"""Read-only, bounded SHA-256 preflight for application-owned installations."""
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
import hashlib
import os
import re
import time

from nexus_tab_installer.core.recovery_center import safe_info, identity, read_record
from nexus_tab_installer.integrations import managed_install as m

MAX_BYTES=8*1024**3
MAX_SECONDS=30
MAX_FILES=10000
MAX_JOURNALS=1000
HASH=re.compile(r'[0-9a-f]{64}\Z')
ID=re.compile(r'[0-9a-f]{32}\Z')


@dataclass(frozen=True)
class FileCheck:
    path: str
    current: str
    backup: str
    snapshot: str
    action: str
    receipt: tuple


@dataclass(frozen=True)
class RollbackPreview:
    install_id: str
    mode: str
    target: str
    state: str
    rows: tuple
    blockers: tuple
    manifest_stamp: tuple
    complete: bool
    target_identity: tuple=()

    @property
    def ready(self):
        return self.complete and bool(self.rows) and not self.blockers


class Limit(m.InstallError):
    pass


class Budget:
    def __init__(self,max_bytes,max_seconds):
        self.remaining=max_bytes
        self.deadline=time.monotonic()+max_seconds

    def tick(self):
        if time.monotonic()>=self.deadline:
            raise Limit()

    def hash(self,path):
        self.tick()
        try:
            info=safe_info(path,'file')
        except FileNotFoundError:
            if path.resolve()!=path:
                raise OSError('Unsafe path')
            return None,None
        if info.st_nlink!=1:raise OSError('Unsafe linked file')
        if info.st_size>self.remaining:
            raise Limit()
        h=hashlib.sha256()
        with path.open('rb') as f:
            while True:
                self.tick()
                chunk=f.read(1024*1024)
                if not chunk:break
                self.remaining-=len(chunk)
                if self.remaining<0:raise Limit()
                h.update(chunk)
        stamp=identity(info)
        if identity(safe_info(path,'file'))!=stamp:
            raise OSError('File changed during verification')
        return h.hexdigest(),stamp


def relative(value):
    if not isinstance(value,str) or '\\' in value or ':' in value:
        raise ValueError('Unsafe manifest path')
    parts=value.split('/')
    if any(not p or p in ('.','..') or p.rstrip(' .')!=p or
           any(ord(c)<32 or c in '<>"|?*' for c in p) or
           (os.path.isreserved(p) if os.name=='nt' and hasattr(os.path,'isreserved') else PureWindowsPath(p).is_reserved())
           for p in parts):
        raise ValueError('Unsafe manifest path')
    return Path(*parts)


def checked_path(root,rel):
    path=root/rel
    if path.resolve()!=path or not m._inside(root,path):
        raise OSError('Unsafe path')
    try:safe_info(root,'directory')
    except FileNotFoundError:pass
    parent=path.parent
    while parent!=root:
        try:safe_info(parent,'directory')
        except FileNotFoundError:pass
        parent=parent.parent
    return path


