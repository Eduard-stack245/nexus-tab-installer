"""Bounded read-only inspection and explicit restore of crashed session trash."""
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
import json
import math
import os
import re
import socket
import stat
import time
import uuid

import psutil

from nexus_tab_installer.core.storage_usage import _link

MAX_ROWS = 100
MAX_ENTRIES = 20000
MAX_SECONDS = 3
MAX_TREE = 10000
HEX = re.compile(r'[0-9a-f]{32}\Z')


@dataclass(frozen=True)
class RecoveryItem:
    entry: Path
    original: Path
    created_ns: int
    kind: str
    size: int
    files: int
    status: str
    receipt: tuple


@dataclass(frozen=True)
class RecoveryReport:
    rows: tuple
    partial: bool
    uncertain: int
    live: int


def safe_info(path, kind=None):
    info = path.lstat()
    if (_link(info) or path.resolve() != path or
            not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)) or
            (kind == 'directory' and not stat.S_ISDIR(info.st_mode)) or
            (kind == 'file' and not stat.S_ISREG(info.st_mode))):
        raise OSError('Unsafe recovery path')
    return info


def identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, info.st_mode, info.st_nlink)


def _unique_record_keys(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('Duplicate recovery record key')
        result[key]=value
    return result


def _invalid_constant(value):
    raise ValueError('Invalid recovery record number')


def _finite_float(value):
    result=float(value)
    if not math.isfinite(result):raise ValueError('Invalid recovery record number')
    return result


def read_record(path, limit, *, record_type=dict):
    info=safe_info(path,'file')
    stamp=identity(info)
    if info.st_size>limit:raise ValueError('Recovery record too large')
    if info.st_nlink!=1 or not info.st_ino:raise ValueError('Unsafe recovery record')
    with path.open('rb') as stream:
        opened=identity(os.fstat(stream.fileno()))
        # Windows lstat/fstat may differ in the creation/change time field.
        comparable=lambda v:v[:4]+v[5:] if os.name=='nt' else v
        if comparable(opened)!=comparable(stamp):raise ValueError('Recovery record changed')
        raw=stream.read(limit+1)
        if identity(os.fstat(stream.fileno()))!=opened:raise ValueError('Recovery record changed')
    if len(raw)>limit or len(raw)!=info.st_size or identity(safe_info(path,'file'))!=stamp:
        raise ValueError('Recovery record changed')
    return decode_record(raw,record_type=record_type),stamp


def decode_record(raw, *, record_type=dict):
    """Decode already bounded bytes with the same strict record rules."""
    try:
        obj=json.loads(raw,object_pairs_hook=_unique_record_keys,parse_constant=_invalid_constant,parse_float=_finite_float)
    except (UnicodeError,RecursionError) as exc:raise ValueError('Invalid recovery record') from exc
    if not isinstance(obj,record_type):raise ValueError('Invalid recovery record')
    return obj


def owner_status(folder):
    meta, stamp = read_record(folder / 'owner.json', 4096)
    if (meta.get('host') != socket.gethostname() or type(meta.get('pid')) is not int or
            meta['pid'] <= 0 or type(meta.get('created')) not in (int, float) or
            not 0 <= meta['created'] <= time.time()+1):
        return 'unknown', stamp
    try:
        proc = psutil.Process(meta['pid'])
        if abs(proc.create_time() - meta['created']) < 1:
            return 'live', stamp
    except psutil.NoSuchProcess:
        pass
    except psutil.Error:
        return 'unknown', stamp
    return 'ended', stamp


def original_path(sessions, value):
    if not isinstance(value, str) or '\\' in value or ':' in value:
        raise ValueError('Invalid original path')
    parts = value.split('/')
    if len(parts) not in (1, 2) or any(
        not p or p.startswith('.') or p.rstrip(' .') != p or
        p.casefold() == 'collection.json' or (os.path.isreserved(p) if hasattr(os.path, 'isreserved') and os.name=='nt' else PureWindowsPath(p).is_reserved()) or
        any(ord(c) < 32 or c in '<>"|?*' for c in p) for p in parts):
        raise ValueError('Invalid original path')
    return sessions.joinpath(*parts)


def destination_status(sessions, path):
    try:
        safe_info(sessions, 'directory')
        if path.parent != sessions:
            try:
                safe_info(path.parent, 'directory')
            except FileNotFoundError:
                pass
        try:
            path.lstat()
        except FileNotFoundError:
            if path.resolve() != path:
                return 'unsafe'
            return 'ready'
        return 'occupied'
    except (OSError, RuntimeError):
        return 'unsafe'


def inspect_entry(trash, entry, tick=lambda: None):
    entry = Path(entry)
    if (entry.parent.parent != trash.root or entry.parent == trash.folder or
            not HEX.fullmatch(entry.name) or not HEX.fullmatch(entry.parent.name)):
        raise ValueError('Invalid recovery entry')
    safe_info(trash.root, 'directory')
    safe_info(entry.parent, 'directory')
    state, owner_stamp = owner_status(entry.parent)
    if state != 'ended':
        raise ValueError('Recovery owner unavailable or live')
    safe_info(entry, 'directory')
    data, record_stamp = read_record(entry / 'record.json', 8192)
    if data.get('payload') != 'payload' or type(data.get('created_ns')) is not int or data['created_ns'] < 0:
        raise ValueError('Invalid recovery record')
    path = original_path(trash.sessions, data.get('original'))
    payload = entry / 'payload'
    first = safe_info(payload)
    kind = 'directory' if stat.S_ISDIR(first.st_mode) else 'file'
    if (kind == 'directory') != (path.parent == trash.sessions):
        raise ValueError('Recovery type mismatch')
    rows = []
    size = files = 0
    stack = [payload]
    while stack:
        tick()
        item = stack.pop()
        info = safe_info(item)
        rows.append((item.relative_to(payload).as_posix(), identity(info)))
        if len(rows) > MAX_TREE:
            raise ValueError('Recovery tree exceeds limit')
        if stat.S_ISDIR(info.st_mode):
            with os.scandir(item) as children:
                for child in children:
                    tick()
                    if len(stack)+len(rows) >= MAX_TREE:
                        raise ValueError('Recovery tree exceeds limit')
                    stack.append(Path(child.path))
        else:
            size += info.st_size
            files += 1
    manifest_stamp = None
    if kind == 'file':
        try:
            _, manifest_stamp = read_record(entry / 'collection.json', 8*1024**2)
        except FileNotFoundError:
            pass
    status = destination_status(trash.sessions, path)
    # A linked or unreadable existing manifest must not be used by the library.
    if status == 'ready' and kind == 'file':
        try:
            read_record(path.parent / 'collection.json', 8*1024**2)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, UnicodeError):
            status = 'unsafe'
    return RecoveryItem(entry, path, data['created_ns'], kind, size, files, status,
                        (owner_stamp, record_stamp, manifest_stamp, tuple(sorted(rows))))


