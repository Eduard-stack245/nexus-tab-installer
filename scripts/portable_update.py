"""Stable offline updater for manifest-enabled Windows portable releases.

No third-party dependencies; bootstrap/runtime are immutable in this protocol.
Only manifest-owned files are changed. All transaction state is under data/app-update.
"""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import uuid
import zipfile

PREFIX='NexusTabInstaller/'
MANIFEST='release.json'
FORMAT='nexus-tab-portable-v1'
LIMIT=4*1024**3
MAX_FILES=12000
MAX_FILE=512*1024**2
MAX_JSON=8*1024**2
HEX=re.compile(r'[0-9a-f]{64}\Z')
BOOTSTRAP={'START.bat','scripts/UPDATE.bat','scripts/portable_update.py',
           'scripts/nxm_entry.py','scripts/UNINSTALL.bat','scripts/UNINSTALL.ps1'}
ROOT_FILES=BOOTSTRAP|{'README.md','README_UK.md','LICENSE','CHANGELOG.md','requirements.txt'}
TREES={'src','docs','extensions','manager_plugins','runtime'}


def fail(message):raise ValueError(message)


def sha(data):return hashlib.sha256(data).hexdigest()


def valid_hash(value):return isinstance(value,str) and HEX.fullmatch(value) is not None


def path_name(name):
    if not isinstance(name,str) or len(name)>240 or '\\' in name:fail('Invalid package path')
    parts=name.split('/')
    if any(not p or p in ('.','..') or p.endswith((' ','.')) or any(ord(c)<32 or c in ':<>|?*"' for c in p)
           or p.split('.')[0].rstrip(' ').upper() in {'CON','PRN','AUX','NUL','CONIN$','CONOUT$',*('COM'+c for c in '123456789¹²³'),*('LPT'+c for c in '123456789¹²³')} for p in parts):fail('Unsafe package path')
    if name not in ROOT_FILES and name!=MANIFEST and (len(parts)<2 or parts[0] not in TREES):
        fail('Unknown package component')
    if parts[0]!='runtime' and any(p.casefold() in ('data','__pycache__','.git','.pytest_cache') or p.startswith('.') for p in parts):
        fail('Private package path')
    return name


def info(path,kind=None):
    s=path.lstat()
    if (stat.S_ISLNK(s.st_mode) or getattr(s,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0)
            or path.resolve()!=path or not (stat.S_ISREG(s.st_mode) or stat.S_ISDIR(s.st_mode))):
        fail('Unsafe filesystem object')
    if kind=='file' and (not stat.S_ISREG(s.st_mode) or s.st_nlink!=1):fail('Unsafe file')
    if kind=='dir' and not stat.S_ISDIR(s.st_mode):fail('Unsafe directory')
    return s


def safe(root,relative,create=False):
    """Check all ancestors, including on missing paths; never follow reparse points."""
    info(root,'dir')
    path=root
    parts=relative.split('/')
    for part in parts[:-1]:
        path=path/part
        if not os.path.lexists(path):
            if create:path.mkdir()
            else:return root.joinpath(*parts)
        info(path,'dir')
    path=path/parts[-1]
    if os.path.lexists(path):info(path,'file')
    return path


def file_hash(path,limit=MAX_FILE):
    before=info(path,'file')
    if before.st_size>limit:fail('File too large')
    h=hashlib.sha256()
    size=0
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):
            size+=len(chunk)
            if size>limit:fail('File too large')
            h.update(chunk)
    after=info(path,'file')
    if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
        fail('File changed during verification')
    return h.hexdigest(),size


def pairs(items):
    result={}
    for k,v in items:
        if k in result:fail('Duplicate JSON key')
        result[k]=v
    return result


def decode(raw):
    if len(raw)>MAX_JSON:fail('JSON too large')
    obj=json.loads(raw,object_pairs_hook=pairs)
    if not isinstance(obj,dict):fail('Invalid JSON')
    return obj


