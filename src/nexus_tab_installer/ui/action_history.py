"""Session timeline presentation. No copies of undo payloads or credentials."""
from datetime import datetime
import flet as ft
from nexus_tab_installer.ui import design as D

LABELS = {
    'hotkeys_saved':'Горячие клавиши сохранены',
    'settings_import':'Настройки импортированы',
    'profile_switch':'Переключён игровой профиль',
    'profile_save':'Сохранён игровой профиль',
    'profile_delete':'Удалён игровой профиль',
    'import': 'Импорт списка модов',
    'bookmark_import': 'Импорт закладок',
    'scan': 'Поиск открытых вкладок',
    'remove_mod': 'Мод убран из списка',
    'select': 'Изменён выбор модов',
    'file': 'Изменён выбор файлов',
    'target': 'Изменено назначение установки',
    'settings': 'Изменены настройки',
    'collection_save': 'Сохранена подборка',
    'collection_update': 'Обновлена подборка',
    'archive_delete': 'Удалён скачанный файл или папка',
    'local_archive_import':'Импортированы локальные архивы',
    'local_archive_import_failed':'Импорт локальных архивов не завершён',
    'mo2_enable': 'Включён мод MO2',
    'mo2_disable': 'Отключён мод MO2',
    'download_start': 'Запущена загрузка',
    'download_file': 'Файл скачан',
    'download_failed': 'Ошибка скачивания файла',
    'download_cancelled': 'Загрузка файла отменена',
    'batch_cancelled': 'Операция загрузки отменена',
    'batch_finished': 'Загрузка завершена',
    'delivery': 'Файл передан или установлен',
    'delivery_failed': 'Ошибка обработки файла',
    'managed_install': 'Выполнена ручная установка',
    'fomod_open':'Прочитана конфигурация FOMOD',
    'fomod_preview':'Проверен план FOMOD',
    'fomod_prepare':'Подготовлены компоненты FOMOD',
    'pending_install_preview':'Проверен план прерванной установки',
    'pending_install_recovery':'Выполнено восстановление прерванной установки',
    'installation_audit':'Проверка фактической установки',
    'rollback_preview': 'Проверен план отката',
    'rollback_failed': 'Откат остановлен',
    'managed_uninstall': 'Выполнено удаление установки',
    'managed_recover': 'Восстановлен прерванный откат',
    'temporary_quarantine':'Перемещение временных данных в карантин',
    'temporary_restore':'Восстановление временных данных',
    'temporary_purge':'Окончательное удаление временных данных',
    'duplicate_cleanup':'Очистка совпадающих архивов',
    'storage_cleanup_failed': 'Очистка хранилища остановлена',
    'storage_scan': 'Проверено занятое место',
    'archive_verified': 'Содержимое архива проверено',
    'archive_verify_failed': 'Ошибка проверки архива',
    'manager_order_list':'Прочитан порядок модов',
    'manager_rule_change':'Изменено правило Vortex',
    'manager_order_move':'Изменён приоритет мода MO2',
    'manager_preflight': 'Проверены возможные конфликты архива',
    'backup_export':'Создана переносимая резервная копия',
    'backup_restore':'Восстановлен раздел резервной копии',
    'manager_dependency_graph':'Прочитан граф зависимостей менеджера',
    'fomod_requirements':'Проверены внешние требования FOMOD',
    'manager_plugin_order': 'Прочитан порядок плагинов менеджера',
    'manager_file_audit': 'Проверено содержимое файлов мода через менеджер',
    'manager_analyze': 'Проверены конфликты и зависимости',
    'manager_enable_batch': 'Группа модов активирована через менеджер',
    'manager_disable_batch': 'Группа модов отключена через менеджер',
    'manager_enable': 'Мод включён через менеджер',
    'manager_disable': 'Мод отключён через менеджер',
    'manager_remove': 'Мод удалён через менеджер',
    'manager_remove_batch':'Группа модов удалена через менеджер',
    'manager_index_warning':'MO2: зарегистрировано сообщение о неверном индексе',
    'manager_install_checked':'Защищённая установка подтверждена менеджером',
    'manager_install_checked_v2':'Защищённая установка подтверждена менеджером',
    'manager_install_checked_v3':'Защищённая установка подтверждена менеджером',
    'manager_install_checked_v4':'Защищённая установка подтверждена менеджером',
    'manager_authorize_install_queue':'Группа архивов согласована в менеджере',
    'manager_install': 'Установка подтверждена менеджером',
    'manager_deploy': 'Команда развёртывания Vortex подтверждена',
    'manager_reconciled':'Выполнено сравнение состояния менеджера',
    'manager_history_retired':'Прежняя история менеджеров закрыта',
    'manager_recovered_response': 'Проверен сохранённый ответ менеджера',
    'manager_command_failed': 'Команда менеджера не подтверждена',
    'replay_failed': 'Не удалось отменить или повторить действие',
    'recovery_failed': 'Восстановление остановлено',
    'recovery': 'Восстановлен файл прошлой сессии',
}
STATUS = {
    'pending_undo': ('Ожидает отмены', D.WARN, ft.Icons.HOURGLASS_EMPTY),
    'pending_redo': ('Ожидает повтора', D.WARN, ft.Icons.HOURGLASS_EMPTY),
    'current': ('Текущая позиция', D.ACCENT, ft.Icons.RADIO_BUTTON_CHECKED),
    'applied': ('Выполнено', D.TEXT, ft.Icons.CHECK_CIRCLE_OUTLINE),
    'undone': ('Отменено — доступен повтор', D.SUBTLE, ft.Icons.UNDO),
    'retired': ('Предыдущее состояние — без отмены', D.SUBTLE, ft.Icons.LOCK_OUTLINE),
    'committed': ('Вне лимита отмены', D.SUBTLE, ft.Icons.LOCK_OUTLINE),
    'event': ('Событие — без отмены', D.MUTED, ft.Icons.INFO_OUTLINE),
    'failed': ('Ошибка — без отмены', D.BAD, ft.Icons.ERROR_OUTLINE),
}