def scan_recovery(trash, *, max_rows=MAX_ROWS, max_entries=MAX_ENTRIES, max_seconds=MAX_SECONDS):
    rows = []
    partial = False
    uncertain = live = entries = 0
    deadline = time.monotonic() + max_seconds
    class Budget(Exception):
        pass
    def tick():
        nonlocal entries
        if entries >= max_entries or time.monotonic() >= deadline:
            raise Budget()
        entries += 1
    try:
        safe_info(trash.root, 'directory')
        with os.scandir(trash.root) as folders:
            for folder in folders:
                tick()
                path = Path(folder.path)
                if path == trash.folder:
                    continue
                try:
                    if not HEX.fullmatch(path.name):
                        raise ValueError('Invalid recovery folder')
                    safe_info(path, 'directory')
                    state, _ = owner_status(path)
                    if state == 'live':
                        live += 1
                        continue
                    if state != 'ended':
                        raise ValueError('Unknown recovery owner')
                    with os.scandir(path) as children:
                        for child in children:
                            tick()
                            if child.name == 'owner.json':
                                continue
                            try:
                                if len(rows) >= max_rows:
                                    raise Budget()
                                rows.append(inspect_entry(trash, Path(child.path), tick))
                            except (OSError, ValueError, RuntimeError, TypeError):
                                uncertain += 1
                                partial = True
                except (OSError, ValueError, RuntimeError, TypeError):
                    uncertain += 1
                    partial = True
    except FileNotFoundError:
        pass
    except Budget:
        partial = True
    except (OSError, ValueError, RuntimeError):
        uncertain += 1
        partial = True
    # Block ambiguous targets (same target or parent/child) rather than choosing a winner.
    keys = [tuple(p.casefold() for p in r.original.relative_to(trash.sessions).parts) for r in rows]
    for i, key in enumerate(keys):
        if any(i != j and (key[:len(other)] == other or other[:len(key)] == key)
               for j, other in enumerate(keys)):
            rows[i] = replace(rows[i], status='overlap')
    return RecoveryReport(tuple(sorted(rows, key=lambda r: r.created_ns, reverse=True)), partial, uncertain, live)


