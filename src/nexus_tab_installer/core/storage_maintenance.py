"""Read-only inventory of old temporary data and protected recovery material.

Age is only a hint, not proof that a file is abandoned. No deletion APIs.
"""
from dataclasses import dataclass
from pathlib import Path
import os
import re
import time
from .recovery_center import safe_info
import stat

MAX_ENTRIES=20000
MAX_SECONDS=5
MAX_ROWS=100
AGE=7*86400


@dataclass(frozen=True)
class MaintenanceRow:
    path: Path
    category: str
    size: int
    files: int
    modified: float


@dataclass(frozen=True)
class MaintenanceReport:
    rows: tuple
    partial: bool
    entries: int


def inspect_maintenance(data,*,now=None,max_entries=MAX_ENTRIES,max_seconds=MAX_SECONDS,max_rows=MAX_ROWS):
    data=Path(data).absolute()
    cutoff=(time.time() if now is None else now)-AGE
    deadline=time.monotonic()+max_seconds
    entries=0
    partial=False
    issues=0
    rows=[]
    def mark():
        nonlocal partial,issues
        partial=True;issues+=1
    def tick():
        nonlocal entries,partial
        if entries>=max_entries or time.monotonic()>=deadline:
            mark()
            return False
        entries+=1
        return True
    def children(path,required=False):
        nonlocal partial
        try:
            safe_info(path,'directory')
            with os.scandir(path) as iterator:
                for child in iterator:
                    if not tick():break
                    try:
                        info=safe_info(Path(child.path))
                        if stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode):
                            yield Path(child.path),info
                        else:mark()
                    except OSError:mark()
        except FileNotFoundError:
            if required:mark()
        except (OSError,ValueError):mark()
    def measure(path,info):
        nonlocal partial
        size=0;files=0;latest=info.st_mtime
        # Depth-first iterator; no unbounded list of directory children.
        stack=[iter(((path,info),))]
        while stack:
            try:current,st=next(stack[-1])
            except StopIteration:
                stack.pop();continue
            if time.monotonic()>=deadline or len(stack)>64:
                mark();return None
            try:
                current_info=safe_info(current)
                if (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)!=(current_info.st_dev,current_info.st_ino,current_info.st_size,current_info.st_mtime_ns,current_info.st_ctime_ns):
                    mark();return None
            except (OSError,ValueError):
                mark();return None
            latest=max(latest,st.st_mtime)
            if stat.S_ISDIR(st.st_mode):
                stack.append(iter(children(current,required=True)))
            elif st.st_nlink==1:
                size+=st.st_size;files+=1
            else:
                mark()
        return size,files,latest
    def add(path,info,category,old_only=False):
        nonlocal partial
        if old_only and info.st_mtime>cutoff:return
        if len(rows)>=max_rows:mark();return
        before=issues
        value=measure(path,info)
        if value is None or issues!=before:return
        size,files,latest=value
        if old_only and latest>cutoff:return
        rows.append(MaintenanceRow(path,category,size,files,latest))
    try:
        safe_info(data,'directory')
        # Only known application locations. No browser folders or manager staging.
        for folder,info in children(data/'sessions'):
            if not stat.S_ISDIR(info.st_mode):continue
            for path,st in children(folder):
                if stat.S_ISREG(st.st_mode) and path.name.startswith('.') and path.name.endswith('.part'):
                    add(path,st,'partial_download',True)
        # Current transfer layout is queue/transfers/game/mod/file, including
        # the explicitly supported unknown-file directory.
        for game,gst in children(data/'queue'/'transfers'):
            if not stat.S_ISDIR(gst.st_mode) or not re.fullmatch(r'[a-z0-9_-]{2,80}',game.name):continue
            for mod,mst in children(game):
                if not stat.S_ISDIR(mst.st_mode) or not re.fullmatch(r'[1-9][0-9]{0,19}',mod.name):continue
                for file,fst in children(mod):
                    if not stat.S_ISDIR(fst.st_mode) or not (file.name=='unknown' or re.fullmatch(r'[1-9][0-9]{0,19}',file.name)):continue
                    for path,st in children(file):
                        if stat.S_ISREG(st.st_mode) and path.name.startswith('.') and path.name.endswith('.part'):
                            add(path,st,'partial_download',True)
        for path,st in children(data/'staging'):
            if stat.S_ISDIR(st.st_mode) and path.name.startswith('.nexus-stage-'):
                add(path,st,'temporary_stage',True)
        for category,folder in (('install_backup','managed-installs'),('session_recovery','session-undo')):
            for path,st in children(data/folder):
                if stat.S_ISDIR(st.st_mode):add(path,st,category)
        for path,st in children(data/'packs'):
            if stat.S_ISREG(st.st_mode) and re.fullmatch(r'manager-diagnostic-[0-9a-f]{32}\.json',path.name):
                add(path,st,'diagnostic_export',True)
        for manager in ('mo2','vortex'):
            for path,st in children(data/'manager-bridge'/manager/'reconciliation'):
                if stat.S_ISREG(st.st_mode) and path.suffix=='.json':
                    add(path,st,'diagnostic_case')
    except (OSError,ValueError):mark()
    rows.sort(key=lambda r:(r.category,-r.size,str(r.path).casefold()))
    return MaintenanceReport(tuple(rows),partial,entries)
