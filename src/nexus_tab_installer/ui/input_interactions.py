"""Focus-aware keyboard dispatch and native path selection for one UI session.

Owns transient editor/dialog state only. The caller still validates archives,
imports, updates and installation consent through its existing handlers.
"""
from pathlib import Path
from types import SimpleNamespace

import flet as ft


class InputInteractions:
    def __init__(self, roots, *, profile_epoch, translate, tell, redraw):
        self._roots = roots
        self._profile_epoch = profile_epoch
        self._translate = translate
        self._tell = tell
        self._redraw = redraw
        self._focused = None
        self._navigation = 0
        self._picker = None
        self._dialog_field = None

    def _inputs(self, *, visible_only=False):
        seen = set()

        def visit(control):
            if not isinstance(control, ft.Control) or id(control) in seen:
                return
            if visible_only and (control.visible is False or control.disabled is True):
                return
            seen.add(id(control))
            if isinstance(control, (ft.TextField, ft.Dropdown)):
                yield control
            for attr in ('controls', 'content', 'options', 'actions', 'leading', 'trailing', 'title', 'subtitle'):
                child = getattr(control, attr, None)
                if isinstance(child, (list, tuple)):
                    for item in child:
                        yield from visit(item)
                else:
                    yield from visit(child)

        for root in self._roots:
            yield from visit(root)

    def _accessible(self, control):
        return any(item is control for item in self._inputs(visible_only=True))

    def _track(self, control):
        if getattr(control, '_nti_focus_tracked', False):
            return
        control._nti_focus_tracked = True
        prior_focus, prior_blur = control.on_focus, control.on_blur

        def focus(event):
            # A queued native event can outlive its panel or row.
            if not self._accessible(control):
                return
            self._focused = control
            if prior_focus:
                prior_focus(event)

        def blur(event):
            if self._focused is control:
                self._focused = None
            if prior_blur:
                prior_blur(event)

        control.on_focus, control.on_blur = focus, blur

    def navigate(self):
        """Invalidate focus and any outstanding dialog result on navigation."""
        self._focused = None
        self._navigation += 1

    def editing_active(self):
        if self._dialog_field is not None:
            return True
        current = self._focused
        if current is None:
            return False
        if self._accessible(current):
            return True
        if self._focused is current:
            self._focused = None
        return self._focused is not None

    def refresh(self):
        # Keep hooks on folded controls so they work again when reopened.
        for control in self._inputs():
            self._track(control)
        # A dialog opened for a field that becomes inaccessible is stale,
        # even if the same panel is reopened before the result arrives.
        if self._dialog_field is not None and not self._accessible(self._dialog_field):
            self._navigation += 1
        # Clear detached focus even while a native dialog is open.
        if self._focused is not None and not self._accessible(self._focused):
            self._focused = None

    def path_row(self, field, extensions, label='Выбрать файл', *, multiple=False):
        """Choose a path only; dispatch the existing on_change invalidation."""
        field.expand = True

        async def choose(event):
            if self._dialog_field is not None or field.disabled or not self._accessible(field):
                return
            self._dialog_field = field
            try:
                before = field.value
                navigation = self._navigation
                epoch = self._profile_epoch()
                if self._picker is None:
                    self._picker = ft.FilePicker()
                files = await self._picker.pick_files(
                    dialog_title=self._translate(label),
                    file_type=ft.FilePickerFileType.CUSTOM,
                    allowed_extensions=list(extensions), allow_multiple=multiple, with_data=False)
                if not files:
                    return
                if (navigation != self._navigation or epoch != self._profile_epoch()
                        or before != field.value or field.disabled or not self._accessible(field)):
                    return
                paths=[Path(item.path or '') for item in files]
                if ((not multiple and len(paths)!=1) or any(not path.is_absolute() or
                        path.suffix.casefold().lstrip('.') not in extensions or not path.is_file() for path in paths)):
                    self._tell('Не удалось выбрать локальный файл нужного формата.')
                    return
                field.value = '\n'.join(str(path) for path in paths)
                # Flet programmatic value assignment does not dispatch on_change.
                if field.on_change:
                    field.on_change(SimpleNamespace(control=field))
                self._redraw()
            except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
                self._tell('Не удалось открыть диалог выбора файла. Введите путь вручную.')
            finally:
                self._dialog_field = None

        return ft.Row([field, ft.IconButton(ft.Icons.FOLDER_OPEN_OUTLINED,
            tooltip=label, on_click=choose)], spacing=6)
