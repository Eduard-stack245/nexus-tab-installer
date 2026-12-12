"""Bounded, cancellable download jobs with independent start pacing."""
from dataclasses import dataclass, field
from threading import Event, Lock, Thread, current_thread
from queue import Queue, Empty
import itertools
import time
import json
from pathlib import Path
import re
import os
import tempfile
from nexus_tab_installer.core.recovery_center import read_record, safe_info, identity

HISTORY_LIMIT=8*1024**2
HISTORY_COUNT=500
MAX_DOWNLOAD_SLOTS=128
DEFAULT_DOWNLOAD_SLOTS=3
WORKER_IDLE_SECONDS=2.0


def validate_workers(value):
    if type(value) is not int or not 1 <= value <= MAX_DOWNLOAD_SLOTS:
        raise ValueError(f'Download workers must be between 1 and {MAX_DOWNLOAD_SLOTS}')
    return value


def parse_slots(value):
    """One canonical integer format shared by config, UI and portable transfers."""
    if (type(value) is not str or not value or len(value)>len(str(MAX_DOWNLOAD_SLOTS))
            or not value.isascii() or not value.isdecimal() or value.startswith('0')):
        raise ValueError('Invalid download slots')
    return validate_workers(int(value))


def configured_slots(value):
    """Invalid or missing stored preferences keep the original safe default."""
    try:return parse_slots(value)
    except ValueError:return DEFAULT_DOWNLOAD_SLOTS


class HistoryConflict(ValueError):
    """An existing history file cannot safely be replaced."""

@dataclass
class Job:
    id: int
    game: str
    mod_id: int
    file_id: int
    filename: str
    key: str | None = field(default=None, repr=False)
    expires: str | None = field(default=None, repr=False)
    user_id: str | None = field(default=None, repr=False)
    apikey: str = field(default='', repr=False)
    # Signed CDN link handed over by the browser extension (short-lived, never saved).
    url: str | None = field(default=None, repr=False)
    task: str = ''
    fallback: str = ''  # 'browser' when the CDN refused the handed-over link
    directory: str = ''
    export_directory: str = ''
    state: str = 'queued'
    progress: int = 0
    total: int = 0
    error: str = ''
    cancel: Event = field(default_factory=Event, repr=False)


@dataclass(frozen=True)
class JobView:
    """Immutable presentation data, without download credentials."""
    id: int
    game: str
    mod_id: int
    file_id: int
    filename: str
    directory: str
    state: str
    progress: int
    total: int
    error: str


class JobNotifications:
    """Coalesce UI wake-ups, not job state or terminal results.

    A consumer must acknowledge before reading the current job state. If a
    producer updates the job after acknowledgement, it can enqueue a new wake-up.
    The queue is unbounded, so publication never waits for the UI to drain it.
    """
    def __init__(self, incoming):
        self.incoming=incoming
        self.lock=Lock()
        self.pending=set()

    def publish(self, job):
        with self.lock:
            if job.id not in self.pending:
                self.incoming.put_nowait(('job',job.id))
                self.pending.add(job.id)

    def acknowledge(self, job_id):
        with self.lock:
            self.pending.discard(job_id)


