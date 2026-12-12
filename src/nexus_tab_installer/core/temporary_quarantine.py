"""Persistent, bounded quarantine for narrowly scoped temporary application data.

A record is published before a same-volume, no-replace Windows rename.
No automatic purge. A failed/interrupted purge remains visible as unsafe.
"""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
import ctypes
import json
from itertools import islice
import ntpath
import os
import re
import stat
import time
import uuid

from .recovery_center import safe_info, read_record
from .settings_transfer import write_new
from .session_undo import atomic_json

DAYS=(7,14,30,90)
MIN_AGE=7*86400
MAX_CASES=200
MAX_TREE=4000
MAX_SECONDS=5
MAX_RECORD=2*1024**2
MAX_BATCH=10
HEX=re.compile(r'[0-9a-f]{32}\Z')
EXPORT=re.compile(r'manager-diagnostic-[0-9a-f]{32}\.json\Z')
SLUG=re.compile(r'[a-z0-9_-]{2,80}\Z')
NUMBER=re.compile(r'[1-9][0-9]{0,19}\Z')


def parts(value):
    if not isinstance(value,str) or len(value)>4096:raise ValueError('Unsafe relative path')
    items=value.split('/')
    if any(not p or p in ('.','..') or p.rstrip(' .')!=p or
           (ntpath.isreserved(p) if hasattr(ntpath,'isreserved') else PureWindowsPath(p).is_reserved()) or any(ord(c)<32 or c in '\\:<>"|?*' for c in p) for p in items):
        raise ValueError('Unsafe relative path')
    return items


def scope(value):
    p=parts(value)
    if len(p)==3 and p[0]=='sessions' and p[2].startswith('.') and p[2].endswith('.part'):
        return 'partial_download'
    if (len(p)==6 and p[:2]==['queue','transfers'] and SLUG.fullmatch(p[2]) and NUMBER.fullmatch(p[3]) and
        (p[4]=='unknown' or NUMBER.fullmatch(p[4])) and p[5].startswith('.') and p[5].endswith('.part')):
        return 'partial_download'
    if len(p)==2 and p[0]=='staging' and p[1].startswith('.nexus-stage-') and len(p[1])>13:
        return 'temporary_stage'
    if len(p)==2 and p[0]=='packs' and EXPORT.fullmatch(p[1]):
        return 'diagnostic_export'
    raise ValueError('Protected location')


def report_format(path):
    from nexus_tab_installer.integrations import manager_reconcile as rec
    obj,_=read_record(path,8192)
    if (set(obj)!={'format','manager','operation','journal_state','protocol_artifacts','execution_marker',
                 'comparison','execution_proven','automatic_replay','history_reconstructed'} or
        obj['format']!='nexus-tab-manager-diagnostic-v1' or obj['manager'] not in ('mo2','vortex') or
        obj['operation'] not in rec.MUTATIONS or obj['journal_state'] not in rec.STATES or
        obj['execution_marker'] not in ('present','absent','unknown') or
        not isinstance(obj['protocol_artifacts'],list) or any(a not in rec.recovery.ARTIFACTS for a in obj['protocol_artifacts']) or
        any(obj[k] is not False for k in ('execution_proven','automatic_replay','history_reconstructed'))):
        raise ValueError('Not an anonymized report')
    comparison=obj['comparison']
    if comparison is not None and (not isinstance(comparison,dict) or set(comparison)!={'status','detail','coverage'} or
        comparison['status'] not in rec.RESULTS or comparison['detail'] not in rec.DETAILS or
        comparison['coverage'] not in ('inventory','selected','rules','none')):
        raise ValueError('Invalid report comparison')


def signature(info):
    # Rename may change ctime. Retain the identity, type, link count, size and mtime.
    return (info.st_dev,info.st_ino,info.st_size if stat.S_ISREG(info.st_mode) else 0,
            info.st_mtime_ns,'file' if stat.S_ISREG(info.st_mode) else 'directory',info.st_nlink)


def probe(path):
    """Windows share-mode probe. No data are written; handles are closed immediately."""
    if os.name!='nt':raise OSError('Quarantine mutations require Windows')
    from ctypes import wintypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    create=kernel.CreateFileW
    create.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    create.restype=wintypes.HANDLE
    close=kernel.CloseHandle;close.argtypes=[wintypes.HANDLE];close.restype=wintypes.BOOL
    handle=create(str(path),0x80000000,0,None,3,0x00200000,None)
    if handle==ctypes.c_void_p(-1).value:raise OSError('File is open or inaccessible')
    if not close(handle):raise OSError('Could not close file probe')


