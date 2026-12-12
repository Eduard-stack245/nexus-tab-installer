"""Publish an archive to an explicitly configured mod-manager inbox.

Never replace an existing destination, even if it appeared during a copy.
Hard links are optional; files on another disk are copied and verified first.
"""
from __future__ import annotations
import hashlib
import os
import shutil
import tempfile
import threading
from pathlib import Path

_export_lock = threading.RLock()


def _sha(path: Path):
    d = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            d.update(chunk)
    return d.digest()


def free_target(source: Path, folder: Path, *, reuse_identical=True):
    """Reuse identical numbered copies too; never follow destination symlinks."""
    digest = None
    size = source.stat().st_size
    for n in range(10000):
        target = folder / (source.name if not n else f'{source.stem} ({n}){source.suffix}')
        if target.is_symlink():
            continue
        if not target.exists():
            return target, False
        if reuse_identical and target.is_file() and target.stat().st_size == size:
            if digest is None:
                digest = _sha(source)
            if _sha(target) == digest:
                return target, True
    raise ValueError('Слишком много одноимённых файлов.')


def _publish(temp: Path, target: Path):
    # Windows rename fails if the destination exists, including on FAT/exFAT.
    # POSIX rename can overwrite; a hard link instead creates the final name
    # exclusively. On a filesystem without that operation, fail safely.
    if os.name == 'nt':
        os.rename(temp, target)
    else:
        os.link(temp, target)


def put_file(source: Path, target: Path, link: bool = False):
    """Publish a complete file exclusively, never clobbering a manager's file."""
    if link:
        try:
            os.link(source, target)
            return target
        except FileExistsError:
            raise
        except OSError:
            pass  # Another disk or no hard-link support.
    fd, filename = tempfile.mkstemp(prefix='.nexus-copy-', dir=target.parent)
    temp = Path(filename)
    try:
        with os.fdopen(fd, 'wb') as dst, source.open('rb') as src:
            shutil.copyfileobj(src, dst, 1024 * 1024)
            dst.flush()
            os.fsync(dst.fileno())
        if _sha(source) != _sha(temp):
            raise IOError('Контрольная сумма передачи не совпадает.')
        _publish(temp, target)
        return target
    finally:
        temp.unlink(missing_ok=True)


def export_archive(source: str | Path, destination: str | Path, link: bool = False, *, reuse_identical=True) -> Path:
    source, folder = Path(source).resolve(), Path(destination).resolve()
    if not source.is_file() or not folder.is_dir():
        raise ValueError('Архив или выбранная папка менеджера не существует.')
    if source.parent == folder:
        return source
    with _export_lock:
        for _ in range(10000):
            target, already = free_target(source, folder,reuse_identical=reuse_identical)
            if already:
                return target
            try:
                return put_file(source, target, link=link)
            except FileExistsError:
                # A manager (or another process) created this name while we
                # were copying. Re-evaluate the collision, never overwrite.
                continue
    raise ValueError('Слишком много одноимённых файлов.')
