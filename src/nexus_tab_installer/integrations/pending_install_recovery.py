"""Preview 44: explicit recovery of a durable Preview 43 install intent.

Caller must stop non-cooperating writers. Shared crash-released journal lock
with managed installation and rollback. No automatic replay, no external transaction.
"""
from __future__ import annotations
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import ntpath
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile
import time
from . import managed_install

MAX_BYTES=8*1024**3
MAX_SECONDS=30
MAX_FILES=10000
MAX_JOURNALS=1000
MAX_RECORD=8*1024**2
ID=re.compile(r'[0-9a-f]{32}\Z')
HASH=re.compile(r'[0-9a-f]{64}\Z')


class RecoveryError(RuntimeError):pass


def _require(condition,message):
    if not condition:raise RecoveryError(message)


def _relative(value):
    _require(isinstance(value,str) and 0<len(value)<=4096,'invalid relative path')
    parts=value.split('/')
    _require(len(parts)<=64,'path depth limit')
    for p in parts:
        _require(p not in ('','.','..') and p.rstrip(' .')==p and
            not (ntpath.isreserved(p) if hasattr(ntpath,'isreserved') else PureWindowsPath(p).is_reserved()) and
            not any(ord(c)<32 or c in '\\:<>"|?*' for c in p),'unsafe path')
    return Path(*parts)


def _absolute(path):
    result=Path(path).absolute()
    _require('..' not in result.parts and result!=Path(result.anchor),'unsafe root')
    return result


def _info(path,*,missing=False):
    path=Path(path).absolute()
    chain=list(reversed(path.parents))+[path]
    for i,part in enumerate(chain):
        try:info=part.lstat()
        except FileNotFoundError:
            if missing:return None
            raise RecoveryError('missing path')
        _require(not stat.S_ISLNK(info.st_mode) and not getattr(info,'st_file_attributes',0)&0x400,'link/reparse point')
        _require(stat.S_ISDIR(info.st_mode) if i<len(chain)-1 else
            stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode),'unsupported path type')
    return info


def _directory(path):
    _require(stat.S_ISDIR(_info(path).st_mode),'expected directory')


def _stamp(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns,info.st_nlink,info.st_mode)


def _handle_matches(handle_info,path_info):
    # Windows CPython may expose creation time via lstat and change time
    # via fstat. Cross-source comparisons exclude only that field.
    a,b=_stamp(handle_info),_stamp(path_info)
    return (a[:4]+a[5:]==b[:4]+b[5:]) if os.name=='nt' else a==b


class Budget:
    def __init__(self,max_bytes,max_seconds):
        self.remaining=max_bytes
        self.deadline=time.monotonic()+max_seconds

    def tick(self,count=0):
        self.remaining-=count
        _require(self.remaining>=0 and time.monotonic()<self.deadline,'verification budget exhausted')

    def digest(self,path):
        self.tick()
        info=_info(path,missing=True)
        if info is None:return None,None
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_ino!=0,'unsafe regular file')
        _require(info.st_size<=self.remaining,'verification byte limit')
        h=hashlib.sha256()
        with path.open('rb') as f:
            opened=os.fstat(f.fileno())
            _require(_handle_matches(opened,info),'file changed before open')
            while chunk:=f.read(1024*1024):
                self.tick(len(chunk));h.update(chunk)
            _require(_stamp(os.fstat(f.fileno()))==_stamp(opened),'file changed during read')
        _require(_stamp(_info(path))==_stamp(info),'file changed after read')
        return h.hexdigest(),_stamp(info)


def _unique_pairs(pairs):
    out={}
    for k,v in pairs:
        _require(k not in out,'duplicate JSON key')
        out[k]=v
    return out


def _record(path,budget):
    info=_info(path)
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_size<=MAX_RECORD,'unsafe journal')
    with path.open('rb') as f:
        opened=os.fstat(f.fileno())
        _require(_handle_matches(opened,info),'journal changed')
        raw=f.read(MAX_RECORD+1)
        _require(_stamp(os.fstat(f.fileno()))==_stamp(opened),'journal changed')
    budget.tick(len(raw))
    _require(len(raw)<=MAX_RECORD and _stamp(_info(path))==_stamp(info),'journal changed')
    try:data=json.loads(raw,object_pairs_hook=_unique_pairs)
    except (ValueError,RecursionError,UnicodeError) as exc:raise RecoveryError('invalid journal JSON') from exc
    _require(isinstance(data,dict),'invalid journal')
    return data,(hashlib.sha256(raw).hexdigest(),_stamp(info))


