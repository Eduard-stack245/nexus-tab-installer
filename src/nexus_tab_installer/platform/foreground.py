"""Windows foreground handoff, only for explicit user actions."""
from pathlib import Path
import os
import threading
import time
from urllib.parse import urlsplit
from urllib.request import url2pathname

_lock = threading.Lock()
_generation = 0


def _browser_windows(executable):
    try:
        import psutil
        import win32gui as g
        import win32process as p
        names = {Path(executable).name.lower()}
        if 'launcher.exe' in names:
            names.add('opera.exe')
        result = set()
        def visit(hwnd, _):
            if g.IsWindowVisible(hwnd) and g.GetWindowText(hwnd):
                try:
                    _, pid = p.GetWindowThreadProcessId(hwnd)
                    if psutil.Process(pid).name().lower() in names:
                        result.add(hwnd)
                except (OSError, psutil.Error):
                    pass
            return True
        g.EnumWindows(visit, None)
        return result
    except Exception:
        return set()


def _focus(handle):
    """Raise a known HWND, restoring its original topmost state."""
    import win32api
    import win32con as c
    import win32gui as g
    import win32process as p
    hwnd = int(handle)
    if not g.IsWindow(hwnd) or not g.IsWindowVisible(hwnd):
        return False
    hwnd = g.GetAncestor(hwnd, c.GA_ROOT)
    attached = []
    pulsed = False
    current = win32api.GetCurrentThreadId()
    flags = c.SWP_NOMOVE | c.SWP_NOSIZE | c.SWP_NOOWNERZORDER
    try:
        if g.IsIconic(hwnd):
            g.ShowWindow(hwnd, c.SW_RESTORE)
        if g.GetForegroundWindow() == hwnd:
            return True
        # Temporarily connect input queues, without injecting keys.
        foreground = g.GetForegroundWindow()
        threads = {p.GetWindowThreadProcessId(w)[0] for w in (foreground, hwnd) if w}
        for thread_id in threads - {current, 0}:
            try:
                p.AttachThreadInput(current, thread_id, True)
                attached.append(thread_id)
            except Exception:
                pass
        # A transient Z-order lift, never a permanent always-on-top setting.
        if not (g.GetWindowLong(hwnd, c.GWL_EXSTYLE) & c.WS_EX_TOPMOST):
            g.SetWindowPos(hwnd, c.HWND_TOPMOST, 0, 0, 0, 0, flags | c.SWP_NOACTIVATE)
            pulsed = True
        try:
            g.SetForegroundWindow(hwnd)
        except Exception:
            pass
        try:
            g.BringWindowToTop(hwnd)
        except Exception:
            pass
        return g.GetForegroundWindow() == hwnd
    except Exception:
        return False
    finally:
        if pulsed:
            try:
                g.SetWindowPos(hwnd, c.HWND_NOTOPMOST, 0, 0, 0, 0, flags | c.SWP_NOACTIVATE)
            except Exception:
                pass
        for thread_id in reversed(attached):
            try:
                p.AttachThreadInput(current, thread_id, False)
            except Exception:
                pass


def _later(find):
    global _generation
    if os.name != 'nt':
        return None
    with _lock:
        _generation += 1
        generation = _generation
    def work():
        until = time.monotonic() + 8
        while time.monotonic() < until:
            with _lock:
                if generation != _generation:
                    return
            try:
                handle = find()
                with _lock:
                    if generation != _generation:
                        return
                    if handle and _focus(handle):
                        return
            except Exception:
                pass
            time.sleep(.25)
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def browser_before(executable):
    return _browser_windows(executable) if os.name == 'nt' else set()


def focus_new_browser(executable, before):
    def find():
        fresh = _browser_windows(executable) - before
        return next(iter(fresh)) if len(fresh) == 1 else None
    return _later(find)


def _folder_key(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))


def _explorer_handles(folder):
    import pythoncom
    import win32com.client
    import win32gui
    import win32con
    wanted = _folder_key(folder)
    pythoncom.CoInitialize()
    try:
        shell = win32com.client.Dispatch('Shell.Application')
        handles = set()
        for window in shell.Windows():
            try:
                if Path(str(window.FullName)).name.lower() != 'explorer.exe':
                    continue
                try:
                    path = str(window.Document.Folder.Self.Path)
                except Exception:
                    path = ''
                if not path:
                    url = urlsplit(str(window.LocationURL))
                    if url.scheme != 'file':
                        continue
                    raw = ('//' + url.netloc if url.netloc else '') + url.path
                    path = url2pathname(raw)
                if _folder_key(path) == wanted:
                    hwnd = int(window.HWND)
                    if win32gui.IsWindow(hwnd):
                        handles.add(win32gui.GetAncestor(hwnd, win32con.GA_ROOT))
            except Exception:
                continue
        return handles
    finally:
        pythoncom.CoUninitialize()


def focus_explorer(folder):
    def find():
        import win32gui
        handles = _explorer_handles(folder)
        front = win32gui.GetForegroundWindow()
        return front if front in handles else next(iter(handles)) if len(handles) == 1 else None
    return _later(find)


def focus_workspace(title, owner_pid=None):
    """Only raise a Flet window belonging to this application instance."""
    owner_pid = os.getpid() if owner_pid is None else owner_pid
    def find():
        import psutil
        import win32gui as g
        import win32process as p
        handles = []
        def visit(hwnd, _):
            if g.IsWindowVisible(hwnd) and g.GetWindowText(hwnd) == title:
                try:
                    _, pid = p.GetWindowThreadProcessId(hwnd)
                    if pid == owner_pid or any(parent.pid == owner_pid for parent in psutil.Process(pid).parents()):
                        handles.append(hwnd)
                except (OSError, psutil.Error):
                    pass
            return True
        g.EnumWindows(visit, None)
        return handles[0] if len(handles) == 1 else None
    return _later(find)


def focus_bookmark_picker():
    def find():
        import win32gui as g
        names = ('msedge.exe', 'chrome.exe', 'opera.exe', 'firefox.exe', 'brave.exe', 'vivaldi.exe', 'chromium.exe')
        prefixes = ('Nexus Tab Collector — Bookmarks',)
        found = {hwnd for name in names for hwnd in _browser_windows(name)
                 if any(g.GetWindowText(hwnd).startswith(prefix) for prefix in prefixes)}
        return next(iter(found)) if len(found) == 1 else None
    return _later(find)
