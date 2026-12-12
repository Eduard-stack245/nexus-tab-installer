"""Structured, bounded, credential-safe diagnostics for the local download process.

Only allowlisted short event codes and scalar metadata are written. Never accept
full URLs, page titles, cookies, authentication tokens, NXM links or filenames.
"""
from __future__ import annotations
import hashlib
import os
import tempfile
import json
import re
import threading
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from nexus_tab_installer.core.archive_diagnostics import REASONS as ARCHIVE_REASONS, archive_message, archive_advice

CODE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
# Strict codes: a compromised page/extension cannot inject arbitrary strings
# (including secrets) into logs. All text metadata is likewise enumerated.
EVENTS = set('''app.started app.export_requested server.started server.start_failed
server.request server.auto_result server.job_claimed server.response batch.started batch.stopped
batch.paused batch.cooldown ui.rate_limited ui.mods_restored
job.leased job.lease_expired job.progress job.completed job.external_ack
ui.scan_clicked ui.scan_results ui.download_clicked ui.download_preparing
ui.free_queue_created ui.heartbeat ui.browser_sync_received ui.auto_update
ui.download_job_updated ui.extension_scan_timeout ui.extension_scanned
ui.windows_scanned ui.file_catalog_failed ui.file_catalog_received
ui.nxm_import_failed ui.nxm_import_accepted ui.download_job_terminal
ui.archive_delivery_result ui.nexus_account_verified
ui.transfer_started ui.transfer_link_acquired ui.transfer_finished
ui.browser_archive_detected server.snapshot_received
ui.auto_handoff ui.auto_failed ui.auto_retry ui.auto_paused ui.direct_link_rejected
ui.archive_reused ui.browser_file_imported library.migrated
ui.log_opened ui.log_exported ui.log_refresh ui.action ui.operation_error
app.exception app.thread_exception ui.navigation ui.configuration_required ui.user_error ui.user_warning ui.user_success
ui.rollback_requested ui.rollback_completed ui.rollback_failed ui.manager_action ui.manager_failed
ui.bookmark_open_requested ui.bookmark_open_unavailable ui.bookmark_opened ui.bookmark_open_failed server.browser_action_claimed server.browser_action_result
ui.recovery_requested ui.recovery_completed ui.recovery_failed'''.split())
EXT_EVENTS = set('''snapshot.started job.received window.create_requested window.created
window.tab_ready content.command_delivered content.command_failed
content.result_received server.result_rejected server.result_accepted
content.ready_received content.ready_early job.poll_failed
page.job_started page.stage page.challenge_detected page.login_required
page.adblock_offer_blocked page.adblock_offer_closed page.nxm_link_found
page.slow_button_found page.slow_button_clicked page.manager_button_found
page.manager_button_clicked page.no_actionable_button page.deadline_exceeded
page.command_received page.assignment_requested page.assignment_received
snapshot.finished snapshot.failed pairing.started pairing.approved helper.poll_ok helper.poll_failed
trace.delivered trace.buffered trace.delivery_failed
page.assignment_not_for_tab page.assignment_timeout page.attention page.control_scan page.cancel_received
page.login_required page.button_clicked page.modal_confirmed page.countdown page.no_button
page.site_error page.site_refused page.resolved_file page.navigate page.focus_requested page.resume_cancelled page.manual_link
page.premium_start tab.created window.reused window.closed job.timeout job.failed job.cancelled
job.retry_tab download.intercepted download.handoff download.browser_started
download.browser_complete download.browser_failed download.ignored'''.split())
EVENTS.update('extension.' + e for e in EXT_EVENTS)
ENUMS = {
 'step':set('page file manager slow link scan select target settings import cancel session download export '
            'opening resolve resolved clicked modal countdown login verify heartbeat start profiles downloads logs '
            'destination_settings manage_installations download_panel source_mode workspace_list remove_mod '
            'collections collection_save collection_update collection_load bookmark_picker bookmark_import '
            'links json_save json_load instructions help file_reveal folder_open mod_page delete history '
            'mo2_disable mo2_enable vortex_open rollback retry notification undo redo history_travel locations storage_scan archive_delete archive_verify manager_bridge_prepare manager_bridge_list manager_bridge_enable manager_bridge_disable manager_bridge_remove manager_bridge_install manager_bridge_deploy manager_bridge_reset manager_bridge_install_plugin manager_bridge_replay_enable manager_bridge_replay_disable manager_bridge_analyze manager_bridge_preflight'.split()),
 'state':set('pending leased confirmed attention cancelled unknown finished failed interrupted hidden shown'.split()),
 'result':set('confirmed attention accepted rejected pending cancelled failed retry'.split()),
 'stage':set('active waiting progress attention nxm url file failed'.split()),
 'status':set('ok failed pending timeout'.split()),
 'browser':set('edge chrome opera-gx firefox'.split()),
 'method':{'post'},
 'endpoint':set('pair.request auto.complete snapshot diagnostics.event auto.next auto.status pair.status health'.split()),
 'reason':set('port_unavailable nxm attention content_script_unavailable network_or_server needs_user unknown '
              'timeout no_button site_error tab_closed lease_expired page_error transfer_failed navigation '
              'login_required verification file_unavailable content_restricted mismatch premium_only cancelled '
              'url file retry failed paused app browser not_https html referrer no_click '
              'rate_limited blocked no_site_access site_failures cooldown ask_where_to_save manager_cancelled manager_profile_changed manager_dependency manager_other_profile manager_game_running manager_activity_busy manager_archive_changed manager_expired manager_error manager_partial'.split()),
 'area':set('ui server network queue scanner browser install export startup eventloop thread unknown'.split()),
 'error_type':set('exception valueerror typeerror keyerror attributeerror indexerror oserror permissionerror filenotfounderror timeouterror connectionerror runtimeerror nexuserro r'.replace('nexuserro r','nexuserror').split()),
 'ack':set('yes no pending'.split()),
}

