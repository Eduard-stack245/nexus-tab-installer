"""Reversible file installation owned by this application only.

Does not manipulate MO2/Vortex installations. Refuses overwrite of changed files
on uninstall, preventing accidental destruction of another manager's changes.
"""
from __future__ import annotations
import hashlib
import json
import os
import shutil
import stat
import threading
import time
import uuid
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from pathlib import Path

class InstallError(RuntimeError): pass

_lock = threading.RLock()
_guarded = set()


@contextmanager
def journal_guard(journal):
    """Serialize cooperating writers to one existing journal, including recovery.

    The legacy recovery lock name is kept so older recovery tools contend too.
    Reentrant only inside the same thread (the process RLock is held throughout).
    Does not lock unrelated journal roots or external applications.
    """
    from . import pending_install_recovery as recovery
    with _lock:
        try:
            root=recovery._absolute(journal)
            recovery._directory(root)
            if root.resolve()!=root:raise InstallError('Unsafe journal root')
        except (OSError,ValueError,recovery.RecoveryError) as exc:
            raise InstallError('Unsafe journal root') from exc
        if root in _guarded:
            yield root
            return
        with ExitStack() as stack:
            try:stack.enter_context(recovery._lock(root))
            except (ValueError,recovery.RecoveryError) as exc:
                raise InstallError('Installation journal is busy or unsafe') from exc
            _guarded.add(root)
            try:yield root
            finally:_guarded.remove(root)

def _copy_atomic(source, dest):
    temp = dest.with_name('.nxi-' + uuid.uuid4().hex + '.tmp')
    try:
        shutil.copy2(source, temp)
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)

def _write_manifest(path, data):
    temp = path.with_name('.nxi-' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('w', encoding='utf-8') as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)

def digest(p: Path) -> str:
    h=hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024), b''):h.update(chunk)
    return h.hexdigest()

def _inside(root: Path, child: Path) -> bool:
    return child != root and root in child.parents

def deploy(stage: str | Path, target: str | Path, journal: str | Path, mod_name: str, *, expected_target=None, allow_overwrite=True) -> str:
    """Explicitly deploy staging files into an opt-in target with rollback on error."""
    with _lock:
        return _deploy(stage, target, journal, mod_name, expected_target=expected_target, allow_overwrite=allow_overwrite)

def _deploy(stage, target, journal, mod_name, *, expected_target=None, allow_overwrite=True):
    from . import pending_install_recovery as recovery
    try:
        stage,target,journal=map(recovery._absolute,(stage,target,journal))
        recovery._directory(stage);recovery._directory(target)
        recovery._info(journal,missing=True)
        if any(p.resolve()!=p for p in (stage,target,journal)):raise InstallError('Unsafe installation root')
    except (OSError,ValueError,recovery.RecoveryError) as exc:
        raise InstallError('Unsafe installation root') from exc
    if not stage.is_dir() or not target.is_dir(): raise InstallError('Исходная и целевая папки должны существовать')
    if stage == target or _inside(stage,target) or _inside(target,stage) or journal==target or _inside(target,journal) or _inside(journal,target) or stage==journal or _inside(stage,journal) or _inside(journal,stage):
        raise InstallError('Папки не должны перекрывать друг друга; журнал храните отдельно')
    journal.mkdir(parents=True,exist_ok=True)
    with journal_guard(journal):
        return _deploy_locked(stage,target,journal,mod_name,expected_target=expected_target,allow_overwrite=allow_overwrite)