def _inside(a,b):
    a,b=os.path.normcase(str(a)),os.path.normcase(str(b))
    try:return os.path.commonpath((a,b))==b
    except ValueError:return False


def _overlaps(a,b):return _inside(a,b) or _inside(b,a)


def _decode(record,mid,statuses):
    _require(record.get('id')==mid and record.get('status') in statuses,'wrong journal state')
    target=record.get('target')
    _require(isinstance(target,str) and Path(target).is_absolute(),'invalid target')
    target=_absolute(target)
    try:managed_install.recorded_target_id(record)
    except ValueError as exc:raise RecoveryError('invalid target identity') from exc
    _require(type(record.get('installed_at_ns')) is int and record['installed_at_ns']>0,'missing installation timestamp')
    files=record.get('files')
    _require(isinstance(files,list) and 0<len(files)<=MAX_FILES,'invalid file list')
    seen=set()
    for row in files:
        _require(isinstance(row,dict) and set(row)=={'path','old_hash','new_hash','existed'},'invalid file row')
        rel=_relative(row['path']);key=tuple(p.casefold() for p in rel.parts)
        _require(key not in seen,'duplicate path');seen.add(key)
        old,new=row['old_hash'],row['new_hash']
        _require(type(row['existed']) is bool and row['existed']==(old is not None) and
            (old is None or isinstance(old,str) and HASH.fullmatch(old)) and
            isinstance(new,str) and HASH.fullmatch(new),'invalid file hashes')
    _require(not any(key[:i] in seen for key in seen for i in range(1,len(key))),'file/directory collision')
    return target,files


def _check_target_id(target,expected):
    try:return managed_install.check_target_id(target,expected)
    except (OSError,ValueError,managed_install.InstallError) as exc:
        raise RecoveryError('Target directory identity changed or unavailable') from exc


def _read_plan(root,mid,budget):
    _require(isinstance(mid,str) and ID.fullmatch(mid),'invalid installation ID')
    _directory(root);work=root/mid;_directory(work)
    _require(not os.path.lexists(work/'manifest.json'),'installation already closed or final journal present')
    data,stamp=_record(work/'install-intent.json',budget)
    target,files=_decode(data,mid,('install_pending',))
    _directory(target)
    _check_target_id(target,managed_install.recorded_target_id(data))
    _require(not _overlaps(root,target),'target overlaps journal')
    return work,data,stamp,target,files


def _other_journals(root,mid,target,timestamp,budget):
    receipts=[]
    with os.scandir(root) as entries:
        for index,entry in enumerate(entries):
            budget.tick();_require(index<MAX_JOURNALS,'journal scan limit')
            if entry.name in (mid,'.pending-recovery.lock'):continue
            _require(ID.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False),'unknown journal entry')
            folder=root/entry.name;_directory(folder)
            final=folder/'manifest.json'
            source=final if os.path.lexists(final) else folder/'install-intent.json'
            record,stamp=_record(source,budget)
            other,_=_decode(record,entry.name,('installed','removed','rollback_pending') if source==final else ('install_pending',))
            if _overlaps(target,other):
                _require(record['status']=='removed' or
                    (record['status']=='installed' and record['installed_at_ns']<timestamp),
                    'overlapping pending or newer installation')
            receipts.append((entry.name,source.name,stamp))
    return tuple(sorted(receipts))


@dataclass(frozen=True)
class FilePlan:
    path:str
    current:str
    action:str
    old_hash:str|None
    new_hash:str
    target_stamp:tuple|None
    source_stamp:tuple|None
    reason:str|None


@dataclass(frozen=True)
class Plan:
    journal:Path
    mid:str
    target:Path
    mode:str
    stage:Path|None
    intent_stamp:tuple
    other_receipts:tuple
    rows:tuple[FilePlan,...]
    target_identity:tuple=()

    @property
    def ready(self):return bool(self.rows) and all(r.action!='blocked' for r in self.rows)