class DownloadQueue:
    def __init__(self, process, on_change=None, history_path=None, on_history_error=None, *,
                 workers=1, start_interval=lambda: 0, start_hold=lambda: 0):
        self.process, self.on_change = process, (on_change or (lambda job: None))
        self.items = {}
        self.pending = Queue()
        self.lock = Lock()
        self.history_lock = Lock()
        self.on_history_error = on_history_error or (lambda exc: None)
        self.history_unavailable = False
        self.history_conflict = False
        self._history_identity = None
        self.ids = itertools.count(1)
        self.history_path = Path(history_path).absolute() if history_path else None
        self._load_history()
        self.max_workers = validate_workers(workers)
        self.worker_start_limited = False
        self.start_interval, self.start_hold = start_interval, start_hold
        self._dispatch_lock = Lock()
        self._last_start = None
        self._browser_reserved = False
        self.stopped = Event()
        self._worker_lock = Lock()
        self.thread = Thread(target=self._run, daemon=True)
        self.threads = [self.thread]
        self.thread.start()

    def _enqueue(self, job):
        self.pending.put(job)
        self._grow_workers()

    def set_workers(self, workers):
        """Apply a live limit. Already running transfers and browser leases finish normally."""
        validate_workers(workers)
        with self.lock:
            self.max_workers=workers
        self._grow_workers()

    def _grow_workers(self):
        # Idle controllers need only the original worker. Grow on actual demand.
        with self._worker_lock:
            if self.stopped.is_set():
                return
            self.threads[:]=[t for t in self.threads if t.is_alive()]
            with self.lock:
                needed = min(self.max_workers, sum(j.state in ('queued','downloading') for j in self.items.values()))
            limited=False
            while len(self.threads) < needed:
                thread = Thread(target=self._run, daemon=True)
                try:thread.start()
                except (RuntimeError,OSError):
                    # OS resource exhaustion must not strand the queued job.
                    # Existing workers continue; a later enqueue or completion retries.
                    limited=True
                    break
                self.threads.append(thread)
            with self.lock:self.worker_start_limited=limited

    def _retire_idle(self, idle_since):
        if time.monotonic()-idle_since<WORKER_IDLE_SECONDS:return False
        # Called outside the dispatch lock. Enqueue publishes before acquiring
        # this lock, so retirement cannot leave newly queued work without a worker.
        with self._worker_lock:
            if len(self.threads)<=1 or current_thread() is self.thread or not self.pending.empty():
                return False
            self.threads.remove(current_thread())
            return True

    def _history_stamp(self):
        try:info=safe_info(self.history_path,'file')
        except FileNotFoundError:return None
        if info.st_nlink!=1 or not info.st_ino:
            raise HistoryConflict('Unsafe download history file')
        return identity(info)

    def _load_history(self):
        if not self.history_path:return
        try:
            records,stamp=read_record(self.history_path,HISTORY_LIMIT,record_type=list)
            if len(records)>HISTORY_COUNT:raise ValueError('History record limit')
            restored={}
            for record in records:
                if not isinstance(record,dict):raise ValueError('Invalid history record')
                numbers=(record.get('id'),record.get('mod_id'),record.get('file_id'),
                         record.get('progress',0),record.get('total',0))
                if (any(type(n) is not int or not 0<=n<2**63 for n in numbers)
                        or not numbers[0] or not numbers[1] or numbers[0] in restored):
                    raise ValueError('Invalid history identifiers')
                if (not isinstance(record.get('game'),str) or
                        not re.fullmatch(r'[A-Za-z0-9_-]{2,80}',record['game']) or
                        any(not isinstance(record.get(k,''),str) for k in
                            ('filename','directory','export_directory','error')) or
                        not isinstance(record.get('state'),str)):
                    raise ValueError('Invalid history fields')
                state=record['state']
                if state in ('queued','downloading'):state='interrupted'
                if state not in ('finished','failed','cancelled','interrupted'):
                    raise ValueError('Invalid history state')
                job=Job(numbers[0],record['game'],numbers[1],numbers[2],record.get('filename',''),
                        directory=record.get('directory',''),export_directory=record.get('export_directory',''),
                        state=state,progress=numbers[3],total=numbers[4],error=record.get('error',''))
                restored[job.id]=job
            self.items.update(restored)
            self.ids=itertools.count(max(restored,default=0)+1)
            self._history_identity=stamp
        except FileNotFoundError:
            return
        except (OSError,ValueError,TypeError,RuntimeError) as exc:
            self.history_unavailable=True
            self.history_conflict=True
            try:self.on_history_error(exc)
            except Exception:pass

    @staticmethod
    def _history_error_text(job):
        # HTTP exceptions may embed the very credentials omitted from the schema.
        error = str(job.error or '')
        for secret in sorted({str(s) for s in (job.apikey, job.key, job.url) if s}, key=len, reverse=True):
            error = error.replace(secret, '[redacted]')
        return re.sub(r'(?i)\b(?:https?://|nxm://)\S+', '[link redacted]', error)[:1000]

    def _forget_credentials(self, job):
        """Called under self.lock only when no transfer needs the credentials."""
        # Sanitize the retained error BEFORE dropping the values used to redact it.
        job.error=self._history_error_text(job)
        job.apikey=''
        job.key=job.expires=job.user_id=job.url=None

    def _save_history(self):
        if not self.history_path:
            return
        # Serialize the snapshot AND its publication. Taking a snapshot before
        # acquiring history_lock can let an older snapshot overwrite a newer one.
        report = None
        with self.history_lock:
            temporary = None
            try:
                with self.lock:
                    records = [dict(id=j.id, game=j.game, mod_id=j.mod_id, file_id=j.file_id,
                                    filename=j.filename, directory=j.directory, export_directory=j.export_directory, state=j.state,
                                    progress=j.progress, total=j.total, error=self._history_error_text(j))
                               for j in list(self.items.values())[-HISTORY_COUNT:]]
                raw=json.dumps(records,ensure_ascii=False,indent=2).encode('utf-8')
                if len(raw)>HISTORY_LIMIT:raise ValueError('History storage limit')
                self.history_path.parent.mkdir(parents=True,exist_ok=True)
                safe_info(self.history_path.parent,'directory')
                try:previous=self._history_stamp()
                except OSError as exc:raise HistoryConflict('Unsafe download history path') from exc
                if previous is not None and previous!=self._history_identity:
                    raise HistoryConflict('Download history changed or could not be loaded')
                with tempfile.NamedTemporaryFile(mode='wb', dir=self.history_path.parent,
                                                 prefix=self.history_path.name+'.', suffix='.tmp', delete=False) as out:
                    temporary = Path(out.name)
                    out.write(raw)
                    out.flush()
                    os.fsync(out.fileno())
                if self._history_stamp()!=previous:
                    raise HistoryConflict('Download history changed before publication')
                temporary.replace(self.history_path)
                self._history_identity=self._history_stamp()
                self.history_unavailable=False
                self.history_conflict=False
            except (OSError,ValueError,UnicodeError,RuntimeError) as exc:
                if isinstance(exc,HistoryConflict):self.history_conflict=True
                if not self.history_unavailable:
                    report = exc
                self.history_unavailable = True
            finally:
                if temporary is not None:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass
        if report is not None:
            try:
                self.on_history_error(report)
            except Exception:
                # A diagnostics callback must not kill the download worker.
                pass

    def flush_history(self):
        """Retry a failed save without scheduling or cancelling any download."""
        self._save_history()
        return not self.history_unavailable

    def prune_history(self, *, settled_ids, protected_ids, first_new_job):
        """Release only obsolete jobs, preserving the persisted history window.

        Called by the UI after terminal handling, never by the worker.
        Current-launch retryable failures and workspace references outlive
        the usual history window. Do not prune unsaved history or busy jobs.
        """
        if not self.history_path or not self.history_lock.acquire(blocking=False):
            return set()
        try:
            if self.history_unavailable or self._history_identity is None:
                return set()
            with self.lock:
                if len(self.items)<=HISTORY_COUNT:
                    return set()
                if any(j.state in ('queued','downloading') for j in self.items.values()):
                    return set()
                recent=set(list(self.items)[-HISTORY_COUNT:])
                newest={}
                for j in self.items.values():
                    newest[(j.game,j.mod_id,j.file_id)]=j
                retryable={j.id for j in newest.values()
                           if j.id>=first_new_job and j.state in ('failed','cancelled','interrupted')}
                keep=recent | retryable | set(protected_ids)
                keep.update(j.id for j in self.items.values()
                            if j.id>=first_new_job and j.id not in settled_ids)
                # A protected older failure must not become the latest
                # attempt merely because its successful retry was retired.
                keep.update(newest[(j.game,j.mod_id,j.file_id)].id
                            for j in self.items.values()
                            if j.id in keep and j.id>=first_new_job
                            and j.state in ('failed','cancelled','interrupted'))
                retired={j.id for j in self.items.values()
                         if j.id not in keep
                         and j.state in ('finished','failed','cancelled','interrupted')
                         and (j.id<first_new_job or j.id in settled_ids)}
                for ident in retired:del self.items[ident]
                return retired
        finally:
            self.history_lock.release()

    def presentation_snapshot(self):
        with self.lock:
            return tuple(JobView(j.id,j.game,j.mod_id,j.file_id,j.filename,j.directory,
                                 j.state,j.progress,j.total,self._history_error_text(j))
                         for j in self.items.values())

    def busy(self):
        with self.lock:
            return any(j.state in ('queued', 'downloading') for j in self.items.values())

    def has_capacity(self):
        """Whether another handoff can be admitted without a transfer backlog."""
        with self.lock:
            return (sum(j.state in ('queued', 'downloading') for j in self.items.values())
                    + int(self._browser_reserved)) < self.max_workers

    def scheduling_status(self):
        """Read-only snapshot for displaying why the next transfer is waiting."""
        with self.lock:
            active = sum(j.state == 'downloading' for j in self.items.values())
            waiting = sum(j.state == 'queued' for j in self.items.values())
            occupied = active + int(self._browser_reserved)
            last = self._last_start
            capacity = self.max_workers
            limited = self.worker_start_limited
        hold = self.start_hold() if waiting else 0
        gap = max(0, last + self.start_interval() - time.monotonic()) if waiting and last is not None else 0
        if hold > 0:
            reason, delay = 'cooldown', hold
        elif waiting and occupied >= capacity:
            reason, delay = 'capacity', 0
        elif gap > 0:
            reason, delay = 'gap', gap
        elif waiting and limited:
            reason, delay = 'resources', 0
        else:
            reason, delay = '', 0
        return active, waiting, occupied, reason, delay

    def reserve_browser_slot(self):
        """Reserve capacity before the browser opens a page that may download a file."""
        with self.lock:
            if self.stopped.is_set() or self._browser_reserved:
                return False
            if sum(j.state in ('queued', 'downloading') for j in self.items.values()) >= self.max_workers:
                return False
            self._browser_reserved = True
            return True

    def release_browser_slot(self):
        with self.lock:
            self._browser_reserved = False

    def has_active(self, game, mod_id, file_id):
        with self.lock:
            return any(j.game == game and j.mod_id == int(mod_id) and
                       j.file_id == int(file_id) and j.state in ('queued', 'downloading')
                       for j in self.items.values())

    def add(self, game, mod_id, file_id, filename, key=None, expires=None, apikey="", directory="", user_id=None, export_directory="", url=None, task="", *, before_enqueue=None):
        # Check and insert atomically: concurrent NXM deliveries cannot create duplicate jobs.
        with self.lock:
            if any(j.game == game and j.mod_id == int(mod_id) and
                   j.file_id == int(file_id) and j.state in ('queued', 'downloading')
                   for j in self.items.values()):
                return None
            job = Job(next(self.ids), game, int(mod_id), int(file_id), filename,
                      key=key, expires=expires, user_id=user_id, apikey=apikey,
                      url=url, task=task, directory=directory)
            job.export_directory = export_directory
            self.items[job.id] = job
            # The caller may register the session route before a fast worker
            # can emit a terminal event. This callback must not re-enter the queue.
            if before_enqueue is not None:
                try:
                    before_enqueue(job)
                except Exception:
                    del self.items[job.id]
                    raise
        # Publish the initial state before the worker can mutate this shared Job.
        # Otherwise a fast transfer can emit a premature terminal notification
        # from this caller while the worker is still writing its final history.
        self._save_history()
        try:
            self.on_change(job)
        finally:
            self._enqueue(job)
        return job

    def retry(self, id, *, apikey, key=None, expires=None, user_id=None, directory=None, export_directory=None):
        """Retry historical job with fresh credentials. NXM tokens are never restored from disk."""
        with self.lock:
            original = self.items.get(int(id))
            if not original or original.state not in ('failed', 'cancelled', 'interrupted'):
                return None
            if any(j.id != original.id and j.game == original.game and
                   j.mod_id == original.mod_id and j.file_id == original.file_id and
                   j.state in ('queued', 'downloading') for j in self.items.values()):
                return None
            if not apikey:
                raise ValueError('API key required to retry')
            job = Job(next(self.ids), original.game, original.mod_id, original.file_id,
                      original.filename, key=key, expires=expires, user_id=user_id, apikey=apikey,
                      task=original.task,
                      directory=directory if directory is not None else original.directory)
            job.export_directory = export_directory if export_directory is not None else original.export_directory
            self.items[job.id] = job
        # Publish the initial state before the worker can mutate this shared Job.
        # Otherwise a fast transfer can emit a premature terminal notification
        # from this caller while the worker is still writing its final history.
        self._save_history()
        try:
            self.on_change(job)
        finally:
            self._enqueue(job)
        return job

    def cancel(self, id):
        with self.lock:
            job = self.items.get(int(id))
            if not job or job.state not in ('queued', 'downloading'):
                return False
            job.cancel.set()
            if job.state == 'queued':
                self._forget_credentials(job)
                job.state = 'cancelled'
        self._save_history()
        self.on_change(job)
        return True

    def update(self, job, done, total):
        with self.lock:
            job.progress, job.total = done, total
        self.on_change(job)

    def _start(self, job):
        # Reserve starts in FIFO order. Never hold the state/history locks while waiting.
        while not self.stopped.is_set() and not job.cancel.is_set():
            now = time.monotonic()
            gap = 0 if self._last_start is None else self._last_start + self.start_interval() - now
            delay = max(gap, self.start_hold())
            if delay <= 0:
                with self.lock:
                    if self.stopped.is_set() or job.cancel.is_set():
                        break
                    active = sum(j.state == 'downloading' for j in self.items.values())
                    if active + int(self._browser_reserved) < self.max_workers:
                        job.state = 'downloading'
                        self._last_start = time.monotonic()
                        return True
                delay = .1
            job.cancel.wait(min(delay, .1))
        return False

    def _run(self):
        idle_since=time.monotonic()
        while not self.stopped.is_set():
            with self._dispatch_lock:
                if self.stopped.is_set():
                    return
                try:
                    job = self.pending.get(timeout=.05)
                except Empty:
                    job=None
                if job is not None and not self._start(job):
                    self.pending.task_done()
                    idle_since=time.monotonic()
                    continue
            if job is None:
                if self._retire_idle(idle_since):return
                continue
            try:
                self.on_change(job)
                try:
                    self.process(job, lambda n, t: self.update(job, n, t))
                    with self.lock:
                        self._forget_credentials(job)
                        job.state = 'cancelled' if job.cancel.is_set() else 'finished'
                except Exception as exc:
                    with self.lock:
                        job.error = '' if job.cancel.is_set() else str(exc)
                        self._forget_credentials(job)
                        job.state = 'cancelled' if job.cancel.is_set() else 'failed'
                self._save_history()
                self.on_change(job)
            finally:
                self.pending.task_done()
                idle_since=time.monotonic()
                if self.worker_start_limited and not self.stopped.is_set():
                    self._grow_workers()

    def close(self):
        self.stopped.set()
        with self.lock:
            for job in self.items.values():
                if job.state in ('queued', 'downloading'):
                    job.cancel.set()
                    if job.state=='queued':
                        self._forget_credentials(job)
        with self._worker_lock:
            threads = tuple(self.threads)
        deadline = time.monotonic() + 2
        for thread in threads:
            thread.join(timeout=max(0, deadline - time.monotonic()))