def read_install(root,mid,*,intent=False,allow_missing_target=False):
    # Other journals may name a removed or disconnected directory.
    # A present target must still be safe; permission errors and links block.
    # Actual file operations must keep the default live target validation.
    if not isinstance(mid,str) or not ID.fullmatch(mid):
        raise ValueError('Invalid installation id')
    safe_info(root,'directory')
    work=root/mid
    safe_info(work,'directory')
    data,stamp=read_record(work/('install-intent.json' if intent else 'manifest.json'),8*1024**2)
    if data.get('id')!=mid or data.get('status') not in (('install_pending',) if intent else ('installed','rollback_pending','removed')):
        raise ValueError('Invalid manifest')
    raw_target=data['target']
    if not isinstance(raw_target,str) or not raw_target or '\x00' in raw_target:
        raise ValueError('Unsafe target')
    target=Path(raw_target)
    if (not target.is_absolute() or '..' in target.parts or target==Path(target.anchor) or
            target==root or m._inside(target,root) or m._inside(root,target)):
        raise ValueError('Unsafe target')
    expected=m.recorded_target_id(data)
    if not intent and os.path.lexists(work/'install-intent.json'):
        original,_=read_record(work/'install-intent.json',8*1024**2)
        if (m.recorded_target_id(original)!=expected or
                (expected is not None and original.get('target')!=raw_target)):
            raise ValueError('Installation target binding mismatch')
    try:
        info=safe_info(target,'directory')
        m.check_target_id(target,expected,info=info)
    except FileNotFoundError:
        if not allow_missing_target:
            raise
        # A missing leaf must not disguise an existing unsafe ancestor.
        for parent in target.parents:
            try:
                safe_info(parent,'directory')
            except FileNotFoundError:
                continue
            break
    files=data.get('files')
    if not isinstance(files,list) or not 0<len(files)<=MAX_FILES:
        raise ValueError('Invalid manifest files')
    seen=set()
    for row in files:
        if not isinstance(row,dict):raise ValueError('Invalid file record')
        rel=relative(row['path'])
        key=tuple(p.casefold() for p in rel.parts)
        if key in seen:raise ValueError('Duplicate file')
        seen.add(key)
        if (type(row.get('existed')) is not bool or not isinstance(row.get('new_hash'),str)
            or not HASH.fullmatch(row['new_hash']) or
            (row['existed'] and (not isinstance(row.get('old_hash'),str) or not HASH.fullmatch(row['old_hash']))) or
            (not row['existed'] and row.get('old_hash') is not None)):
            raise ValueError('Invalid hashes')
    for key in seen:
        if any(key[:i] in seen for i in range(1,len(key))):
            raise ValueError('Overlapping file paths')
    order=data.get('installed_at_ns',stamp[3])
    if type(order) is not int or order<0:raise ValueError('Invalid order')
    return data,target,stamp


def overlap(root,mid,data,target,budget):
    current={tuple(p.casefold() for p in (target/relative(r['path'])).parts) for r in data['files']}
    prefixes={key[:i] for key in current for i in range(1,len(key))}
    order=data['installed_at_ns'] if 'installed_at_ns' in data else (root/mid/'manifest.json').stat().st_mtime_ns
    with os.scandir(root) as entries:
        for i,entry in enumerate(entries):
            budget.tick()
            if i>=MAX_JOURNALS:raise Limit()
            if entry.name==mid:continue
            # A directory without a durable manifest may be an interrupted deploy.
            if not entry.is_dir(follow_symlinks=False):
                info=entry.stat(follow_symlinks=False)
                if entry.is_symlink() or getattr(info,'st_file_attributes',0)&0x400:
                    raise OSError('Unsafe journal')
                continue
            folder=root/entry.name
            safe_info(folder,'directory')
            final=folder/'manifest.json'
            intent=not os.path.lexists(final)
            if not intent:
                other_raw,_=read_record(final,8*1024**2)
                if other_raw.get('id')==entry.name and ID.fullmatch(entry.name) and other_raw.get('status')=='removed':continue
            # Compare validated recorded paths, not the availability of every
            # other game's disk. A missing or corrupt record is still blocking.
            other,other_target,stamp=read_install(root,entry.name,intent=intent,allow_missing_target=True)
            if other['status']=='installed' and other.get('installed_at_ns',stamp[3])<order:continue
            if other['status']=='install_pending':
                a=tuple(p.casefold() for p in target.parts)
                b=tuple(p.casefold() for p in other_target.parts)
                if a[:len(b)]==b or b[:len(a)]==a:return True
            for row in other['files']:
                budget.tick()
                key=tuple(p.casefold() for p in (other_target/relative(row['path'])).parts)
                if key in current or key in prefixes or any(key[:i] in current for i in range(1,len(key))):
                    return True
    return False


