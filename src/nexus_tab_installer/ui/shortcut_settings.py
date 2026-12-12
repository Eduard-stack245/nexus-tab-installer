"""Application-local shortcut editor and its single saved/draft state owner."""
from pathlib import Path
import secrets

import flet as ft

from nexus_tab_installer.core import hotkeys, portable_backup as backups
from nexus_tab_installer.ui import design as D


_ERRORS = (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError)
_LABELS = {
    'undo': 'Отмена действия', 'redo': 'Повтор действия',
    'redo_alt': 'Повтор действия (дополнительное сочетание)',
    'mods': 'Открыть мои моды', 'downloads': 'Открыть загрузки',
    'settings': 'Открыть настройки', 'logs': 'Открыть журнал',
    'history': 'Показать или скрыть историю действий',
    'select_all': 'Выбрать все моды', 'clear_selection': 'Снять выбор модов',
    'refresh_library': 'Обновить библиотеку загрузок',
}


class ShortcutSettings:
    def __init__(self, state_dir, *, path_row, guard, redraw, tell, note, on_bindings_changed):
        self._state_dir = Path(state_dir)
        self._store = hotkeys.Store(self._state_dir / 'config' / 'hotkeys.json')
        self._redraw = redraw
        self._tell = tell
        self._note = note
        self._on_bindings_changed = on_bindings_changed
        self._import = None
        try:
            self._bindings, self._stamp = self._store.load()
            self._error = False
        except _ERRORS:
            self._bindings = dict.fromkeys(hotkeys.DEFAULTS, '')
            self._stamp = None
            self._error = True
        self._dispatch = hotkeys.Dispatcher(self._bindings)

        self._fields = {name: D.text_field(label=label, value=self._bindings[name],
            max_length=40, dense=True, width=270, hint_text='Ctrl+Shift+M')
            for name, label in _LABELS.items()}
        self._path = D.text_field(label='Файл горячих клавиш JSON', dense=True, expand=True)
        self._notice = ft.Text('', size=12, color=D.MUTED, selectable=True)
        self._save = ft.Button('Сохранить горячие клавиши', icon=ft.Icons.SAVE_OUTLINED,
                               on_click=guard(self._save_draft))
        self._preview = ft.TextButton('Просмотреть импорт клавиш', on_click=guard(self._preview_import))
        self._export = ft.TextButton('Экспорт горячих клавиш', on_click=guard(self._export_bindings))
        reset = ft.TextButton('Стандартные сочетания', on_click=self._reset)
        revert = ft.TextButton('Отменить несохранённые изменения', on_click=self._revert)
        for field in self._fields.values():
            field.on_change = self._changed
        self._path.on_change = self._path_changed
        self._preview.disabled = self._export.disabled = self._error
        self.panel = ft.Container(bgcolor=D.SURFACE, border_radius=D.RADIUS, padding=10,
            content=ft.Column([
                ft.Text('Горячие клавиши', weight=ft.FontWeight.BOLD, size=16),
                ft.Text('Действуют только в окне приложения. Пустое поле отключает сочетание. Ввод текста и открытые списки защищены от команд.', size=12, color=D.MUTED),
                ft.Row(list(self._fields.values()), wrap=True, spacing=8, run_spacing=8),
                ft.Row([self._save, reset, revert], wrap=True),
                path_row(self._path, ('json',), 'Выбрать файл горячих клавиш JSON'),
                ft.Row([self._preview, self._export], wrap=True),
                ft.Text('Импорт заполняет редактор, экспорт сохраняет действующие сочетания. Изменения вступают в силу только после сохранения.', size=11, color=D.MUTED),
                self._notice,
            ], spacing=6))
        self._review()

    @property
    def labels(self):
        return dict(_LABELS)

    @property
    def active_bindings(self):
        return dict.fromkeys(hotkeys.DEFAULTS, '') if self._error else dict(self._bindings)

    def action(self, event, *, editing):
        if hotkeys.event_chord(event) is None:
            return None
        return self._dispatch.action(event, editing=editing(), blocked=self._error)

    def _draft(self):
        return {name: field.value or '' for name, field in self._fields.items()}

    def _set_draft(self, values):
        for name, field in self._fields.items():
            field.value = values[name]

    def _review(self):
        draft, errors = hotkeys.review(self._draft())
        messages = {'invalid': 'Используйте Ctrl+буква или Ctrl+Shift+буква.',
                    'reserved': 'Сочетание зарезервировано.',
                    'conflict': 'Сочетание уже назначено другой команде.'}
        for name, field in self._fields.items():
            field.error_text = messages.get(errors.get(name))
        self._save.disabled = bool(errors) or self._error
        if self._error:
            self._notice.value = 'Файл горячих клавиш повреждён или изменён. Сочетания отключены; сохраните файл отдельно и перезапустите приложение.'
        elif errors:
            self._notice.value = 'Исправьте конфликты и недопустимые сочетания.'
        else:
            self._notice.value = ('Импорт проверен. Сохраните сочетания для применения.' if self._import else
                'Есть несохранённые изменения.' if draft != self._bindings else 'Действуют сохранённые сочетания.')
        return draft, errors

    def _changed(self, event=None):
        self._import = None
        self._review()
        self._redraw()

    def _reset(self, event=None):
        self._import = None
        self._set_draft(hotkeys.DEFAULTS)
        self._review()
        self._redraw()

    def _discard_import(self):
        self._import = None
        self._set_draft(self._bindings)
        self._review()

    def _revert(self, event=None):
        self._discard_import()
        self._redraw()

    def _path_changed(self, event=None):
        if self._import:
            self._discard_import()
        else:
            self._notice.value = ''
        self._redraw()

    def _source(self):
        return Path((self._path.value or '').strip().strip('"')).expanduser().absolute()

    def accept_saved(self, bindings, stamp):
        """Apply the already committed store result, including after backup restore."""
        self._bindings, self._stamp = dict(bindings), stamp
        self._import = None
        self._dispatch.configure(bindings)
        self._set_draft(bindings)
        self._on_bindings_changed(self.active_bindings)
        self._review()

    def _save_draft(self, event=None):
        values, errors = self._review()
        if errors or self._error:
            self._redraw()
            return
        committed = False
        try:
            if self._import:
                path, stamp = self._import
                if self._source() != path or hotkeys.read_bindings(path) != (values, stamp):
                    raise ValueError('Stale shortcut import')
            bindings, stamp = self._store.save(values, self._stamp)
            committed = True
            self.accept_saved(bindings, stamp)
            self._note('hotkeys_saved')
            self._notice.value = 'Горячие клавиши сохранены.'
            self._tell(self._notice.value, severity='success')
        except _ERRORS:
            try:
                _, stamp = self._store.load()
                if stamp != self._stamp:
                    raise ValueError('External edit')
            except _ERRORS:
                self._error = True
                self._dispatch.configure(dict.fromkeys(hotkeys.DEFAULTS, ''))
                self._save.disabled = self._preview.disabled = self._export.disabled = True
                self._on_bindings_changed(self.active_bindings)
            self._notice.value = (
                'Горячие клавиши записаны, но интерфейс не обновлён. Перезапустите приложение.' if committed else
                'Не удалось сохранить горячие клавиши. Проверьте файл и повторите импорт или перезапустите приложение.')
        self._redraw()

    def _preview_import(self, event=None):
        if self._error:
            return
        if self._import:
            self._set_draft(self._bindings)
        self._import = None
        try:
            path = self._source()
            values, stamp = hotkeys.read_bindings(path)
            self._set_draft(values)
            self._import = (path, stamp)
            self._review()
        except _ERRORS:
            self._review()
            self._notice.value = 'Файл горячих клавиш отклонён. Проверьте формат и отсутствие конфликтов.'
        self._redraw()

    def _export_bindings(self, event=None):
        if self._error:
            return
        try:
            path = self._state_dir / 'packs' / ('hotkeys-' + secrets.token_hex(16) + '.json')
            hotkeys.export_bindings(path, self._bindings)
            if self._import:
                self._discard_import()
            self._path.value = str(path)
            self._notice.value = 'Горячие клавиши экспортированы: {}'.format(path)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            self._notice.value = 'Не удалось экспортировать горячие клавиши.'
        self._redraw()

    def backup_current(self):
        if self._error or self._draft() != self._bindings:
            raise ValueError('Unsaved shortcut draft')
        return backups.shortcuts_current(self._store, self._bindings, self._stamp)

    def restore_backup(self, report, directory):
        self.backup_current()
        return backups.restore_shortcuts(report, self._store, self._bindings, self._stamp, directory)