def tree(path,*,check_open=False,deadline=None):
    if deadline is None:deadline=time.monotonic()+MAX_SECONDS
    rows=[]
    stack=[path]
    while stack:
        if len(rows)>=MAX_TREE or time.monotonic()>=deadline:raise OSError('Quarantine tree limit')
        p=stack.pop()
        info=safe_info(p)
        sig=signature(info)
        if not info.st_ino:raise OSError('Unavailable file identity')
        if sig[4]=='file':
            if info.st_nlink!=1:raise OSError('Hardlinked file')
            if check_open:probe(p)
            if signature(safe_info(p,'file'))!=sig:raise OSError('File changed')
        else:
            with os.scandir(p) as children:
                for child in children:
                    if len(stack)+len(rows)>=MAX_TREE or time.monotonic()>=deadline:raise OSError('Quarantine tree limit')
                    stack.append(Path(child.path))
        relative='.' if p==path else p.relative_to(path).as_posix()
        if relative!='.':parts(relative)
        rows.append((relative,*sig))
    rows.sort()
    # Check directory membership metadata once again after walking.
    for row in rows:
        if time.monotonic()>=deadline:raise OSError('Quarantine tree limit')
        p=path if row[0]=='.' else path.joinpath(*parts(row[0]))
        if signature(safe_info(p))!=row[1:]:raise OSError('Tree changed')
    return tuple(rows)


def totals(rows):
    return sum(r[3] for r in rows if r[5]=='file'),sum(r[5]=='file' for r in rows)


@dataclass(frozen=True)
class Candidate:
    original: str
    category: str
    receipt: tuple
    @property
    def size(self):return totals(self.receipt)[0]


@dataclass(frozen=True)
class Item:
    id: str
    candidate: Candidate
    created: int
    expires: int
    status: str
    phase: str
    stamp: tuple
    @property
    def size(self):return self.candidate.size


def candidate(data,row,*,now=None,deadline=None):
    data=Path(data).absolute()
    safe_info(data,'directory')
    relative=row.path.relative_to(data).as_posix()
    category=scope(relative)
    if category!=row.category:raise ValueError('Category changed')
    receipt=tree(row.path,deadline=deadline)
    if receipt[0][5]!=('directory' if category=='temporary_stage' else 'file'):raise ValueError('Wrong temporary type')
    if (max(r[4] for r in receipt)/1e9>(time.time() if now is None else now)-MIN_AGE or
        totals(receipt)!=(row.size,row.files) or abs(max(r[4] for r in receipt)/1e9-row.modified)>1e-6):
        raise OSError('Temporary file changed or is too recent')
    if category=='diagnostic_export':report_format(row.path)
    return Candidate(relative,category,receipt)


def candidates(data,report):
    result=[];partial=False
    deadline=time.monotonic()+MAX_SECONDS
    for row in report.rows:
        if row.category not in ('partial_download','temporary_stage','diagnostic_export'):continue
        if time.monotonic()>=deadline:partial=True;break
        try:result.append(candidate(data,row,deadline=deadline))
        except (OSError,ValueError,TypeError,RuntimeError,RecursionError):partial=True
    return tuple(result),partial


def _decode(record):
    if set(record)!={'version','original','category','receipt','created','expires','phase'} or type(record['version']) is not int or record['version']!=1:
        raise ValueError('Invalid quarantine record')
    category=scope(record['original'])
    if (category!=record['category'] or type(record['created']) is not int or type(record['expires']) is not int or
        not 0<=record['created']<=253402300799 or record['expires']-record['created'] not in [d*86400 for d in DAYS] or
        record['phase'] not in ('moved','prepared','restored','purging','purged')):
        raise ValueError('Invalid quarantine metadata')
    rows=record['receipt']
    if not isinstance(rows,list) or not 1<=len(rows)<=MAX_TREE:raise ValueError('Invalid tree receipt')
    keys=set()
    for r in rows:
        if (not isinstance(r,list) or len(r)!=7 or not isinstance(r[0],str) or
            (r[0]!='.' and not parts(r[0])) or r[0].casefold() in keys or
            any(type(r[i]) is not int or r[i]<0 for i in (1,2,3,4,6)) or not r[2] or
            r[5] not in ('file','directory') or (r[5]=='file' and r[6]!=1)):
            raise ValueError('Invalid quarantine tree row')
        keys.add(r[0].casefold())
    if rows[0][0]!='.' or rows[0][5]!=('directory' if category=='temporary_stage' else 'file') or rows!=sorted(rows):
        raise ValueError('Invalid quarantine root')
    if category!='temporary_stage' and len(rows)!=1:raise ValueError('Unexpected tree')
    return Candidate(record['original'],category,tuple(tuple(r) for r in rows))


