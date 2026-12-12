"""Bounded session-only undo/redo; archive moves never copy the payload.

The journal is written before moving a file. A crashed session is retained
rather than guessed to be safe to clean. Only this process's session is finalized.
"""
from pathlib import Path
import json
import os
import shutil
import uuid
import socket
import time
import threading
import psutil
from dataclasses import dataclass, field

@dataclass
class Action:
    label: str
    undo: object
    redo: object
    detail: str = ''
    deferred: bool = False
    sequence: int = field(default=0, init=False)

@dataclass(frozen=True)
class HistoryRow:
    sequence: int
    label: str
    detail: str
    timestamp: float
    state: str

class SessionHistory:
    def __init__(self, limit=40, event_limit=200):
        if limit < 1 or event_limit < limit:
            raise ValueError('Invalid history limits')
        self.limit=limit
        self.event_limit=event_limit
        self._rows=[]
        self._sequence=0
        self.revision=0
        self.past=[]
        self.future=[]
        self.replaying=False
        self.pending_move=None
        self._queued=[]
        self.lock=threading.RLock()

    def push(self, action):
        with self.lock:
            if self.pending_move is not None:
                self._queued.append(action)
                self._queued=self._queued[-self.limit:]
                return
            if not self.replaying:
                discarded={a.sequence for a in self.future}
                self._rows=[r for r in self._rows if r.sequence not in discarded]
                self.future.clear()
                action.sequence=self._append(action.label, action.detail, 'action')
                self.past.append(action)
                self.past=self.past[-self.limit:]
                self._trim()
                self.revision+=1

    def _append(self,label,detail,state):
        self._sequence+=1
        self._rows.append(HistoryRow(self._sequence,label,str(detail)[:240],time.time(),state))
        return self._sequence

    def _trim(self):
        live={a.sequence for a in self.past+self.future}
        while len(self._rows)>self.event_limit:
            idx=next((i for i,r in enumerate(self._rows) if r.sequence not in live),None)
            if idx is None:
                break
            self._rows.pop(idx)

    def note(self,label,detail='',*,failed=False):
        """Record an observed result, not a command; never invalidate Redo."""
        with self.lock:
            self._append(label,detail,'failed' if failed else 'event')
            self._trim()
            self.revision+=1

    def retire(self,labels):
        """Close profile-local undo branches without deleting shared trash payloads."""
        with self.lock:
            if self.pending_move is not None or self.replaying:
                raise ValueError('History is busy')
            old=len(self.past)+len(self.future)
            retired={a.sequence for a in self.past+self.future if a.label in labels}
            self.past[:]=[a for a in self.past if a.sequence not in retired]
            self.future[:]=[a for a in self.future if a.sequence not in retired]
            self._rows=[HistoryRow(r.sequence,r.label,r.detail,r.timestamp,'retired') if r.sequence in retired else r for r in self._rows]
            if old!=len(self.past)+len(self.future):self.revision+=1

    def rows(self):
        with self.lock:
            applied={a.sequence for a in self.past}
            undone={a.sequence for a in self.future}
            current=self.past[-1].sequence if self.past else None
            pending=self.pending_move
            pending_sequence=pending[1].sequence if pending else None
            return tuple(HistoryRow(r.sequence,r.label,r.detail,r.timestamp,
                       (('pending_redo' if pending[0] else 'pending_undo') if r.sequence==pending_sequence else 'current' if r.sequence==current else 'applied' if r.sequence in applied else
                        'undone' if r.sequence in undone else 'committed') if r.state=='action' else r.state)
                       for r in self._rows)

    def move(self, redo=False):
        with self.lock:
            return self._move(redo)

    def _move(self, redo):
        source,target=(self.future,self.past) if redo else (self.past,self.future)
        if not source or self.replaying or self.pending_move is not None:
            return False
        action=source[-1]
        if action.deferred:
            # Callback submits the request only. The history remains unchanged
            # until its exact response is validated by the bridge.
            self.pending_move=(redo,action)
            self.revision+=1
            try:
                (action.redo if redo else action.undo)()
            except BaseException:
                self.finish_move(False)
                raise
            return False
        self.replaying=True
        try:
            (action.redo if redo else action.undo)()
            source.pop()
            target.append(action)
            self.revision+=1
            return True
        finally:
            self.replaying=False

    def finish_move(self,success):
        with self.lock:
            if self.pending_move is None:
                return False
            redo,action=self.pending_move
            source,target=(self.future,self.past) if redo else (self.past,self.future)
            if success:
                if not source or source[-1] is not action:
                    raise RuntimeError('History position changed unexpectedly')
                source.pop()
                target.append(action)
            self.pending_move=None
            queued,self._queued=self._queued,[]
            # Independent edits made while the manager was responding are not lost.
            # A new edit after a successful Undo discards the redo branch as usual.
            for item in queued:
                self.push(item)
            self.revision+=1
            return success

def atomic_json(path, data):
    tmp=path.with_name('.'+uuid.uuid4().hex+'.tmp')
    try:
        with tmp.open('w',encoding='utf-8') as stream:
            json.dump(data,stream,ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)

