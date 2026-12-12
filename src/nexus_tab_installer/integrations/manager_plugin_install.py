"""Opt-in installation of only the NexusTabBridge plugin in a closed manager.

A receipt contains hashes of every installed source/config file. Unknown or
externally modified plugin folders are never overwritten. No manager database
or profile data is touched.
"""
from pathlib import Path
import hashlib
import json
import uuid
import os
import re
from contextlib import contextmanager
import psutil
from nexus_tab_installer.core.recovery_center import safe_info, identity, read_record, decode_record
from nexus_tab_installer.core.storage_usage import _link

RECEIPT = 'nxi-owner.json'
NAMES = {'mo2': ('__init__.py', 'connection.json'),
         'vortex': ('index.js', 'info.json', 'connection.json')}

def require_closed(manager):
    exe={'mo2':'modorganizer.exe','vortex':'vortex.exe'}[manager]
    for process in psutil.process_iter(['name']):
        if str(process.info.get('name') or '').casefold()==exe:
            raise ValueError('Close the manager first')

def _regular(path):
    if path.resolve()!=path:
        return False
    for part in (path,*path.parents):
        try:
            if _link(part.lstat()):return False
        except FileNotFoundError:
            continue
    return True


def plugin_bytes(path):
    """Read one bounded, ordinary file and verify its opened identity."""
    path=Path(path).absolute()
    if not _regular(path):raise ValueError('Unsafe plugin file')
    before=safe_info(path,'file')
    stamp=identity(before)
    if before.st_nlink!=1 or not before.st_ino or before.st_size>1024*1024:
        raise ValueError('Unsafe plugin file')
    comparable=lambda v:v[:4]+v[5:] if os.name=='nt' else v
    with path.open('rb') as stream:
        opened=identity(os.fstat(stream.fileno()))
        if comparable(opened)!=comparable(stamp):raise ValueError('Plugin file changed')
        content=stream.read(1024*1024+1)
        if identity(os.fstat(stream.fileno()))!=opened:raise ValueError('Plugin file changed')
    if len(content)!=before.st_size or identity(safe_info(path,'file'))!=stamp:
        raise ValueError('Plugin file changed')
    return content


def _digest(path):
    return hashlib.sha256(plugin_bytes(path)).hexdigest()


def _owned(folder,manager,source=None):
    if not _regular(folder) or not folder.is_dir():
        raise ValueError('Unsafe plugin folder')
    allowed=set(NAMES[manager])
    entries=set()
    for entry in folder.iterdir():
        entries.add(entry.name)
        if len(entries)>len(allowed)+2:raise ValueError('Unexpected files in plugin folder')
    # A previous manually copied, byte-identical plugin can be adopted.
    if RECEIPT not in entries:
        if source is None or entries!=allowed or any(_digest(folder/n)!=_digest(source/n) for n in allowed):
            raise ValueError('Unknown existing plugin; use the manual setup')
        return
    if entries!=allowed|{RECEIPT} and entries!=allowed|{RECEIPT,'__pycache__'}:
        raise ValueError('Unexpected files in plugin folder')
    receipt=folder/RECEIPT
    record,_=read_record(receipt,16384)
    if not isinstance(record,dict) or record.get('owner')!='NexusTabInstaller' or record.get('manager')!=manager or not isinstance(record.get('files'),dict) or set(record['files'])!=allowed:
        raise ValueError('Invalid ownership receipt')
    if any(_digest(folder/n)!=record['files'][n] for n in allowed):
        raise ValueError('Plugin files changed externally')
    cache=folder/'__pycache__'
    if os.path.lexists(cache):
        if not _regular(cache) or not cache.is_dir():raise ValueError('Unexpected plugin cache')
        for index,p in enumerate(cache.iterdir()):
            if (index>=64 or not _regular(p) or not p.is_file() or
                    p.stat().st_nlink!=1 or p.suffix!='.pyc'):
                raise ValueError('Unexpected plugin cache')