def _encode(c,days):
    if type(days) is not int or days not in DAYS:raise ValueError('Invalid retention')
    now=int(time.time())
    return {'version':1,'original':c.original,'category':c.category,'receipt':[list(r) for r in c.receipt],
            'created':now,'expires':now+days*86400,'phase':'prepared'}


class Quarantine:
    def __init__(self,data):
        self.data=Path(data).absolute()
        self.root=self.data/'temporary-quarantine'

    def _idle(self):
        safe_info(self.data,'directory')
        queue=self.data/'queue'
        if os.path.lexists(queue):
            safe_info(queue,'directory')
            if os.path.lexists(queue/'unfinished-batch.json'):raise OSError('Unfinished queue')
            free=queue/'free-pending.json'
            if os.path.lexists(free):
                info=safe_info(free,'file')
                if info.st_size>1024*1024:raise OSError('Free queue unavailable')
                with free.open('rb') as f:raw=f.read(1024*1024+1)
                if len(raw)>1024*1024 or json.loads(raw)!=[]:raise OSError('Free queue not empty')

    @contextmanager
    def _lock(self):
        self._idle()
        if os.name!='nt':raise OSError('Quarantine mutations require Windows')
        self.root.mkdir(exist_ok=True)
        safe_info(self.root,'directory')
        # OS byte-range lock is released on process exit, including a crash.
        # Keep the lock file itself; never remove a live or stale lock pathname.
        import msvcrt
        lock=self.root/'claim.lock'
        try:
            with lock.open('xb') as f:f.write(b'0')
        except FileExistsError:pass
        info=safe_info(lock,'file')
        if info.st_nlink!=1:raise OSError('Unsafe quarantine lock')
        with lock.open('r+b') as f:
            if signature(os.fstat(f.fileno()))!=signature(info):raise OSError('Quarantine lock changed')
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            try:yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)

    @contextmanager
    def _partial_claims(self, candidates):
        from nexus_tab_installer.downloads.transfer import _partial_lock, DownloadError
        with ExitStack() as stack:
            for c in sorted(candidates,key=lambda x:x.original.casefold()):
                if c.category=='partial_download':
                    try:
                        stack.enter_context(_partial_lock(self._path(c)))
                    except DownloadError as exc:
                        raise OSError('Partial download is active or unsafe') from exc
            yield
    def _path(self,c):
        if scope(c.original)!=c.category:raise ValueError('Protected location')
        return self.data.joinpath(*parts(c.original))

    def _entry(self,ident):
        if not isinstance(ident,str) or not HEX.fullmatch(ident):raise ValueError('Invalid quarantine ID')
        safe_info(self.root,'directory')
        entry=self.root/ident
        safe_info(entry,'directory')
        return entry

    def _record(self,ident):
        entry=self._entry(ident)
        record,stamp=read_record(entry/'record.json',MAX_RECORD)
        c=_decode(record)
        return entry,record,c,stamp

    def _inspect(self,ident,*,deadline=None):
        entry,r,c,stamp=self._record(ident)
        payload=entry/'payload';original=self._path(c)
        has_payload=os.path.lexists(payload)
        has_source=os.path.lexists(original)
        if r['phase']=='purging':status='unsafe'
        elif r['phase']=='purged':status='unsafe' if has_payload else 'purged'
        elif r['phase']=='restored':status='unsafe' if has_payload else 'restored'
        elif has_payload:
            status='occupied' if has_source else 'ready'
            try:
                if tree(payload,deadline=deadline)!=c.receipt:status='unsafe'
                safe_info(original.parent,'directory')
            except (OSError,ValueError):status='unsafe'
        elif has_source and r['phase']=='prepared':
            try:status='not_moved' if tree(original,deadline=deadline)==c.receipt else 'unsafe'
            except (OSError,ValueError):status='unsafe'
        elif has_source and r['phase']=='moved':
            # Crash after restore rename, before journal publication.
            try:status='restored' if tree(original,deadline=deadline)==c.receipt else 'unsafe'
            except (OSError,ValueError):status='unsafe'
        else:status='unsafe'
        return Item(ident,c,r['created'],r['expires'],status,r['phase'],stamp)

    def scan(self):
        rows=[];partial=False;deadline=time.monotonic()+MAX_SECONDS
        try:
            safe_info(self.root,'directory')
            with os.scandir(self.root) as entries:
                count=0
                for e in entries:
                    if e.name=='claim.lock':continue
                    count+=1
                    if count>MAX_CASES or time.monotonic()>=deadline:partial=True;break
                    try:rows.append(self._inspect(e.name,deadline=deadline))
                    except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):partial=True
        except FileNotFoundError:pass
        except OSError:partial=True
        return tuple(sorted(rows,key=lambda x:(-x.created,x.id))),partial

    def _check_source(self,c,deadline):
        self._idle()
        path=self._path(c)
        if tree(path,check_open=True,deadline=deadline)!=c.receipt:raise OSError('Temporary file changed')
        if max(r[4] for r in c.receipt)/1e9>time.time()-MIN_AGE:raise OSError('Temporary file too recent')
        if c.category=='diagnostic_export':report_format(path)
        return path

    def _publish(self,entry,record,phase):
        safe_info(entry/'record.json','file')
        atomic_json(entry/'record.json',dict(record,phase=phase))

    def move(self,selected,days):
        selected=tuple(selected)
        if not 1<=len(selected)<=MAX_BATCH or len({c.original.casefold() for c in selected})!=len(selected):
            raise ValueError('Invalid quarantine selection')
        with self._lock(), self._partial_claims(selected):
            with os.scandir(self.root) as entries:
                count=sum(1 for e in islice(entries,MAX_CASES+2) if e.name!='claim.lock')
            if count+len(selected)>MAX_CASES:raise OSError('Quarantine retention limit')
            deadline=time.monotonic()+MAX_SECONDS
            # Recheck the entire plan before the first move.
            for c in selected:
                _decode(_encode(c,days));self._check_source(c,deadline)
            moved=[]
            for c in selected:
                try:
                    path=self._check_source(c,deadline)
                    entry=self.root/uuid.uuid4().hex;entry.mkdir()
                    record=_encode(c,days)
                    write_new(entry/'record.json',record,MAX_RECORD)
                    if os.path.lexists(entry/'payload'):raise OSError('Occupied payload')
                    os.rename(path,entry/'payload') # Windows no-replace, same-volume only.
                    moved.append(entry.name)
                    self._publish(entry,record,'moved')
                except (OSError,ValueError,TypeError,RuntimeError):
                    return tuple(moved),True
            return tuple(moved),False

    def _validate_item(self,item,*,purge=False,deadline=None):
        self._idle()
        if self._inspect(item.id,deadline=deadline)!=item or item.status!='ready':raise OSError('Quarantine entry changed')
        if purge and item.expires>time.time():
            raise OSError('Retention not expired')
        entry,r,c,_=self._record(item.id)
        original=self._path(c);payload=entry/'payload'
        if os.path.lexists(original):raise OSError('Original occupied')
        safe_info(original.parent,'directory')
        if tree(payload,check_open=True,deadline=deadline)!=c.receipt:raise OSError('Quarantine payload changed')
        return entry,r,original,payload

    def _purge_payload(self,payload,receipt,deadline):
        # Remove only recorded files and then empty recorded directories.
        # A newly inserted child prevents rmdir. A failure leaves purging
        # evidence and never resumes automatically.
        for row in sorted(receipt,key=lambda r:(r[5]=='file',r[0].count('/')+(r[0]!='.'),r[0]),reverse=True):
            self._idle()
            if time.monotonic()>=deadline:raise OSError('Quarantine purge limit')
            path=payload if row[0]=='.' else payload.joinpath(*parts(row[0]))
            current=signature(safe_info(path))
            if row[5]=='file':
                if current!=row[1:]:raise OSError('Quarantine file changed')
                probe(path)
                if signature(safe_info(path,'file'))!=current:raise OSError('Quarantine file changed')
                path.unlink()
            else:
                if current[:2]!=row[1:3] or current[4]!='directory':raise OSError('Quarantine directory changed')
                path.rmdir()

    def act(self,selected,*,purge=False):
        selected=tuple(selected)
        if not 1<=len(selected)<=MAX_BATCH or len({x.id for x in selected})!=len(selected):
            raise ValueError('Invalid quarantine selection')
        with self._lock(), self._partial_claims(() if purge else (item.candidate for item in selected)):
            deadline=time.monotonic()+MAX_SECONDS
            for item in selected:self._validate_item(item,purge=purge,deadline=deadline)
            done=[]
            for item in selected:
                try:
                    entry,r,original,payload=self._validate_item(item,purge=purge,deadline=deadline)
                    if purge:
                        self._publish(entry,r,'purging')
                        self._purge_payload(payload,item.candidate.receipt,deadline)
                        done.append(item.id)
                        self._publish(entry,r,'purged')
                    else:
                        os.rename(payload,original)
                        done.append(item.id)
                        self._publish(entry,r,'restored')
                except (OSError,ValueError,TypeError,RuntimeError):
                    return tuple(done),True
            return tuple(done),False