class SessionTrash:
    """Owned archive/session paths only; same-volume rename or refuse."""
    def __init__(self, data, sessions, limit=40):
        self.root=Path(data).resolve()/'session-undo'
        self.sessions=Path(sessions).resolve()
        self.folder=self.root/uuid.uuid4().hex
        self.limit=limit
        self.records=[]
        self.closed=False

    def _safe(self,path):
        path=Path(path)
        if path.resolve()!=path or self.sessions not in path.parents or len(path.relative_to(self.sessions).parts) not in (1,2):
            raise ValueError('Unsafe archive path')
        if path.name.startswith('.') or path.name=='collection.json':
            raise ValueError('Unsafe archive path')
        return path

    def _move(self,src,dst):
        if not src.exists() or src.is_symlink() or src.resolve()!=src or dst.exists() or dst.resolve()!=dst:
            raise OSError('Archive location changed; operation refused')
        dst.parent.mkdir(parents=True,exist_ok=True)
        # os.rename on Windows refuses an existing destination; no copy fallback.
        os.rename(src,dst)

    @staticmethod
    def fingerprint(path):
        rows=[]
        stack=[path]
        while stack:
            item=stack.pop()
            if item.is_symlink() or item.resolve()!=item:
                raise OSError('Unsafe archive path')
            info=item.stat()
            rows.append((str(item.relative_to(path)),info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns))
            if len(rows)>10000:
                raise OSError('Too many files in one session')
            if item.is_dir():
                stack.extend(item.iterdir())
        return sorted(rows)

    def remove(self,path,*,expected_fingerprint=None):
        if self.closed or len(self.records)>=self.limit:
            raise OSError('Session trash limit reached')
        path=self._safe(Path(path).absolute())
        if path.is_dir() and len(path.relative_to(self.sessions).parts)!=1:
            raise ValueError('Unsafe session folder')
        if path.is_file() and len(path.relative_to(self.sessions).parts)!=2:
            raise ValueError('Unsafe archive file')
        original_fingerprint=self.fingerprint(path)
        if expected_fingerprint is not None and original_fingerprint!=expected_fingerprint:
            raise OSError('Archive changed after confirmation')
        if self.root.resolve()!=self.root:
            raise OSError('Unsafe session trash')
        self.folder.mkdir(parents=True,exist_ok=True)
        if self.folder.resolve()!=self.folder:
            raise OSError('Unsafe session trash')
        owner=self.folder/'owner.json'
        if not owner.exists():
            atomic_json(owner,{'pid':os.getpid(),'created':psutil.Process().create_time(),'host':socket.gethostname()})
        entry=self.folder/uuid.uuid4().hex
        entry.mkdir()
        record={'original':path.relative_to(self.sessions).as_posix(),'payload':'payload','created_ns':time.time_ns()}
        atomic_json(entry/'record.json',record)
        payload=entry/'payload'
        try:
            if path.is_file() and (path.parent/'collection.json').is_file():
                manifest=path.parent/'collection.json'
                if manifest.is_symlink() or manifest.stat().st_size>8*1024*1024:
                    raise OSError('Unsafe session manifest')
                shutil.copy2(manifest,entry/'collection.json')
            if expected_fingerprint is not None and self.fingerprint(path)!=expected_fingerprint:
                raise OSError('Archive changed after confirmation')
            self._move(path,payload)
        except Exception:
            shutil.rmtree(entry,ignore_errors=True)
            raise
        self.records.append(entry)
        def undo():
            if self.fingerprint(payload)!=original_fingerprint:
                raise OSError('Archive contents changed; operation refused')
            if path.exists():
                raise OSError('Archive location changed; operation refused')
            if (entry/'collection.json').is_file() and not (path.parent/'collection.json').exists():
                path.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(entry/'collection.json',path.parent/'collection.json')
            self._move(payload,self._safe(path))
        def redo():
            if self.fingerprint(path)!=original_fingerprint:
                raise OSError('Archive contents changed; operation refused')
            self._move(self._safe(path),payload)
        return Action('archive_delete',undo,redo)

    def finalize(self):
        if self.closed:
            return
        self.closed=True
        # Only folders created by this instance. Never purge older crash sessions.
        if self.folder.exists() and self.folder.resolve()==self.folder:
            shutil.rmtree(self.folder)
        try:
            self.root.rmdir()
        except OSError:
            pass

    def previous(self):
        """Compatibility view of bounded recovery inspection."""
        from nexus_tab_installer.core.recovery_center import scan_recovery
        return [(r.entry,r.original,r.created_ns) for r in scan_recovery(self).rows]

    def restore_previous(self, entry):
        from nexus_tab_installer.core.recovery_center import scan_recovery, restore_item
        matches=[row for row in scan_recovery(self).rows if row.entry==Path(entry)]
        if len(matches)!=1:
            raise OSError('Recovery entry is unavailable or still in use')
        return restore_item(self,matches[0])
