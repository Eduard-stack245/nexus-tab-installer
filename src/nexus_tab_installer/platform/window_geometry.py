"""Initial Windows workspace placement in Flet logical pixels."""
import ctypes
import os


def primary_work_area():
    """Read primary work area at 96 DPI without changing process DPI policy."""
    if os.name != 'nt':
        return None
    try:
        import win32api
        set_context = ctypes.windll.user32.SetThreadDpiAwarenessContext
        set_context.argtypes = [ctypes.c_void_p]
        set_context.restype = ctypes.c_void_p
        previous = set_context(-1)  # DPI_AWARENESS_CONTEXT_UNAWARE
        if not previous:
            return None
        try:
            monitor = win32api.MonitorFromPoint((0, 0), 1)
            return tuple(win32api.GetMonitorInfo(monitor)['Work'])
        finally:
            set_context(previous)
    except Exception:
        # Keep the platform defaults if monitor information is unavailable.
        return None


def initial_geometry(work_area, width, height, min_width, min_height):
    """Fit the initial window to the work area, preserving normal size if possible."""
    defaults = dict(width=width, height=height, min_width=min_width, min_height=min_height)
    if work_area is None:
        return defaults
    left, top, right, bottom = work_area
    available_width, available_height = right-left, bottom-top
    if available_width <= 0 or available_height <= 0:
        return defaults
    # Leave room for non-client borders and DPI rounding on constrained screens.
    margin_x = min(12, available_width // 8)
    margin_y = min(12, available_height // 8)
    width = min(width, available_width-2*margin_x)
    height = min(height, available_height-2*margin_y)
    return dict(width=width, height=height,
                min_width=min(min_width, width), min_height=min(min_height, height),
                left=left+(available_width-width)//2,
                top=top+(available_height-height)//2)


def configure_initial_window(window, width, height, min_width, min_height):
    geometry = initial_geometry(primary_work_area(), width, height, min_width, min_height)
    # Set constraints before size; position is startup-only, not a resize handler.
    for name in ('min_width', 'min_height', 'width', 'height', 'left', 'top'):
        if name in geometry:
            setattr(window, name, geometry[name])