ENUMS['reason'].update(ARCHIVE_REASONS)
ENUMS['step'].update(('archive_auto_verify','manager_bridge_install_checked','manager_bridge_install_checked_v2','manager_bridge_install_checked_v3','manager_bridge_remove_batch','manager_bridge_remove_batch_v2'))

FIELDS = {
    'job_id', 'mod_id', 'file_id', 'step', 'state', 'result', 'stage',
    'status', 'http_status', 'attempt', 'window_id', 'tab_id', 'count',
    'browser', 'method', 'endpoint', 'reason', 'elapsed_ms', 'selected',
    'source_id', 'profile_count', 'items', 'ack', 'age_ms', 'client_ts', 'body_hint', 'iframe_count', 'area', 'error_type'
}
TEXT = {'step', 'state', 'result', 'stage', 'status', 'browser', 'method',
        'endpoint', 'reason', 'ack', 'area', 'error_type'}
NUMERIC = {'mod_id', 'file_id', 'http_status', 'attempt', 'window_id',
           'tab_id', 'count', 'elapsed_ms', 'selected', 'profile_count', 'items', 'age_ms', 'client_ts', 'body_hint', 'iframe_count'}

def _safe_details(details, *, persisted=False):
    safe = {}
    for k, value in (details or {}).items():
        if k not in FIELDS or isinstance(value, (dict, list, bool)):
            continue
        if k in NUMERIC:
            if type(value) is int and 0 <= value <= (10_000_000_000_000 if k == 'client_ts' else 1_000_000_000):
                safe[k] = value
        elif k == 'source_id':
            if persisted:
                if isinstance(value,str) and re.fullmatch(r'[a-f0-9]{12}',value):safe[k]=value
            elif isinstance(value, str) and len(value) <= 128:
                # Never write the persistent browser installation identifier.
                safe[k] = hashlib.sha256(value.encode()).hexdigest()[:12]
        elif k == 'job_id':
            if isinstance(value, str) and re.fullmatch(r'[a-f0-9]{24}', value):
                safe[k] = value
        elif k in TEXT and isinstance(value, str) and value in ENUMS[k]:
            safe[k] = value
    return safe


def safe_event(event, details=None):
    if not isinstance(event,str) or event not in EVENTS:
        raise ValueError('Invalid diagnostic event')
    return {'ts':datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
            'event':event,'data':_safe_details(details)}