def _snapshot(folder,manager,source=None):
    """Fingerprint the exact owned package, including its identity and cache."""
    _owned(folder,manager,source)
    before=safe_info(folder,'directory')
    if not before.st_ino:raise ValueError('Unknown plugin folder identity')
    rows=[]
    for name in (*NAMES[manager],RECEIPT):
        path=folder/name
        if os.path.lexists(path):
            info=safe_info(path,'file')
            rows.append((name,info.st_dev,info.st_ino,_digest(path)))
    cache=folder/'__pycache__'
    if os.path.lexists(cache):
        info=safe_info(cache,'directory')
        rows.append(('__pycache__',info.st_dev,info.st_ino,None))
        for index,path in enumerate(cache.iterdir()):
            if index>=64:raise ValueError('Plugin cache limit')
            info=safe_info(path,'file')
            rows.append(('__pycache__/'+path.name,info.st_dev,info.st_ino,_digest(path)))
    after=safe_info(folder,'directory')
    if identity(before)!=identity(after):raise ValueError('Plugin folder changed')
    _owned(folder,manager,source)
    return (before.st_dev,before.st_ino,tuple(sorted(rows)))


LOCK='nxi-plugin-install.lock'
INTENT='.nxi-connector-transaction.json'


@contextmanager
def _install_lock(parent, *, lock_name=LOCK):
    """A persistent one-byte lock, automatically released on process death."""
    if not _regular(parent) or not parent.is_dir():raise ValueError('Unsafe manager directory')
    path=parent/lock_name
    try:
        with path.open('xb') as f:f.write(b'0');f.flush();os.fsync(f.fileno())
    except FileExistsError:pass
    info=safe_info(path,'file')
    if info.st_nlink!=1 or info.st_size!=1 or not info.st_ino:raise ValueError('Unsafe installer lock')
    with path.open('r+b') as f:
        opened=os.fstat(f.fileno())
        if (opened.st_dev,opened.st_ino,opened.st_size,opened.st_nlink)!=(info.st_dev,info.st_ino,1,1):
            raise ValueError('Installer lock changed')
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            try:yield
            finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            try:yield
            finally:fcntl.flock(f,fcntl.LOCK_UN)


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=True,separators=(',',':')).encode()).hexdigest()


def _write_intent(path,record):
    # Publish a complete flushed record without replacing another transaction.
    temporary=path.with_name('.nxi-intent-'+uuid.uuid4().hex+'.tmp')
    try:
        with temporary.open('x',encoding='utf-8') as f:
            json.dump(record,f);f.flush();os.fsync(f.fileno())
        if os.name=='nt':temporary.rename(path)
        else:os.link(temporary,path)
    finally:temporary.unlink(missing_ok=True)


class ConnectorRecoveryError(ValueError):
    """Retained transaction requires manual review; no blind replay."""


def _recover_transaction(plugins,manager,binding,check_target):
    try:
        _reconcile_transaction(plugins,manager,binding,check_target)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as exc:
        raise ConnectorRecoveryError('Connector recovery requires review') from exc


