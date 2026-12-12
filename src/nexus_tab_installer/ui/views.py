"""Pure Flet screen factories. Behaviour is injected by the application controller.
Screens do not own Nexus credentials, queues, or persistence.
"""
import flet as ft
from nexus_tab_installer.downloads.queue import MAX_DOWNLOAD_SLOTS
from nexus_tab_installer.ui import design as D
from nexus_tab_installer.core.archive_diagnostics import archive_message

from nexus_tab_installer.core.requirements import DOWNLOADED, ELSEWHERE, GAME_DLC, INSTALLED, LISTED, MISSING

PREMIUM_WARNING = ('Premium-аккаунт: эта часть программы на Premium не проверялась. '
                   'Скачивание может работать неправильно. Начните с одного-двух модов и проверьте результат.')


def mods_view(*, link_field, count, list_area, add_text):
    """Mod list with bounded, non-wrapping header layout and a single page scroll."""
    return ft.Column([
        ft.Row([
            ft.Text('Мои моды', size=D.TITLE_SIZE, weight=ft.FontWeight.BOLD),
            ft.Container(expand=True), count,
        ]),
        ft.Text('Импорт из вкладок Chrome, Edge, Opera GX и Firefox или вставка ссылок.', color=D.SUBTLE),
        ft.Container(
            padding=14, bgcolor=D.SURFACE, border_radius=D.RADIUS,
            content=ft.Column([
                link_field,
                ft.Row([
                    ft.Button('Добавить в библиотеку', icon=ft.Icons.ADD_LINK, on_click=add_text),
                ]),
            ]),
        ),
        ft.Container(
            bgcolor=D.SURFACE,
            border=ft.Border.all(1, D.BORDER),
            border_radius=D.RADIUS,
            padding=14,
            content=ft.Column([
                # IMPORTANT: do not use an expanding spacer inside a wrapping Row.
                # Flutter receives unbounded width constraints in that combination,
                # which can display a large grey rendering-error widget on Windows.
                ft.Text('Список модов', size=D.SECTION_SIZE, weight=ft.FontWeight.W_600),
                ft.Text('Сохранённые моды. Загрузка из открытых вкладок запускается на Главной.',
                        size=12, color=D.SUBTLE),
                ft.Divider(height=1, color=D.BORDER),
                list_area,
            ], spacing=14),
        ),
    ], scroll=ft.ScrollMode.AUTO, expand=True, spacing=14)

MONTHS = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа',
          'сентября', 'октября', 'ноября', 'декабря')
MUTED = D.SUBTLE
ACCENT = D.ACCENT
GOOD = D.GOOD
WARN = D.WARN
BAD = D.BAD
SURFACE = D.SURFACE
JOB_STATES = {'queued': ('В очереди', ACCENT), 'downloading': ('Скачивается', ACCENT), 'finished': ('Готово', GOOD),
              'failed': ('Ошибка', BAD), 'cancelled': ('Отменено', MUTED), 'interrupted': ('Прервано', WARN)}
RETRYABLE_STATES = ('failed', 'cancelled', 'interrupted')
ACTIVE_STATES = ('queued', 'downloading')


def plural(count, one, few, many):
    tens, units = count % 100, count % 10
    word = many if 11 <= tens <= 14 else one if units == 1 else few if 2 <= units <= 4 else many
    return f'{count} {word}'


def size_text(size):
    if size < 1024 ** 2:
        return f'{max(1, round(size / 1024)) if size else 0} КБ'
    if size < 1024 ** 3:
        return f'{size / 1024 ** 2:.1f} МБ'.replace('.', ',')
    return f'{size / 1024 ** 3:.2f} ГБ'.replace('.', ',')


def session_title(when, now):
    clock = when.strftime('%H:%M')
    days = (now.date() - when.date()).days
    if days == 0:
        return f'Сегодня, {clock}'
    if days == 1:
        return f'Вчера, {clock}'
    return f'{when.day} {MONTHS[when.month - 1]} {when.year}, {clock}'


# ------------------------------------------------------------------ small building blocks
def chip(text, color=MUTED, *, on_click=None, tooltip=None, icon=None):
    """A short remark that does not take a line of its own, and opens more when it can."""
    parts = [ft.Icon(icon, size=14, color=color)] if icon else []
    parts.append(ft.Text(text, size=12, color=color, no_wrap=True))
    content=ft.Row(parts, spacing=4, tight=True)
    if on_click is not None:
        style=D.disclosure_style()
        style.padding=ft.Padding.symmetric(horizontal=8,vertical=3)
        style.visual_density=ft.VisualDensity.COMPACT
        return ft.Button(content=content,style=style,bgcolor=D.FIELD,elevation=0,
                         tooltip=tooltip,on_click=on_click,data='requirement_toggle')
    return ft.Container(content=content,border_radius=D.RADIUS,
                        padding=ft.Padding.symmetric(horizontal=8,vertical=3),bgcolor=D.FIELD,tooltip=tooltip)


