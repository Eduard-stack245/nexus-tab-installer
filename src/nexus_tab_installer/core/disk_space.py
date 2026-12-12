"""Is there room for what is about to be downloaded? A warning, the decision stays with the person."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

RESERVE = 300 * 1024 ** 2  # the system and other programs need some room as well


def _existing(path):
    path = Path(path).expanduser().absolute()
    if os.name == 'nt' and path.drive.startswith(chr(92)*2):
        raise OSError('Network storage is not measured automatically')
    while not path.exists() and path != path.parent:
        path = path.parent
    if not path.exists():
        raise FileNotFoundError(path)
    return path.resolve(strict=True)


def free_bytes(path):
    return shutil.disk_usage(_existing(path)).free


def volume_location(path):
    """Return (volume identity, mount root) for an existing ancestor.

    Windows can mount a separate volume under a directory on another drive.
    Measuring only the drive-letter root would report the wrong capacity.
    """
    existing = _existing(path)
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        mount = ctypes.create_unicode_buffer(32768)
        get_path = kernel.GetVolumePathNameW
        get_path.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        get_path.restype = wintypes.BOOL
        if not get_path(str(existing), mount, len(mount)):
            raise ctypes.WinError(ctypes.get_last_error())
        guid = ctypes.create_unicode_buffer(128)
        get_name = kernel.GetVolumeNameForVolumeMountPointW
        get_name.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        get_name.restype = wintypes.BOOL
        # A mounted volume can be exposed at several paths.
        ident = guid.value if get_name(mount.value, guid, len(guid)) else mount.value
        return ident.casefold(), Path(mount.value)
    device=existing.stat().st_dev
    mount=existing
    while mount!=mount.parent and mount.parent.stat().st_dev==device:
        mount=mount.parent
    return device,mount


def shortages(folders, needed=0, free_of=free_bytes):
    """[(folder, free bytes)] for each disk among these folders that has too little room.

    Every file passes through all of them, so each has to hold the whole amount.
    """
    problems, seen = [], set()
    for folder in folders:
        if not folder:
            continue
        try:
            device, _ = volume_location(folder)
            if device in seen:
                continue
            free = free_of(folder)
        except (OSError, ValueError, RuntimeError):
            continue
        seen.add(device)
        if free < needed + RESERVE:
            problems.append((Path(folder), free))
    return problems