def _reconcile_transaction(plugins,manager,binding,check_target):
    """Resolve only an exact, previously recorded rename state. Never replay."""
    path=plugins.parent/INTENT
    if not os.path.lexists(path):return
    record,stamp=read_record(path,4096)
    if (set(record)!={'version','manager','id','binding','old','new'} or
        type(record['version']) is not int or record['version']!=1 or
        record['manager']!=manager or record['binding']!=binding or
        not isinstance(record['id'],str) or not re.fullmatch(r'[0-9a-f]{32}',record['id']) or
        any(not isinstance(record[k],str) or not re.fullmatch(r'[0-9a-f]{64}',record[k])
            for k in ('new','binding')) or
        (record['old'] is not None and (not isinstance(record['old'],str) or
            not re.fullmatch(r'[0-9a-f]{64}',record['old'])))):
        raise ValueError('Unknown connector transaction; manual review required')
    target=plugins/'NexusTabBridge'
    stage=plugins.parent/('.nxi-stage-'+record['id'])
    backup=plugins.parent/('.nxi-backup-'+record['id'])
    def observed(folder):
        return _fingerprint(check_target(folder)) if os.path.lexists(folder) else None
    def unchanged():
        if read_record(path,4096)!=(record,stamp):raise ValueError('Connector transaction changed')
    def remove_exact(folder,wanted):
        unchanged()
        if wanted is None:raise ValueError('Connector recovery content changed')
        snapshot=check_target(folder)
        if _fingerprint(snapshot)!=wanted:raise ValueError('Connector recovery content changed')
        # Delete only the entries in the exact snapshot, never a fresh directory
        # listing that could now contain a different, unreviewed file.
        for name,dev,ino,digest in snapshot[2]:
            if digest is None:continue
            entry=folder/name
            info=safe_info(entry,'file')
            if (info.st_dev,info.st_ino)!=(dev,ino) or _digest(entry)!=digest:
                raise ValueError('Connector cleanup file changed')
            entry.unlink()
        for name,dev,ino,digest in snapshot[2]:
            if digest is not None:continue
            entry=folder/name
            info=safe_info(entry,'directory')
            if (info.st_dev,info.st_ino)!=(dev,ino):raise ValueError('Connector cleanup directory changed')
            entry.rmdir()
        info=safe_info(folder,'directory')
        if (info.st_dev,info.st_ino)!=snapshot[:2]:raise ValueError('Connector cleanup root changed')
        folder.rmdir()
    old,new=record['old'],record['new']
    t,s,b=map(observed,(target,stage,backup))
    unchanged()
    if t==new and s is None and b in (old,None):
        # Publication completed: retain the new connector.
        if b is not None:remove_exact(backup,old)
    elif t==old and b is None and s in (new,None):
        # Publication never began, or compensation already restored it.
        if s is not None:remove_exact(stage,new)
    elif old is not None and t is None and b==old and s in (new,None):
        # Interrupted between directory renames: restore the old connector.
        if os.path.lexists(target) or observed(backup)!=old:raise ValueError('Connector recovery changed')
        backup.rename(target)
        if observed(target)!=old:raise ValueError('Restored connector changed')
        if s is not None:remove_exact(stage,new)
    else:
        raise ValueError('Ambiguous connector transaction; manual review required')
    unchanged()
    path.unlink()


def install_plugin(manager,source,plugins):
    """Serialize cooperating installers for this manager directory."""
    plugins=Path(plugins).absolute()
    if plugins.name.casefold()!='plugins' or not _regular(plugins):
        raise ValueError('Choose a regular manager plugins directory')
    with _install_lock(plugins.parent):
        return _install_plugin_locked(manager,source,plugins)