def notice(text_control, *actions, color=D.WARNING_SURFACE, edge=D.WARNING_BORDER, icon=ft.Icons.WARNING_AMBER_ROUNDED, icon_color=D.WARN, visible=True):
    """A warning or a hint. It offers things, and everything goes on if nobody answers it."""
    body = [ft.Row([ft.Icon(icon, color=icon_color, size=20), ft.Container(expand=True, content=text_control)],
                   spacing=10, vertical_alignment=ft.CrossAxisAlignment.START)]
    if actions:
        body.append(ft.Row(list(actions), spacing=8, wrap=True))
    return ft.Container(visible=visible, bgcolor=color, border_radius=D.RADIUS, padding=12, border=ft.Border.all(1, edge),
                        content=ft.Column(body, spacing=8))


def section(title, controls, *, opened, refresh, icon=None, hint=''):
    """A part of a long screen that can be folded away; what is rarely needed starts folded."""
    arrow = ft.Icon(ft.Icons.EXPAND_MORE if opened else ft.Icons.CHEVRON_RIGHT, color=ACCENT, size=22)
    body = ft.Column(controls, spacing=12, visible=opened)

    def toggle(e=None):
        body.visible = not body.visible
        arrow.icon = ft.Icons.EXPAND_MORE if body.visible else ft.Icons.CHEVRON_RIGHT
        disclosure.expanded = body.visible
        refresh()

    heading = [ft.Text(title, size=D.SECTION_SIZE, weight=ft.FontWeight.W_600)]
    if hint:
        heading.append(ft.Text(hint, size=12, color=MUTED))
    header = ft.Button(on_click=toggle, tooltip=hint or title, data='section_toggle',
                       style=D.disclosure_style(), bgcolor=SURFACE, elevation=0,
                       content=ft.Row([arrow, *([ft.Icon(icon, color=ACCENT, size=20)] if icon else []),
                                       ft.Column(heading, spacing=0, expand=True)],
                                      spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER))
    # Keep one native activation target; annotate its disclosure state without
    # introducing a second click handler or keyboard stop.
    disclosure = ft.Semantics(content=header, expanded=opened)
    return ft.Container(bgcolor=SURFACE, border_radius=D.RADIUS, padding=12,
                        content=ft.Column([disclosure, body], spacing=10))


# ------------------------------------------------------------------ requirements of a mod
_NEED_STATES = {MISSING: ('Нет у вас', WARN, ft.Icons.ERROR_OUTLINE), LISTED: ('В этом списке', GOOD, ft.Icons.CHECK_CIRCLE_OUTLINE),
                DOWNLOADED: ('Уже скачан', GOOD, ft.Icons.CHECK_CIRCLE_OUTLINE), INSTALLED: ('Есть в {}', GOOD, ft.Icons.CHECK_CIRCLE_OUTLINE),
                ELSEWHERE: ('Вне Nexus: проверьте сами', MUTED, ft.Icons.OPEN_IN_NEW), GAME_DLC: ('Дополнение игры', MUTED, ft.Icons.INFO_OUTLINE)}


def requirement_chip(needs, on_click):
    """How things stand in one glance. A mod without requirements shows nothing at all."""
    if not needs:
        return None
    missing = [need for need in needs if need.state == MISSING]
    required = [need for need in missing if not need.optional]
    outside = sum(need.state == ELSEWHERE for need in needs)
    if required:
        return chip(f'Не хватает: {len(required)}', WARN, on_click=on_click, icon=ft.Icons.WARNING_AMBER_ROUNDED, tooltip='Показать требования мода')
    if missing:
        return chip(f'По желанию: {len(missing)}', MUTED, on_click=on_click, tooltip='Показать требования мода')
    if outside:
        return chip(f'Вне Nexus: {outside}', MUTED, on_click=on_click, tooltip='Показать требования мода')
    return chip('Требования есть', GOOD, on_click=on_click, icon=ft.Icons.CHECK, tooltip='Показать требования мода')


