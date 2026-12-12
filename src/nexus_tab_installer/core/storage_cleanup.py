"""Bounded read-only selection of registered archives for session-local cleanup."""
from dataclasses import dataclass
from pathlib import Path
import json
import os
import stat
import time

from nexus_tab_installer.core.storage_usage import _link

EXTENSIONS = frozenset(('.zip', '.7z', '.rar'))
MAX_ENTRIES = 20000
MAX_SECONDS = 3
MAX_CANDIDATES = 100
MAX_MANIFEST = 8 * 1024**2


@dataclass(frozen=True)
class Candidate:
    path: Path
    identity: tuple

    @property
    def size(self):
        return self.identity[2]


@dataclass(frozen=True)
class CleanupReport:
    candidates: tuple
    partial: bool


def _safe_info(path, directory=False):
    info = path.lstat()
    if (_link(info) or path.resolve() != path or
            not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
        raise OSError('Unsafe cleanup path')
    return info


def _manifest_names(folder):
    manifest = folder / 'collection.json'
    info = _safe_info(manifest)
    if info.st_size > MAX_MANIFEST:
        raise ValueError('Session manifest exceeds cleanup limit')
    with manifest.open('rb') as stream:
        raw = stream.read(MAX_MANIFEST + 1)
    if len(raw) > MAX_MANIFEST:
        raise ValueError('Session manifest exceeds cleanup limit')
    obj = json.loads(raw)
    if not isinstance(obj, dict) or not isinstance(obj.get('files'), list):
        raise ValueError('Invalid session manifest')
    names = {}
    for entry in obj['files']:
        if not isinstance(entry, dict):
            continue
        name, size = entry.get('name'), entry.get('bytes')
        if (isinstance(name, str) and name and Path(name).name == name and
                not name.startswith('.') and not any(c in name for c in ('/', chr(92), ':')) and
                type(size) is int and size >= 0):
            if name in names:
                names[name] = None  # ambiguous manifest record
            else:
                names[name] = size
    return names


def _candidate(path, names):
    if path.name.startswith('.') or path.suffix.lower() not in EXTENSIONS:
        return None
    if path.name not in names or names[path.name] is None:
        return None
    info = _safe_info(path)
    # A hard-linked file cannot be counted as space reclaimable by deleting it.
    if info.st_nlink != 1 or info.st_size != names[path.name]:
        return None
    return Candidate(path, (info.st_dev, info.st_ino, info.st_size,
                            info.st_mtime_ns, info.st_ctime_ns, info.st_nlink))


def scan_cleanup(root, *, max_entries=MAX_ENTRIES, max_seconds=MAX_SECONDS,
                 max_candidates=MAX_CANDIDATES):
    root = Path(root).absolute()
    deadline = time.monotonic() + max_seconds
    entries = 0
    partial = False
    rows = []
    def tick():
        nonlocal entries, partial
        if entries >= max_entries or time.monotonic() >= deadline:
            partial = True
            return False
        entries += 1
        return True
    try:
        _safe_info(root, True)
        with os.scandir(root) as sessions:
            for folder in sessions:
                if not tick():
                    break
                path = Path(folder.path)
                try:
                    if not folder.is_dir(follow_symlinks=False):
                        if folder.is_symlink():
                            partial = True
                        continue
                    _safe_info(path, True)
                    names = _manifest_names(path)
                    with os.scandir(path) as files:
                        for file in files:
                            if not tick():
                                break
                            try:
                                candidate = _candidate(Path(file.path), names)
                            except (OSError, ValueError):
                                partial = True
                                continue
                            if candidate is not None:
                                rows.append(candidate)
                except (OSError, ValueError, UnicodeError):
                    partial = True
                if entries >= max_entries or time.monotonic() >= deadline:
                    partial = True
                    break
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        partial = True
    rows.sort(key=lambda c: (-c.size, str(c.path).casefold()))
    return CleanupReport(tuple(rows[:max_candidates]), partial or len(rows) > max_candidates)


def validate_candidate(root, candidate, *, restored=False):
    """Refuse changes since the preview; never follow directory or file links."""
    root = Path(root).absolute()
    path = candidate.path
    if root not in path.parents or len(path.relative_to(root).parts) != 2:
        raise ValueError('Archive outside cleanup root')
    _safe_info(root, True)
    _safe_info(path.parent, True)
    current = _candidate(path, _manifest_names(path.parent))
    # A same-volume restore may change ctime even when content/identity is unchanged.
    matches = current == candidate
    if restored and current is not None:
        matches = current.identity[:4] == candidate.identity[:4] and current.identity[5] == candidate.identity[5]
    if not matches:
        raise OSError('Archive changed after cleanup preview')
    return path