def read(path):
    before=info(path,'file')
    if before.st_size>MAX_JSON:fail('JSON too large')
    with path.open('rb') as f:raw=f.read(MAX_JSON+1)
    after=info(path,'file')
    if (before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
        fail('JSON changed during read')
    return decode(raw)


def encoded(data):return json.dumps(data,ensure_ascii=True,sort_keys=True,indent=2).encode('ascii')


def atomic(path,data):
    if os.path.lexists(path):info(path,'file')
    info(path.parent,'dir')
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.update-',delete=False) as out:
            tmp=Path(out.name)
            out.write(encoded(data));out.flush();os.fsync(out.fileno())
        os.replace(tmp,path)
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)


def validate_manifest(m):
    if set(m)!={'format','version','preview','platform','data_schema','files'} or m['format']!=FORMAT or m['version']!='1.0.0' or m['platform']!='windows-amd64' or type(m['data_schema']) is not int or m['data_schema']!=1:
        fail('Unsupported release format')
    if type(m['preview']) is not int or not 34<=m['preview']<=100000:fail('Invalid release number')
    rows=m['files']
    if not isinstance(rows,dict) or not 1<=len(rows)<=MAX_FILES:fail('Invalid file inventory')
    seen=set()
    total=0
    for name,row in rows.items():
        path_name(name)
        if name==MANIFEST or name.casefold() in seen:fail('Duplicate file')
        seen.add(name.casefold())
        if not isinstance(row,list) or len(row)!=2 or not valid_hash(row[0]) or type(row[1]) is not int or not 0<=row[1]<=MAX_FILE:
            fail('Invalid file receipt')
        total+=row[1]
    if total>LIMIT:fail('Package too large')
    if any('/'.join(n.split('/')[:i]) in seen for n in seen for i in range(1,len(n.split('/')))):
        fail('Conflicting paths')
    if not BOOTSTRAP.issubset(rows) or not {'runtime/python/python.exe','runtime/python/pythonw.exe','src/nexus_tab_installer/ui/flet_app.py'}.issubset(rows):
        fail('Missing required component')
    return m


def manifest_for(preview,rows):
    return validate_manifest({'format':FORMAT,'version':'1.0.0','preview':preview,'platform':'windows-amd64','data_schema':1,'files':rows})


def root_manifest(root):
    root=Path(root).absolute()
    if any(os.path.lexists(root/p) for p in ('.git','pyproject.toml')):fail('Source checkout is not updatable')
    return validate_manifest(read(safe(root,MANIFEST)))


def inventory(root,m):
    for name,row in m['files'].items():
        try:
            path=safe(root,name)
            if not os.path.lexists(path):fail('Missing installed file: '+name)
            value=list(file_hash(path))
        except OSError:
            fail('Cannot read installed file: '+name)
        except ValueError as exc:
            if str(exc).startswith('Missing installed file: '):raise
            fail('Unsafe or invalid installed file: '+name)
        if value!=row:fail('Installed file differs (changed, damaged or wrong version): '+name)


SOURCE_MANIFEST='source-integrity.json'
SOURCE_FORMAT='nexus-tab-source-v1'
SOURCE_EXTRAS={'pyproject.toml','scripts/setup_windows.bat','SECURITY.md',
               '.gitattributes','.gitignore','.github/workflows/release-checks.yml'}
SOURCE_REQUIRED=BOOTSTRAP|{'requirements.txt','pyproject.toml','scripts/setup_windows.bat',
    'src/nexus_tab_installer/release_info.py','src/nexus_tab_installer/ui/flet_app.py',
    'src/nexus_tab_installer/integrations/manager_bridge.py',
    'src/nexus_tab_installer/integrations/managed_install.py',
    'src/nexus_tab_installer/integrations/fomod.py',
    'src/nexus_tab_installer/downloads/archives.py',
    'extensions/chromium/manifest.json','extensions/firefox/manifest.json',
    'manager_plugins/mo2/__init__.py','manager_plugins/vortex/index.js',
    'manager_plugins/vortex/info.json'}