def validate_recovery(trash, item):
    deadline = time.monotonic() + MAX_SECONDS
    entries = 0
    def tick():
        nonlocal entries
        entries += 1
        if entries > MAX_ENTRIES or time.monotonic() >= deadline:
            raise OSError('Recovery verification limit reached')
    fresh = inspect_entry(trash, item.entry, tick)
    if item.status != 'ready' or fresh != item:
        raise OSError('Recovery preview changed or destination is blocked')
    return fresh


def restore_item(trash, item):
    """No overwrite; journal remains if the move itself fails."""
    item = validate_recovery(trash, item)
    entry, path = item.entry, item.original
    manifest = entry / 'collection.json'
    target_manifest = path.parent / 'collection.json'
    if item.kind == 'file' and item.receipt[2] is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        safe_info(path.parent, 'directory')
        temp = path.parent / ('.recovery-'+uuid.uuid4().hex+'.tmp')
        try:
            # Publish the complete metadata without replacing a concurrent creator.
            with temp.open('xb') as out:
                with manifest.open('rb') as inp:
                    raw=inp.read(8*1024**2+1)
                if len(raw)>8*1024**2 or identity(safe_info(manifest,'file'))!=item.receipt[2]:
                    raise OSError('Recovery manifest changed')
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
            try:
                if os.name == 'nt':
                    os.rename(temp, target_manifest)
                else:
                    os.link(temp, target_manifest)
            except FileExistsError:
                read_record(target_manifest, 8*1024**2)
        finally:
            temp.unlink(missing_ok=True)
    trash._move(entry / 'payload', trash._safe(path))
    # A confirmed move is a success even if journal housekeeping fails.
    # No recursive deletion of unknown contents.
    try:
        for name in ('collection.json', 'record.json'):
            (entry / name).unlink(missing_ok=True)
        entry.rmdir()
        parent = entry.parent
        if all(p.name == 'owner.json' for p in parent.iterdir()):
            (parent / 'owner.json').unlink(missing_ok=True)
            parent.rmdir()
    except OSError:
        return False
    return True



def queue_journal(path):
    """Validate the bounded queue journal; do not resume or expose saved URLs."""
    from nexus_tab_installer.core.batch_recovery import load_recovery
    try:
        mods, _ = load_recovery(path)
        return 'saved', len(mods)
    except FileNotFoundError:
        return 'absent', 0
    except (OSError, ValueError, RuntimeError, TypeError):
        return 'unknown', 0


def manager_journal(root, manager):
    """Read directory entry types only; never expose tokens or replay a request."""
    folder = Path(root) / manager
    try:
        safe_info(folder, 'directory')
    except FileNotFoundError:
        return 'absent'
    except (OSError, RuntimeError):
        return 'unknown'
    found = set()
    for name in ('claim.lock', 'claimed.json', 'request.json', 'response.json'):
        try:
            safe_info(folder / name, 'directory' if name == 'claim.lock' else 'file')
            found.add(name)
        except FileNotFoundError:
            pass
        except (OSError, RuntimeError):
            return 'unknown'
    if 'claimed.json' in found or 'claim.lock' in found:
        return 'claimed'
    if 'request.json' in found:
        return 'requested'
    if 'response.json' in found:
        return 'response'
    return 'absent'