def inspect(journal,mid,mode,*,stage=None,max_bytes=MAX_BYTES,max_seconds=MAX_SECONDS):
    with managed_install._lock:
        return _inspect(journal,mid,mode,stage=stage,max_bytes=max_bytes,max_seconds=max_seconds)


def _inspect(journal,mid,mode,*,stage=None,max_bytes=MAX_BYTES,max_seconds=MAX_SECONDS):
    _require(mode in ('restore','complete'),'invalid recovery mode')
    root=_absolute(journal);budget=Budget(max_bytes,max_seconds)
    work,data,receipt,target,files=_read_plan(root,mid,budget)
    target_id=_check_target_id(target,managed_install.recorded_target_id(data))
    stage=_absolute(stage) if stage is not None else None
    if mode=='complete':
        _require(stage is not None,'verified staging directory required')
        _directory(stage)
        _require(not _overlaps(stage,target) and not _overlaps(stage,root),'staging overlaps protected location')
        if 'fomod' in data:
            from . import fomod
            recipe=fomod.validate_recipe(data['fomod'])
            if recipe['format'] in fomod.BOUND_FORMATS:
                fomod.validate_stage_recipe(stage,recipe)
                _require(fomod.read_recipe(stage.with_name(stage.name+'.json'))==recipe,'bound recipe differs from intent')
                fomod.check_recipe_target(recipe,target)
    else:_require(stage is None,'unexpected staging directory')
    other=_other_journals(root,mid,target,data['installed_at_ns'],budget)
    rows=[]
    for row in files:
        rel=_relative(row['path']);old,new=row['old_hash'],row['new_hash']
        current,current_stamp=budget.digest(target/rel)
        source_stamp=None;reason=None
        desired=old if mode=='restore' else new
        if current not in (old,new):
            action,state='blocked','different';reason='target_not_original_or_expected'
        else:
            state='both' if old==new else 'original' if current==old else 'installed'
            action='keep' if current==desired else 'delete' if desired is None else 'copy'
            if mode=='complete':
                digest,source_stamp=budget.digest(stage/rel)
                if digest!=new:action='blocked';reason='stage_missing_or_changed'
                if old is not None and budget.digest(work/'backup'/rel)[0]!=old:
                    action='blocked';reason='backup_missing_or_changed'
            elif action=='copy':
                digest,source_stamp=budget.digest(work/'backup'/rel)
                if digest!=old:action='blocked';reason='backup_missing_or_changed'
        rows.append(FilePlan(row['path'],state,action,old,new,current_stamp,source_stamp,reason))
    _require(_record(work/'install-intent.json',budget)[1]==receipt and
        not os.path.lexists(work/'manifest.json'),'plan changed during inspection')
    _check_target_id(target,target_id)
    return Plan(root,mid,target,mode,stage,receipt,other,tuple(rows),target_id)


@contextmanager
def _lock(root):
    path=root/'.pending-recovery.lock';_directory(root)
    try:
        with path.open('xb') as f:f.write(b'0')
    except FileExistsError:pass
    info=_info(path)
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_size==1,'unsafe lock')
    with path.open('r+b') as f:
        _require(_handle_matches(os.fstat(f.fileno()),info),'lock changed')
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            try:yield
            finally:
                f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            try:yield
            finally:fcntl.flock(f,fcntl.LOCK_UN)


def _publish_new(tmp,dest):
    if os.name=='nt':os.rename(tmp,dest)
    else:os.link(tmp,dest);tmp.unlink()


def _copy(source,dest,expected,prior,budget):
    _require(budget.digest(source)[0]==expected,'recovery source changed')
    _info(dest,missing=True)
    dest.parent.mkdir(parents=True,exist_ok=True);_directory(dest.parent)
    temp=None
    try:
        h=hashlib.sha256()
        with tempfile.NamedTemporaryFile(dir=dest.parent,prefix='.nexus-recovery-',delete=False) as out:
            temp=Path(out.name);source_info=_info(source)
            with source.open('rb') as inp:
                opened=os.fstat(inp.fileno())
                _require(_handle_matches(opened,source_info),'source changed')
                while chunk:=inp.read(1024*1024):
                    budget.tick(len(chunk));out.write(chunk);h.update(chunk)
                _require(_stamp(os.fstat(inp.fileno()))==_stamp(opened),'source changed')
            out.flush();os.fsync(out.fileno())
        _require(h.hexdigest()==expected and budget.digest(temp)[0]==expected,'copied bytes differ')
        _require(budget.digest(dest)==prior,'destination changed')
        if prior[0] is None:_publish_new(temp,dest)
        else:os.replace(temp,dest)
        _require(budget.digest(dest)[0]==expected,'destination verification failed')
    finally:
        if temp is not None:temp.unlink(missing_ok=True)


