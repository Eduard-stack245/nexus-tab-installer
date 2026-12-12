"""Bounded read-only accounting of app data. Never traverse links or external trees."""
from dataclasses import dataclass
from pathlib import Path
import os
import shutil
import stat
import time

from nexus_tab_installer.core.disk_space import volume_location

CATEGORIES = (
    ('sessions', 'archives'), ('library', 'library'), ('queue', 'queue'),
    ('staging', 'staging'), ('session-undo', 'undo'), ('managed-installs', 'backups'),
    ('logs', 'logs'), ('history', 'history'), ('packs', 'packs'),
    ('config', 'config'), ('manager-bridge', 'bridge'), ('nxm', 'nxm'),
    ('temporary-quarantine', 'quarantine'),
)
MAX_ENTRIES = 200000
MAX_SECONDS = 12

@dataclass(frozen=True)
class Usage:
    key: str
    path: Path
    size: int
    files: int
    present: bool
    partial: bool

@dataclass(frozen=True)
class Volume:
    path: str
    total: int
    free: int

@dataclass(frozen=True)
class StorageReport:
    rows: tuple
    volumes: tuple
    entries: int
    skipped: int
    partial: bool
    duplicates: int
    @property
    def size(self):
        return sum(row.size for row in self.rows)
    @property
    def files(self):
        return sum(row.files for row in self.rows)

def _link(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0))

def scan_storage(data, locations=(), *, max_entries=MAX_ENTRIES, max_seconds=MAX_SECONDS):
    """Count logical file bytes once per known inode in application-owned data.

    External paths contribute volume capacity only. No file content is read.
    The report is a snapshot, not an atomic filesystem view or allocated size.
    """
    data=Path(data).absolute()
    deadline=time.monotonic()+max_seconds
    seen=set()
    entries=skipped=duplicates=0
    partial=False
    def exhausted():
        return entries>=max_entries or time.monotonic()>=deadline
    def walk(path):
        nonlocal entries, skipped, duplicates, partial
        size=files=0
        present=False
        incomplete=False
        stack=[path]
        while stack:
            if exhausted():
                partial=incomplete=True
                break
            current=stack.pop()
            entries+=1
            try:
                info=current.lstat()
            except FileNotFoundError:
                if current!=path:
                    skipped+=1
                    partial=incomplete=True
                continue
            except OSError:
                skipped+=1
                partial=incomplete=True
                continue
            if current==path:
                present=True
            if _link(info):
                skipped+=1
                partial=incomplete=True
                continue
            if stat.S_ISDIR(info.st_mode):
                try:
                    with os.scandir(current) as children:
                        for child in children:
                            if exhausted() or len(stack)>=max_entries-entries:
                                partial=incomplete=True
                                break
                            stack.append(Path(child.path))
                except OSError:
                    skipped+=1
                    partial=incomplete=True
            elif stat.S_ISREG(info.st_mode):
                inode=(info.st_dev,info.st_ino)
                if info.st_ino and info.st_nlink>1:
                    if inode in seen:
                        duplicates+=1
                        continue
                    seen.add(inode)
                size+=info.st_size
                files+=1
            else:
                skipped+=1
                partial=incomplete=True
        return size,files,present,incomplete

    rows=[]
    try:
        root_info=data.lstat()
        safe=stat.S_ISDIR(root_info.st_mode) and not _link(root_info) and data.resolve()==data
    except OSError:
        safe=False
    if safe:
        for folder,key in CATEGORIES:
            path=data/folder
            size,files,present,incomplete=walk(path)
            rows.append(Usage(key,path,size,files,present,incomplete))
        size=files=0
        incomplete=False
        known={folder.casefold() for folder,_ in CATEGORIES}
        try:
            with os.scandir(data) as children:
                for child in children:
                    if exhausted():
                        partial=incomplete=True
                        break
                    if child.name.casefold() in known:
                        continue
                    s,f,_,p=walk(Path(child.path))
                    size+=s
                    files+=f
                    incomplete|=p
        except OSError:
            partial=incomplete=True
            skipped+=1
        rows.append(Usage('other',data,size,files,True,incomplete))
    else:
        partial=True
        skipped+=1
    volumes=[]
    devices=set()
    # Resolve volume metadata only for explicitly configured locations;
    # never enumerate files in external directories or scan all drives.
    for raw in (data,*locations):
        if len(devices)>=32:
            partial=True
            break
        try:
            path=Path(raw)
            if not path.is_absolute():
                continue
            device,mount=volume_location(path)
            if device in devices:
                continue
            disk=shutil.disk_usage(mount)
            devices.add(device)
            volumes.append(Volume(str(mount),disk.total,disk.free))
        except (OSError,ValueError,TypeError,RuntimeError):
            continue
    return StorageReport(tuple(rows),tuple(volumes),entries,skipped,partial,duplicates)


def recovery_installations(root, *, limit=200, max_seconds=0.5):
    """Count readable pending rollback manifests, not a recovery or cleanup action."""
    import json
    root=Path(root).absolute()
    pending=0
    uncertain=False
    deadline=time.monotonic()+max_seconds
    try:
        info=root.lstat()
        if _link(info) or not stat.S_ISDIR(info.st_mode) or root.resolve()!=root:
            return 0,True
        with os.scandir(root) as children:
            for index,child in enumerate(children):
                if index>=limit or time.monotonic()>=deadline:
                    uncertain=True
                    break
                try:
                    if child.name=='.pending-recovery.lock':
                        info=Path(child.path).lstat()
                        if _link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size!=1:
                            uncertain=True
                        continue
                    info=child.stat(follow_symlinks=False)
                    if _link(info) or not stat.S_ISDIR(info.st_mode):
                        uncertain=True
                        continue
                    manifest=Path(child.path)/'manifest.json'
                    info=manifest.lstat()
                    if _link(info) or not stat.S_ISREG(info.st_mode) or info.st_size>4*1024*1024:
                        uncertain=True
                        continue
                    with manifest.open('rb') as stream:
                        raw=stream.read(4*1024*1024+1)
                    if len(raw)>4*1024*1024:
                        uncertain=True
                        continue
                    record=json.loads(raw)
                    if not isinstance(record,dict) or record.get('status') not in ('installed','removed','rollback_pending'):
                        uncertain=True
                        continue
                    if record['status']=='rollback_pending':
                        pending+=1
                except (OSError,ValueError,TypeError):
                    uncertain=True
    except FileNotFoundError:
        pass
    except OSError:
        uncertain=True
    return pending,uncertain