def timeline_rows(history, *, on_select=None, selected=None, disabled=False, previous=()):
    """Reuse unchanged native focus targets. Selection only previews an action."""
    rows = history.rows()
    if not rows:
        return [ft.Text('В этой сессии пока нет действий.', size=13, color=D.MUTED)]
    existing = {getattr(control,'_nti_history_row',None):control for control in previous
                if getattr(control,'_nti_history_row',None) is not None}
    result = []
    for row in rows:
        status, color, icon = STATUS[row.state]
        title = LABELS.get(row.label, row.label)
        actionable = on_select is not None and row.state in ('current','applied','undone')
        key = (row,actionable)
        control = existing.get(key)
        if control is None:
            content=ft.Row([
                ft.Text(datetime.fromtimestamp(row.timestamp).strftime('%H:%M:%S'), color=color, size=11),
                ft.Icon(icon, color=color, size=17),
                ft.Column([
                    ft.Text(title, color=color, size=13, weight=ft.FontWeight.W_600),
                    *([ft.Text(row.detail, color=color, size=11, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS,
                               tooltip=row.detail)] if row.detail else []),
                ], expand=True, spacing=2),
                ft.Text(status,color=color,size=11, text_align=ft.TextAlign.RIGHT, width=156),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
            data={'sequence':row.sequence,'state':row.state}
            if actionable:
                button=ft.Button(data=data,content=content,style=D.disclosure_style(),elevation=0)
                control=ft.Semantics(content=button,selected=False)
            else:
                control=ft.Container(data=data,border_radius=D.RADIUS,padding=8,content=content)
            control._nti_history_row=key
        chosen=actionable and selected==row.sequence
        background=D.SELECTED_STRONG if chosen else D.SELECTED if row.state=='current' else D.SURFACE
        if actionable:
            control.selected=chosen
            button=control.content
            button.bgcolor=background
            button.disabled=disabled
            def select(e,seq=row.sequence,button=button):
                if not button.disabled:on_select(seq)
            button.on_click=select if not disabled else None
        else:
            control.bgcolor=background
        result.append(control)
    return result