def _stage_files(stage,budget):
    from .rollback_preview import MAX_FILES, relative
    from nexus_tab_installer.core.recovery_center import safe_info
    files=[];seen=set();stack=[stage];entries=0
    while stack:
        folder=stack.pop();safe_info(folder,'directory')
        with os.scandir(folder) as children:
            for child in children:
                budget.tick();entries+=1
                if entries>20000:raise InstallError('Installation tree limit')
                f=Path(child.path);info=safe_info(f)
                if stat.S_ISDIR(info.st_mode):
                    stack.append(f);continue
                rel=relative(f.relative_to(stage).as_posix())
                key=tuple(n.casefold() for n in rel.parts)
                if key in seen:raise InstallError('Duplicate installation path')
                seen.add(key);files.append((f,rel))
                if len(files)>MAX_FILES:raise InstallError('Installation file limit')
    if not files:raise InstallError('Нет файлов для установки')
    files.sort(key=lambda pair:pair[1].as_posix())
    if any(len(rel.parts)>=2 and tuple(p.casefold() for p in rel.parts[-2:])==('fomod','moduleconfig.xml') for _,rel in files):
        raise InstallError('Перед установкой FOMOD подготовьте выбранные компоненты.')
    return files


@dataclass(frozen=True)
class DirectTargetFile:
    path:str
    expected:str
    current:str|None
    action:str


@dataclass(frozen=True)
class DirectTargetPreview:
    stage:Path
    target:Path
    roots:tuple
    rows:tuple

    @property
    def ready(self):return bool(self.rows)


class TargetChanged(InstallError):
    """A recorded installation directory no longer has the observed identity."""

def directory_id(path,*,info=None):
    if info is None:
        from nexus_tab_installer.core.recovery_center import safe_info
        info=safe_info(path,'directory')
    if not info.st_ino:raise InstallError('Unknown directory identity')
    return (info.st_dev,info.st_ino)


def recorded_target_id(data):
    if 'target_identity' not in data:
        return None  # Legacy journal, never infer an original identity.
    value=data['target_identity']
    if (not isinstance(value,list) or len(value)!=2 or
            any(type(n) is not int or n<0 or n>=2**128 for n in value) or not value[1]):
        raise ValueError('Invalid target identity')
    return tuple(value)


def check_target_id(target,expected,*,info=None):
    current=directory_id(target,info=info)
    if expected is not None and current!=expected:
        raise TargetChanged('Target directory identity changed')
    return current


def _root_ids(stage,target):
    return directory_id(stage),directory_id(target)


def inspect_target(stage,target,*,max_bytes=8*1024**3,max_seconds=30):
    """Read-only plan for an ordinary direct installation, not FOMOD."""
    from . import pending_install_recovery as recovery
    from .rollback_preview import checked_path
    with _lock:
        stage,target=map(recovery._absolute,(stage,target))
        recovery._directory(stage);recovery._directory(target)
        if recovery._overlaps(stage,target):raise InstallError('Overlapping installation paths')
        if stage.name.casefold().startswith('.nexus-fomod-stage-'):
            raise InstallError('FOMOD-specific preview required')
        roots=_root_ids(stage,target)
        budget=recovery.Budget(max_bytes,max_seconds)
        rows=[]
        for f,rel in _stage_files(stage,budget):
            expected,_=budget.digest(f)
            current,_=budget.digest(checked_path(target,rel))
            if expected is None:raise InstallError('Source file missing')
            rows.append(DirectTargetFile(rel.as_posix(),expected,current,
                'add' if current is None else 'same' if current==expected else 'replace'))
        if _root_ids(stage,target)!=roots:raise InstallError('Installation directories changed')
        return DirectTargetPreview(stage,target,roots,tuple(rows))


def _validate_direct_preview(preview,stage,target,records):
    if (not isinstance(preview,DirectTargetPreview) or not preview.ready or
        preview.stage!=stage or preview.target!=target or preview.roots!=_root_ids(stage,target) or
        tuple((x.path,x.expected,x.current) for x in preview.rows)!=
        tuple((x['path'],x['new_hash'],x['old_hash']) for x in records)):
        raise InstallError('План установки изменился. Повторите проверку целевой папки.')