def source_name(name):
    if name not in SOURCE_EXTRAS:
        path_name(name)
        if name==MANIFEST or name.startswith('runtime/'):fail('Invalid source component')
    return name


def source_file_receipt(root,name):
    # Git source downloads can use LF or CRLF; only this normalization is allowed.
    path=safe(root,source_name(name))
    if not os.path.lexists(path):fail('Missing source file: '+name)
    before=info(path,'file')
    if before.st_size>MAX_FILE:fail('Source file too large: '+name)
    with path.open('rb') as f:raw=f.read(MAX_FILE+1)
    after=info(path,'file')
    if len(raw)>MAX_FILE or (before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
        fail('Source file changed during verification: '+name)
    raw=raw.replace(b'\r\n',b'\n')
    return [sha(raw),len(raw)]


def source_manifest(root):
    path=safe(root,SOURCE_MANIFEST)
    if not os.path.lexists(path):fail('Missing '+SOURCE_MANIFEST+'; restore the complete source distribution')
    m=read(path)
    if (set(m)!={'format','version','preview','files'} or m['format']!=SOURCE_FORMAT
        or m['version']!='1.0.0' or type(m['preview']) is not int or not 34<=m['preview']<=100000):
        fail('Invalid source integrity manifest')
    rows=m['files']
    if not isinstance(rows,dict) or not 1<=len(rows)<=MAX_FILES:fail('Invalid source inventory')
    missing=SOURCE_REQUIRED-set(rows)
    if missing:fail('Source manifest missing required component: '+min(missing))
    seen=set()
    for name,row in rows.items():
        source_name(name)
        if name.casefold() in seen or not isinstance(row,list) or len(row)!=2 or not valid_hash(row[0]) or type(row[1]) is not int or not 0<=row[1]<=MAX_FILE:
            fail('Invalid source file receipt')
        seen.add(name.casefold())
    if sum(row[1] for row in rows.values())>LIMIT:fail('Source inventory too large')
    return m


def check_installation(root,*,dependencies=True):
    """Read-only startup check; never contact services or load user configuration."""
    root=Path(root).absolute()
    portable=os.path.lexists(root/MANIFEST) or os.path.lexists(root/'runtime')
    if portable:
        if not os.path.lexists(root/MANIFEST):fail('Missing release.json; restore the complete portable distribution')
        m=root_manifest(root)
        missing=(SOURCE_REQUIRED-SOURCE_EXTRAS)-set(m['files'])
        if missing:fail('Release manifest missing required component: '+min(missing))
        inventory(root,m)
    else:
        m=source_manifest(root)
        for name,row in m['files'].items():
            try:value=source_file_receipt(root,name)
            except OSError:fail('Cannot read source file: '+name)
            except ValueError as exc:
                if str(exc).startswith('Missing source file: '):raise
                fail('Unsafe or invalid source file: '+name)
            if value!=row:fail('Source file differs (changed, damaged or wrong version): '+name)
    check_program_tree(root,m['files'])
    # Verify the build identity without importing application modules.
    import ast
    name='src/nexus_tab_installer/release_info.py'
    path=safe(root,name)
    tree=ast.parse(path.read_text(encoding='utf-8'),filename=name)
    values=[n.value.value for n in tree.body if isinstance(n,ast.Assign)
            and any(isinstance(t,ast.Name) and t.id=='PREVIEW_BUILD' for t in n.targets)
            and isinstance(n.value,ast.Constant)]
    if values!=[m['preview']]:fail('Build version mismatch: '+name)
    if dependencies:
        check_dependencies(root)
    return m


def check_program_tree(root,rows):
    for base in ('src','extensions','manager_plugins'):
        start=root/base
        info(start,'dir')
        stack=[start]
        while stack:
            folder=stack.pop()
            with os.scandir(folder) as entries:
                for entry in entries:
                    path=Path(entry.path)
                    name=path.relative_to(root).as_posix()
                    st=entry.stat(follow_symlinks=False)
                    if stat.S_ISLNK(st.st_mode) or getattr(st,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0):
                        fail('Unexpected linked program component: '+name)
                    if stat.S_ISDIR(st.st_mode):
                        if entry.name!='__pycache__':stack.append(path)
                    elif name not in rows:
                        fail('Unexpected program file: '+name)


def check_dependencies(root):
    import importlib.metadata as metadata
    import importlib.util
    import struct
    if sys.version_info[:2]!=(3,14) or struct.calcsize('P')!=8:
        fail('Python 3.14 x64 is required')
    # The pinned requirements are already protected by the file inventory.
    for line in safe(root,'requirements.txt').read_text(encoding='utf-8').splitlines():
        line=line.strip()
        if not line or line.startswith('#'):continue
        match=re.fullmatch(r'([A-Za-z0-9_-]+)==([A-Za-z0-9_.+-]+)(?:\s*;\s*sys_platform\s*==\s*"win32")?',line)
        if not match:fail('Unsupported dependency requirement: requirements.txt')
        name,version=match.groups()
        if ';' in line and sys.platform!='win32':continue
        try:actual_version=metadata.version(name)
        except metadata.PackageNotFoundError:fail('Missing dependency: '+name)
        if actual_version!=version:fail('Dependency version mismatch: '+name+' (expected '+version+', found '+actual_version+')')
        if importlib.util.find_spec(name.replace('-','_')) is None:fail('Missing dependency module: '+name)


def package(path,expected):
    path=Path(path).absolute()
    if not valid_hash(expected):fail('Expected SHA-256 required')
    if file_hash(path,LIMIT)[0]!=expected:fail('Package SHA-256 mismatch')
    with zipfile.ZipFile(path) as z:
        entries=z.infolist()
        if not 1<=len(entries)<=MAX_FILES+1:fail('Too many ZIP members')
        names={}
        total=0
        for member in entries:
            if not member.filename.startswith(PREFIX):fail('Invalid package root')
            name=path_name(member.filename[len(PREFIX):])
            mode=member.external_attr>>16
            if (member.is_dir() or stat.S_IFMT(mode) not in (0,stat.S_IFREG) or member.flag_bits&1
                    or name.casefold() in names or member.file_size>MAX_FILE):
                fail('Unsafe ZIP member')
            names[name.casefold()]=name
            total+=member.file_size
        if total>LIMIT or MANIFEST not in names.values():fail('Invalid ZIP inventory')
        mi=z.getinfo(PREFIX+MANIFEST)
        if mi.file_size>MAX_JSON:fail('Release manifest too large')
        manifest=validate_manifest(decode(z.read(mi)))
        if set(names.values())!=set(manifest['files'])|{MANIFEST}:fail('ZIP inventory mismatch')
        for name,(digest,size) in manifest['files'].items():
            member=z.getinfo(PREFIX+name)
            if member.file_size!=size:fail('ZIP size mismatch')
            h=hashlib.sha256();count=0
            with z.open(member) as f:
                for chunk in iter(lambda:f.read(1024*1024),b''):
                    count+=len(chunk)
                    if count>size:fail('ZIP data exceeds receipt')
                    h.update(chunk)
            if count!=size or h.hexdigest()!=digest:fail('ZIP content mismatch')
    if file_hash(path,LIMIT)[0]!=expected:fail('Package changed during inspection')
    return manifest


def changes(old,new):
    a,b=old['files'],new['files']
    # Refuse path case changes and bootstrap/runtime changes.
    lower={k.casefold() for k in a}
    if any(n.casefold() in lower and n not in a for n in b):fail('Path case changed')
    for n in set(a)|set(b):
        if (n in BOOTSTRAP or n.startswith('runtime/')) and a.get(n)!=b.get(n):fail('Runtime or bootstrap update not supported')
    rows=[{'path':n,'old':a.get(n),'new':b.get(n)} for n in sorted(set(a)|set(b)) if a.get(n)!=b.get(n)]
    if len(rows)>500:fail('Too many changed program files')
    return rows


def inspect(root,path,expected):
    root=Path(root).absolute();path=Path(path).absolute()
    old=root_manifest(root)
    new=package(path,expected)
    if new['preview']<=old['preview']:fail('Update must be newer')
    inventory(root,old)
    rows=changes(old,new)
    for row in rows:
        dest=safe(root,row['path'])
        if row['old'] is None and os.path.lexists(dest):fail('Unowned destination: '+row['path'])
    return {'version':1,'package':str(path),'sha256':expected,'old':old,'new':new,'changes':rows}


def state_dir(root,create=False):
    root=Path(root).absolute();info(root,'dir')
    path=root
    for part in ('data','app-update'):
        path=path/part
        if not os.path.lexists(path):
            if create:path.mkdir()
            else:return path if part=='app-update' else path/'app-update'
        info(path,'dir')
    return path


@contextlib.contextmanager
def app_lock(root):
    folder=state_dir(root,True)
    path=folder/'lock'
    if os.path.lexists(path):info(path,'file')
    with path.open('a+b') as f:
        if f.tell()==0:f.write(b'0');f.flush()
        f.seek(0)
        if os.name=='nt':
            import msvcrt
            try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:fail('Close the running application or updater first')
        else:
            import fcntl
            try:fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:fail('Close the running application or updater first')
        try:yield
        finally:
            f.seek(0)
            if os.name=='nt':msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(f.fileno(),fcntl.LOCK_UN)


def status(root):
    folder=state_dir(root)
    path=folder/'journal.json'
    if os.path.lexists(path):return validate_journal(read(path))
    return {'state':'idle'}


def stage_request(root,plan):
    root=Path(root).absolute()
    folder=state_dir(root,True)
    if status(root)['state'] not in ('idle','installed','rolled_back'):fail('Recovery required')
    if os.path.lexists(folder/'request.json'):fail('A request already exists')
    # No program modifications while GUI is running. CLI repeats the full check.
    atomic(folder/'request.json',plan)


def copy_checked(source,dest,row):
    if list(file_hash(source))!=row:fail('Backup or staged file changed')
    info(dest.parent,'dir')
    original=actual(dest)
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent,prefix='.update-',delete=False) as f:
            tmp=Path(f.name)
            with source.open('rb') as inp:shutil.copyfileobj(inp,f,1024*1024)
            f.flush();os.fsync(f.fileno())
        if list(file_hash(tmp))!=row:fail('Copy verification failed')
        if actual(dest)!=original:fail('Destination changed during copy')
        if original is None:
            if os.name=='nt':tmp.rename(dest)
            else:os.link(tmp,dest)
        else:os.replace(tmp,dest)
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)