def _install_plugin_locked(manager,source,plugins):
    """Install a prepared package; caller chooses the verified manager location."""
    require_closed(manager)
    source=Path(source).absolute()
    plugins=Path(plugins).absolute()
    if not _regular(source) or not source.is_dir():
        raise ValueError('Unsafe source plugin directory')
    contents={name:plugin_bytes(source/name) for name in NAMES[manager]}
    if len(contents['connection.json'])>16384:raise ValueError('Invalid source plugin binding')
    connection=decode_record(contents['connection.json'])
    if (connection.get('manager')!=manager or not isinstance(connection.get('folder'),str)
            or not 0<len(connection['folder'])<=4096 or chr(0) in connection['folder']
            or not Path(connection['folder']).is_absolute()
            or not isinstance(connection.get('token'),str)
            or not re.fullmatch(r'[0-9a-f]{64}',connection['token'])):
        raise ValueError('Invalid source plugin binding')
    if plugins.name.casefold()!='plugins' or not _regular(plugins):
        raise ValueError('Choose a regular manager plugins directory')
    if manager=='vortex' and not plugins.exists() and plugins.parent.is_dir() and _regular(plugins.parent) and plugins.parent.name.casefold()=='vortex':
        plugins.mkdir()
    if not plugins.is_dir():
        raise ValueError('Choose an existing manager plugins directory')
    target=plugins/'NexusTabBridge'
    if source==target or source in target.parents or target in source.parents:
        raise ValueError('Plugin source overlaps destination')
    def check_target(folder):
        snapshot=_snapshot(folder,manager,source)
        # Never silently take over a plugin bound to another portable instance.
        old,_=read_record(folder/'connection.json',16384)
        new=connection
        if old.get('manager')!=manager or old.get('folder')!=new.get('folder') or old.get('token')!=new.get('token'):
            raise ValueError('Plugin is connected to another portable copy')
        return snapshot
    binding=_fingerprint([manager,connection['folder'],connection['token']])
    _recover_transaction(plugins,manager,binding,check_target)
    original=check_target(target) if os.path.lexists(target) else None
    # Staging and backups must not appear in the manager's plugin discovery tree.
    ident=uuid.uuid4().hex
    stage=plugins.parent/('.nxi-stage-'+ident)
    backup=plugins.parent/('.nxi-backup-'+ident)
    journal=plugins.parent/INTENT
    hashes={name:hashlib.sha256(content).hexdigest() for name,content in contents.items()}
    contents[RECEIPT]=json.dumps({'owner':'NexusTabInstaller','manager':manager,'files':hashes}).encode('utf-8')
    expected={name:hashlib.sha256(content).hexdigest() for name,content in contents.items()}
    stage.mkdir()
    stage_info=safe_info(stage,'directory')
    published=False
    try:
        for name,content in contents.items():
            with (stage/name).open('xb') as stream:
                stream.write(content);stream.flush();os.fsync(stream.fileno())
            if _digest(stage/name)!=expected[name]:
                raise OSError('Plugin copy failed verification')
        prepared=check_target(stage)
        require_closed(manager)
        if any(_digest(source/name)!=hashes[name] for name in NAMES[manager]):
            raise ValueError('Source plugin changed')
        current=check_target(target) if os.path.lexists(target) else None
        if current!=original:
            raise ValueError('Installed plugin changed during preparation')
        if check_target(stage)!=prepared:
            raise ValueError('Prepared plugin changed')
        if os.path.lexists(backup):raise ValueError('Backup path already exists')
        _write_intent(journal,{'version':1,'manager':manager,'id':ident,'binding':binding,
                              'old':_fingerprint(original) if original is not None else None,
                              'new':_fingerprint(prepared)})
        published=True
        try:
            if original is not None:
                target.rename(backup)
                if check_target(backup)!=original:raise ValueError('Plugin backup changed')
            require_closed(manager)
            if os.path.lexists(target):raise ValueError('Plugin destination appeared')
            if check_target(stage)!=prepared:raise ValueError('Prepared plugin changed')
            stage.rename(target)
            if check_target(target)!=prepared:raise ValueError('Published plugin changed')
        except (OSError,ValueError,TypeError):
            # Ordinary failure: restore only an exact recognized state.
            _recover_transaction(plugins,manager,binding,check_target)
            raise
        _recover_transaction(plugins,manager,binding,check_target)
        return target
    finally:
        if not published and os.path.lexists(stage):
            # Never recursively delete an unexpected replacement or extra files.
            # An ambiguous stage is deliberately retained for manual inspection.
            try:
                info=safe_info(stage,'directory')
                if (info.st_dev,info.st_ino)!=(stage_info.st_dev,stage_info.st_ino):
                    raise ValueError('Staging directory changed')
                paths=[]
                for path in stage.iterdir():
                    if path.name not in expected or _digest(path)!=expected[path.name]:
                        raise ValueError('Staging content changed')
                    paths.append(path)
                for path in paths:path.unlink()
                stage.rmdir()
            except (OSError,ValueError,TypeError):
                pass

