"""Discover a selected browser without assuming its version or installation drive.

Use registered App Paths, explicit PATH directories and known installation roots.
Never scan entire drives or silently launch a different browser.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys

from nexus_tab_installer.browser.browser_setup import get_browser_setup


_EXECUTABLES = {
    'edge': ('msedge.exe', 'msedge'),
    'chrome': ('chrome.exe', 'chrome'),
    'opera-gx': ('opera.exe', 'opera', 'launcher.exe'),
    'firefox': ('firefox.exe', 'firefox'),
}
_RELATIVE = {
    'edge': ('Microsoft/Edge/Application/msedge.exe',),
    'chrome': ('Google/Chrome/Application/chrome.exe',),
    'opera-gx': ('Programs/Opera GX/launcher.exe', 'Programs/Opera GX/opera.exe',
                 'Opera GX/launcher.exe', 'Opera GX/opera.exe'),
    'firefox': ('Mozilla Firefox/firefox.exe', 'Programs/Mozilla Firefox/firefox.exe'),
}


def _registered_paths(key):
    """Read both registry views, without executing registry command strings."""
    if sys.platform != 'win32' or key == 'opera-gx':
        # Opera and Opera GX share the executable name.
        return
    import winreg
    name = _EXECUTABLES[key][0]
    subkey = rf'Software\Microsoft\Windows\CurrentVersion\App Paths\{name}'
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | view) as entry:
                    value, kind = winreg.QueryValueEx(entry, None)
                if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and isinstance(value, str):
                    yield os.path.expandvars(value) if kind == winreg.REG_EXPAND_SZ else value
            except OSError:
                continue


def _executable_path(key, raw, *, explicit=False):
    if not isinstance(raw, (str, os.PathLike)):
        return None
    try:
        path = Path(str(raw).strip().strip('"')).expanduser()
        if not path.is_absolute() or path.name.casefold() not in _EXECUTABLES[key]:
            return None
        # Avoid implicit network lookups for executable discovery.
        if sys.platform == 'win32' and (not path.drive or path.drive.startswith('\\'*2)):
            return None
        if key == 'opera-gx' and not explicit and not any(
                part.casefold() == 'opera gx' for part in path.parts[:-1]):
            return None
        if not path.is_file():
            return None
        return str(path)
    except (OSError, ValueError, RuntimeError):
        return None


def candidate_executables(key, env=None):
    """Bounded discovery, independent of drive letters and browser versions."""
    environment = os.environ if env is None else env
    aliases = _EXECUTABLES[key]
    candidates = []
    if sys.platform == 'win32':
        candidates.extend(_registered_paths(key))
        # Search only explicit absolute PATH entries (not the process CWD).
        for directory in environment.get('PATH', '').split(os.pathsep):
            if directory and Path(directory.strip('"')).is_absolute():
                candidates.extend(Path(directory.strip('"')) / alias for alias in aliases if alias.endswith('.exe'))
        for name in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'PROGRAMW6432', 'LOCALAPPDATA'):
            root = environment.get(name)
            if root:
                candidates.extend(Path(root) / relative for relative in _RELATIVE[key])
    else:
        for alias in aliases:
            resolved = shutil.which(alias, path=environment.get('PATH', ''))
            if resolved:
                candidates.append(resolved)
    found = {}
    for raw in candidates:
        path = _executable_path(key, raw)
        if path:
            found.setdefault(os.path.normcase(os.path.normpath(path)), path)
    return list(found.values())


def open_extension_manager(key, *, executable=None, launcher=subprocess.Popen):
    setup = get_browser_setup(key)
    if executable:
        path = _executable_path(key, executable, explicit=True)
        if path is None:
            raise ValueError('Укажите существующий локальный EXE выбранного браузера.')
        # Do not silently fall back to another installation when the user chose one.
        return launcher([path, setup.management_url])
    found = candidate_executables(key)
    if not found:
        raise FileNotFoundError(
            f'{setup.name} не найден автоматически. Укажите EXE или откройте {setup.management_url} в этом браузере вручную.')
    for path in found:
        try:
            return launcher([path, setup.management_url])
        except OSError as exc:
            last = exc
    raise OSError(f'Не удалось открыть {setup.name}. Укажите EXE браузера вручную.') from last