def _stored_record(raw):
    """Treat records read from disk as untrusted, even in our own log."""
    try:
        record=json.loads(raw)
        if not isinstance(record,dict) or not isinstance(record.get('event'),str) or record['event'] not in EVENTS:
            return None
        if not isinstance(record.get('data'),dict):return None
        safe={'event':record['event'],'data':_safe_details(record['data'],persisted=True)}
        stamp=record.get('ts')
        if isinstance(stamp,str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:\+00:00|Z)',stamp):
            try:
                datetime.fromisoformat(stamp)
                safe['ts']=stamp
            except ValueError:pass
        run=record.get('run_id')
        if isinstance(run,str) and re.fullmatch(r'[a-f0-9]{12}',run):safe['run_id']=run
        frames=record.get('frames')
        if record['event'] in ('app.exception','app.thread_exception') and isinstance(frames,list):
            safe['frames']=[{'file':f['file'],'line':f['line']} for f in frames[-8:]
                if isinstance(f,dict) and isinstance(f.get('file'),str)
                and re.fullmatch(r'[A-Za-z0-9_.-]{1,77}\.py',f['file'])
                and type(f.get('line')) is int and 0<=f['line']<=1000000]
        return safe
    except (ValueError,TypeError,RecursionError,UnicodeError):
        return None




# Generated diagnostic records are much smaller than this limit.
_TRACE_BLOCK = 65536
_TRACE_LINE_LIMIT = 65536


def _reverse_lines(stream):
    """Yield newest lines first without reading an entire rotated log.

    Oversized lines are skipped, including those spanning several blocks.
    A final line without a newline can still be a complete JSON record.
    """
    position=stream.seek(0,2)
    carry=b''
    oversized=False
    while position:
        size=min(_TRACE_BLOCK,position)
        position-=size
        stream.seek(position)
        parts=stream.read(size).split(b'\n')
        if len(parts)==1:
            if not oversized:
                if len(parts[0])+len(carry)>_TRACE_LINE_LIMIT:
                    carry=b''
                    oversized=True
                else:
                    carry=parts[0]+carry
            continue
        if not oversized and len(parts[-1])+len(carry)<=_TRACE_LINE_LIMIT:
            yield parts[-1]+carry
        for line in reversed(parts[1:-1]):
            if len(line)<=_TRACE_LINE_LIMIT:yield line
        carry=parts[0]
        oversized=len(carry)>_TRACE_LINE_LIMIT
        if oversized:carry=b''
    if not oversized:yield carry