def actual(path):
    return list(file_hash(path)) if os.path.lexists(path) else None


def prepare(root,folder,plan):
    previous=status(root)
    if previous['state'] in ('installed','rolled_back'):
        previous_tx=folder/previous['id'];info(previous_tx,'dir')
        atomic(previous_tx/'receipt.json',previous)
    ident=uuid.uuid4().hex
    tx=folder/ident;tx.mkdir()
    (tx/'backup').mkdir();(tx/'stage').mkdir()
    rows=plan['changes']
    needed=sum((r['old'] or ['',0])[1]+(r['new'] or ['',0])[1] for r in rows)
    if shutil.disk_usage(folder).free<needed+MAX_FILE:fail('Insufficient disk space for update')
    with zipfile.ZipFile(plan['package']) as z:
        for row in rows:
            name=row['path']
            if row['old']:
                copy_checked(safe(root,name),safe(tx/'backup',name,True),row['old'])
            if row['new']:
                target=safe(tx/'stage',name,True)
                remaining=row['new'][1]
                with z.open(PREFIX+name) as inp,target.open('xb') as out:
                    for chunk in iter(lambda:inp.read(1024*1024),b''):
                        remaining-=len(chunk)
                        if remaining<0:fail('Staging size mismatch')
                        out.write(chunk)
                    if remaining:fail('Staging size mismatch')
                    out.flush();os.fsync(out.fileno())
                if actual(target)!=row['new']:fail('Staging content mismatch')
    if file_hash(Path(plan['package']),LIMIT)[0]!=plan['sha256']:fail('Package changed during staging')
    inventory(root,plan['old'])
    journal={'version':1,'id':ident,'state':'applying','old':plan['old'],'new':plan['new'],'changes':rows,
             'sha256':plan['sha256']}
    atomic(tx/'receipt.json',journal)
    atomic(folder/'journal.json',journal)
    return journal