def execute(plan,*,confirmed=False,max_bytes=MAX_BYTES,max_seconds=MAX_SECONDS):
    _require(confirmed is True and isinstance(plan,Plan) and plan.ready,'explicit valid confirmation required')
    with managed_install.journal_guard(plan.journal):
        fresh=_inspect(plan.journal,plan.mid,plan.mode,stage=plan.stage,max_bytes=max_bytes,max_seconds=max_seconds)
        _require(fresh==plan and fresh.ready,'stale recovery preview')
        budget=Budget(max_bytes,max_seconds)
        work,data,stamp,target,_=_read_plan(plan.journal,plan.mid,budget)
        _require(stamp==plan.intent_stamp and target==plan.target,'intent changed before execution')
        _require(_other_journals(plan.journal,plan.mid,target,data['installed_at_ns'],budget)==plan.other_receipts,'other journal changed')
        if plan.mode=='complete' and 'fomod' in data:
            from . import fomod
            recipe=fomod.validate_recipe(data['fomod'])
        else:recipe=None
        if recipe is not None:fomod.check_recipe_target(recipe,target)
        for row in plan.rows:
            _check_target_id(target,plan.target_identity)
            if recipe is not None:fomod.check_recipe_target(recipe,target,full=False)
            rel=_relative(row.path);dest=target/rel
            expected=row.old_hash if plan.mode=='restore' else row.new_hash
            current=row.old_hash if row.current in ('original','both') else row.new_hash
            prior=(current,row.target_stamp)
            _require(budget.digest(dest)==prior,'target changed after preview')
            if row.action=='delete':
                _require(expected is None and current is not None,'invalid delete plan')
                _check_target_id(target,plan.target_identity);dest.unlink()
            elif row.action=='copy':
                if plan.mode=='complete' and row.old_hash is not None:
                    _require(budget.digest(work/'backup'/rel)[0]==row.old_hash,'original backup changed before copy')
                source=(work/'backup' if plan.mode=='restore' else plan.stage)/rel
                _require(budget.digest(source)==(expected,row.source_stamp),'source changed after preview')
                _check_target_id(target,plan.target_identity)
                _copy(source,dest,expected,prior,budget)
            _require(budget.digest(dest)[0]==expected,'recovery result differs')
        final=Budget(max_bytes,max_seconds)
        for row in plan.rows:
            desired=row.old_hash if plan.mode=='restore' else row.new_hash
            _require(final.digest(target/_relative(row.path))[0]==desired,'final verification failed')
            if plan.mode=='complete' and row.old_hash is not None:
                _require(final.digest(work/'backup'/_relative(row.path))[0]==row.old_hash,'original backup changed')
        _require(_other_journals(plan.journal,plan.mid,target,data['installed_at_ns'],final)==plan.other_receipts,'other journal changed')
        _require(_record(work/'install-intent.json',final)[1]==plan.intent_stamp,'intent changed')
        if recipe is not None:fomod.check_recipe_target(recipe,target)
        result=dict(data,status='removed' if plan.mode=='restore' else 'installed')
        raw=json.dumps(result,ensure_ascii=False,indent=2).encode('utf-8')
        _require(len(raw)<=MAX_RECORD,'final manifest limit')
        temp=None
        try:
            with tempfile.NamedTemporaryFile(dir=work,prefix='.recovery-final-',delete=False) as f:
                temp=Path(f.name);f.write(raw);f.flush();os.fsync(f.fileno())
            _check_target_id(target,plan.target_identity)
            _directory(work);_publish_new(temp,work/'manifest.json')
        finally:
            if temp is not None:temp.unlink(missing_ok=True)
        return result['status']