def _deploy_locked(stage,target,journal,mod_name,*,expected_target=None,allow_overwrite=True):
    # Use the same strict path validation and bounded hashing as rollback.
    from .rollback_preview import Budget, MAX_BYTES, MAX_SECONDS, MAX_FILES, checked_path, relative, read_install
    from nexus_tab_installer.core.recovery_center import safe_info, read_record
    budget=Budget(MAX_BYTES,MAX_SECONDS)
    safe_info(stage,'directory');target_id=directory_id(target)
    files=_stage_files(stage,budget)
    safe_info(journal,'directory')
    # Fail closed on overlapping pending rollback or unfinished install plans.
    with os.scandir(journal) as children:
        for index,child in enumerate(children):
            budget.tick()
            if index>=1000:raise InstallError('Installation journal limit')
            if not child.is_dir(follow_symlinks=False):
                if child.is_symlink():raise InstallError('Unsafe journal')
                continue
            folder=journal/child.name
            try:
                if os.path.lexists(folder/'manifest.json'):
                    record,_=read_record(folder/'manifest.json',8*1024**2)
                    if record.get('id')!=child.name or record.get('status') not in ('installed','removed','rollback_pending'):
                        raise ValueError('Invalid installation journal')
                    pending=record['status']=='rollback_pending'
                    if not pending:continue
                    record,root,_=read_install(journal,child.name,allow_missing_target=True)
                elif os.path.lexists(folder/'install-intent.json'):
                    record,root,_=read_install(journal,child.name,intent=True,allow_missing_target=True)
                    pending=True
                else:
                    # An orphan may belong to a legacy interrupted install.
                    raise ValueError('Missing installation plan')
                if pending and (root==target or _inside(root,target) or _inside(target,root)):
                    raise InstallError('Предыдущая установка или откат прерваны. Проверьте журнал восстановления.')
            except (OSError,ValueError,TypeError,KeyError) as exc:
                raise InstallError('Повреждён журнал установки') from exc
    # Compute expected source and original destination hashes before any copy.
    records=[];planned=[]
    for f,rel in files:
        dest=checked_path(target,rel)
        new_hash,_=budget.hash(f)
        old_hash,_=budget.hash(dest)
        if new_hash is None:raise InstallError('Source file missing')
        row={'path':rel.as_posix(),'old_hash':old_hash,'new_hash':new_hash,'existed':old_hash is not None}
        records.append(row);planned.append((f,rel,dest,row))
    if not allow_overwrite and any(row['existed'] and row['old_hash'] != row['new_hash'] for row in records):
        raise InstallError('Обнаружена перезапись файлов. Требуется ручная проверка плана.')
    from .fomod import for_install, validate_target_records, check_recipe_target
    recipe=for_install(stage,records)
    if recipe is not None and expected_target is None:
        raise InstallError('Для FOMOD требуется подтверждённый план целевой папки.')
    if expected_target is not None:
        if recipe is None:_validate_direct_preview(expected_target,stage,target,records)
        else:validate_target_records(expected_target,stage,target,records)
    check_target_id(target,target_id)
    mid=uuid.uuid4().hex;work=journal/mid;backup=work/'backup'
    work.mkdir();backup.mkdir()
    manifest={'id':mid,'name':mod_name,'target':str(target),'files':records,'status':'install_pending','installed_at_ns':time.time_ns(),'target_identity':list(target_id)}
    if recipe is not None:manifest['fomod']=recipe
    # A full intent must be durable before any target mutation. Retain it even
    # on failure, so an interrupted copy is never mistaken for a clean install.
    raw=json.dumps(manifest,ensure_ascii=False,indent=2).encode('utf-8')
    if len(raw)>8*1024**2:raise InstallError('Installation manifest limit')
    _write_manifest(work/'install-intent.json',manifest)
    changed=[]
    try:
        # Prepare and verify every original backup before touching destinations.
        for f,rel,dest,row in planned:
            budget.tick()
            check_target_id(target,target_id)
            if budget.hash(checked_path(target,rel))[0]!=row['old_hash']:
                raise InstallError('Target changed before installation')
            if row['existed']:
                b=backup/rel;b.parent.mkdir(parents=True,exist_ok=True)
                _copy_atomic(dest,b)
                if budget.hash(b)[0]!=row['old_hash']:raise InstallError('Backup verification failed')
        check_recipe_target(recipe,target)
        # A separate bounded verification budget covers the copy and final check.
        verify=Budget(MAX_BYTES,MAX_SECONDS)
        for f,rel,dest,row in planned:
            check_target_id(target,target_id)
            check_recipe_target(recipe,target,full=False)
            if verify.hash(f)[0]!=row['new_hash'] or verify.hash(checked_path(target,rel))[0]!=row['old_hash']:
                raise InstallError('Source or target changed before copy')
            dest.parent.mkdir(parents=True,exist_ok=True)
            checked_path(target,rel)
            check_target_id(target,target_id)
            # Mark as attempted before copying; an exception can follow replacement.
            changed.append((dest,rel,row))
            _copy_atomic(f,dest)
            if verify.hash(checked_path(target,rel))[0]!=row['new_hash']:
                raise InstallError('Installed file verification failed')
        final=Budget(MAX_BYTES,MAX_SECONDS)
        for _,rel,_,row in planned:
            if final.hash(checked_path(target,rel))[0]!=row['new_hash']:
                raise InstallError('Target changed before installation commit')
        check_recipe_target(recipe,target)
        check_target_id(target,target_id)
        _write_manifest(work/'manifest.json',dict(manifest,status='installed'))
        return mid
    except Exception:
        # Ordinary errors: only restore files still matching our intended bytes.
        # Leave journal/backups intact even when all observed originals return.
        recovery_budget=Budget(MAX_BYTES,MAX_SECONDS)
        for dest,rel,row in reversed(changed):
            try:
                check_target_id(target,target_id)
                current=recovery_budget.hash(checked_path(target,rel))[0]
                if current==row['old_hash']:continue
                if current!=row['new_hash']:continue
                if row['existed']:
                    source=checked_path(backup,rel)
                    if recovery_budget.hash(source)[0]!=row['old_hash']:continue
                    _copy_atomic(source,dest)
                else:dest.unlink()
            except (OSError,ValueError,InstallError):break
        # If and only if every target matches its initial value, close the
        # failed plan as removed. Preserve its immutable intent and backups.
        # A failed publication or ambiguous result leaves install_pending.
        try:
            check_target_id(target,target_id)
            restored=Budget(MAX_BYTES,MAX_SECONDS)
            if all(restored.hash(checked_path(target,rel))[0]==row['old_hash'] for _,rel,_,row in planned):
                check_target_id(target,target_id)
                _write_manifest(work/'manifest.json',dict(manifest,status='removed'))
        except (OSError,ValueError,InstallError):pass
        raise