def validate_journal(j):
    if (set(j)!={'version','id','state','old','new','changes','sha256'} or j['version']!=1
        or not isinstance(j['id'],str) or not re.fullmatch('[0-9a-f]{32}',j['id'])
        or j['state'] not in ('applying','installed','rolling_back','rolled_back') or not valid_hash(j['sha256'])):
        fail('Invalid update journal')
    validate_manifest(j['old']);validate_manifest(j['new'])
    if j['new']['preview']<=j['old']['preview'] or changes(j['old'],j['new'])!=j['changes']:fail('Invalid update receipt')
    return j


def transition(root,journal,rollback=False):
    folder=state_dir(root)
    j=validate_journal(journal)
    tx=folder/j['id'];info(tx,'dir')
    info(tx/'backup','dir');info(tx/'stage','dir')
    if rollback and j['state'] not in ('applying','installed','rolling_back'):fail('No rollback available')
    if not rollback and j['state']!='applying':fail('No update to apply')
    before,after=('new','old') if rollback else ('old','new')
    # All backups and current files checked before any mutations, then per file.
    for row in j['changes']:
        name=row['path'];current=actual(safe(root,name))
        if current not in (row['old'],row['new']):fail('Changed program file: '+name)
        if row[after] is not None and actual(safe(tx/('backup' if rollback else 'stage'),name))!=row[after]:
            fail('Backup/staging receipt mismatch')
    if root_manifest(root) not in (j['old'],j['new']):fail('Release manifest changed')
    # Unchanged components must still match.
    for name,row in j['old']['files'].items():
        if j['new']['files'].get(name)==row and actual(safe(root,name))!=row:fail('Unchanged component modified')
    j={**j,'state':'rolling_back' if rollback else 'applying'}
    atomic(folder/'journal.json',j)
    for row in j['changes']:
        name=row['path'];dest=safe(root,name,True)
        current=actual(dest)
        if current not in (row['old'],row['new']):fail('Changed program file: '+name)
        if current==row[after]:continue
        if row[after] is None:dest.unlink()
        else:copy_checked(safe(tx/('backup' if rollback else 'stage'),name),dest,row[after])
    inventory(root,j[after])
    if any(os.path.lexists(safe(root,r['path'])) for r in j['changes'] if r[after] is None):fail('Removed file still exists')
    atomic(safe(root,MANIFEST),j[after])
    j['state']='rolled_back' if rollback else 'installed'
    atomic(folder/'journal.json',j)
    return j