def requirement_panel(needs, *, on_add, on_page):
    rows = []
    for need in needs:
        label, color, icon = _NEED_STATES[need.state]
        lines = [ft.Text(need.name, size=13, color=D.TEXT, max_lines=2)]
        if need.note:
            lines.append(ft.Text(need.note, size=11, color=MUTED, max_lines=3, overflow=ft.TextOverflow.ELLIPSIS, tooltip=need.note))
        actions = [ft.Text(label.format(need.where) if need.state == INSTALLED else label, size=12, color=color)]
        if need.state == MISSING and need.mod_id and need.game:
            actions.append(ft.TextButton('Добавить', icon=ft.Icons.ADD, on_click=lambda e, chosen=need: on_add(chosen)))
        if need.page:
            actions.append(ft.IconButton(ft.Icons.OPEN_IN_NEW, icon_size=16, icon_color=ACCENT, tooltip='Открыть страницу',
                                         visual_density=ft.VisualDensity.COMPACT,
                                         on_click=lambda e, page=need.page: on_page(page)))
        rows.append(ft.Container(bgcolor=D.SURFACE, border_radius=D.RADIUS, padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                                 content=ft.Row([ft.Icon(icon, size=16, color=color),
                                                 ft.Column(lines, spacing=1, expand=True), *actions],
                                                spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)))
    rows.append(ft.Text('Список пишет автор мода, а что из него нужно именно вам, решаете вы. Скачать можно и без этого.', size=11, color=MUTED))
    return ft.Column(rows, spacing=4)


# ------------------------------------------------------------------ downloads
def _confirmation(text, on_confirm, on_cancel):
    return D.confirmation_panel(text,
        ft.TextButton('Удалить', icon=ft.Icons.DELETE_OUTLINE, on_click=lambda e: on_confirm(),
                      style=ft.ButtonStyle(color=D.BAD)),
        ft.TextButton('Оставить', on_click=lambda e: on_cancel()))