def uninstall(journal: str | Path, install_id: str) -> None:
    from .rollback_preview import inspect_rollback
    with journal_guard(journal):
        preview=inspect_rollback(journal,install_id,'uninstall')
        if not preview.ready:raise InstallError('Rollback preview is blocked')
        _uninstall(journal,install_id,preview=preview)

def _uninstall(journal,install_id,*,preview):
    if not isinstance(install_id,str) or len(install_id)!=32 or any(c not in '0123456789abcdef' for c in install_id):raise InstallError('Неверный идентификатор установки')
    work=Path(journal).resolve()/install_id
    manifest_file=work/'manifest.json'
    if work.is_symlink() or work.resolve().parent!=Path(journal).resolve() or manifest_file.is_symlink():
        raise InstallError('Повреждён журнал установки')
    from .rollback_preview import read_install
    try:data,checked_target,manifest_stamp=read_install(work.parent,install_id)
    except (OSError,ValueError,TypeError,KeyError) as exc:raise InstallError('Invalid installation journal') from exc
    if manifest_stamp!=preview.manifest_stamp:raise InstallError('Rollback journal changed')
    if data.get('status')=='rollback_pending':
        raise InstallError('Предыдущий откат прерван. Сохраните журнал и резервные копии для восстановления.')
    if data.get('status')!='installed':raise InstallError('Мод уже удалён')
    target=Path(data['target'])
    if not target.is_absolute() or target.resolve()!=target or not target.is_dir():
        raise InstallError('Путь вне папки установки')
    target_id=check_target_id(target,recorded_target_id(data))
    if target_id!=preview.target_identity:raise TargetChanged('Target directory identity changed')
    checks=[]
    # Two-phase verification: no changes until all files have been checked.
    for row in data['files']:
        rel=Path(row['path'])
        if rel.is_absolute() or '..' in rel.parts:raise InstallError('Повреждён журнал установки')
        raw=target/rel
        dest=raw.resolve()
        if raw.is_symlink() or dest!=raw or not _inside(target,dest) or not dest.is_file() or digest(dest)!=row['new_hash']:
            raise InstallError(f'Файл изменён после установки: {rel}. Удаление отменено для защиты данных.')
        original=work/'backup'/rel
        if row['existed'] and (original.is_symlink() or original.resolve()!=original or not original.is_file() or digest(original)!=row['old_hash']):
            raise InstallError(f'Резервная копия повреждена: {rel}')
        checks.append((dest,original,row['existed'],rel,row['new_hash']))
    if not checks or len({r[0] for r in checks})!=len(checks):
        raise InstallError('Повреждён журнал установки')
    from .rollback_preview import overlap, Budget, MAX_BYTES, MAX_SECONDS
    if overlap(work.parent,install_id,data,target,Budget(MAX_BYTES,MAX_SECONDS)):
        raise InstallError('Сначала отмените более новую установку, которая использует эти файлы.')
    snapshot=work/'rollback-snapshot'
    if snapshot.exists():
        raise InstallError('Предыдущий откат прерван. Сохраните журнал и резервные копии для восстановления.')
    snapshot.mkdir()
    try:
        for dest,_,_,rel,expected in checks:
            copy=snapshot/rel
            copy.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(dest,copy)
            if digest(copy)!=expected:
                raise InstallError('Файл изменился во время отката. Повторите операцию.')
        check_target_id(target,target_id)
        _write_manifest(manifest_file,{**data,'status':'rollback_pending'})
    except Exception:
        shutil.rmtree(snapshot,ignore_errors=True)
        raise
    changed=[]
    next_row={Path(row['path']):row for row in data['files']}
    verification=Budget(MAX_BYTES,MAX_SECONDS)
    def current_hash(path):return verification.hash(path)[0]
    try:
        for dest,original,existed,rel,expected in checks:
            check_target_id(target,target_id)
            if dest.resolve()!=dest or not dest.is_file() or digest(dest)!=expected:
                raise InstallError('Файл изменился во время отката. Повторите операцию.')
            # Recheck the original backup at the last possible point.
            old=next_row[rel]['old_hash']
            if existed and (original.resolve()!=original or not original.is_file() or digest(original)!=old):
                raise InstallError('Backup changed during rollback')
            # Include an attempted replacement even if the copy raises afterwards.
            check_target_id(target,target_id)
            changed.append((dest,rel))
            if existed:_copy_atomic(original,dest)
            else:dest.unlink()
        for dest,_,existed,rel,_ in checks:
            if current_hash(dest)!=next_row[rel]['old_hash']:
                raise InstallError('Target changed before rollback commit')
        check_target_id(target,target_id)
        _write_manifest(manifest_file,{**data,'status':'removed'})
    except Exception:
        verification=Budget(MAX_BYTES,MAX_SECONDS)
        # Never overwrite a third-party change to compensate for our own failure.
        # Leave the pending marker and snapshot when the observed state is unclear.
        for dest,rel in reversed(changed):
            check_target_id(target,target_id)
            row=next_row[rel];current=current_hash(dest)
            if current==row['new_hash']:continue
            if current!=row['old_hash'] or current_hash(snapshot/rel)!=row['new_hash']:
                raise InstallError('Target or snapshot changed during rollback recovery')
            _copy_atomic(snapshot/rel,dest)
        for dest,_,_,rel,expected in checks:
            if current_hash(dest)!=expected:
                raise InstallError('Rollback recovery incomplete')
        check_target_id(target,target_id)
        _write_manifest(manifest_file,data)
        shutil.rmtree(snapshot,ignore_errors=True)
        raise
    shutil.rmtree(snapshot,ignore_errors=True)