class TraceLog:
    def __init__(self, directory: Path, max_bytes=8_000_000):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'download-trace.jsonl'
        self._lock = threading.RLock()
        self.max_bytes = max_bytes
        self.run_id = uuid.uuid4().hex[:12]

    def emit(self, event, **details):
        record = safe_event(event, details)
        self._append_record(record)
        return record

    def emit_exception(self, exc, area='unknown', event='app.exception'):
        """Report exception type and *code locations*, never exception text/locals.

        Callers can use this even if the exception message contains API tokens,
        filesystem paths, account identifiers or download URLs.
        """
        kind = type(exc).__name__.lower()
        if kind not in ENUMS['error_type']:
            kind = 'exception'
        if area not in ENUMS['area']:
            area = 'unknown'
        record = safe_event(event, {'area': area, 'error_type': kind})
        frame_list = []
        for frame in traceback.extract_tb(exc.__traceback__)[-8:]:
            file_name = Path(frame.filename).name
            # Only source-file names and line numbers, no absolute paths,
            # traceback source lines, local variables, or error messages.
            if ('nexus_tab_installer' in Path(frame.filename).parts and file_name.endswith('.py')
                    and re.fullmatch(r'[A-Za-z0-9_.-]{1,80}',file_name)):
                frame_list.append({'file': file_name, 'line': max(0, int(frame.lineno))})
        record['frames'] = frame_list
        self._append_record(record)
        return record

    def _append_record(self, record):
        record['run_id'] = self.run_id
        with self._lock:
            if self.path.exists() and self.path.stat().st_size >= self.max_bytes:
                rotated = self.directory / 'download-trace.previous.jsonl'
                self.path.replace(rotated)
            with self.path.open('a', encoding='utf-8') as fp:
                fp.write(json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n')

    def read_recent(self, limit=200):
        """Read the latest valid records in chronological order."""
        limit=max(1,min(int(limit),1000))
        rows=[]
        with self._lock:
            for name in ('download-trace.jsonl','download-trace.previous.jsonl'):
                path=self.directory/name
                try:stream=path.open('rb')
                except FileNotFoundError:continue
                with stream:
                    for line in _reverse_lines(stream):
                        record=_stored_record(line)
                        if record is not None:
                            rows.append(record)
                            if len(rows)>=limit:return list(reversed(rows))
        return list(reversed(rows))

    def export(self):
        """Publish a sanitized diagnostic pack; never copy raw logs into it."""
        destination=self.directory/'diagnostics-for-support.zip'
        self.emit('ui.log_exported')
        temporary=None
        try:
            with self._lock:
                with tempfile.NamedTemporaryFile(dir=self.directory,prefix='.diagnostics-',suffix='.tmp',delete=False) as fp:
                    temporary=Path(fp.name)
                with ZipFile(temporary,'w',ZIP_DEFLATED) as z:
                    for name in ('download-trace.previous.jsonl','download-trace.jsonl'):
                        path=self.directory/name
                        try:stream=path.open('rb')
                        except FileNotFoundError:continue
                        with stream,z.open(name,'w') as member:
                            while raw:=stream.readline(_TRACE_LINE_LIMIT+2):
                                if len(raw.rstrip(b'\r\n'))>_TRACE_LINE_LIMIT:
                                    while raw and not raw.endswith(b'\n'):
                                        raw=stream.readline(_TRACE_LINE_LIMIT+2)
                                    continue
                                record=_stored_record(raw)
                                if record is not None:
                                    member.write((json.dumps(record,ensure_ascii=True,separators=(',',':'))+'\n').encode('ascii'))
                    z.writestr('SUMMARY.txt',self.summary_text())
                    z.writestr('README.txt',
                        'Nexus Tab Installer diagnostics. Allowlisted events and metadata only.\n'
                        'Review this report before sharing. It contains timestamps and numeric identifiers.\n'
                        'Send this ZIP to support after reproducing the issue.\n')
                os.replace(temporary,destination)
        finally:
            if temporary is not None:temporary.unlink(missing_ok=True)
        return destination

    def summary_text(self):
        entries = self.read_recent(1000)
        errors = [e for e in entries if classify_event(e['event']) == 'error']
        steps = [e for e in entries if e['event'] != 'ui.heartbeat']
        latest = steps[-1] if steps else None
        last_stage = diagnose_trace(entries)
        return ('Nexus Tab Installer - diagnostics overview (sanitized)\n'
                f'Events in available log: {len(entries)}\n'
                f'Errors / warnings: {len(errors)}\n'
                f'Last event: {latest["event"] if latest else "none"}\n'
                f'Diagnosis: {last_stage}\n'
                'No API keys, cookies, NXM links, page text or full URLs.\n'
                'An attempt to click is not proof that the website started a download.\n')


# User-visible names. Unknown event codes are still visible, never hidden.
EVENT_LABELS = {
    'app.started': 'Программа запущена',
    'server.started': 'Сервер подключения запущен',
    'server.start_failed': 'Сервер подключения не запустился',
    'ui.scan_clicked': 'Начат поиск модов',
    'ui.scan_results': 'Результаты поиска получены',
    'ui.download_clicked': 'Нажата кнопка скачивания',
    'ui.download_preparing': 'Подготавливаем выбранные файлы',
    'ui.free_queue_created': 'Создана очередь скачивания',
    'batch.started': 'Очередь передана браузеру',
    'job.leased': 'Браузер получил задание',
    'job.progress': 'Новый этап скачивания',
    'job.completed': 'Этап браузера завершён',
    'job.lease_expired': 'Браузер не ответил вовремя',
    'ui.transfer_started': 'Началось скачивание архива',
    'ui.transfer_finished': 'Архив скачан',
    'ui.download_job_terminal': 'Задание завершилось',
    'ui.file_catalog_failed': 'Не удалось получить перечень файлов',
    'app.exception': 'Ошибка приложения',
    'app.thread_exception': 'Ошибка фонового потока',
    'ui.operation_error': 'Операция завершилась ошибкой',
    'extension.window.create_requested': 'Запрошено отдельное окно',
    'extension.window.created': 'Окно браузера открыто',
    'extension.content.command_delivered': 'Команда доставлена странице',
    'extension.page.control_scan': 'Проверка доступных кнопок на странице',
    'extension.page.cancel_received': 'Страница получила команду отмены',
    'extension.content.command_failed': 'Команда не дошла до страницы',
    'extension.page.job_started': 'Страница начала выполнять задание',
    'extension.page.manager_button_found': 'Найдена кнопка менеджера',
    'extension.page.manager_button_clicked': 'Выполнено нажатие кнопки менеджера',
    'extension.page.slow_button_found': 'Найдена кнопка Slow download',
    'extension.page.slow_button_clicked': 'Выполнена попытка нажатия Slow download',
    'extension.page.nxm_link_found': 'Найдена NXM-ссылка',
    'extension.page.no_actionable_button': 'Подходящая кнопка не найдена',
    'extension.page.deadline_exceeded': 'Страница не ответила вовремя',
    'extension.trace.buffered': 'Событие временно сохранено расширением',
    'extension.page.button_clicked': 'Нажата кнопка скачивания на сайте',
    'extension.page.modal_confirmed': 'Выбрана обычная загрузка (Standard download)',
    'extension.page.countdown': 'Сайт ведёт отсчёт перед скачиванием',
    'extension.page.login_required': 'Nexus требует вход в аккаунт',
    'extension.page.no_button': 'Кнопка скачивания не найдена',
    'extension.page.site_error': 'Nexus показал ошибку загрузки',
    'extension.page.resolved_file': 'Определён основной файл мода',
    'extension.download.intercepted': 'Браузер начал скачивание файла',
    'extension.download.handoff': 'Ссылка на файл передана программе',
    'extension.download.browser_started': 'Файл скачивается средствами браузера',
    'extension.download.browser_complete': 'Браузер сохранил файл',
    'extension.download.browser_failed': 'Браузер не смог сохранить файл',
    'extension.job.timeout': 'Сайт не начал скачивание вовремя',
    'ui.auto_handoff': 'Файл получен от браузера',
    'ui.auto_failed': 'Файл не удалось получить',
    'ui.auto_retry': 'Повторная попытка файла',
    'ui.auto_paused': 'Загрузка ждёт действия человека',
    'ui.direct_link_rejected': 'Ссылка CDN отклонена, скачиваем через браузер',
    'ui.archive_reused': 'Архив уже был скачан ранее',
    'library.migrated': 'Старые архивы разложены по папкам сессий',
    'ui.browser_file_imported': 'Файл из браузера перенесён в библиотеку',
    'ui.archive_delivery_result': 'Архив обработан',
    'ui.rate_limited': 'Сервер загрузки просит подождать',
    'ui.mods_restored': 'Восстановлен список незавершённой загрузки',
    'ui.scan_results': 'Получен список модов',
    'ui.extension_scanned': 'Получен список вкладок из браузера',
    'ui.windows_scanned': 'Вкладки найдены средствами Windows',
    'ui.extension_scan_timeout': 'Браузер не ответил на поиск вкладок',
    'ui.file_catalog_received': 'Получен список файлов модов',
    'ui.nexus_account_verified': 'Аккаунт Nexus проверен',
    'ui.log_opened': 'Открыт журнал',
    'ui.log_exported': 'Сохранён отчёт ZIP',
    'ui.log_refresh': 'Журнал обновлён',
    'ui.action': 'Действие в программе',
    'ui.heartbeat': 'Программа работает',
    'ui.auto_update': 'Обновлён ход загрузки',
    'ui.browser_sync_received': 'Браузер прислал список вкладок',
    'ui.browser_archive_detected': 'Найден архив в папке браузера',
    'ui.nxm_import_accepted': 'Принята ссылка NXM',
    'ui.nxm_import_failed': 'Ссылка NXM не принята',
    'ui.transfer_link_acquired': 'Получена ссылка на файл',
    'batch.stopped': 'Очередь завершена',
    'batch.paused': 'Загрузка приостановлена',
    'batch.cooldown': 'Nexus просит подождать: пауза',
    'job.external_ack': 'Файл получен другим способом',
    'server.request': 'Запрос от расширения',
    'server.response': 'Ответ расширению',
    'server.auto_result': 'Результат от расширения',
    'server.job_claimed': 'Расширение взяло задание',
    'server.snapshot_received': 'Получен список вкладок',
    'extension.pairing.started': 'Расширение запрашивает подключение',
    'extension.pairing.approved': 'Браузер подключён',
    'extension.snapshot.started': 'Расширение собирает вкладки',
    'extension.snapshot.finished': 'Расширение передало вкладки',
    'extension.snapshot.failed': 'Расширение не смогло передать вкладки',
    'extension.helper.poll_ok': 'Расширение на связи',
    'extension.helper.poll_failed': 'Расширение потеряло связь с программой',
    'extension.job.received': 'Расширение получило задание',
    'extension.job.failed': 'Расширение сообщило об ошибке файла',
    'extension.job.cancelled': 'Задание отменено',
    'extension.tab.created': 'Открыта вкладка файла',
    'extension.window.reused': 'Использовано уже открытое окно браузера',
    'extension.window.closed': 'Окно браузера закрыто',
    'extension.content.ready_received': 'Страница готова к работе',
    'extension.page.stage': 'Новый этап на странице',
    'extension.page.navigate': 'Переход на страницу файла',
    'extension.page.command_received': 'Страница получила команду',
    'extension.page.assignment_received': 'Страница получила задание',
    'extension.page.challenge_detected': 'Nexus показал проверку (CAPTCHA): её проходит человек',
    'extension.page.site_refused': 'Nexus отказал в доступе или попросил подождать',
    'extension.page.focus_requested': 'Окно браузера выведено вперёд',
    'extension.page.resume_cancelled': 'Отменена старая незавершённая загрузка на сайте',
    'extension.page.manual_link': 'Взята ссылка на файл со страницы сайта',
    'extension.page.premium_start': 'Нажата кнопка Start download (Premium)',
    'extension.page.adblock_offer_closed': 'Закрыто окно про блокировщик рекламы',
    'extension.download.ignored': 'Эта загрузка браузера пропущена',
}

ACTION_LABELS = {
    "start": "Мои моды",
    "profiles": "Профили",
    "downloads": "Загрузки",
    "settings": "Настройки",
    "logs": "Журнал",
    "archive_verify": "Проверка архива",
    "archive_auto_verify": "Автоматическая проверка архива",
    "destination_settings": "Настройка назначения",
    "manage_installations": "Управление установленными модами",
    "download_panel": "Панель загрузки",
    "source_mode": "Режим источников",
    "workspace_list": "Рабочий список",
    "remove_mod": "Убрать мод из списка",
    "collections": "Мои списки",
    "collection_save": "Сохранение списка",
    "collection_update": "Обновление списка",
    "collection_load": "Открытие списка",
    "bookmark_picker": "Открытие закладок",
    "bookmark_import": "Импорт закладок",
    "links": "Ссылки",
    "json_save": "Сохранение JSON",
    "json_load": "Открытие JSON",
    "instructions": "Инструкция подключения",
    "help": "Как пользоваться",
    "file_reveal": "Показать файл",
    "folder_open": "Открыть папку",
    "mod_page": "Открыть страницу мода",
    "delete": "Удаление",
    "history": "История загрузок",
    "mo2_disable": "Отключить мод MO2",
    "mo2_enable": "Включить мод MO2",
    "vortex_open": "Открыть Vortex",
    "rollback": "Откат установки",
    "retry": "Повторить",
    "notification": "Проверить уведомление",
    "undo": "Отменить действие",
    "redo": "Повторить действие",
    "locations": "Расположение файлов",
    "archive_delete": "Удалить архив",
    "select": "Выбор модов",
    "target": "Назначение установки",
    "scan": "Поиск модов",
    "import": "Импорт",
    "cancel": "Отмена",
    "download": "Загрузка",
    "export": "Экспорт",
    "file": "Выбор файла",
    "manager": "Менеджер модов"
}
EVENT_LABELS.update({
    'ui.recovery_requested': 'Запрошено восстановление отката',
    'ui.recovery_completed': 'Прерванный откат восстановлен',
    'ui.recovery_failed': 'Восстановление отката остановлено',
    "ui.configuration_required": "Требуется настройка назначения",
    "ui.user_error": "Ошибка операции пользователя",
    "ui.user_warning": "Требуется действие пользователя",
    "ui.user_success": "Операция пользователя выполнена",
    "ui.rollback_requested": "Запрошен откат установки",
    "ui.rollback_completed": "Установка отменена",
    "ui.rollback_failed": "Откат установки остановлен",
    "ui.manager_action": "Команда менеджера модов",
    "ui.manager_failed": "Ошибка команды менеджера",
    "ui.bookmark_open_requested": "Запрошено открытие закладок",
    "ui.bookmark_open_unavailable": "Нет единственного подключённого профиля для открытия закладок",
    "ui.bookmark_opened": "Закладки открыты в браузере",
    "ui.bookmark_open_failed": "Не удалось открыть закладки",
    "server.browser_action_claimed": "Браузер получил команду открытия закладок",
    "server.browser_action_result": "Получен результат открытия закладок"
})


# Service chatter: the person reading the log is interested in the rest.
NOISE_EVENTS = frozenset({'ui.heartbeat', 'ui.auto_update', 'ui.log_opened', 'ui.log_refresh',
                          'ui.browser_sync_received', 'job.progress',
                          # Every successful file ends with it: the copy in the browser is not needed.
                          'extension.page.cancel_received'})
NOISE_PREFIXES = ('server.', 'extension.snapshot.', 'extension.helper.poll_ok', 'extension.pairing.started',
                  'extension.content.', 'extension.page.stage', 'extension.page.command_received',
                  'extension.page.assignment_', 'extension.page.control_scan', 'extension.page.navigate',
                  'extension.trace.', 'extension.job.received', 'extension.tab.', 'extension.window.')


def local_clock(stamp):
    """A trace time is stored in UTC; the person compares it with the clock on their screen."""
    try:
        return datetime.fromisoformat(stamp).astimezone().strftime('%H:%M:%S')
    except (TypeError, ValueError):
        return '--:--:--'


def is_main_event(event):
    if classify_event(event) == 'error':
        return True
    return event not in NOISE_EVENTS and not event.startswith(NOISE_PREFIXES)


def classify_event(event):
    if any(word in event for word in ('failed','error','expired','rejected','blocked','timeout','deadline','unavailable','attention','exception')):
        return 'error'
    if event.startswith(('extension.','server.')):
        return 'browser'
    if event.startswith(('job.','batch.','ui.download','ui.transfer','ui.nxm','ui.free')):
        return 'download'
    return 'app'


def event_severity(record):
    event, data = record.get('event',''), record.get('data',{})
    if event in ('ui.configuration_required', 'ui.user_warning', 'ui.bookmark_open_unavailable',
                 'ui.rate_limited', 'batch.cooldown', 'batch.paused', 'extension.page.login_required',
                 'extension.page.challenge_detected') or 'attention' in event or data.get('state')=='attention':
        return 'warning'
    if classify_event(event)=='error' or data.get('state')=='failed' or data.get('result') in ('failed','rejected') or data.get('status') in ('failed','timeout'):
        return 'error'
    if event in ('ui.user_success', 'ui.transfer_finished', 'ui.browser_file_imported', 'ui.rollback_completed', 'ui.recovery_completed'):
        return 'success'
    return 'info'


def log_action(record):
    """Advice about the observed event, not a claim about live state."""
    event=record.get('event','')
    reason=record.get('data',{}).get('reason')
    if event=='ui.action' and reason in ARCHIVE_REASONS and record.get('data',{}).get('step') in ('archive_verify','archive_auto_verify'):
        return archive_advice(reason)
    if event in ('ui.rate_limited','batch.cooldown') or reason=='rate_limited':
        return 'Дождитесь окончания серверной паузы. Не запускайте повторные запросы вручную.'
    if event=='extension.page.login_required' or reason=='login_required':
        return 'Войдите в Nexus Mods в подключённом браузере и проверьте состояние очереди.'
    if event=='extension.page.challenge_detected' or reason=='verification':
        return 'Откройте страницу в браузере и самостоятельно пройдите проверку сайта.'
    if event in ('extension.page.no_button','extension.page.no_actionable_button') or reason=='no_button':
        return 'Проверьте доступность выбранного файла и кнопки скачивания в браузере.'
    if event=='extension.content.command_failed' or reason=='content_script_unavailable':
        return 'Проверьте подключение и версию расширения браузера.'
    if event=='ui.direct_link_rejected':
        return 'Проверьте доступ к файлу через официальный способ загрузки Nexus Mods.'
    if event_severity(record)=='error':
        return 'Проверьте сведения события. Если проблема повторяется, сохраните отчёт ZIP.'
    return ''


def last_download_stage(records):
    """Last observed transfer milestone, including direct API downloads."""
    for r in reversed(records):
        event=r.get('event','')
        if event in ('ui.transfer_started','ui.transfer_link_acquired','ui.transfer_finished',
                     'ui.browser_file_imported','ui.download_job_terminal','ui.rate_limited','batch.cooldown','batch.stopped',
                     'job.leased','batch.started','extension.page.job_started','extension.page.assignment_received',
                     'extension.page.login_required','extension.page.challenge_detected','extension.page.no_button',
                     'extension.page.countdown','extension.download.intercepted','extension.content.command_delivered'):
            return describe_event(r)
    return 'В этом запуске этапы скачивания ещё не записаны.'


def describe_event(record):
    event = record.get('event','')
    data = record.get('data',{})
    label = EVENT_LABELS.get(event, event)
    if event == 'ui.action':
        if data.get('step') in ('archive_verify','archive_auto_verify') and data.get('reason') in ARCHIVE_REASONS:
            return archive_message(data['reason'])
        label = 'Действие пользователя: ' + ACTION_LABELS.get(data.get('step'), data.get('step','unknown'))
    elif event == 'ui.navigation':
        label = 'Открыт раздел: ' + ACTION_LABELS.get(data.get('step'), data.get('step','unknown'))
    if event == 'extension.page.control_scan':
        label += (' — элементов: ' + str(data.get('count','?')) +
                  ', совпадений Slow Download: ' + str(data.get('items','?')) +
                  ', доступных для нажатия: ' + str(data.get('selected','?')))
    if event == 'job.progress':
        step = {'page':'Открыта страница', 'file':'Поиск файла', 'manager':'Кнопка менеджера',
                'slow':'Нажатие Slow download', 'link':'Ожидание ссылки'}.get(data.get('step'), '')
        if step: label += ' — '+step
    if event == 'app.exception' or event == 'app.thread_exception':
        label += ' (' + str(data.get('error_type','exception')) + ')'
    return label


def diagnose_trace(records):
    """Summarize the most recent *actual* workflow, not a recovered early error.

    An initial sendMessage failure is common before content_script document_idle;
    it must not hide later proof of assignment and message delivery.
    """
    records = [r for r in records if isinstance(r, dict)]
    last_start = next((i for i in range(len(records)-1, -1, -1)
                       if records[i].get('event') in ('job.leased', 'batch.started')), 0)
    scoped = records[last_start:]
    names = [r.get('event') for r in scoped]
    if not any(r in names for r in ('job.leased','extension.page.job_started','extension.content.command_delivered')):
        return 'Скачивание через браузер ещё не запускалось.'
    clicked = 'extension.page.slow_button_clicked' in names or 'extension.page.button_clicked' in names
    file_delivered = 'extension.content.command_delivered' in names or 'extension.page.assignment_received' in names
    cancelled = 'batch.stopped' in names and names.index('batch.stopped') > (names.index('job.leased') if 'job.leased' in names else -1)
    if 'ui.transfer_finished' in names or 'ui.browser_file_imported' in names:
        return 'Получено подтверждение завершения передачи архива.'
    if 'extension.download.intercepted' in names or 'ui.auto_handoff' in names:
        return 'Сайт начал скачивание; файл передан программе.'
    if 'extension.page.login_required' in names:
        return 'Nexus требует вход в аккаунт в окне браузера.'
    if 'extension.page.no_button' in names:
        return 'Страница открыта, но кнопка скачивания не найдена.'
    if 'extension.page.countdown' in names:
        return 'Кнопка нажата, сайт вёл отсчёт; начало скачивания не подтверждено.'
    if 'extension.page.nxm_link_found' in names:
        return 'Страница сообщила об обнаружении NXM-ссылки; проверьте очередь.'
    if clicked:
        return ('Операция отменена после попытки нажатия Slow Download; ' if cancelled else 'Попытка нажатия Slow Download была, ') + 'получение файла не подтверждено.'
    probes = [r.get('data', {}) for r in scoped if r.get('event') == 'extension.page.control_scan']
    if probes:
        probe = probes[-1]
        if probe.get('items', 0) > 0 and probe.get('selected',0) == 0:
            explanation = 'Сценарий видит надпись Slow Download, но элемент недоступен для нажатия.'
        elif probe.get('items',0) == 0 and probe.get('body_hint',0):
            explanation = 'Текст Slow Download есть на странице, но ни одна поддерживаемая кнопка не совпала.'
        elif probe.get('items',0) == 0:
            explanation = 'Сценарий не обнаружил кнопку Slow Download в доступных элементах страницы.'
        else:
            explanation = 'Кнопка видна сценарию, но попытка нажатия не подтверждена.'
        if cancelled:
            explanation += ' Очередь отменена пользователем.'
        return explanation
    if file_delivered:
        return ('Команда успешно передана странице; достигнут поиск действия скачивания. '
                'Нахождение/нажатие Slow Download не подтверждено.' +
                (' Очередь отменена пользователем.' if cancelled else ''))
    if 'extension.content.command_failed' in names:
        return 'Команду не удалось передать сценарию страницы.'
    if cancelled:
        return 'Очередь была отменена до подтверждения этапа загрузки.'
    return 'Задание выдано, но работа сценария на странице не подтверждена.'
