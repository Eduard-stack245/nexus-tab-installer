"""Shared desktop design tokens and native Flet theme.

Use semantic roles instead of literal colors in screens. Color never replaces
a status label or an explicit confirmation.
"""
import flet as ft

CANVAS = '#16191D'
SIDEBAR = '#1C2025'
SURFACE = '#20252B'
FIELD = '#282E35'
ROW = '#1C2127'
SELECTED = '#293B4D'
SELECTED_STRONG = '#344E65'
BORDER = '#39434D'
SELECTION_BORDER = '#86A5BF'
INPUT_BORDER = '#75818D'
TEXT = '#E5E9EE'
MUTED = '#B1BAC5'
SUBTLE = '#99A5B2'
ACCENT = '#91BCE1'
PRIMARY = '#37658D'
ON_PRIMARY = '#FFFFFF'
GOOD = '#9BCDAA'
WARN = '#E2BB7D'
BAD = '#F0A5A5'
WARNING_SURFACE = '#352C20'
WARNING_BORDER = '#775E36'
ERROR_SURFACE = '#382729'
ERROR_BORDER = '#805157'
ERROR_SOLID = '#963F48'
WARNING_SOLID = '#79521E'

RADIUS = 6
SMALL_RADIUS = 4
PANEL_PADDING = 12
PAGE_PADDING = 16
GAP = 8
TITLE_SIZE = 24
SECTION_SIZE = 16
BODY_SIZE = 13
CAPTION_SIZE = 12

SIDEBAR_WIDTH = 200
COMPACT_SIDEBAR_WIDTH = 108
COMPACT_BREAKPOINT = 1000
MIN_WINDOW_WIDTH = 850
MIN_WINDOW_HEIGHT = 580


def compact_navigation(width):
    """Use logical viewport width, not physical monitor pixels."""
    return type(width) in (int,float) and 0 < width < COMPACT_BREAKPOINT


def summary_text(value='', *, lines=2, **kwargs):
    """Bound the height of a summary; its complete text remains in the tooltip."""
    kwargs.setdefault('size',BODY_SIZE)
    kwargs.setdefault('max_lines',lines)
    kwargs.setdefault('overflow',ft.TextOverflow.ELLIPSIS)
    kwargs.setdefault('tooltip',value or None)
    return ft.Text(value,**kwargs)


def desktop_theme():
    """Common styling for controls, including dynamically created buttons."""
    state = ft.ControlState
    def button_style(*, primary=False, text=False):
        return ft.ButtonStyle(
            bgcolor={state.DEFAULT: PRIMARY if primary else ('transparent' if text else FIELD),
                     state.DISABLED: SURFACE if not text else 'transparent'},
            color={state.DEFAULT: ON_PRIMARY if primary else TEXT,
                   state.DISABLED: SUBTLE},
            overlay_color={state.HOVERED: '#197FA1C1', state.FOCUSED: '#337FA1C1'},
            shape=ft.RoundedRectangleBorder(radius=RADIUS),
            side={state.FOCUSED:ft.BorderSide(2,ACCENT),state.DEFAULT:ft.BorderSide(2,'transparent')},
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            elevation=0, text_style=ft.TextStyle(size=BODY_SIZE, weight=ft.FontWeight.W_500),
        )
    return ft.Theme(
        use_material3=True,
        color_scheme_seed=ACCENT,
        color_scheme=ft.ColorScheme(
            primary=ACCENT, on_primary=CANVAS, primary_container=SELECTED,
            on_primary_container=TEXT, secondary=ACCENT, on_secondary=CANVAS,
            surface=SURFACE, on_surface=TEXT, on_surface_variant=MUTED,
            surface_container=FIELD, outline=SUBTLE, outline_variant=BORDER,
            error=BAD, on_error=CANVAS, error_container=ERROR_SURFACE,
            on_error_container=TEXT, surface_tint='transparent'),
        scaffold_bgcolor=CANVAS, divider_color=BORDER,
        text_theme=ft.TextTheme(
            body_medium=ft.TextStyle(size=BODY_SIZE,color=TEXT),
            body_small=ft.TextStyle(size=CAPTION_SIZE,color=MUTED),
            title_large=ft.TextStyle(size=TITLE_SIZE,weight=ft.FontWeight.W_600,color=TEXT),
            title_medium=ft.TextStyle(size=SECTION_SIZE,weight=ft.FontWeight.W_600,color=TEXT)),
        button_theme=ft.ButtonTheme(style=button_style()),
        filled_button_theme=ft.FilledButtonTheme(style=button_style(primary=True)),
        text_button_theme=ft.TextButtonTheme(style=button_style(text=True)),
        outlined_button_theme=ft.OutlinedButtonTheme(style=ft.ButtonStyle(
            color=TEXT, shape=ft.RoundedRectangleBorder(radius=RADIUS),
            side={state.FOCUSED:ft.BorderSide(2,ACCENT),state.DEFAULT:ft.BorderSide(1,INPUT_BORDER)},
            padding=ft.Padding.symmetric(horizontal=12,vertical=8))),
        divider_theme=ft.DividerTheme(color=BORDER,thickness=1),
        card_theme=ft.CardTheme(color=SURFACE,elevation=0,shape=ft.RoundedRectangleBorder(radius=RADIUS)),
        dialog_theme=ft.DialogTheme(bgcolor=SURFACE,shape=ft.RoundedRectangleBorder(radius=RADIUS)),
        tooltip_theme=ft.TooltipTheme(wait_duration=500, padding=8,
            text_style=ft.TextStyle(size=CAPTION_SIZE,color=CANVAS)),
        progress_indicator_theme=ft.ProgressIndicatorTheme(color=ACCENT,linear_track_color=FIELD),
    )