def recover_rollback(journal: str | Path, install_id: str) -> None:
    """Return a failed/interrupted rollback to its pre-operation state.

    Validate every path and checksum before changing anything. Refuse external
    modifications. The pending marker remains until the complete recovery succeeds,
    so recovery is idempotent and can be retried after ordinary I/O failures.
    """
    from .rollback_preview import inspect_rollback, Budget, MAX_BYTES, MAX_SECONDS
    with journal_guard(journal):
        preview=inspect_rollback(journal,install_id,'recover')
        if not preview.ready:raise InstallError('Rollback recovery preview is blocked')
        if not isinstance(install_id,str) or len(install_id)!=32 or any(c not in '0123456789abcdef' for c in install_id):
            raise InstallError('Неверный идентификатор установки')
        root=Path(journal).resolve()
        work=root/install_id
        manifest=work/'manifest.json'
        snapshot=work/'rollback-snapshot'
        if work.is_symlink() or work.resolve().parent!=root or manifest.is_symlink() or snapshot.is_symlink():
            raise InstallError('Повреждён журнал установки')
        from .rollback_preview import read_install
        try:data,checked_target,manifest_stamp=read_install(root,install_id)
        except (OSError,ValueError,TypeError,KeyError) as exc:raise InstallError('Invalid installation journal') from exc
        if manifest_stamp!=preview.manifest_stamp:raise InstallError('Rollback journal changed')
        if data.get('status')!='rollback_pending' or not snapshot.is_dir():
            raise InstallError('Нет прерванного отката для восстановления.')
        target=Path(data['target'])
        if not target.is_absolute() or target.resolve()!=target or not target.is_dir():
            raise InstallError('Путь вне папки установки')
        target_id=check_target_id(target,recorded_target_id(data))
        if target_id!=preview.target_identity:raise TargetChanged('Target directory identity changed')
        checks=[]
        for row in data['files']:
            rel=Path(row['path'])
            dest=target/rel
            copy=snapshot/rel
            if (rel.is_absolute() or '..' in rel.parts or not _inside(target,dest) or dest.resolve()!=dest
                    or not _inside(snapshot,copy) or copy.resolve()!=copy or not copy.is_file()
                    or digest(copy)!=row['new_hash']):
                raise InstallError('Повреждён журнал установки')
            current=digest(dest) if dest.is_file() else None
            if dest.exists() and not dest.is_file():
                raise InstallError('Конфликт с каталогом')
            if current not in (row['new_hash'],row['old_hash'] if row['existed'] else None):
                raise InstallError(f'Файл изменён после установки: {rel}. Удаление отменено для защиты данных.')
            checks.append((dest,copy,row,current))
        if not checks or len({r[0] for r in checks})!=len(checks):
            raise InstallError('Повреждён журнал установки')
        from .rollback_preview import overlap
        if overlap(root,install_id,data,target,Budget(MAX_BYTES,MAX_SECONDS)):
            raise InstallError('Сначала отмените более новую установку, которая использует эти файлы.')
        verify=Budget(MAX_BYTES,MAX_SECONDS)
        for dest,copy,row,current in checks:
            check_target_id(target,target_id)
            if current==row['new_hash']:
                continue
            if verify.hash(dest)[0]!=current or verify.hash(copy)[0]!=row['new_hash']:
                raise InstallError('Target or snapshot changed during rollback recovery')
            check_target_id(target,target_id)
            _copy_atomic(copy,dest)
        final=Budget(MAX_BYTES,MAX_SECONDS)
        for dest,_,row,_ in checks:
            if final.hash(dest)[0]!=row['new_hash']:
                raise InstallError('Rollback recovery incomplete')
        check_target_id(target,target_id)
        _write_manifest(manifest,{**data,'status':'installed'})
        shutil.rmtree(snapshot,ignore_errors=True)