def _archive_row(archive, on_reveal, *, pending=None, on_delete=None, on_confirm=None, on_cancel=None, integrity=None, on_verify=None, selected=False, on_select=None, origin=None):
    name = archive.path.name
    lines = [ft.Text(archive.title or name, size=13, color=D.TEXT, max_lines=1,
                     overflow=ft.TextOverflow.ELLIPSIS, tooltip=name)]
    if archive.title:
        lines.append(ft.Text(name, size=11, color=MUTED, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS))
    if getattr(archive,'origin','')=='local':
        lines.append(ft.Text('Локальный архив · без Nexus ID',size=11,color=MUTED))
        if archive.game:lines.append(ft.Text(archive.game,size=11,color=MUTED))
    if integrity is not None:
        labels={'verified':'Целостность проверена','failed':'Проверка не пройдена','changed':'Архив изменился',
                'unchecked':'Архив не проверен','unsupported':'Формат не проверяется','plain':'Обычный файл',
                'unavailable':'Журнал проверки недоступен','checking':'Проверяется архив'}
        lines.append(ft.Text(labels[integrity.state],size=11,color=D.GOOD if integrity.state=='verified' else MUTED if integrity.state=='plain' else D.WARN,
                             tooltip=('SHA-256: '+integrity.sha256) if integrity.sha256 else None))
        if integrity.reason:
            lines.append(ft.Text(archive_message(integrity.reason),size=11,color=D.WARN,selectable=True))
    if origin is not None:
        lines.append(ft.Text(origin,size=11,color=MUTED,max_lines=1,overflow=ft.TextOverflow.ELLIPSIS,tooltip=origin))
    actions = [ft.IconButton(ft.Icons.FIND_IN_PAGE_OUTLINED, icon_size=18, icon_color=ACCENT, tooltip='Показать файл в папке',
                             visual_density=ft.VisualDensity.COMPACT,
                             on_click=lambda e, path=archive.path: on_reveal(path))]
    if on_verify and integrity and integrity.state not in ('plain','unsupported','checking'):
        actions.append(ft.IconButton(ft.Icons.SHIELD_OUTLINED,icon_size=18,icon_color=ACCENT,tooltip='Повторно проверить архив',
                                     on_click=lambda e,path=archive.path:on_verify(path)))
    if on_delete:
        actions.append(ft.IconButton(ft.Icons.DELETE_OUTLINE, icon_size=18, icon_color=MUTED, tooltip='Удалить файл',
                                     visual_density=ft.VisualDensity.COMPACT,
                                     on_click=lambda e, path=archive.path: on_delete(path)))
    identity=f'{name} · {archive.path.parent.name}'
    select_box=[ft.Semantics(label=identity,content=ft.Checkbox(value=selected,tooltip='Выбрать для проверки',
                            on_change=lambda e,p=archive.path:on_select(p,e.control.value)))] if on_select else []
    reveal=ft.Button(content=ft.Column(lines,spacing=0),expand=True,elevation=0,bgcolor=SURFACE,
                     style=D.disclosure_style(),tooltip='Показать файл в папке',
                     on_click=lambda e,path=archive.path:on_reveal(path))
    row = ft.Row([*select_box,reveal,
                  ft.Text(size_text(archive.size), size=12, color=MUTED), *actions],
                 spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
    content = ft.Column([row, _confirmation('Удалить этот файл? Ctrl+Z вернёт его до закрытия программы. После закрытия удаление окончательное. Копии в MO2 и Vortex останутся.', on_confirm, on_cancel)], spacing=2) \
        if pending == archive.path else row
    panel=ft.Container(padding=ft.Padding.only(left=44, right=12, top=2, bottom=2), content=content)
    # Never cache a confirmation panel. Selection alone is not part of the key.
    if pending!=archive.path:
        panel.data=('library_file',archive.path,archive.title,archive.size,getattr(archive,'origin',''),archive.game,
                    integrity.state if integrity else None,integrity.sha256 if integrity else None,
                    origin,bool(on_select),bool(on_delete),bool(on_verify),integrity.reason if integrity else None)
    return panel


def session_card(session, *, opened, now, on_toggle, on_open_folder, on_reveal, pending=None, on_delete=None, on_confirm=None, on_cancel=None, integrity=None, on_verify=None, selectable=None, selected=(), on_select=None, allow_session_delete=True, origin=None,total_files=None):
    """One download run: the header says when and how much, the files fold away."""
    summary = f"{plural(len(session.archives), 'файл', 'файла', 'файлов')} · {size_text(session.size)}"
    if total_files is not None and total_files!=len(session.archives):
        summary='В представлении: {} из {} · {}'.format(len(session.archives),total_files,size_text(session.size))
    actions = [ft.IconButton(ft.Icons.FOLDER_OPEN, icon_size=20, icon_color=ACCENT, tooltip='Открыть папку сессии',
                             on_click=lambda e, folder=session.folder: on_open_folder(folder))]
    if on_delete and allow_session_delete:
        actions.append(ft.IconButton(ft.Icons.DELETE_OUTLINE, icon_size=20, icon_color=MUTED, tooltip='Удалить сессию',
                                     on_click=lambda e, folder=session.folder: on_delete(folder)))
    # Disclosure and file-management actions are separate native targets.
    toggle = ft.Button(
        data='session_toggle',on_click=lambda e,name=session.folder.name:on_toggle(name),
        style=D.disclosure_style(),bgcolor=SURFACE,elevation=0,
        content=ft.Row([
            ft.Icon(ft.Icons.EXPAND_MORE if opened else ft.Icons.CHEVRON_RIGHT,color=ACCENT,size=22),
            ft.Column([ft.Text(session_title(session.when,now),size=14,weight=ft.FontWeight.W_600),
                       ft.Text(summary,size=12,color=MUTED)],spacing=0,expand=True),
        ],spacing=10,vertical_alignment=ft.CrossAxisAlignment.CENTER))
    header=ft.Container(padding=ft.Padding.symmetric(horizontal=8,vertical=4),
        content=ft.Row([ft.Semantics(content=toggle,expanded=opened,expand=True),*actions],
                       spacing=6,vertical_alignment=ft.CrossAxisAlignment.CENTER))
    rows = [_confirmation(f'Удалить всю сессию: {summary}? Ctrl+Z вернёт её до закрытия программы. После закрытия удаление окончательное. Копии в MO2 и Vortex останутся.', on_confirm, on_cancel)] if pending == session.folder and allow_session_delete else []
    if opened:
        rows += [_archive_row(archive, on_reveal, pending=pending, on_delete=on_delete, on_confirm=on_confirm, on_cancel=on_cancel, integrity=integrity(archive.path) if integrity else None, on_verify=on_verify,
                              selected=archive.path in selected,on_select=on_select if selectable and selectable(archive.path) else None,
                              origin=origin(archive) if origin else None)
                 for archive in session.archives]
    return ft.Container(bgcolor=SURFACE, border_radius=D.RADIUS,
                        padding=ft.Padding.only(bottom=6 if rows else 0),
                        content=ft.Column([header, *rows], spacing=0))


def library_group_card(title, rows, *, opened, on_toggle, on_reveal, pending=None, on_delete=None,
                       on_confirm=None,on_cancel=None,on_verify=None,selected=(),on_select=None,origin=None):
    # Synthetic groups never expose deletion of a session or game directory.
    heading=ft.Row([
        *([ft.Icon(ft.Icons.EXPAND_MORE if opened else ft.Icons.CHEVRON_RIGHT,color=ACCENT)] if on_toggle else []),
        ft.Text(title,weight=ft.FontWeight.W_600,expand=True),
        ft.Text(str(len(rows)),color=MUTED,size=12)])
    if on_toggle:
        button=ft.Button(data='library_group_toggle',content=heading,on_click=lambda e:on_toggle(),
                         style=D.disclosure_style(),bgcolor=SURFACE,elevation=0)
        header=ft.Semantics(content=button,expanded=opened)
    else:
        header=ft.Container(content=heading,padding=10)
    controls=[header]
    if opened:
        controls.extend(_archive_row(r.archive,on_reveal,pending=pending,on_delete=on_delete,on_confirm=on_confirm,
                        on_cancel=on_cancel,integrity=r.integrity,on_verify=on_verify,selected=r.path in selected,
                        on_select=on_select if r.selectable else None,origin=origin(r) if origin else None) for r in rows)
    return ft.Container(bgcolor=SURFACE,border_radius=D.RADIUS,content=ft.Column(controls,spacing=2))


def reuse_library_card(previous, fresh):
    """Retain the mounted disclosure and its ancestors for a still-visible group.

    Retain unchanged passive file rows and native focus targets, but
    refresh all action callbacks. Confirmations are always built anew.
    """
    if previous is None:return fresh
    old_header=previous.content.controls[0]
    new_header=fresh.content.controls[0]
    if isinstance(new_header,ft.Semantics):
        old_sem,new_sem=old_header,new_header
    elif isinstance(new_header,ft.Container) and isinstance(new_header.content,ft.Row) and isinstance(new_header.content.controls[0],ft.Semantics):
        old_sem,new_sem=old_header.content.controls[0],new_header.content.controls[0]
        old_header.content.controls[:]=[old_sem,*new_header.content.controls[1:]]
    else:
        old_sem=new_sem=None
        old_header=new_header  # Flat grouping has no disclosure.
    if old_sem is not None:
        old_button,new_button=old_sem.content,new_sem.content
        old_button.content=new_button.content
        old_button.on_click=new_button.on_click
        old_sem.expanded=new_sem.expanded
    existing={c.data:c for c in previous.content.controls[1:]
              if isinstance(c.data,tuple) and c.data[:1]==('library_file',)}
    rows=[]
    for row in fresh.content.controls[1:]:
        old=existing.get(row.data) if isinstance(row.data,tuple) else None
        if old is not None:
            for a,b in zip(old.content.controls,row.content.controls):
                if isinstance(a,ft.Semantics):
                    a.content.value=b.content.value
                    a.content.on_change=b.content.on_change
                elif isinstance(a,(ft.Button,ft.IconButton)):
                    a.on_click=b.on_click
            row=old
        rows.append(row)
    previous.padding=fresh.padding
    updated=[old_header,*rows]
    if len(updated)!=len(previous.content.controls) or any(a is not b for a,b in zip(updated,previous.content.controls)):
        previous.content.controls[:]=updated
    return previous


def updates_card(updates, *, on_fetch, on_fetch_all, on_page):
    """Newer versions of what was downloaded. Only an offer, nothing starts by itself."""
    rows = []
    for update in updates:
        details = ' · '.join(part for part in (update.version and f'версия {update.version}', update.size and size_text(update.size)) if part)
        rows.append(ft.Row([
            ft.Column([ft.Text(update.title or f'Мод #{update.mod_id}', size=13, color=D.TEXT, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                       ft.Text(details, size=11, color=MUTED)], spacing=0, expand=True),
            ft.IconButton(ft.Icons.OPEN_IN_NEW, icon_size=16, icon_color=ACCENT, tooltip='Открыть страницу мода',
                          visual_density=ft.VisualDensity.COMPACT,
                          on_click=lambda e, chosen=update: on_page(chosen)),
            ft.TextButton('Скачать', icon=ft.Icons.DOWNLOAD, on_click=lambda e, chosen=update: on_fetch(chosen)),
        ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))
    return ft.Container(bgcolor=D.SELECTED, border_radius=D.RADIUS, padding=12, border=ft.Border.all(1, D.SELECTION_BORDER), content=ft.Column([
        ft.Row([ft.Icon(ft.Icons.NEW_RELEASES_OUTLINED, color=ACCENT, size=20),
                ft.Text(f'Вышли новые версии: {len(updates)}', size=14, weight=ft.FontWeight.W_600, expand=True),
                *([ft.TextButton('Скачать все', icon=ft.Icons.DOWNLOAD, on_click=lambda e: on_fetch_all())] if len(updates) > 1 else [])],
               spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        *rows,
    ], spacing=4))


def job_row(job, *, on_retry, on_cancel, archive_path=None, on_reveal=None, on_open_folder=None, show_location=False):
    """One file in the queue or the history. It offers only what can be done with it right now."""
    label, color = JOB_STATES.get(job.state, (job.state, MUTED))
    actions = []
    if job.state in ACTIVE_STATES:
        actions.append(ft.TextButton('Отменить', icon=ft.Icons.CLOSE, on_click=lambda e, jid=job.id: on_cancel(jid)))
    elif job.state in RETRYABLE_STATES:
        actions.append(ft.TextButton('Повторить', icon=ft.Icons.REFRESH, on_click=lambda e, jid=job.id: on_retry(jid)))
    if show_location and job.state == 'finished':
        if archive_path is not None:
            actions.append(ft.TextButton('Показать файл', icon=ft.Icons.FIND_IN_PAGE_OUTLINED,
                                         on_click=lambda e, path=archive_path: on_reveal(path)))
            actions.append(ft.IconButton(ft.Icons.FOLDER_OPEN, tooltip='Открыть папку файла',
                                         on_click=lambda e, path=archive_path: on_open_folder(path.parent)))
        else:
            label, color = 'Файла больше нет на диске', MUTED
    fraction=D.transfer_fraction(job.progress,job.total)
    if job.state in ACTIVE_STATES and job.total:
        amount = f'{size_text(job.progress)} из {size_text(job.total)}'
    elif job.state=='downloading':
        amount = '{} · Размер неизвестен'.format(size_text(job.progress))
    else:
        amount = size_text(job.total or job.progress) if (job.total or job.progress) else ''
    name=job.filename or f'Файл #{job.file_id}'
    lines=[ft.Text(name,size=D.BODY_SIZE,color=D.TEXT,max_lines=2,
                   overflow=ft.TextOverflow.ELLIPSIS,tooltip=name),
           ft.Row([ft.Text(label,size=D.CAPTION_SIZE,color=color),
                   *([ft.Text(amount,size=D.CAPTION_SIZE,color=MUTED)] if amount else []),
                   *([ft.Text(f'{int(fraction*100)}%',size=D.CAPTION_SIZE,color=ACCENT)]
                     if job.state=='downloading' and fraction is not None else []),
                   *actions],wrap=True,spacing=D.GAP,run_spacing=4)]
    if job.state=='downloading':
        lines.append(ft.ProgressBar(value=fraction,color=D.ACCENT,bgcolor=D.FIELD))
    if job.error:
        lines.append(ft.Text(job.error[:200],size=D.CAPTION_SIZE,color=BAD,max_lines=2,
                             overflow=ft.TextOverflow.ELLIPSIS,tooltip=job.error[:650]))

    return ft.Container(data={'kind':'download_job','id':job.id},bgcolor=SURFACE, border_radius=D.RADIUS,
                        padding=ft.Padding.symmetric(horizontal=12, vertical=6),content=ft.Column(lines, spacing=4))


def downloads_view(*, nxm_field, import_nxm, next_free, free_count, archive_field, check_archive, unpack_archive, archive_result, summary, now_area, updates_area, library, history_button, history_area, refresh_library, open_library, check_updates, refresh, integrity_panel=None, library_filter_panel=None, open_pace_settings=None,local_import_panel=None):
    # What most people came for goes first; the rarely needed tools stay folded.
    advanced = ft.Column(visible=False, spacing=14, controls=[
        ft.Container(padding=14, bgcolor=SURFACE, border_radius=D.RADIUS,
                     content=ft.Column([ft.Text('Ссылка NXM', weight=ft.FontWeight.BOLD), nxm_field,
                         ft.Row([ft.Button('Добавить NXM в очередь', icon=ft.Icons.ADD, on_click=import_nxm)])])),
        ft.Container(padding=14, bgcolor=SURFACE, border_radius=D.RADIUS,
            content=ft.Column([ft.Text('Ручной режим · ожидающие файлы', weight=ft.FontWeight.BOLD),
                ft.Text('Нужен, только если скачивание через браузер выключено: подтвердите файл на сайте, программа заберёт архив из папки загрузок или ссылку NXM.', color=D.MUTED, size=12),
                free_count,
                ft.Button('Открыть следующий файл на Nexus', icon=ft.Icons.OPEN_IN_BROWSER, on_click=next_free)])),
        ft.Container(padding=14, bgcolor=SURFACE, border_radius=D.RADIUS,
            content=ft.Column([
                ft.Text('Проверка и подготовка ZIP / 7z / RAR', weight=ft.FontWeight.BOLD),
                ft.Text('Архив распаковывается только во временную staging-папку; установка в игру не выполняется.', color=D.MUTED, size=12),
                archive_field,
                ft.Row([ft.Button('Проверить архив', on_click=check_archive),
                        ft.Button('Подготовить архив', on_click=unpack_archive)], wrap=True),
                archive_result])),
    ])

    def toggle_advanced(e=None):
        advanced.visible = not advanced.visible
        advanced_toggle.content = 'Скрыть инструменты загрузок' if advanced.visible else 'Инструменты загрузок'
        advanced_toggle.icon = ft.Icons.EXPAND_LESS if advanced.visible else ft.Icons.EXPAND_MORE
        refresh()

    advanced_toggle = ft.TextButton('Инструменты загрузок', icon=ft.Icons.EXPAND_MORE,
                                     tooltip='Дополнительно: ссылка NXM, ручной режим, проверка архива', on_click=toggle_advanced)
    return ft.Column([
        ft.Text('Загрузки', size=D.TITLE_SIZE, weight=ft.FontWeight.BOLD),
        now_area,
        ft.Row([
            ft.Button('Проверить обновления', icon=ft.Icons.NEW_RELEASES_OUTLINED, on_click=check_updates),
            ft.Button('Открыть все папки', icon=ft.Icons.FOLDER_OPEN, on_click=open_library),
            ft.IconButton(ft.Icons.REFRESH, icon_color=ACCENT, tooltip='Обновить список', on_click=refresh_library),
            *([ft.TextButton('Темп скачивания', icon=ft.Icons.SPEED, on_click=open_pace_settings)] if open_pace_settings else []),
        ], wrap=True, spacing=D.GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ft.Row([history_button, advanced_toggle], wrap=True, spacing=D.GAP),
        history_area,
        advanced,
        updates_area,
        ft.Column([ft.Text('Библиотека файлов', size=D.SECTION_SIZE, weight=ft.FontWeight.W_600), summary], spacing=2),
        *([local_import_panel] if local_import_panel is not None else []),
        *([integrity_panel] if integrity_panel is not None else []),
        *([library_filter_panel] if library_filter_panel is not None else []),
        ft.Text('Нажмите название скачанного файла, чтобы показать его в папке. История сохраняет сведения об удалённых файлах.', size=12, color=MUTED),
        library,
    ], expand=True, spacing=10, scroll=ft.ScrollMode.AUTO)


def nexus_account_section(*, key, remember_key, check_key, open_api_help, refresh, opened=False):
    return section('Nexus Mods', [
            ft.Text('Личный API-ключ предназначен для личного использования или тестирования. Для публичного приложения требуется регистрация в Nexus Mods.', size=12, color=D.MUTED),
            ft.Text('Аккаунт Nexus Mods общий для всех игровых профилей. Переключение профиля не меняет API-ключ.',size=D.CAPTION_SIZE,color=D.MUTED),
            ft.TextButton('Открыть Nexus Mods → API Keys', on_click=open_api_help),
            ft.Row([key, ft.Button('Проверить аккаунт', on_click=check_key)]),
            remember_key,
            ft.Text('Внимание: сохранённый API-ключ и токен подключения хранятся без шифрования. Не передавайте папку data другим людям.', size=12, color=D.WARN),
            ft.Text(PREMIUM_WARNING, size=12, color=D.WARN),
        ], opened=opened, refresh=refresh, icon=ft.Icons.KEY_ROUNDED, hint='Аккаунт и API-ключ')


def settings_view(*, general, auto_free_opt, pace_choice, download_slots, pace_custom, pace_hint, pace_warning, browser_download_folder, open_browser_setup, enable_nxm, destination_panel, destination_mode, mo2_ini_note, folder, destination_hint, find_managers, detected_managers, validate_destination, store_config, pack_path, pack_save, pack_load, manual_install, refresh, focus=None, locations=(), maintenance_groups=()):
    """Everything in one place and one scroll. What most people never need starts folded."""
    destination_section = section('Куда устанавливать', [
        ft.Button('Обнаружить MO2 / Vortex', icon=ft.Icons.SEARCH, on_click=find_managers),
        detected_managers,
        destination_panel,
        ft.Divider(color=D.BORDER), ft.Text('Копия архивов в другую папку', weight=ft.FontWeight.BOLD),
        destination_mode, mo2_ini_note, folder, destination_hint,
        ft.Row([ft.Button('Проверить путь', on_click=validate_destination), ft.Button('Сохранить настройки', on_click=store_config)], wrap=True)],
        opened=focus=='destination', refresh=refresh, icon=ft.Icons.FOLDER_COPY_OUTLINED,
        hint='Mod Organizer 2, Vortex и папка игры')
    pace_section = section('Очередь и темп загрузок', [
        ft.Text('Интервал задаёт время между стартами, а не между завершениями. Длинная пауза и дневной предел относятся к запросам через браузер.', size=D.CAPTION_SIZE, color=D.MUTED),
        download_slots,
        ft.Text('Введите своё число от 1 до {} и примените лимит. Учитываются передачи приложения и один автоматический браузерный запрос. При уменьшении лимита текущие передачи завершатся, новые будут ждать. Большие значения повышают нагрузку на компьютер и сеть. Ручные загрузки вне приложения не учитываются.'.format(MAX_DOWNLOAD_SLOTS),size=D.CAPTION_SIZE,color=D.MUTED),
        pace_choice, pace_custom, pace_hint, pace_warning,
    ], opened=True, refresh=refresh, icon=ft.Icons.SPEED, hint='Интервалы запуска, параллельные передачи и паузы')
    locations_section = section('Расположение файлов', list(locations), opened=focus=='locations', refresh=refresh,
                                icon=ft.Icons.FOLDER_OPEN_OUTLINED, hint='Папки приложения и места скачивания')
    manual_section = section('Ручная установка', manual_install, opened=focus=='manual', refresh=refresh,
                             icon=ft.Icons.BUILD_OUTLINED, hint='Установка из распакованной папки и откат своих установок')
    extra_sections=[(name,section(title,controls,opened=focus==name,refresh=refresh,icon=icon,hint=hint))
                    for name,title,controls,icon,hint in maintenance_groups]
    return ft.Column([
        ft.Text('Настройки', size=D.TITLE_SIZE, weight=ft.FontWeight.BOLD),
        ft.Text('Сохраняются сами, в папке data/config программы.', color=MUTED, size=13),
        *([destination_section] if focus=='destination' else [manual_section] if focus=='manual' else [locations_section] if focus=='locations' else []),
        *[panel for name,panel in extra_sections if focus==name],
        *([pace_section] if focus=='pace' else []),
        section('Общее', general, opened=focus!='pace', refresh=refresh, icon=ft.Icons.TUNE_ROUNDED,
                hint='Язык, уведомления и что программа делает сама'),
        *([pace_section] if focus!='pace' else []),
        section('Скачивание через браузер', [
            auto_free_opt,
            ft.Text(PREMIUM_WARNING, size=D.CAPTION_SIZE, color=D.WARN),
            ft.Text('Автоматические действия на сайте выключены по умолчанию. Включайте их только при наличии разрешения Nexus Mods. Медленный темп не делает автоматизацию разрешённой. Нарушение правил может привести к блокировке аккаунта.', size=12, color=D.WARN),
            ft.Text('Если Nexus попросит войти или пройти проверку (CAPTCHA), программа предупредит и подождёт: '
                    'это делает человек в окне браузера.', size=12, color=D.MUTED),
            ft.Text('Если Nexus скачивает файл обычной загрузкой браузера, программа автоматически заберёт его из Downloads. При нестандартной папке укажите её здесь.', size=12, color=D.MUTED),
            browser_download_folder,
            ft.Text('Расширение 1.0.2 и новее автоматически перезагружается из обновлённой папки программы после завершения браузерной очереди. Для старой версии потребуется однократная перезагрузка.',size=D.CAPTION_SIZE,color=D.MUTED),
            ft.Button('Подключить браузер (инструкция)', icon=ft.Icons.EXTENSION, on_click=open_browser_setup),
        ], opened=focus!='pace', refresh=refresh, icon=ft.Icons.PUBLIC, hint='Расширение, разрешения и папка загрузок'),
        *([destination_section] if focus!='destination' else []),
        *([locations_section] if focus!='locations' else []),
        section('Дополнительно', [
            ft.Text('Список модов в файле', weight=ft.FontWeight.BOLD),
            pack_path, ft.Row([ft.Button('Сохранить сборку JSON', on_click=pack_save),
                               ft.Button('Загрузить сборку JSON', on_click=pack_load)], wrap=True),
            ft.Divider(color=D.BORDER),
            ft.Text('Ссылки Mod Manager Download', weight=ft.FontWeight.BOLD),
            ft.Text('Необязательно: обработчик nxm:// нужен только для ручной кнопки Mod Manager Download на сайте. Такие ссылки будут приходить в программу, а не в Vortex или MO2. Это единственная запись программы в Windows: после переноса папки нажмите кнопку ещё раз.', size=12, color=D.MUTED),
            ft.Button('Подключить Mod Manager Download к Windows', icon=ft.Icons.LINK, on_click=enable_nxm),

        ], opened=False, refresh=refresh, icon=ft.Icons.SETTINGS_SUGGEST_OUTLINED, hint='Редко нужные настройки'),
        *[panel for name,panel in extra_sections if focus!=name],
        *([manual_section] if focus!='manual' else []),
    ], expand=True, scroll=ft.ScrollMode.AUTO, spacing=12)