def inspect_rollback(journal,mid,mode,*,max_bytes=MAX_BYTES,max_seconds=MAX_SECONDS):
    """No writes. Modes: uninstall, recover (restore installed bytes), finish."""
    root=Path(journal).absolute()
    budget=Budget(max_bytes,max_seconds)
    rows=[]
    blockers=[]
    state=target_text=''
    stamp=()
    target_id=()
    complete=False
    try:
        if mode not in ('uninstall','recover','finish'):raise ValueError('Invalid mode')
        data,target,stamp=read_install(root,mid)
        target_text=str(target)
        target_id=m.check_target_id(target,m.recorded_target_id(data))
        state=data['status']
        work=root/mid
        if state!=('installed' if mode=='uninstall' else 'rollback_pending'):
            blockers.append('state')
        snapshot=work/'rollback-snapshot'
        if mode=='uninstall':
            if os.path.lexists(snapshot):blockers.append('snapshot_exists')
        for row in data['files']:
            budget.tick()
            rel=relative(row['path'])
            current=backup=snap='not_required'
            action='blocked'
            receipt=()
            try:
                dest=checked_path(target,rel)
                value,ds=budget.hash(dest)
                if value==row['new_hash']:current='installed'
                elif row['existed'] and value==row['old_hash']:current='original'
                elif value is None:current='missing'
                else:current='changed'
                bs=ss=None
                if row['existed']:
                    value,bs=budget.hash(checked_path(work/'backup',rel))
                    backup='valid' if value==row['old_hash'] else 'missing' if value is None else 'changed'
                if mode!='uninstall':
                    value,ss=budget.hash(checked_path(snapshot,rel))
                    snap='valid' if value==row['new_hash'] else 'missing' if value is None else 'changed'
                receipt=(ds,bs,ss)
                valid_current=current=='installed' or (mode!='uninstall' and current==('original' if row['existed'] else 'missing'))
                valid_copies=backup in ('valid','not_required') and snap in ('valid','not_required')
                if valid_current and valid_copies:
                    if mode=='recover':
                        if current=='installed':action='keep'
                        else:
                            # The old rollback recovery does not recreate missing directories.
                            safe_info(dest.parent,'directory')
                            action='restore_mod'
                    elif current!='installed':action='keep'
                    else:action='restore_original' if row['existed'] else 'delete'
                else:blockers.append('file')
            except Limit:
                raise
            except (OSError,ValueError,RuntimeError):
                blockers.append('file')
                current='unsafe'
            rows.append(FileCheck(rel.as_posix(),current,backup,snap,action,receipt))
        if overlap(root,mid,data,target,budget):blockers.append('overlap')
        if read_record(work/'manifest.json',8*1024**2)[1]!=stamp:blockers.append('journal')
        m.check_target_id(target,target_id)
        complete=True
    except m.TargetChanged:
        blockers.append('target_changed')
    except Limit:
        blockers.append('limit')
    except (OSError,ValueError,TypeError,KeyError,RuntimeError):
        blockers.append('journal')
    return RollbackPreview(mid,mode,target_text,state,tuple(rows),tuple(dict.fromkeys(blockers)),stamp,complete,target_id)


def execute_preview(journal,preview):
    """Refuse a stale preview; serialize with all existing managed install operations."""
    with m.journal_guard(journal):
        if not preview.ready:
            raise m.InstallError('Rollback preview is blocked')
        fresh=inspect_rollback(journal,preview.install_id,preview.mode)
        if fresh!=preview:
            raise m.InstallError('Rollback preview changed or is blocked')
        if preview.mode=='uninstall':
            m.uninstall(journal,preview.install_id)
        elif preview.mode=='recover':
            m.recover_rollback(journal,preview.install_id)
        else:
            finish_pending(journal,preview.install_id)