def check_idle_data(root):
    if os.path.lexists(safe(root,'data/queue/unfinished-batch.json')):
        fail('Finish or explicitly reset the unfinished queue first')
    free=safe(root,'data/queue/free-pending.json')
    if os.path.lexists(free):
        if info(free,'file').st_size>MAX_JSON:fail('Free queue unavailable')
        with free.open('rb') as f:pending=json.loads(f.read(MAX_JSON+1))
        if pending!=[]:fail('Finish or reset the Free queue first')
    for manager in ('mo2','vortex'):
        prefix='data/manager-bridge/'+manager+'/'
        for name in ('request.json','claimed.json','response.json','claim.lock'):
            # claim.lock is a directory; inspect its parents via operation.json instead.
            if name=='claim.lock':
                parent=safe(root,prefix+'operation.json').parent
                if os.path.lexists(parent/name):fail('Manager command not settled')
            elif os.path.lexists(safe(root,prefix+name)):fail('Manager command not settled')
        receipt=safe(root,prefix+'operation.json')
        if os.path.lexists(receipt):
            record=read(receipt)
            if record.get('version')!=1 or record.get('state') not in ('confirmed','reported_failure','cancelled','expired','reset'):
                fail('Manager command not settled')


def apply_request(root):
    root=Path(root).absolute()
    check_idle_data(root)
    folder=state_dir(root,True)
    if status(root)['state'] not in ('idle','installed','rolled_back'):fail('Recover interrupted update first')
    request=folder/'request.json'
    plan=read(request)
    if set(plan)!={'version','package','sha256','old','new','changes'} or plan['version']!=1:fail('Invalid update request')
    fresh=inspect(root,plan['package'],plan['sha256'])
    if plan!=fresh:fail('Update preview no longer matches')
    j=prepare(root,folder,plan)
    request.unlink()
    try:return transition(root,j)
    except Exception:
        # Durable journal exists even if rollback itself is interrupted.
        transition(root,j,True)
        raise