def navigation_style(*, compact=False, language=False):
    """Native button affordances without changing the sidebar palette."""
    state=ft.ControlState
    padding=ft.Padding.symmetric(horizontal=2 if compact else 10,vertical=4) if language else (8 if compact else 10)
    return ft.ButtonStyle(
        padding=padding, elevation=0,
        shape=ft.RoundedRectangleBorder(radius=RADIUS),
        alignment=ft.Alignment.CENTER if compact or language else ft.Alignment.CENTER_LEFT,
        side={state.FOCUSED:ft.BorderSide(2,ACCENT),state.DEFAULT:ft.BorderSide(2,'transparent')},
        overlay_color={state.FOCUSED:SELECTED_STRONG,state.HOVERED:SELECTED},
    )


def disclosure_style():
    """Shared full-width disclosure affordance for content sections."""
    style=navigation_style()
    style.padding=ft.Padding.symmetric(horizontal=4,vertical=4)
    return style


def _field_style(kwargs):
    defaults = dict(text_size=BODY_SIZE, border_radius=RADIUS, border_width=1,
                    border_color=INPUT_BORDER, focused_border_color=ACCENT,
                    focused_border_width=2, filled=True, fill_color=FIELD,
                    color=TEXT, dense=True)
    for name,value in defaults.items():
        kwargs.setdefault(name,value)
    return kwargs


def text_field(*args, **kwargs):
    return ft.TextField(*args, **_field_style(kwargs))


def dropdown(*args, **kwargs):
    return ft.Dropdown(*args, **_field_style(kwargs))


STATUS_STYLES = {
    'info': (ft.Icons.INFO_OUTLINE, MUTED),
    'success': (ft.Icons.CHECK_CIRCLE_OUTLINE, GOOD),
    'warning': (ft.Icons.WARNING_AMBER_ROUNDED, WARN),
    'error': (ft.Icons.ERROR_OUTLINE, BAD),
}


def transfer_fraction(progress, total):
    """Unknown total is indeterminate; inconsistent counters stay bounded."""
    return max(0.0, min(1.0, progress / total)) if total and total > 0 else None


def confirmation_panel(message, confirm, cancel):
    """Destructive actions remain explicit, with wrapping commands."""
    return ft.Container(
        bgcolor=ERROR_SURFACE, border=ft.Border.all(1,ERROR_BORDER),
        border_radius=RADIUS, padding=PANEL_PADDING,
        content=ft.Column([
            ft.Row([ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED,color=BAD,size=18),
                    ft.Text(message,size=BODY_SIZE,color=TEXT,expand=True)],spacing=GAP),
            ft.Row([cancel,confirm],wrap=True,spacing=GAP),
        ],spacing=GAP))


def confirmation_checkbox(*, irreversible=False, **kwargs):
    """Explicit, unchecked consent; never infer consent from a visual state."""
    kwargs.setdefault('value',False)
    kwargs.setdefault('active_color',BAD if irreversible else WARN)
    kwargs.setdefault('check_color',CANVAS)
    kwargs.setdefault('label_style',ft.TextStyle(size=BODY_SIZE,color=TEXT))
    kwargs.setdefault('border_side',ft.BorderSide(1,INPUT_BORDER))
    kwargs.setdefault('shape',ft.RoundedRectangleBorder(radius=SMALL_RADIUS))
    return ft.Checkbox(**kwargs)