def finish_pending(journal,mid):
    """Finish a partial rollback using verified original backups, retaining pending on failure."""
    with m.journal_guard(journal):
        plan=inspect_rollback(journal,mid,'finish')
        if not plan.ready:raise m.InstallError('Pending rollback is blocked')
        root=Path(journal).absolute()
        data,target,stamp=read_install(root,mid)
        target_id=m.check_target_id(target,plan.target_identity)
        work=root/mid
        manifest=work/'manifest.json'
        budget=Budget(MAX_BYTES,MAX_SECONDS)
        for row,check in zip(data['files'],plan.rows):
            m.check_target_id(target,target_id)
            if read_record(manifest,8*1024**2)[1]!=stamp:
                raise m.InstallError('Rollback journal changed')
            rel=relative(row['path'])
            dest=checked_path(target,rel)
            value,_=budget.hash(dest)
            if value==(row['old_hash'] if row['existed'] else None):
                continue
            if value!=row['new_hash']:
                raise m.InstallError('Target changed during rollback')
            if budget.hash(checked_path(work/'rollback-snapshot',rel))[0]!=row['new_hash']:
                raise m.InstallError('Rollback snapshot changed')
            if row['existed']:
                original=checked_path(work/'backup',rel)
                if budget.hash(original)[0]!=row['old_hash']:
                    raise m.InstallError('Backup changed during rollback')
                m.check_target_id(target,target_id)
                m._copy_atomic(original,dest)
            else:
                m.check_target_id(target,target_id)
                dest.unlink()
        # Check the final on-disk state before committing the removed marker.
        verify=Budget(MAX_BYTES,MAX_SECONDS)
        for row in data['files']:
            expected=row['old_hash'] if row['existed'] else None
            if verify.hash(checked_path(target,relative(row['path'])))[0]!=expected:
                raise m.InstallError('Target changed before rollback commit')
        if read_record(manifest,8*1024**2)[1]!=stamp:
            raise m.InstallError('Rollback journal changed')
        m.check_target_id(target,target_id)
        m._write_manifest(manifest,{**data,'status':'removed'})
        # The verified snapshot is retained in the journal until explicit maintenance.



@dataclass(frozen=True)
class JournalEntry:
    mid: str
    name: str
    target: str
    state: str
    files: int


def list_install_journals(journal,*,max_entries=200,max_seconds=1):
    """Bounded inspection of local manifests, including orphaned work folders."""
    root=Path(journal).absolute()
    rows=[]
    partial=False
    deadline=time.monotonic()+max_seconds
    try:
        safe_info(root,'directory')
        with os.scandir(root) as children:
            for index,child in enumerate(children):
                if index>=max_entries or time.monotonic()>=deadline:
                    partial=True
                    break
                path=Path(child.path)
                if not ID.fullmatch(child.name):
                    continue
                try:
                    safe_info(path,'directory')
                    record,_=read_record(path/'manifest.json',8*1024**2)
                    if record.get('id')!=child.name or record.get('status') not in ('installed','removed','rollback_pending'):
                        raise ValueError('Invalid journal')
                    if record['status']=='removed':continue
                    data,target,_=read_install(root,child.name)
                    state=data['status']
                    if state=='installed' and os.path.lexists(path/'rollback-snapshot'):
                        state='snapshot_exists'
                    rows.append(JournalEntry(child.name,str(data.get('name',''))[:160],str(target),state,len(data['files'])))
                except m.TargetChanged:
                    rows.append(JournalEntry(child.name,str(record.get('name',''))[:160],str(record.get('target','')),'target_changed',len(record.get('files',[]))))
                except FileNotFoundError:
                    # New installs publish a plan before any target writes.
                    # Legacy orphans still have no reliable file evidence.
                    try:
                        if os.path.lexists(path/'manifest.json'):raise ValueError('Manifest or target unavailable')
                        data,target,_=read_install(root,child.name,intent=True)
                        rows.append(JournalEntry(child.name,str(data.get('name',''))[:160],str(target),'install_pending',len(data['files'])))
                    except m.TargetChanged:
                        pending,_=read_record(path/'install-intent.json',8*1024**2)
                        rows.append(JournalEntry(child.name,str(pending.get('name',''))[:160],str(pending.get('target','')),'target_changed',len(pending.get('files',[]))))
                    except (OSError,ValueError,TypeError,KeyError,RuntimeError):
                        rows.append(JournalEntry(child.name,'','','incomplete',0))
                except (OSError,ValueError,TypeError,KeyError,RuntimeError):
                    rows.append(JournalEntry(child.name,'','','invalid',0))
    except FileNotFoundError:
        pass
    except (OSError,RuntimeError):
        partial=True
    return tuple(sorted(rows,key=lambda r:(r.state=='installed',r.mid))),partial