def pending_recovery(root):
    return status(root)['state'] not in ('idle','installed','rolled_back')


def cli():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['run','run-source','check','check-files','apply','rollback','cancel','status'])
    args=parser.parse_args()
    root=Path(__file__).absolute().parents[1]
    try:
        if args.action in ('check','check-files'):
            m=check_installation(root,dependencies=args.action=='check')
            print('Installation check OK: build',m['preview'],',',len(m['files']),'files')
            return 0
        if args.action=='run-source':
            if os.path.lexists(root/MANIFEST) or os.path.lexists(root/'runtime'):
                fail('Use the portable launcher for a portable installation')
            check_installation(root)
            import runpy
            sys.path.insert(0,str(root/'src'))
            sys.pycache_prefix=str(root/'data'/'app-update'/('cache-'+uuid.uuid4().hex))
            sys.dont_write_bytecode=True
            runpy.run_module('nexus_tab_installer.ui.flet_app',run_name='__main__')
            return 0
        with app_lock(root):
            if args.action=='run':
                if pending_recovery(root):fail('Interrupted update: run scripts/UPDATE.bat rollback first')
                check_installation(root)
                import runpy
                # Avoid stale application bytecode after replacing files.
                sys.pycache_prefix=str(state_dir(root)/('cache-'+uuid.uuid4().hex))
                sys.dont_write_bytecode=True
                runpy.run_module('nexus_tab_installer.ui.flet_app',run_name='__main__',init_globals={'_portable_lock_held':True})
            elif args.action=='status':
                print('Installed:',root_manifest(root)['preview'],'State:',status(root)['state'])
                print('Request pending:',os.path.lexists(state_dir(root)/'request.json'))
            elif args.action=='cancel':
                if pending_recovery(root):fail('Recovery required')
                safe(state_dir(root),'request.json').unlink(missing_ok=True)
            else:
                print('Close all other application windows before continuing.')
                if args.action=='apply':
                    plan=read(safe(state_dir(root),'request.json'))
                    print('Target preview:',plan['new']['preview'],'SHA256:',plan['sha256'])
                    print('Changed files:',len(plan['changes']))
                else:
                    journal=validate_journal(status(root))
                    print('Restore preview:',journal['old']['preview'],'Changed files:',len(journal['changes']))
                if input('Type YES to '+args.action+': ')!='YES':return 1
                if args.action=='apply':j=apply_request(root)
                else:
                    j=transition(root,status(root),True)
                    safe(state_dir(root),'request.json').unlink(missing_ok=True)
                print('Update state:',j['state'])
        return 0
    except Exception as exc:
        # No credentials are read; error only describes program component/path.
        print('Installation check failed:' if args.action in ('run','run-source','check','check-files') else 'Update stopped:',str(exc)[:400],file=sys.stderr)
        return 1


if __name__=='__main__':raise SystemExit(cli())
