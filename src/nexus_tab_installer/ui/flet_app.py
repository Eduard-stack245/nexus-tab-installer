"""Nexus Tab Installer / Flet desktop interface, using the existing tested back end.
Includes optional opt-in Free browser click assistance; no stealth or CAPTCHA bypass.
"""
import json
import os
import time
import queue
import secrets
import subprocess
import threading
import webbrowser
from datetime import datetime
from pathlib import Path
from time import time as time_now
from types import SimpleNamespace

import flet as ft
from nexus_tab_installer.release_info import VERSION_LABEL, PORTABLE_LABEL
from nexus_tab_installer.ui import design as D
from nexus_tab_installer.ui.input_interactions import InputInteractions
from nexus_tab_installer.ui.views import (section, ACCENT, GOOD, MUTED, BAD, WARN, RETRYABLE_STATES, downloads_view, job_row, notice, plural,
                                          requirement_chip, requirement_panel, session_card, library_group_card, reuse_library_card, settings_view, nexus_account_section, size_text,
                                          updates_card, PREMIUM_WARNING)
from nexus_tab_installer.ui.i18n import ScreenLanguage, source_text, system_language
from nexus_tab_installer.core.paths import ensure_layout, storage_paths, application_root, portable_path, saved_path
from nexus_tab_installer.core.settings import load_settings, save_settings
from nexus_tab_installer.core.trace import TraceLog, describe_event, classify_event, event_severity, is_main_event, local_clock, log_action, last_download_stage
from nexus_tab_installer.core.links import normalize_entries, extract_mod_links, save_pack, load_pack
from nexus_tab_installer.core.batch_recovery import save_recovery, load_recovery
from nexus_tab_installer.core import game_profiles as profiles
from nexus_tab_installer.core import stage_origin
from nexus_tab_installer.core import settings_transfer as transfers, portable_backup as backups
from nexus_tab_installer.core.portable_update import load_helper
from nexus_tab_installer.ui.shortcut_settings import ShortcutSettings
from nexus_tab_installer.integrations.install_preflight import assess as assess_install_preflight
from nexus_tab_installer.integrations.native_install_queue import NativeInstallQueue
from nexus_tab_installer.integrations.native_queue_store import QueueStore,QueueReceiptRequired
from nexus_tab_installer.integrations import bridge_recovery
from nexus_tab_installer.integrations.manager_ordering import move_plan, draft_rule, rule_plan, priority_changes, inventory_digest
from nexus_tab_installer.integrations import manager_reconcile as reconciliation
from nexus_tab_installer.core.install_plan import PlanChoice
from nexus_tab_installer.core.named_collections import NamedCollections
from nexus_tab_installer.core.session_undo import SessionHistory, SessionTrash, Action
from nexus_tab_installer.core.history_travel import HistoryTravel, plan_travel, signature as history_signature
from nexus_tab_installer.ui.action_history import timeline_rows, LABELS as HISTORY_LABELS
from nexus_tab_installer.core.locations import catalogue, remember_location, used_locations
from nexus_tab_installer.core.storage_usage import scan_storage, recovery_installations
from nexus_tab_installer.core.storage_cleanup import scan_cleanup, validate_candidate
from nexus_tab_installer.core import storage_duplicates as duplicates
from nexus_tab_installer.core.storage_maintenance import inspect_maintenance
from nexus_tab_installer.core import temporary_quarantine as quarantine
from nexus_tab_installer.core.recovery_center import scan_recovery, validate_recovery, restore_item, queue_journal
from copy import deepcopy
from functools import wraps
from nexus_tab_installer.core.display import clean_mod_title
from nexus_tab_installer.nexus.api import NexusClient, NexusError, NexusRateLimited, nxm_parts, account_is_premium
from nexus_tab_installer.core.file_catalog import FileChoice, catalog, CATEGORY_LABELS
from nexus_tab_installer.core.workflow_session import WorkflowSession, identity
from nexus_tab_installer.core import workspace_view
from nexus_tab_installer.core.library_view import (LibraryPreferences, preferences as library_preferences, load_preferences, save_preferences,
    collect_rows, game_choices, PageCache, reconcile_selection, selection_size, add_selection)
from nexus_tab_installer.core.session_library import (ArchiveIndex, ModCollection, Session, list_sessions, place_archive, record_archive,
                                                      remove_empty_sessions)
from nexus_tab_installer.core.requirements import SURE_LIMIT, Present, as_item, assess, overview
from nexus_tab_installer.core.updates import find_updates, load_found, save_found
from nexus_tab_installer.core.disk_space import shortages
from nexus_tab_installer.core.session_migration import migrate_old_layout
from nexus_tab_installer.core.local_archive_import import select_local_archives,import_local_archives
from nexus_tab_installer.core.install_plan import ModPlan, TARGETS, validate_target
from nexus_tab_installer.downloads.transfer import download, DownloadCancelled, DownloadError, LinkRejected, RateLimited, safe_name
from nexus_tab_installer.downloads.export import export_archive
from nexus_tab_installer.downloads.library import file_directory
from nexus_tab_installer.downloads.browser_watcher import BrowserDownloadWatcher, browser_download_folders
from nexus_tab_installer.downloads.archives import stage_archive, verify_archive, archive_identity, archive_failure_reason, ArchiveVerificationError
from nexus_tab_installer.core.archive_diagnostics import archive_message
from nexus_tab_installer.downloads.integrity import IntegrityStore, Integrity, require_verified, is_supported
from nexus_tab_installer.downloads.queue import DownloadQueue, JobNotifications, configured_slots, parse_slots, MAX_DOWNLOAD_SLOTS
from nexus_tab_installer.browser.import_server import server_factory, ImportServer, PORT
from nexus_tab_installer.browser.auto_free import AutoFreeBatch, file_page_url, REQUIRED_EXTENSION
from nexus_tab_installer.browser.pacing import CUSTOM, CUSTOM_DEFAULTS, custom_preset, DownloadPacer, PRESETS, DEFAULT_PRESET, WAIT_TEXT, clock_text, duration_text
from nexus_tab_installer.browser.tab_snapshots import TabSnapshots
from nexus_tab_installer.browser.ui_actions import BrowserActions
from nexus_tab_installer.browser.pairing import PairingRequests
from nexus_tab_installer.browser.browser_setup import BROWSERS, get_browser_setup, connected_profile_counts
from nexus_tab_installer.platform.browser_setup import open_extension_manager
from nexus_tab_installer.browser.windows_tabs import scan_open_windows, save_scan_diagnostics
from nexus_tab_installer.nexus.nxm_inbox import pending_nxm, acknowledge_nxm
from nexus_tab_installer.nexus.free_workflow import FreeQueue
from nexus_tab_installer.platform.nxm_windows import register_nxm
from nexus_tab_installer.platform.browser_window import open_nexus_window
from nexus_tab_installer.platform.foreground import focus_explorer, focus_workspace, focus_bookmark_picker
from nexus_tab_installer.downloads.history_location import HistoryLocations
from nexus_tab_installer.platform.keep_awake import set_keep_awake
from nexus_tab_installer.platform.window_geometry import configure_initial_window
from nexus_tab_installer.integrations.destinations import resolve_destination, find_mo2_instances, DestinationError, mo2_downloads
from nexus_tab_installer.integrations.mo2_install import instance_info, available_profiles, install_simple, profile_mods, set_profile_mod_enabled, MO2InstallError, paths_from_ini, check_game, matches_profile_context
from nexus_tab_installer.integrations.discovery import discover_mo2, discover_vortex, mo2_profiles
from nexus_tab_installer.integrations import vortex as vortex_link
from nexus_tab_installer.integrations.manager_bridge import ManagerBridge
from nexus_tab_installer.integrations.manager_plugin_install import install_plugin, ConnectorRecoveryError
from nexus_tab_installer.core.file_kinds import is_plain_file
from nexus_tab_installer.integrations.managed_install import InstallError, deploy, inspect_target as inspect_direct_target
from nexus_tab_installer.integrations.rollback_preview import inspect_rollback, execute_preview, list_install_journals
from nexus_tab_installer.integrations import installation_audit, pending_install_recovery, recovery_archive, fomod, native_file_audit, plugin_order, dependency_graph, fomod_requirements
from nexus_tab_installer.integrations.delivery import deliver
from nexus_tab_installer.integrations.installed import installed_mods
from nexus_tab_installer.nexus.graphql import mod_files, mod_infos
from nexus_tab_installer.platform.notify import notify

_live_trash = []
_live_bridges = []
PATHS = storage_paths()
STATE_DIR = PATHS['base']
PACK_FILE = PATHS['pack']
CONFIG_FILE = PATHS['config']
FIRST_SNAPSHOT_WAIT = 20.0  # seconds to wait for a known extension before scanning Windows
RECENT_ARCHIVE_SECONDS = 7 * 86400  # a re-run reuses a mod's archive this fresh without asking the site
AUTO_BROWSER_DOWNLOADS = False
AUTO_SCAN = True  # show the mods of open tabs as soon as a browser connects
UPDATE_CHECK_SECONDS = 86400  # at most one automatic check for new versions a day
DISK_WATCH_TICKS = 100  # a look at the free room during a download, about every half a minute
DONE_STAGES = ('Готово', 'Передано Vortex', 'Требует Vortex', 'Установлен MO2', 'Требует MO2', 'Установлен в игру', 'Уже скачан ранее')


def load_config():
    return load_settings(CONFIG_FILE)


def store_browser_file(source, folder):
    """Move a file the browser saved into the folder of its session."""
    source = Path(source)
    if not source.is_file() or source.is_symlink() or source.stat().st_size <= 0:
        raise ValueError('Браузер сообщил о файле, которого нет на диске')
    if PATHS['base'].resolve() in source.resolve().parents:
        return source.resolve()
    return place_archive(source, folder,reuse_identical=False)


def transfer_folder(game, mod_id, file_id):
    """An unfinished file waits here: a session folder only ever shows complete archives."""
    if file_id:
        return file_directory(PATHS['transfers'], game, mod_id, file_id)
    return file_directory(PATHS['transfers'], game, mod_id, 1).parent / 'unknown'


def main(page: ft.Page):
    page.title = f'Nexus Tab Installer · {VERSION_LABEL}'
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = D.CANVAS
    page.padding = 0
    configure_initial_window(page.window, 1160, 780, D.MIN_WINDOW_WIDTH, D.MIN_WINDOW_HEIGHT)
    page.theme = D.desktop_theme()

    ensure_layout()
    trace = TraceLog(STATE_DIR / 'logs')
    auto_scan = {'done': False}
    moved_archives = 0
    try:
        moved_archives = migrate_old_layout(PATHS['sessions'], PATHS['old_downloads'], PATHS['retired_sessions'])
        remove_empty_sessions(PATHS['sessions'])
        if moved_archives:
            trace.emit('library.migrated', count=moved_archives)
    except Exception as exc:
        trace.emit_exception(exc, area='startup')
    trace.emit('app.started')
    # Python UI and worker exceptions: store safe types and code locations,
    # never the exception message (which might contain tokens or local paths).
    import sys
    def _trace_uncaught(t, exc, tb):
        try: trace.emit_exception(exc, area='ui')
        except Exception: pass
        sys.__excepthook__(t, exc, tb)
    sys.excepthook = _trace_uncaught
    previous_thread_hook = threading.excepthook
    def _trace_thread(args):
        try: trace.emit_exception(args.exc_value, area='thread', event='app.thread_exception')
        except Exception: pass
        previous_thread_hook(args)
    threading.excepthook = _trace_thread
    config = load_config()
    # Preserve a supported saved language; otherwise use the system language.
    screen = ScreenLanguage(config.get('language') if config.get('language') in ('en', 'ru', 'uk') else system_language())
    screen_roots = []

    def redraw():
        """All text reaches the window through here, and so in the chosen language."""
        busy = workflow['running'] or (jobs is not None and jobs.busy()) or manager_bridge.pending is not None or undo_history.pending_move is not None or history_travel.active
        undo_button.disabled = not undo_history.past or busy
        redo_button.disabled = not undo_history.future or busy
        update_history_travel_controls()
        sync_rollback_controls()
        if fomod_require_state['report'] is not None and fomod_require_state['snapshot'] is not None and (
                not plugin_current() or manager_bridge.plugin_order is not fomod_require_state['snapshot']):
            clear_fomod_requirements()
        version_report=fomod_require_state['report']
        if version_report is not None and version_report.physical_files is not None and (
                fomod_require_state['environment']!=fomod_environment() or
                not fomod_requirements.file_dependencies.verify_binding(
                    fomod_requirements.file_dependencies.binding(version_report.physical_files),fomod_environment()[0])):
            clear_fomod_requirements()
            version_report=None
        if version_report is not None and version_report.game_version is not None and (
                fomod_require_state['environment']!=fomod_environment() or
                not fomod_requirements.game_version.current(version_report.game_version,
                    version_report.game_version.game,fomod_environment()[0])):
            clear_fomod_requirements()
        bound_source=fomod_state['source']
        if bound_source is not None and bound_source.file_evidence is not None and (
                fomod_state['environment']!=fomod_environment() or
                not fomod_requirements.file_dependencies.verify_binding(
                    fomod_requirements.file_dependencies.binding(bound_source.file_evidence),fomod_environment()[0])):
            clear_fomod()
            fomod_status.value='Файловые зависимости или папка назначения изменились. Откройте мастер FOMOD заново.'
            fomod_status.color=D.WARN
            bound_source=None
        if bound_source is not None and bound_source.version is not None and (
                fomod_state['environment']!=fomod_environment() or
                not fomod_requirements.game_version.current(bound_source.version,
                    bound_source.version.game,fomod_environment()[0])):
            clear_fomod()
            fomod_status.value='Версия игры или папка Data изменилась. Откройте мастер FOMOD заново.'
            fomod_status.color=D.WARN
        if action_panel.visible and action_view_revision['value'] != undo_history.revision:
            rows = timeline_rows(undo_history, on_select=select_history_operation,
                                 selected=history_selection['sequence'], disabled=history_travel.active,
                                 previous=action_rows.controls)
            if len(rows)!=len(action_rows.controls) or any(a is not b for a,b in zip(rows,action_rows.controls)):
                action_rows.controls[:] = rows
            action_rows.height = min(200, max(32, len(undo_history.rows()) * 64))
            def next_label(stack):
                if not stack:
                    return 'Нет действий'
                return HISTORY_LABELS.get(stack[-1].label,stack[-1].label)
            history_next_undo.value = 'Ожидание подтверждения менеджера' if undo_history.pending_move is not None else f'Следующая отмена: {next_label(undo_history.past)}'
            history_next_redo.value = f'Следующий повтор: {next_label(undo_history.future)}'
            action_view_revision['value'] = undo_history.revision
        for summary in (status,workflow_summary,profile_context,side_browser_text,profile_active,profile_detail_title):
            summary.tooltip=source_text(summary) or None
        side_browser_dot.tooltip=source_text(side_browser_text) or None if compact_state['value'] else None
        input_interactions.refresh()
        screen.apply(*screen_roots)
        page.update()

    token = config.get('browser_token') or secrets.token_urlsafe(24)
    # Browser code must not change each launch: otherwise connected extensions
    # silently stop working after a restart. Persist it inside portable data/.
    if config.get('browser_token') != token or config.get('language') != screen.language:
        save_settings(CONFIG_FILE, {**config, 'browser_token': token, 'language': screen.language})
    incoming = queue.Queue()
    snapshots = TabSnapshots()
    ui_actions = BrowserActions()
    picker_request = {'id': None}
    imported_bookmarks = set()
    source_members = {}
    named_collections = NamedCollections(STATE_DIR / 'packs' / 'collections.json')
    profile_store=profiles.ProfileStore(STATE_DIR/'config'/'game-profiles.json')
    try:
        profile_registry=profile_store.load()
        profile_error=False
    except (OSError,ValueError,TypeError,KeyError,RuntimeError):
        profile_registry=profiles.empty_registry()
        profile_error=True
    profile_state={'registry':profile_registry,'error':profile_error,'ready':False,'saving':False,'epoch':0}
    layout = {'list_collapsed': config.get('list_collapsed') is True,
              'setup_hidden': config.get('setup_hidden') is True,
              'download_panel_hidden': config.get('download_panel_hidden') is True}
    settings_focus = {'value': None}
    settings_alert = ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, color=D.WARN, size=18, visible=False,
                             tooltip='Требуется настройка назначения')
    pairing = PairingRequests(token=token)
    entries = []
    plan = ModPlan()
    undo_history = SessionHistory()
    history_travel=HistoryTravel(undo_history)
    history_selection={'sequence':None,'plan':None}
    manager_bridge = ManagerBridge(STATE_DIR)
    _live_bridges.append(manager_bridge)
    settings_history = {'value': None}
    workspace_depth = {'value': 0}
    input_interactions = InputInteractions(screen_roots, profile_epoch=lambda:profile_state['epoch'],
        translate=screen.text, tell=lambda message:tell(message), redraw=redraw)
    session_trash = SessionTrash(STATE_DIR, PATHS['sessions'])
    _live_trash.append(session_trash)
    archive_operation_lock=threading.RLock()
    def archive_operation(fn):
        # Serialize starts of archive-reading/moving operations in this UI.
        # Async operations publish their existing busy flags before releasing.
        @wraps(fn)
        def guarded(*args,**kwargs):
            if not archive_operation_lock.acquire(blocking=False):
                if not kwargs.get('quiet') and not kwargs.get('uri') and fn.__name__!='advance_history_travel':
                    tell('Сначала завершите текущую операцию с архивами.')
                return False
            try:
                return fn(*args,**kwargs)
            finally:
                archive_operation_lock.release()
        return guarded
    undo_button = ft.IconButton(ft.Icons.UNDO, tooltip='Отменить действие (Ctrl+Z)', disabled=True)
    redo_button = ft.IconButton(ft.Icons.REDO, tooltip='Повторить действие (Ctrl+Y)', disabled=True)
    action_view_revision = {'value': -1}
    action_rows = ft.Column(height=200, scroll=ft.ScrollMode.AUTO, spacing=4)
    history_next_undo = ft.Text('', size=12, color=D.ACCENT, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
    history_next_redo = ft.Text('', size=12, color=D.MUTED, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
    history_travel_info=ft.Text('Выберите обратимое действие в истории.',size=12,color=D.MUTED)
    history_travel_confirm=D.confirmation_checkbox(label='Подтверждаю последовательное изменение действий',value=False,visible=False)
    history_travel_button=ft.Button('Выполнить до выбранного действия',disabled=True,visible=False)
    history_travel_stop=ft.TextButton('Остановить после текущего действия',visible=False)
    def update_history_travel_controls():
        p=history_selection['plan']
        running=history_travel.active
        if p is not None and not running and history_signature(undo_history)!=p.origin:
            history_selection.update(sequence=None,plan=None)
            history_travel_confirm.value=False
            action_view_revision['value']=-1
            p=None
        history_travel_confirm.visible=history_travel_button.visible=p is not None and not running
        history_travel_button.disabled=not bool(p and history_travel_confirm.value) or workflow['running'] or (jobs is not None and jobs.busy()) or manager_bridge.pending is not None or undo_history.pending_move is not None
        history_travel_stop.visible=running
        history_travel_stop.disabled=history_travel.stop_requested
        if running:
            history_travel_info.value='Выполнено действий: {} из {}.'.format(history_travel.completed,len(history_travel.plan.actions))
            if history_travel.state=='waiting':
                history_travel_info.value+=' Ожидание подтверждения менеджера.'
            history_travel_info.color=D.WARN
        elif p:
            history_travel_info.value=('Будет отменено действий: {}.' if not p.redo else 'Будет повторено действий: {}.').format(len(p.actions))
            if p.events:
                history_travel_info.value+=' '+ 'Событий без отмены между выбранными действиями: {}.'.format(p.events)
            history_travel_info.color=D.MUTED
        elif history_travel.state in ('done','stopped','failed'):
            history_travel_info.value={'done':'Переход по истории завершён.','stopped':'Переход по истории остановлен.','failed':'Переход по истории прерван из-за ошибки.'}[history_travel.state]+' '+ 'Выполнено действий: {} из {}.'.format(history_travel.completed,len(history_travel.plan.actions))
            history_travel_info.color=D.GOOD if history_travel.state=='done' else D.WARN
        else:
            history_travel_info.value='Выберите обратимое действие в истории.'
            history_travel_info.color=D.MUTED

    def select_history_operation(sequence):
        if history_travel.active or not action_panel.visible:
            return
        try:
            p=plan_travel(undo_history,sequence)
        except ValueError:
            return
        history_selection.update(sequence=sequence,plan=p)
        history_travel_confirm.value=False
        action_view_revision['value']=-1
        redraw()

    @archive_operation
    def start_history_travel(e=None):
        p=history_selection['plan']
        if not p or not history_travel_confirm.value or native_install_queue.active or workflow['running'] or jobs.busy() or manager_bridge.busy() or (archive_check_state['busy'] or integrity_busy()):
            return
        try:
            history_travel.start(p)
            history_selection.update(sequence=None,plan=None)
            history_travel_confirm.value=False
            action_view_revision['value']=-1
            trace.emit('ui.action',step='history_travel',status='pending')
            advance_history_travel()
        except ValueError:
            history_selection.update(sequence=None,plan=None)
            tell('История изменилась. Выберите действие заново.')
        redraw()

    def stop_history_travel(e=None):
        was_active=history_travel.active
        history_travel.stop()
        if was_active and not history_travel.active:
            trace.emit('ui.action',step='history_travel',status='failed',reason='cancelled')
        action_view_revision['value']=-1
        redraw()

    history_travel_confirm.on_change=lambda e:redraw()
    history_travel_button.on_click=start_history_travel
    history_travel_stop.on_click=stop_history_travel
    action_panel = ft.Container(visible=False, bgcolor=D.SURFACE, padding=10, border_radius=D.RADIUS,
        content=ft.Column([ft.Row([ft.Text('История действий текущей сессии', weight=ft.FontWeight.BOLD, expand=True),
            ft.TextButton('Скрыть', on_click=lambda e: toggle_action_history())]),
            ft.Text('Сверху старые действия. Серые отменённые записи можно повторить по порядку. События загрузки не являются командами отмены.', size=12, color=D.MUTED),
            ft.Row([history_next_undo, history_next_redo], spacing=8),
            action_rows, history_travel_info,
            ft.Text('Выбранная операция включается в отмену или повтор. События без отмены не изменяются.',size=12,color=D.MUTED),
            history_travel_confirm,ft.Row([history_travel_button,history_travel_stop],wrap=True)], spacing=6))

    def toggle_action_history(e=None):
        action_panel.visible = not action_panel.visible
        redraw()

    def workspace_detail(label,before,after):
        old,new = {identity(i):i for i in before[0]}, {identity(i):i for i in after[0]}
        changed = (old.keys() ^ new.keys()) | {key for key in old.keys() & new.keys() if
            old[key]!=new[key] or before[1].get(key)!=after[1].get(key) or before[3].get(key)!=after[3].get(key)}
        if label in ('import','bookmark_import','scan'):
            return f'{len(old)} → {len(new)} модов'
        if len(changed)==1:
            key=next(iter(changed))
            item=new.get(key) or old[key]
            return clean_mod_title(item.get('title'),item['game'],item['mod_id'])
        return f'{len(changed)} модов' if changed else ''

    def workspace_action(label):
        def decorate(fn):
            @wraps(fn)
            def call(*args, **kwargs):
                with undo_history.lock:
                    if undo_history.replaying or workspace_depth['value']:
                        return fn(*args, **kwargs)
                    before = capture_workspace()
                    workspace_depth['value'] += 1
                    try:
                        result = fn(*args, **kwargs)
                    finally:
                        workspace_depth['value'] -= 1
                    after = capture_workspace()
                    if before != after:
                        undo_history.push(Action(label, lambda: restore_workspace(before), lambda: restore_workspace(after), workspace_detail(label,before,after)))
                        redraw()
                    return result
            return call
        return decorate
    mod_info = {}  # (game, mod_id) -> what Nexus says about a mod: name, version, size, requirements
    info_state = {'error': '', 'hidden': None, 'asked': set(), 'downloaded': set(), 'installed': {},
                  # What lies outside Nexus cannot be checked: once the person has hidden a reminder, it does not come back.
                  'known_elsewhere': {name for name in str(config.get('known_elsewhere') or '').split('\n') if name}}
    requirement_open = set()  # mods whose list of requirements is unfolded
    row_memory = {}  # (game, mod_id) -> (what a row shows, its controls): a long list redraws only what changed
    file_preferences = {}  # (game, mod_id) -> FileChoice, kept across re-imports
    file_catalogs = {}  # API responses held in memory, never API credentials
    file_expanded = set()
    file_loading = set()
    file_errors = {}
    job_routes = {}
    installing_jobs = set()
    integrity_store=IntegrityStore(PATHS['sessions'])
    integrity_state={'busy':False,'maintenance':False,'active':{},'lock':threading.RLock()}
    settled_jobs = set()  # download jobs whose final state was already handled
    account_state = {'key': None, 'revision': 0, 'premium': None}
    active = {'tab': 'start'}
    free_queue = FreeQueue(PATHS['free'])
    auto_free = AutoFreeBatch(trace=trace)
    plan.default_target = config.get('default_target') if config.get('default_target') in TARGETS else 'library'
    saved_pace = config.get('download_pace')
    if saved_pace != CUSTOM and saved_pace not in PRESETS:
        saved_pace = DEFAULT_PRESET

    def pace_field(label, name, default):
        return D.text_field(label=label, value=str(config.get(f'pace_{name}', default)), width=240,
                            input_filter=ft.NumbersOnlyInputFilter(), keyboard_type=ft.KeyboardType.NUMBER)

    pace_gap = pace_field('Интервал между стартами, секунд', 'gap', CUSTOM_DEFAULTS['gap'])
    pace_batch = pace_field('Файлов до длинной паузы', 'batch', CUSTOM_DEFAULTS['batch'])
    pace_rest = pace_field('Длинная пауза, минут', 'rest', CUSTOM_DEFAULTS['rest_minutes'])
    pace_daily = pace_field('Файлов за сутки, не больше', 'daily', CUSTOM_DEFAULTS['daily'])
    pace_gap.tooltip='Секунды от начала одного задания до начала следующего. Ноль — без дополнительной паузы.'
    pace_batch.tooltip='Количество запросов к сайту перед длинной паузой. Ноль отключает ограничение.'
    pace_rest.tooltip='Длительность длинной паузы между сериями запросов к сайту, в минутах.'
    pace_daily.tooltip='Максимум запросов к сайту за последние 24 часа. Ноль отключает этот предел.'
    pace_choice = D.dropdown(
        label='Темп скачивания',
        value=saved_pace,
        options=[*(ft.dropdown.Option(name, f'{preset.label}: файл раз в {preset.gap} секунд')
                   for name, preset in PRESETS.items()),
                 ft.dropdown.Option(CUSTOM, 'Свой: время выбираю сам')])

    # Draft input is separate from the committed preference: typing a number
    # must not accidentally save it through an unrelated settings action.
    download_slots=SimpleNamespace(value=str(configured_slots(config.get('download_slots'))))
    download_slots_input=D.text_field(label='Одновременные загрузки',value=download_slots.value,width=240,
        input_filter=ft.NumbersOnlyInputFilter(),keyboard_type=ft.KeyboardType.NUMBER)
    download_slots_apply=ft.Button('Применить лимит')
    download_slots_current=ft.Text('Действующий лимит: {}'.format(download_slots.value),size=12,color=D.MUTED)

    def chosen_pace():
        if pace_choice.value == CUSTOM:
            return custom_preset(pace_gap.value, pace_batch.value, pace_rest.value, pace_daily.value)
        return pace_choice.value

    def normalize_own_pace(*, allow_blank=False):
        # The same bounded preset drives both the UI and the downloader.
        pace=custom_preset(pace_gap.value,pace_batch.value,pace_rest.value,pace_daily.value)
        for field,value in ((pace_gap,pace.gap),(pace_batch,pace.batch),
                            (pace_rest,pace.rest//60),(pace_daily,pace.daily)):
            if not allow_blank or (field.value or '').strip():
                field.value=str(value)
        return pace

    normalize_own_pace()
    pacer = DownloadPacer(PATHS['pace'], preset=chosen_pace())
    auto_free.pacer = pacer
    pace_custom = ft.Column([ft.Row([pace_gap, pace_batch], spacing=10, wrap=True),
                             ft.Row([pace_rest, pace_daily], spacing=10, wrap=True),
                             ft.Text('Ноль выключает паузу или предел. Допустимые значения: интервал 0–86400 с, серия 0–100000 файлов, пауза 0–1440 мин, сутки 0–1000000 файлов.', size=12, color=D.MUTED)],
                            spacing=10, visible=saved_pace == CUSTOM)
    pace_warning = ft.Text('Свой темп вы выбираете на свой страх и риск: чем короче паузы, тем выше риск, что Nexus ограничит '
                           'скачивание или заблокирует аккаунт. Если сайт сам попросит подождать, программа подождёт и при таком темпе.',
                           size=12, color=D.WARN, visible=saved_pace == CUSTOM)
    pace_hint = ft.Text('', size=12, color=D.MUTED)
    language_choice = D.dropdown(label='Язык / Language', value=screen.language, width=260,
                                  options=[ft.dropdown.Option('ru', 'Русский'), ft.dropdown.Option('en', 'English'), ft.dropdown.Option('uk', 'Українська')])
    notify_opt = ft.Checkbox(label='Уведомлять через Windows: загрузка закончилась или нужно ваше действие',
                             value=bool(config.get('notify_enabled', True)))
    auto_scan_opt = ft.Checkbox(label='Сразу показывать моды из открытых вкладок, когда браузер подключён',
                                value=bool(config.get('auto_scan', AUTO_SCAN)))
    updates_auto = ft.Checkbox(label='Проверять новые версии скачанных модов раз в день',
                               value=bool(config.get('updates_auto', True)))
    requirements_mode = D.dropdown(label='Требования модов', value=config.get('requirements_mode') or 'ask', width=420,
                                    options=[ft.dropdown.Option('ask', 'Показывать и спрашивать'),
                                             ft.dropdown.Option('auto', 'Сразу добавлять нужные моды в список'),
                                             ft.dropdown.Option('off', 'Не показывать')])
    awake = {'value': False}
    waiting_for_helper = {'value': False}
    browser_paired = {'value': bool(config.get('browser_paired'))}
    stall_warning = {'value': False}
    browser_download_folder = D.text_field(
        label='Папка загрузок браузера (необязательно)',
        value=config.get('browser_download_folder', ''),
        hint_text='Оставьте пустой для стандартной папки Downloads', expand=True)
    browser_download_watcher = BrowserDownloadWatcher(
        browser_download_folders(browser_download_folder.value))
    browser_download_spec = {}  # (game, mod_id, file_id) -> verified API filename

    free_count = ft.Text(f'Ожидают подтверждения: {len(free_queue)}', size=13, color=D.MUTED)
    status = D.summary_text('Готово к поиску модов.',data='global_status',color=D.MUTED,expand=True,selectable=True)
    status_icon=ft.Icon(ft.Icons.INFO_OUTLINE,color=D.MUTED,size=18)
    key = D.text_field(label='Nexus Personal API Key', password=True, can_reveal_password=True,
                       hint_text='Вставьте ключ через Ctrl+V', value=config.get('api_key', '') if config.get('remember_api_key') else '', expand=True)
    remember_key = ft.Checkbox(label='Сохранять API-ключ в папке программы (нешифрованный файл)', value=bool(config.get('remember_api_key', False)))
    auto_free_opt = ft.Checkbox(label='Скачивать автоматически через браузер (Free-аккаунт или без API-ключа)',
                                value=bool(config.get('auto_free_enabled', AUTO_BROWSER_DOWNLOADS)))
    saved_folder = saved_path(config.get('folder'))
    if saved_folder and Path(saved_folder) == PATHS['old_downloads']:
        saved_folder = None  # the place of older versions, which is gone now
    folder = D.text_field(label='Папка для скачанных модов',
                          value=saved_folder or str(PATHS['downloads']),
                          expand=True)
    destination_mode = D.dropdown(label='Назначение архивов', value=config.get('destination_mode', 'folder'),
        options=[ft.dropdown.Option('folder', 'Обычная папка'),
                 ft.dropdown.Option('mo2', 'Mod Organizer 2 — Downloads'),
                 ft.dropdown.Option('vortex', 'Vortex — выбранная папка загрузок')])
    mo2_ini = D.text_field(label='Папка MO2 или путь к ModOrganizer.ini', value=config.get('mo2_ini', ''),
        hint_text=r'D:\Games\MO2 (или ModOrganizer.ini)', expand=True)
    destination_hint = ft.Text('Для MO2 выберите ModOrganizer.ini нужного экземпляра; файлы попадут в его Downloads. Установка внутри MO2 выполняется отдельно.', size=12, color=D.MUTED)
    detected_managers = ft.Column(spacing=5)
    # A person with one MO2 and one Vortex should not have to type their paths.
    if not mo2_ini.value:
        try:
            instances = find_mo2_instances()
            if len(instances) == 1:
                mo2_ini.value = str(instances[0])
        except OSError:
            pass
    try:
        initial_profiles = available_profiles(mo2_ini.value) if mo2_ini.value else []
    except (OSError, ValueError):
        initial_profiles = []
    remembered_profile = config.get('mo2_profile') or ''
    if remembered_profile not in initial_profiles and mo2_ini.value:
        try:
            remembered_profile = instance_info(mo2_ini.value)['profile']
        except (OSError, ValueError):
            pass
    mo2_profile = D.dropdown(label='Профиль MO2',
        options=[ft.dropdown.Option(p) for p in initial_profiles],
        value=remembered_profile if remembered_profile in initial_profiles else (initial_profiles[0] if len(initial_profiles) == 1 else None))
    mo2_name = D.text_field(label='Название мода в MO2', value='Новый мод')
    install_stage = D.text_field(label='Подготовленная папка staging', expand=True)
    manual_mo2_game = D.text_field(label='Код игры внешнего архива или папки',hint_text='skyrimspecialedition, fallout4',max_length=80,expand=True)
    install_stage_custom = D.text_field(label='Папка staging для ручной установки', expand=True)
    install_target = D.text_field(label='Отдельная папка назначения для установки (вручную)', expand=True)
    install_id_field = D.text_field(label='ID установки из журнала', expand=True)
    install_log = PATHS['managed']
    managed_list = ft.Column(spacing=6)
    rollback_confirm = D.confirmation_checkbox(label='Подтверждаю откат выбранной установки', value=False, disabled=True)
    rollback_state={'busy':False,'receipt':None,'epoch':0}
    audit_state={'report':None,'busy':False}
    pending_install_state={'busy':False,'plan':None,'key':None,'epoch':0}
    pending_install_mode=D.dropdown(label='Режим восстановления установки',value='restore',width=340,options=[
        ft.dropdown.Option('restore','Вернуть исходные файлы'),
        ft.dropdown.Option('complete','Завершить из подготовленной папки'),
        ft.dropdown.Option('zip','Подготовить из проверенного архива')])
    pending_install_source=D.text_field(label='Путь к папке или проверенному архиву',visible=False,expand=True)
    pending_install_prefix=D.text_field(label='Префикс файлов внутри архива (необязательно)',visible=False,expand=True)
    pending_install_source.tooltip='ZIP, 7z, RAR. Восстановление FOMOD — ZIP, 7z, RAR.'
    pending_install_scan=ft.Button('Проверить план прерванной установки',icon=ft.Icons.SEARCH)
    pending_install_info=ft.Text('Выберите прерванную установку и режим восстановления.',size=12,color=D.MUTED,selectable=True)
    pending_install_rows=ft.Column(spacing=3)
    pending_install_confirm=D.confirmation_checkbox(label='Подтверждаю показанный план восстановления установки',value=False,disabled=True)
    pending_install_apply=ft.Button('Выполнить восстановление установки',disabled=True)
    audit_scan=ft.Button('Проверить фактические файлы установки',icon=ft.Icons.SEARCH)
    audit_export=ft.TextButton('Экспорт отчёта установки',disabled=True)
    audit_info=ft.Text('Выберите ID установки или прерванного плана.',size=12,color=D.MUTED)
    audit_details=ft.Column(spacing=4)
    audit_only_changes=ft.Checkbox(label='Только расхождения и проблемы резервных копий',value=False)
    rollback_mode=D.dropdown(label='Вариант отката',value='uninstall',options=[
        ft.dropdown.Option('uninstall','Удалить установленный мод'),
        ft.dropdown.Option('recover','Вернуть установленный мод'),
        ft.dropdown.Option('finish','Завершить прерванное удаление')],width=340)
    rollback_info=ft.Text('Сначала проверьте план отката.',size=12,color=D.MUTED)
    rollback_details=ft.Column(spacing=4)
    rollback_scan=ft.Button('Проверить план отката',icon=ft.Icons.SEARCH)
    rollback_buttons={
        'uninstall':ft.Button('Удалить свою установку и восстановить файлы',color=D.SUBTLE,disabled=True),
        'recover':ft.Button('Восстановить прерванный откат',disabled=True),
        'finish':ft.Button('Завершить прерванное удаление',disabled=True)}

    mo2_mod_select = D.dropdown(label='Мод выбранного профиля MO2', options=[], width=320)
    mo2_mod_status = ft.Text('', size=12, color=D.MUTED)
    mo2_read_context = {'value': None}
    mo2_confirm = D.confirmation_checkbox(label='Подтверждаю изменение выбранного профиля MO2', value=False)
    mo2_mod_select.on_select = lambda e: reset_mo2_confirmation()
    managed_status = ft.Text('Установка доступна только для явно выбранной папки. MO2/Vortex управляются отдельно.', size=12, color=D.MUTED)
    pack_path = D.text_field(label='Путь к сборке JSON', value=saved_path(config.get('pack_path')) or str(PACK_FILE), expand=True)
    link_field = D.text_field(hint_text='Вставьте ссылки Nexus Mods — Ctrl+V',
                              multiline=True, min_lines=2, max_lines=4, expand=True,
                              border_radius=D.RADIUS, bgcolor=D.SURFACE,
                              border_color=D.FIELD, focused_border_color=D.ACCENT,
                              cursor_color=D.ACCENT, content_padding=16)
    nxm_field = D.text_field(label='NXM-ссылка от Mod Manager Download',
                            hint_text='nxm://... (ссылка с сайта Nexus)', expand=True)
    library_summary = ft.Text('', size=13, color=D.SUBTLE)
    active_jobs = ft.Column(spacing=6)
    active_jobs.data='active_download_rows'
    active_job_page={'number':1}
    active_job_summary=ft.Text('',size=D.CAPTION_SIZE,color=D.MUTED)
    active_job_previous=ft.IconButton(ft.Icons.CHEVRON_LEFT,tooltip='Предыдущая страница очереди',disabled=True)
    active_job_next=ft.IconButton(ft.Icons.CHEVRON_RIGHT,tooltip='Следующая страница очереди',disabled=True)
    active_job_navigation=ft.Row([active_job_previous,active_job_summary,active_job_next],wrap=True,spacing=D.GAP,visible=False)
    batch_text = ft.Text('', size=13, color=D.TEXT, expand=True)
    batch_bar = ft.ProgressBar(value=0, color=D.ACCENT, bgcolor=D.FIELD)
    batch_count=ft.Text('',size=D.CAPTION_SIZE,color=D.MUTED,visible=False)
    history_area = ft.Column(spacing=6, visible=False)
    active_job_rows,history_job_rows={},{}
    history_area.data='download_history'
    main_area = ft.Column(expand=True, spacing=14)
    browser_status = ft.Text('Ожидаем расширение браузера…', color=D.MUTED, size=12)
    browser_guide_status = ft.Text('Подключение ещё не проверено.', color=D.MUTED, size=13)
    helper_status = ft.Text('Автозагрузка: проверка подключения…', color=D.WARN, size=12)
    helper_state = {'value': ''}
    side_browser_dot = ft.Icon(ft.Icons.LINK_OFF, size=19, color=MUTED)
    side_browser_text = D.summary_text(size=D.CAPTION_SIZE,color=D.TEXT)
    browser_pair_requests = ft.Column(spacing=8)
    # Pairing must be actionable even when the onboarding panel is collapsed
    # or the user is looking at a different screen.
    pairing_banner_content = ft.Column(spacing=8)
    pairing_banner = ft.Container(visible=False, padding=14, border_radius=D.RADIUS,
        bgcolor=D.SELECTED, content=pairing_banner_content)
    server_notice = ft.Container(visible=False, padding=12, border_radius=D.RADIUS,
        bgcolor=D.ERROR_SURFACE, content=ft.Text('Сервер подключения браузера недоступен.', color=D.BAD))
    jobs = None
    workflow = {'current': None, 'running': False}
    collection = {'loose': None}  # for files that arrive outside any download run
    workflow_rows = ft.Column(data='workspace_rows',spacing=8, visible=not layout['list_collapsed'])
    workspace_page_state={'number':1,'view':None}
    workspace_sources=ft.Column(data='workspace_sources',visible=not bool(plan.items),spacing=D.GAP)
    workspace_source_toggle=ft.TextButton('',icon=ft.Icons.EXPAND_MORE)

    def set_workspace_sources(expanded):
        workspace_sources.visible=bool(expanded)
        workspace_source_toggle.content=('Скрыть источники' if expanded else 'Показать источники')
        workspace_source_toggle.icon=ft.Icons.EXPAND_LESS if expanded else ft.Icons.EXPAND_MORE

    def toggle_workspace_sources(e=None):
        set_workspace_sources(not workspace_sources.visible)
        redraw()

    workspace_source_toggle.on_click=toggle_workspace_sources
    set_workspace_sources(workspace_sources.visible)
    workspace_query=D.text_field(width=280,counter=ft.Text('',size=1),label='Поиск в рабочем списке',hint_text='Название, игра, Mod ID',max_length=200,dense=True)
    workspace_page_label=ft.Text('',size=12,color=D.MUTED)
    workspace_previous=ft.IconButton(ft.Icons.CHEVRON_LEFT,tooltip='Предыдущая страница модов',disabled=True)
    workspace_next=ft.IconButton(ft.Icons.CHEVRON_RIGHT,tooltip='Следующая страница модов',disabled=True)
    workspace_game=D.dropdown(label='Фильтр по игре',value='all',width=210,dense=True,options=[ft.dropdown.Option('all','Все игры')])
    workspace_selected=D.dropdown(label='Фильтр по выбору',value='all',width=180,dense=True,options=[
        ft.dropdown.Option('all','Все моды'),ft.dropdown.Option('checked','Только отмеченные'),
        ft.dropdown.Option('unchecked','Только неотмеченные')])
    workspace_sort=D.dropdown(label='Сортировка модов',value='original',width=205,dense=True,options=[
        ft.dropdown.Option('original','Порядок добавления'),ft.dropdown.Option('name_asc','Название: A–Z'),
        ft.dropdown.Option('name_desc','Название: Z–A'),ft.dropdown.Option('game','Игра'),
        ft.dropdown.Option('id_asc','Mod ID: по возрастанию'),ft.dropdown.Option('id_desc','Mod ID: по убыванию')])
    workspace_reset=ft.TextButton('Сбросить фильтры',icon=ft.Icons.FILTER_ALT_OFF)
    workspace_filters=ft.Row([workspace_game,workspace_selected,workspace_sort,workspace_reset],
                             data='workspace_filters',wrap=True,spacing=D.GAP,visible=False)
    workspace_filter_toggle=ft.TextButton('Фильтры и сортировка',icon=ft.Icons.FILTER_LIST)

    def toggle_workspace_filters(e=None):
        workspace_filters.visible=not workspace_filters.visible
        workspace_filter_toggle.icon=ft.Icons.EXPAND_LESS if workspace_filters.visible else ft.Icons.FILTER_LIST
        redraw()

    workspace_filter_toggle.on_click=toggle_workspace_filters
    workspace_pager=ft.Row([workspace_previous,workspace_page_label,workspace_next],wrap=True)
    workspace_navigation=ft.Container(bgcolor=D.SURFACE,border_radius=D.RADIUS,padding=8,visible=False,content=ft.Column([
        ft.Row([workspace_query,workspace_filter_toggle],wrap=True,spacing=D.GAP),
        workspace_filters,workspace_pager],spacing=4))
    workflow_summary = D.summary_text('Выберите источник: открытые вкладки, закладки, ссылки или мои списки.',data='workspace_summary',color=D.MUTED)
    batch_progress = ft.ProgressBar(value=0, visible=False, color=D.ACCENT, bgcolor=D.FIELD)
    workspace_batch_count=ft.Text('',size=D.CAPTION_SIZE,color=D.MUTED,visible=False)
    setup_opened = {'value': False}  # the person opened the browser setup panel themselves
    workflow_count = ft.Text('0 найденных модов', size=12, color=D.MUTED)
    list_source = ft.Text('Источник списка: пока не выбран', size=12, color=D.MUTED)
    picker_status = ft.Text('', size=12, color=D.MUTED)
    source_mode = D.dropdown(label='Как собирать список', width=265, dense=True,
        bgcolor=D.SURFACE, fill_color=D.SURFACE, color=D.TEXT, border_color=D.BORDER,
        options=[ft.dropdown.Option('replace', 'Заменять список'),
                 ft.dropdown.Option('append', 'Объединять источники')],
        value='append' if config.get('merge_sources') is True else 'replace')
    collection_name = D.text_field(label='Название нового списка', max_length=80, dense=True,
                                   bgcolor=D.SURFACE, filled=True, border_color=D.BORDER, color=D.TEXT)
    collection_rows = ft.ListView(height=52, spacing=4, padding=4, build_controls_on_demand=False,
                                  expand=False, auto_scroll=False)
    collection_selection = {'name': None}
    collection_records = []
    collection_status = ft.Text('', size=12, color=D.MUTED)
    collection_load_button = ft.Button('Загрузить список', icon=ft.Icons.FOLDER_OPEN, disabled=True)
    collection_update_button = ft.TextButton('Сохранить изменения списка', icon=ft.Icons.SAVE, disabled=True)
    list_toggle = ft.TextButton('Показать список' if layout['list_collapsed'] else 'Скрыть список', icon=ft.Icons.EXPAND_MORE if layout['list_collapsed'] else ft.Icons.EXPAND_LESS)
    start_button = ft.Button('Скачать моды из открытых вкладок', icon=ft.Icons.DOWNLOAD)
    cancel_button = ft.Button('Отмена', icon=ft.Icons.CLOSE, disabled=True, visible=False)
    download_selected_button = ft.Button('Скачать выбранные', icon=ft.Icons.DOWNLOAD, disabled=True, bgcolor=D.PRIMARY, color=D.ON_PRIMARY)
    resume_button = ft.Button('Продолжить загрузку', icon=ft.Icons.PLAY_ARROW, visible=False)
    # What the person has to do in the browser: login or CAPTCHA are never done by the program.
    attention_text = ft.Text('', size=14, weight=ft.FontWeight.W_600, color=D.WARN)
    attention_banner = ft.Container(visible=False, bgcolor=D.WARNING_SURFACE, border_radius=D.RADIUS, padding=14,
        border=ft.Border.all(1, D.WARNING_BORDER),
        content=ft.Column([
            ft.Row([ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, color=D.WARN),
                    ft.Container(expand=True, content=attention_text)], spacing=12),
            resume_button,
        ], spacing=10))
    premium_notice = ft.Container(visible=False, bgcolor=D.WARNING_SURFACE, border_radius=D.RADIUS, padding=12,
        border=ft.Border.all(1, D.WARNING_BORDER),
        content=ft.Row([ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, color=D.WARN, size=20),
                        ft.Container(expand=True, content=ft.Text(PREMIUM_WARNING, size=13, color=D.WARN))], spacing=10))
    disk_text = ft.Text('', size=13, color=D.WARN)
    disk_state = {'told': False}

    def hide_disk_notice(e=None):
        disk_notice.visible = False
        redraw()

    disk_notice = notice(disk_text, ft.TextButton('Скрыть', on_click=hide_disk_notice), visible=False)
    history_message=ft.Text('Не удалось сохранить историю загрузок. Очередь продолжает работу. Проверьте место на диске и доступ к папке data.',size=13,color=D.WARN,data='history_warning')
    history_notice = notice(history_message,
                            ft.TextButton('Сохранить историю повторно', on_click=lambda e: threading.Thread(target=jobs.flush_history, daemon=True).start()),
                            visible=False)
    def sync_history_notice():
        message=('История загрузок повреждена или изменена извне. Исходный файл сохранён. Чтобы сохранить новую историю, переместите старый файл data/history/download-history.json в безопасное место и нажмите «Сохранить историю повторно». Загрузки продолжаются.' if jobs.history_conflict else 'Не удалось сохранить историю загрузок. Очередь продолжает работу. Проверьте место на диске и доступ к папке data.')
        changed=history_notice.visible!=jobs.history_unavailable or source_text(history_message)!=message
        history_notice.visible=jobs.history_unavailable
        if source_text(history_message)!=message:history_message.value=message
        return changed

    requirements_text = ft.Text('', size=13, color=D.WARN)
    requirements_add = ft.Button('Добавить в список', icon=ft.Icons.ADD)
    requirements_fetch = ft.Button('Докачать сейчас', icon=ft.Icons.DOWNLOAD)
    requirements_retry = ft.TextButton('Повторить', icon=ft.Icons.REFRESH, visible=False)
    requirements_hide = ft.TextButton('Скрыть')
    requirements_banner = notice(requirements_text, requirements_add, requirements_fetch, requirements_retry, requirements_hide, visible=False)
    select_all_button = ft.TextButton('Выбрать все', icon=ft.Icons.CHECK_BOX_OUTLINE_BLANK)
    game_folder = D.text_field(label='Папка Data игры (для простой прямой установки)',
                               value=config.get('game_folder',''), expand=True)
    vortex_exe = D.text_field(label='Vortex.exe', value=config.get('vortex_exe') or str(vortex_link.find_vortex() or ''),
                              hint_text=r'C:\Program Files\Black Tree Gaming Ltd\Vortex\Vortex.exe', expand=True)
    manager_status = ft.Text('', size=12, color=D.MUTED)
    vortex_folder = D.text_field(label='Папка загрузок Vortex (если пусто, стандартная)',
                                 value=config.get('vortex_folder') or (config.get('folder','') if config.get('destination_mode') == 'vortex' else ''), expand=True)
    vortex_profile=D.text_field(label='Привязанный ID профиля Vortex',value='',read_only=True,expand=True)
    destination_note = ft.Text('MO2: установка простых модов в выбранный профиль, MO2 должен быть закрыт. '
                               'Vortex: для привязанного профиля архив сохраняется в библиотеке до подтверждения через коннектор. '
                               'В игру: только простые архивы, с резервными копиями.',
                               size=12, color=D.MUTED)


    def target_options():
        return [ft.dropdown.Option('library', 'Только скачать'),
                ft.dropdown.Option('mo2', 'В Mod Organizer 2'),
                ft.dropdown.Option('vortex', 'В Vortex'),
                ft.dropdown.Option('game', 'В папку Data игры (с копией)')]

    def open_setup_if_needed(target, *, navigate=True):
        """The paths are asked for only when something is really missing."""
        try:
            validate_target(target, mo2_ini=mo2_ini.value or '', mo2_profile=mo2_profile.value or '',
                            vortex_folder=vortex_folder.value or '', game_folder=game_folder.value or '',
                            vortex_exe=vortex_exe.value or '', vortex_profile=vortex_profile.value or '')
            settings_alert.visible = False
        except (ValueError, OSError):
            settings_alert.visible = True
            trace.emit('ui.configuration_required', step='target')
            if navigate:
                toggle_destination_options()
            else:
                tell('Не настроен выбранный способ установки. Откройте настройки назначения через шестерёнку.')

    @workspace_action('target')
    def set_target_for_all(e=None):
        plan.set_all_targets(target_for_all.value)
        save_choices()
        persist_config(silent=True)
        open_setup_if_needed(target_for_all.value)
        refresh_workflow()

    target_for_all = D.dropdown(label='Куда для всех модов', width=215, dense=True, text_size=13,
                                 content_padding=ft.Padding.symmetric(horizontal=10, vertical=2), options=target_options(),
                                 value=plan.default_target, on_select=set_target_for_all)

    def update_workflow_controls():
        update_batch_progress()
        start_button.disabled = workflow['running']
        source_mode.disabled = workflow['running']
        cancel_button.disabled = not workflow['running']
        cancel_button.visible = workflow['running']
        selected_count=sum(choice.selected for choice in plan.choices.values())
        download_selected_button.disabled = workflow['running'] or not selected_count
        # A colour of its own would hide that the button is off.
        download_selected_button.bgcolor = None if download_selected_button.disabled else D.PRIMARY
        download_selected_button.color = None if download_selected_button.disabled else D.ON_PRIMARY
        all_selected = bool(plan.items) and selected_count == len(plan.items)
        select_all_button.content = 'Снять выбор' if all_selected else 'Выбрать все'
        select_all_button.icon = ft.Icons.CHECK_BOX if all_selected else ft.Icons.CHECK_BOX_OUTLINE_BLANK
        select_all_button.disabled = workflow['running'] or not bool(plan.items)
        collection_load_button.disabled = workflow['running'] or not collection_selection['name']
        collection_update_button.disabled = workflow['running'] or not collection_selection['name'] or not bool(plan.items)
        resume_button.visible = workflow['running'] and auto_free.state()['paused']
        if profile_state['ready']:
            update_profile_buttons()
            if active['tab']=='profiles':refresh_profile_details()

    def present_now():
        return Present({identity(item) for item in plan.items}, info_state['downloaded'], info_state['installed'])

    def needs_of(item, here):
        info = mod_info.get(identity(item))
        return assess(info, here) if info and requirements_mode.value != 'off' else []

    def requirement_overview():
        return overview([mod_info[identity(item)] for item, _ in plan.chosen() if identity(item) in mod_info], present_now())

    def names_of(needs):
        names = ', '.join(need.name for need in needs[:4])
        return names + (f' и ещё {len(needs) - 4}' if len(needs) > 4 else '')

    def refresh_requirements():
        '''One warning for the whole list. It offers and never insists: downloads go on without an answer.'''
        problem = info_state['error'] and requirements_mode.value != 'off'
        found = requirement_overview() if requirements_mode.value != 'off' else None
        missing = found.required if found and info_state['hidden'] != found.signature else []
        outside = [need for need in found.elsewhere if need.name.casefold() not in info_state['known_elsewhere']] if found else []
        worth_telling = bool(missing or outside)
        requirements_banner.visible = bool(problem or worth_telling)
        requirements_retry.visible = bool(problem)
        requirements_add.visible = requirements_fetch.visible = bool(missing)
        requirements_fetch.disabled = workflow['running']
        lines = []
        if problem:
            lines.append(f"Не удалось узнать требования модов: {info_state['error']}.")
            lines.append('Они указаны на странице каждого мода. Скачивать можно и так.')
        if worth_telling:
            if missing:
                lines.append(f'Моды из списка требуют других модов, которых у вас нет ({len(missing)}): {names_of(missing)}.')
            if outside:
                lines.append(f'Вне Nexus, проверьте сами: {names_of(outside)}.')
            lines.append('Это подсказка: скачать можно и без них.')
        requirements_text.value = '\n'.join(lines)

    def stage_color(stage):
        if 'Ошибка' in stage:
            return BAD
        if stage=='Требует Vortex':return D.WARN
        return GOOD if stage in DONE_STAGES else ACCENT

    def file_panel(item, pref):
        ident = identity(item)
        panel = []
        if ident in file_loading:
            panel.append(ft.Text('Получаем список файлов Nexus…', color=D.MUTED, size=12))
        elif ident in file_errors:
            panel.append(ft.Text(file_errors[ident], color=D.WARN, size=12))
            if not (key.value or '').strip():
                panel.append(ft.TextButton('Открыть настройки Nexus', on_click=open_key_settings))
            else:
                panel.append(ft.TextButton('Обновить список', on_click=lambda e, ref=item: reload_files(ref)))
        elif ident in file_catalogs:
            records = file_catalogs[ident]
            try:
                chosen_ids = {f['file_id'] for f in pref.resolve(records)} if pref.mode == 'auto' else set(pref.file_ids)
            except ValueError as exc:
                chosen_ids = set(pref.file_ids)
                panel.append(ft.Text(str(exc), size=11, color=D.WARN))
            panel.append(ft.Row([
                ft.Text('Файлы и версии', size=14, weight=ft.FontWeight.BOLD),
                ft.TextButton('Сбросить: последняя MAIN', on_click=lambda e, ref=item: reset_files(ref)),
                ft.TextButton('Обновить список', on_click=lambda e, ref=item: reload_files(ref)),
            ], wrap=True))
            if not records:
                panel.append(ft.Text('Nexus не вернул файлов для этого мода.', color=D.MUTED))
            by_category = {}
            for record in records:
                by_category.setdefault(record['category_name'], []).append(record)
            for cat, group in by_category.items():
                panel.append(ft.Text(f'{CATEGORY_LABELS.get(cat, cat)} · {len(group)}',
                                     size=12, color=D.MUTED, weight=ft.FontWeight.W_600))
                for record in group:
                    fid = record['file_id']
                    @workspace_action('file')
                    def choose_file(e, ref=item, selected_file=fid):
                        choice_file = file_preferences.setdefault(identity(ref), FileChoice())
                        try:
                            choice_file.toggle(selected_file, bool(e.control.value), file_catalogs[identity(ref)])
                            save_choices()
                        except ValueError as exc:
                            tell(str(exc))
                        refresh_workflow()
                    mb = (record['size_kb'] / 1024) if record['size_kb'] else 0
                    detail_file = f"Версия {record['version']} · #{fid}" + (f' · {mb:.1f} МБ' if mb else '')
                    panel.append(ft.Container(
                        bgcolor=D.SURFACE, padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                        border_radius=D.RADIUS,
                        content=ft.Row([
                            ft.Checkbox(value=fid in chosen_ids, disabled=workflow['running'] or not record['available'],
                                        on_change=choose_file, active_color=D.ACCENT),
                            ft.Column([
                                ft.Text(record['name'], size=12, color=D.TEXT, max_lines=2),
                                ft.Text(record['file_name'], color=D.SUBTLE, size=11, max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS),
                                ft.Text(detail_file + (' · архивная/удалённая версия: Nexus не разрешает скачивать' if not record['available'] else ''),
                                        color=D.SUBTLE, size=11)
                            ], expand=True, spacing=3),
                        ], spacing=5)))
            main_count = sum(1 for record in records if record['file_id'] in chosen_ids and
                             record['category_name'] in ('MAIN', 'OLD_VERSION'))
            if main_count > 1:
                panel.append(ft.Text('Внимание: выбрано несколько основных вариантов. '
                                     'Проверьте их совместимость перед установкой.',
                                     color=D.WARN, size=11))
            panel.append(ft.Text('Отмеченные файлы скачиваются отдельно. '
                                 'Изменения сохраняются после перезапуска.',
                                 size=11, color=D.SUBTLE))
        return panel

    def open_files(ref):
        trace.emit('ui.action', step='file', mod_id=ref['mod_id'])
        if workflow['running']:
            tell('Изменить файлы можно перед началом следующей загрузки.')
            return
        ref_id = identity(ref)
        if ref_id in file_expanded:
            file_expanded.remove(ref_id)
            refresh_workflow()
            return
        file_expanded.add(ref_id)
        if ref_id in file_catalogs:
            refresh_workflow()
            return
        if not (key.value or '').strip():
            file_errors[ref_id] = 'Для выбора версий сначала введите Nexus API Key в разделе «Профили → Nexus Mods».'
            refresh_workflow()
            return
        if ref_id in file_loading:
            return
        file_loading.add(ref_id)
        refresh_workflow()
        def load_files(ref=ref):
            try:
                records = NexusClient(key.value.strip()).files(ref['game'], ref['mod_id'])
                return ('file_catalog', ref, catalog(records), '')
            except Exception as exc:
                return ('file_catalog', ref, [], str(exc))
        background(load_files)

    def reload_files(ref):
        if workflow['running']:
            return
        file_catalogs.pop(identity(ref), None)
        file_errors.pop(identity(ref), None)
        file_expanded.discard(identity(ref))
        open_files(ref)

    @workspace_action('file')
    def reset_files(ref):
        file_preferences.setdefault(identity(ref), FileChoice()).reset()
        save_choices()
        refresh_workflow()

    def toggle_requirements(ident):
        requirement_open.symmetric_difference_update({ident})
        refresh_workflow()

    def open_mod_page(url):
        trace.emit('ui.action', step='mod_page')
        from urllib.parse import urlsplit
        parsed = urlsplit(url)
        if parsed.scheme not in ('http', 'https'):
            return
        if parsed.hostname in ('www.nexusmods.com', 'nexusmods.com'):
            opened, reason = open_nexus_window(url)
            if opened:
                return
        webbrowser.open(url)

    def mod_row(item, states, job_ids, file_jobs, here):
        ident = identity(item)
        choice = plan.choices[ident]
        stage, detail = states.get(ident, ('Не выбран' if not choice.selected else 'Готов к загрузке', ''))
        if ident in job_ids and jobs is not None:
            job = jobs.items.get(job_ids[ident])
            if job:
                jobstage = {'queued':'В очереди','downloading':'Скачивается','finished':'Архив скачан',
                         'cancelled':'Отменено','failed':'Ошибка','interrupted':'Прервано'}.get(job.state,stage)
                if stage not in ('Готово', 'Передано Vortex', 'Требует Vortex', 'Установлен MO2', 'Требует MO2', 'Установлен в игру', 'Ошибка установки', 'Устанавливается'):
                    stage = jobstage
                if stage not in ('Готово', 'Передано Vortex', 'Требует Vortex', 'Установлен MO2', 'Требует MO2', 'Установлен в игру', 'Ошибка установки', 'Устанавливается'):
                    if job.total: detail = f'{job.progress * 100 // job.total} % · {job.filename}'
                    elif job.error: detail = job.error[:160]
        job_ids_for_mod = file_jobs.get(ident,())
        if len(job_ids_for_mod) > 1:
            associated = [jobs.items.get(jid) for jid in job_ids_for_mod]
            done = sum(1 for j in associated if j and j.state == 'finished')
            failed = sum(1 for j in associated if j and j.state in ('failed', 'cancelled'))
            stage = f'Файлы: {done}/{len(associated)} скачано'
            if failed:
                stage += f' · ошибок: {failed}'
            active_file = next((j.filename for j in associated if j and j.state == 'downloading'), '')
            detail = active_file or detail
        pref = file_preferences.setdefault(ident, FileChoice())
        explicit = item.get('file_ids') or []
        if pref.mode == 'manual':
            file_label = f'Выбрано файлов: {len(pref.file_ids)}'
        elif explicit:
            file_label = 'Файл из вкладки/ссылки: ' + ', '.join(f'#{fid}' for fid in explicit)
        else:
            file_label = 'Основной файл, последняя версия'
        info = mod_info.get(ident)
        facts = [info.game_name if info and info.game_name else item['game'], f"#{item['mod_id']}"]
        if info and info.version:
            facts.append(f'версия {info.version}')
        if info and info.size_kb:
            facts.append(size_text(info.size_kb * 1024))
        for source_label, members in source_members.items():
            if ident in members:
                facts.append(source_label)
        if ident in imported_bookmarks:
            facts.append('Из закладок')
        needs = needs_of(item, here)
        files_open, needs_open = ident in file_expanded, ident in requirement_open and bool(needs)
        shown = (id(item), item.get('title'), choice.selected, choice.target, stage, detail, file_label, workflow['running'], tuple(facts),
                 tuple((need.name, need.state, need.optional, need.where,need.note,need.game,need.mod_id,need.url) for need in needs),files_open,needs_open)
        remembered = row_memory.get(ident)
        if remembered and not files_open and not needs_open:
            prior,row=remembered
            if prior==shown:
                return row
            # Retain native focus targets for presentation-only changes.
            # A change in the presence of the optional detail line, the
            # workflow lock, requirements or expanded panels still rebuilds.
            if prior[:2]==shown[:2] and prior[7:]==shown[7:] and bool(prior[5])==bool(detail):
                identity_row,action_row,file_text,*detail_rows=row.content.controls
                if prior[2]!=choice.selected:
                    row.bgcolor=D.SELECTED if choice.selected else D.ROW
                    row.border=ft.Border.all(1,D.SELECTION_BORDER if choice.selected else D.BORDER)
                    identity_row.controls[0].content.value=choice.selected
                if prior[3]!=choice.target:
                    action_row.controls[0].value=choice.target
                if prior[4]!=stage:
                    stage_text=action_row.controls[-1]
                    stage_text.value=stage
                    stage_text.color=stage_color(stage)
                if prior[6]!=file_label:
                    file_text.value=file_text.tooltip=file_label
                if detail and prior[5]!=detail:
                    detail_rows[0].value=detail_rows[0].tooltip=detail
                row_memory[ident]=(shown,row)
                return row
        @workspace_action('select')
        def toggle(e, ref=item):
            plan.update(ref, selected=bool(e.control.value))
            save_choices()
            refresh_workflow()
        @workspace_action('target')
        def set_destination(e, ref=item):
            plan.update(ref, target=e.control.value)
            save_choices()
            open_setup_if_needed(e.control.value, navigate=False)
            refresh_workflow()
        badge = requirement_chip(needs, lambda e, chosen=ident: toggle_requirements(chosen))
        extra = []
        if files_open:
            extra += file_panel(item, pref)
        if needs_open:
            extra.append(requirement_panel(needs, on_add=lambda need: add_requirements([need]), on_page=open_mod_page))
        title=clean_mod_title(item.get('title'), item['game'], item['mod_id'])
        facts_text=' · '.join(facts)
        row = ft.Container(data={'kind':'workspace_mod','game':item['game'],'mod_id':item['mod_id']},
            bgcolor=D.SELECTED if choice.selected else D.ROW, padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            border=ft.Border.all(1, D.SELECTION_BORDER if choice.selected else D.BORDER),
            border_radius=D.RADIUS,
            content=ft.Column([
                ft.Row([
                    ft.Semantics(label=f"{title} · {item['game']} #{item['mod_id']}",
                        content=ft.Checkbox(value=choice.selected, on_change=toggle, active_color=D.ACCENT,
                                            tooltip='Выбрать мод для загрузки')),
                    ft.Column([
                        ft.Text(title, size=14, color=D.TEXT, weight=ft.FontWeight.W_600, max_lines=2,
                                overflow=ft.TextOverflow.ELLIPSIS, tooltip=title),
                        ft.Text(facts_text, size=D.CAPTION_SIZE, color=D.MUTED, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS, tooltip=facts_text),
                    ], expand=True, spacing=1),
                    ft.IconButton(ft.Icons.OPEN_IN_NEW, icon_size=18, icon_color=D.MUTED, tooltip='Открыть страницу мода',
                                  visual_density=ft.VisualDensity.COMPACT,
                                  on_click=lambda e, url=item['url']: open_mod_page(url)),
                    ft.IconButton(ft.Icons.REMOVE_CIRCLE_OUTLINE, tooltip='Убрать мод из списка', disabled=workflow['running'],
                                  on_click=lambda e, ref=item: remove_from_workspace(ref)),
                ], spacing=D.GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Row([
                    D.dropdown(label='Куда установить', value=choice.target, width=215, dense=True, text_size=12,
                                content_padding=ft.Padding.symmetric(horizontal=10, vertical=2),
                                options=target_options(), on_select=set_destination),
                    ft.TextButton('Файлы / версии', icon=ft.Icons.FOLDER_OPEN, disabled=workflow['running'],
                                  style=ft.ButtonStyle(visual_density=ft.VisualDensity.COMPACT, padding=ft.Padding.symmetric(horizontal=6, vertical=0)),
                                  on_click=lambda e, ref=item: open_files(ref)),
                    *([badge] if badge else []),
                    ft.Text(stage, size=D.CAPTION_SIZE, color=stage_color(stage)),
                ], wrap=True, spacing=D.GAP, run_spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Text(file_label, size=D.CAPTION_SIZE, color=D.MUTED, max_lines=2,
                        overflow=ft.TextOverflow.ELLIPSIS, tooltip=file_label),
                *([ft.Text(detail, size=D.CAPTION_SIZE, color=D.SUBTLE, max_lines=2,
                           overflow=ft.TextOverflow.ELLIPSIS, tooltip=detail)] if detail else []),
                *extra,
            ], spacing=4))
        row_memory[ident] = (shown, row)
        return row

    def refresh_workflow():
        session = workflow['current']
        workflow_count.value = f'{len(plan.items)} найденных модов · {sum(c.selected for c in plan.choices.values())} выбрано'
        if active['tab']!='start':
            row_memory.clear()
            workflow_rows.controls.clear()
            update_workflow_controls()
            redraw()
            return
        refresh_requirements()
        games=sorted({item['game'] for item in plan.items})
        if {o.key for o in workspace_game.options}!={'all',*games}:
            workspace_game.options=[ft.dropdown.Option('all','Все игры'),*(ft.dropdown.Option(g) for g in games)]
        if workspace_game.value not in {'all',*games}:workspace_game.value='all'
        titles={ident:info.name for ident,info in mod_info.items() if info.name}
        view=workspace_view.make_page(plan.items,workspace_query.value or '',workspace_page_state['number'],
            game=None if workspace_game.value=='all' else workspace_game.value,selection=workspace_selected.value,
            sort=workspace_sort.value,choices=plan.choices,titles=titles)
        workspace_page_state.update(number=view.number,view=view)
        workspace_navigation.visible=workflow_rows.visible and bool(plan.items)
        workspace_pager.visible=view.pages>1 or view.matched!=view.total
        workspace_filter_toggle.content=('Фильтры и сортировка · активно' if
            (workspace_game.value!='all' or workspace_selected.value!='all' or workspace_sort.value!='original')
            else 'Фильтры и сортировка')
        if not plan.items and not workspace_sources.visible:
            set_workspace_sources(True)
        workspace_previous.disabled=view.number<=1
        workspace_next.disabled=view.number>=view.pages
        workspace_page_label.value='Страница модов {} из {} · {} из {}'.format(view.number,view.pages,view.matched,view.total)
        if not workflow_rows.visible:
            row_memory.clear()
            workflow_rows.controls.clear()
        elif not plan.items:
            row_memory.clear()
            workflow_rows.controls[:] = [ft.Container(
                bgcolor=D.SURFACE, padding=20, border_radius=D.RADIUS,
                content=ft.Column([
                    ft.Text('Добавьте моды из одного или нескольких источников, затем отметьте нужные.', color=D.SUBTLE),
                    ft.Text('Найти можно моды из открытых вкладок браузера. А ещё можно вставить ссылки на них, сразу много.', color=D.SUBTLE, size=12),
                ], spacing=6))]
        elif not view.items:
            row_memory.clear()
            workflow_rows.controls[:]=[ft.Text('В рабочем списке нет модов по этому запросу.',color=D.MUTED)]
        else:
            states,job_ids,file_jobs=session.presentation_snapshot() if session else ({},{},{})
            file_jobs=workspace_view.index_file_jobs(file_jobs)
            here=present_now()
            workspace_view.retain_rows(row_memory,view.items,identity)
            rows=[mod_row(item,states,job_ids,file_jobs,here) for item in view.items]
            if len(rows)!=len(workflow_rows.controls) or any(a is not b for a,b in zip(rows,workflow_rows.controls)):
                workflow_rows.controls[:]=rows
        update_workflow_controls()
        redraw()

    def workspace_search_changed(e=None):
        workspace_page_state['number']=1
        refresh_workflow()

    def turn_workspace_page(delta):
        workspace_page_state['number']=max(1,workspace_page_state['number']+delta)
        refresh_workflow()

    def reset_workspace_filters(e=None):
        workspace_query.value=''
        workspace_game.value=workspace_selected.value='all'
        workspace_sort.value='original'
        workspace_search_changed()

    workspace_game.on_select=workspace_selected.on_select=workspace_sort.on_select=workspace_search_changed
    workspace_reset.on_click=reset_workspace_filters
    workspace_query.on_change=workspace_search_changed
    workspace_previous.on_click=lambda e:turn_workspace_page(-1)
    workspace_next.on_click=lambda e:turn_workspace_page(1)

    def export_diagnostics(e=None):
        trace.emit('app.export_requested')
        try:
            archive = trace.export()
            import os, subprocess, sys
            if sys.platform == 'win32':
                os.startfile(str(archive.parent))
                focus_explorer(archive.parent)
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', str(archive.parent)])
            else:
                subprocess.Popen(['xdg-open', str(archive.parent)])
            tell('Журнал сохранён: data/logs/diagnostics-for-support.zip. Пришлите этот ZIP для анализа.')
        except Exception as exc:
            trace.emit_exception(exc, area='export')
            tell('Не удалось создать или открыть отчёт. Откройте раздел «Журнал» для подробностей.')

    def tell(message, *, severity=None):
        value = str(message)[:650]
        status.value = value
        low = value.casefold()
        severity = severity or ('error' if low.startswith(('ошибка', 'не удалось', 'удаление остановлено')) else
                    'warning' if low.startswith(('не настроен', 'внимание', 'сначала', 'нет соединения')) else
                    'success' if low.startswith(('готово:', 'сохранено', 'получено', 'список сохранён', 'удалено')) else 'info')
        status_icon.icon,status.color=D.STATUS_STYLES[severity]
        status_icon.color=status.color
        if severity != 'info':
            trace.emit({'error':'ui.user_error','warning':'ui.user_warning','success':'ui.user_success'}[severity])
        redraw()

    def announce(title, message):
        """For the person who is not looking at the window just now."""
        if notify_opt.value:
            notify(screen.text(title), screen.text(str(message)), page.title)

    def persist():
        if profile_state['registry']['active']!=profiles.DEFAULT:
            save_active_profile()
            return
        PACK_FILE.parent.mkdir(parents=True, exist_ok=True)
        save_pack(PACK_FILE, entries)

    # Each launch starts with an empty working list. Earlier downloads stay on the «Загрузки» tab.
    # Rows of the list are built only from what plan holds: a new list starts from nothing.
    plan.replace(entries)
    choice_file = STATE_DIR / 'config' / 'mod-choices.json'
    def save_choices():
        if profile_state['registry']['active']!=profiles.DEFAULT:
            return save_active_profile()
        try:
            saved_choices = json.loads(choice_file.read_text(encoding='utf-8'))
            content = saved_choices if isinstance(saved_choices, dict) else {}
        except (OSError, ValueError):
            content = {}
        # Keep settings for mods not included in the current browser scan.
        content.update({f'{g}:{mid}': {'selected': choice.selected, 'target': choice.target,
                                      'files': file_preferences.get((g, mid), FileChoice()).as_dict()}
                        for (g, mid), choice in plan.choices.items()})
        choice_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = choice_file.with_suffix('.tmp')
        tmp.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(choice_file)
        save_active_profile()

    def restore_choices(skip=()):
        if profile_state['registry']['active']!=profiles.DEFAULT:
            return
        try:
            saved = json.loads(choice_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        if not isinstance(saved, dict):
            return
        for item in plan.items:
            if identity(item) in skip:
                continue
            choice = saved.get(f"{item['game']}:{item['mod_id']}", {})
            if isinstance(choice, dict):
                try:
                    # A destination chosen for the whole list outweighs the one remembered for a mod.
                    plan.update(item, selected=choice.get('selected'),
                                target=choice.get('target') if plan.default_target == 'library' else None)
                    file_preferences[identity(item)] = FileChoice.from_dict(choice.get('files'))
                except ValueError:
                    continue
    restore_choices()

    def capture_workspace():
        prefs = {ident: pref for ident,pref in file_preferences.items() if ident in plan.choices}
        return deepcopy((plan.items, plan.choices, plan.default_target, prefs,
                         source_members, imported_bookmarks, source_text(list_source), source_mode.value))

    def restore_workspace(state):
        items, choices, default, prefs, members, bookmarks, label, mode = deepcopy(state)
        ui_actions.cancel()
        picker_request['id'] = None
        auto_scan['done'] = True
        affected = set(plan.choices) | set(choices)
        plan.items, plan.choices, plan.default_target = items, choices, default
        entries[:] = items
        for ident in affected:
            file_preferences.pop(ident,None)
        file_preferences.update(prefs)
        source_members.clear()
        source_members.update(members)
        imported_bookmarks.clear()
        imported_bookmarks.update(bookmarks)
        list_source.value, source_mode.value = label, mode
        target_for_all.value = default
        workflow['current'] = WorkflowSession(entries)
        row_memory.clear()
        save_choices()
        persist()
        persist_config(silent=True)
        look_up_mods(entries)
        refresh_workflow()

    @archive_operation
    def replay_action(redo=False):
        if history_travel.active:
            tell('Сначала завершите переход по истории.')
            return
        if native_install_queue.active or workflow['running'] or jobs.busy() or integrity_busy() or installing_jobs or archive_check_state['busy'] or manager_bridge.busy() or undo_history.pending_move is not None:
            tell('Сначала завершите текущую загрузку и установку.')
            return
        try:
            stack = undo_history.future if redo else undo_history.past
            label = HISTORY_LABELS.get(stack[-1].label,stack[-1].label) if stack else ''
            if undo_history.move(redo):
                trace.emit('ui.action', step='redo' if redo else 'undo')
                refresh_workflow()
                refresh_library()
                refresh_present()
                tell(('Действие повторено.' if redo else 'Действие отменено.') + ' ' + label)
            elif undo_history.pending_move is not None:
                native_analysis.visible=False
                trace.emit('ui.manager_action',step='manager_bridge_'+manager_bridge.pending['op'],status='pending')
                tell('Подтвердите отмену или повтор в исходном менеджере модов.')
        except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
            undo_history.note('replay_failed', failed=True)
            tell(f'Не удалось восстановить действие: {exc}')

    @archive_operation
    def advance_history_travel():
        if history_travel.state!='ready':
            return
        if workflow['running'] or jobs.busy() or manager_bridge.busy() or (archive_check_state['busy'] or integrity_busy()):
            history_travel.stop()
        else:
            try:
                before=history_travel.completed
                history_travel.step()
                if history_travel.completed>before:
                    trace.emit('ui.action',step='redo' if history_travel.plan.redo else 'undo')
                    refresh_workflow()
                    refresh_library()
                    refresh_present()
                elif history_travel.state=='waiting':
                    native_analysis.visible=False
                    trace.emit('ui.manager_action',step='manager_bridge_'+manager_bridge.pending['op'],status='pending')
                    tell('Подтвердите отмену или повтор в исходном менеджере модов.')
            except (OSError,ValueError,RuntimeError,TypeError,KeyError) as exc:
                history_travel.fail()
                undo_history.note('replay_failed',failed=True)
                tell(f'Не удалось восстановить действие: {exc}')
        if not history_travel.active:
            trace.emit('ui.action',step='history_travel',status='ok' if history_travel.state=='done' else 'failed')
            action_view_revision['value']=-1
            if history_travel.state=='done':
                tell('Переход по истории завершён.',severity='success')
            elif history_travel.state=='stopped':
                tell('Переход по истории остановлен.',severity='warning')
        redraw()

    undo_button.on_click = lambda e: replay_action()
    redo_button.on_click = lambda e: replay_action(True)

    def track_source(items, source, append):
        if not append:
            source_members.clear()
            imported_bookmarks.clear()
        labels = {'Источник списка: открытые вкладки': 'Из открытых вкладок',
                  'Источник списка: ссылки или JSON': 'Из ссылок / JSON',
                  'Источник списка: мои списки': 'Из моих списков',
                  'Источник списка: восстановленная очередь': 'Из восстановленной очереди'}
        if source in labels and items:
            source_members.setdefault(labels[source], set()).update(identity(item) for item in items)
        if append and not items:
            return
        if append and (len(source_members) + bool(imported_bookmarks)) > 1:
            list_source.value = 'Источник списка: несколько источников'
        else:
            list_source.value = source if items else 'Источник списка: пока не выбран'

    def apply_workspace_items(items, source, append=False, saved=None):
        items = normalize_entries(items)
        previous = {identity(item) for item in plan.items} if append else set()
        track_source(items, source, append)
        # An unchecked mod in a saved collection must not add files to an
        # already selected mod. A saved manual choice overrides stale link IDs.
        incoming_items = []
        for item in items:
            ident = identity(item)
            if saved is not None and ident in previous:
                selected, _target, pref = saved[ident]
                if not selected:
                    continue
                if pref.mode == 'manual':
                    item = {**item, 'file_ids': list(pref.file_ids)}
            incoming_items.append(item)
        entries[:] = plan.merge(plan.items, incoming_items) if append else plan.replace(incoming_items)
        restore_choices(skip=previous)
        for item in incoming_items:
            ident = identity(item)
            ids = item.get('file_ids', [])
            if ident in previous:
                # Preserve existing checkbox/destination; combine explicit versions.
                pref = file_preferences.get(ident)
                if ids and pref and pref.mode == 'manual':
                    file_preferences[ident] = FileChoice('manual', tuple(dict.fromkeys([*pref.file_ids, *ids])))
            elif saved is not None:
                selected, target, pref = saved[ident]
                plan.update(item, selected=selected, target=target)
                file_preferences[ident] = FileChoice.from_dict(pref.as_dict())
            elif append:
                plan.update(item, selected=True)
                if ids:
                    file_preferences[ident] = FileChoice()
        return len(items)

    @workspace_action('import')
    def add(items, source='Источник списка: ссылки или JSON', *, append=None, saved=None):
        """Import into the workspace according to the explicit source mode."""
        if workflow['running']:
            tell('Поиск или загрузка уже выполняется. Для остановки нажмите «Отмена».')
            return False
        auto_scan['done'] = True
        ui_actions.cancel()
        picker_request['id'] = None
        append = source_mode.value == 'append' if append is None else append
        items,excluded=profile_items(items)
        if excluded and not items:
            tell('В импорте нет модов активной игры. Рабочий список сохранён.')
            return False
        apply_workspace_items(items, source, append, saved)
        trace.emit('ui.scan_results', count=len(entries))
        save_choices()
        row_memory.clear()
        persist()
        look_up_mods(plan.items)
        fold_setup_for_list()
        workflow['current'] = WorkflowSession(entries)
        workflow['running'] = False
        workflow_summary.value = f'Добавлено модов: {len(entries)}. Снимите лишние галочки и нажмите «Скачать выбранные».'
        refresh_workflow()
        tell(f'Новый список: {len(entries)} модов. История и скачанные файлы сохранены.')
        if excluded:tell('Пропущено модов других игр: {}.'.format(excluded))
        return True

    @workspace_action('bookmark_import')
    def import_bookmarks(items, mode):
        """Apply explicit bookmark choices only while the workspace is idle."""
        if workflow['running']:
            return 409, {'error': 'workflow_busy'}
        items,excluded=profile_items(items)
        if excluded and not items:
            tell('В импорте нет модов активной игры. Рабочий список сохранён.')
            return 409,{'error':'profile_game_mismatch'}
        trace.emit('ui.action', step='bookmark_import', count=len(items))
        previous = {identity(item) for item in plan.items} if mode == 'append' else set()
        if mode == 'replace':
            imported_bookmarks.clear()
            source_members.clear()
        imported_bookmarks.update(identity(item) for item in items)
        source_mode.value = mode
        list_source.value = 'Источник списка: закладки + предыдущий список' if previous else 'Источник списка: закладки браузера / HTML'
        entries[:] = plan.merge(plan.items, items) if mode == 'append' else plan.replace(items)
        # Keep the existing in-memory choices; restore only newly imported mods.
        restore_choices(skip=previous)
        for item in items:
            ident = identity(item)
            plan.update(item, selected=True)
            if ident in previous:
                # Do not silently override an existing manual file selection;
                # include explicitly selected bookmark file IDs in it.
                pref = file_preferences.get(ident)
                if pref and pref.mode == 'manual' and item.get('file_ids'):
                    file_preferences[ident] = FileChoice('manual', tuple(dict.fromkeys([*pref.file_ids, *item['file_ids']])))
            else:
                plan.update(item, selected=True)
                if item.get('file_ids'):
                    file_preferences[ident] = FileChoice()
        auto_scan['done'] = True
        save_choices()
        persist()
        row_memory.clear()
        look_up_mods(items)
        fold_setup_for_list()
        import_options.visible = False
        bookmark_options.visible = False
        collection_panel.visible = False
        workflow['current'] = WorkflowSession(entries)
        trace.emit('ui.scan_results', count=len(entries))
        workflow_summary.value = f'Модов из закладок: {len(items)}. Всего в списке: {len(entries)}.'
        ui_actions.cancel()
        picker_request['id'] = None
        change_tab('start')
        refresh_workflow()
        tell(f'Получено из закладок: {len(items)}. Выбрано для загрузки: {len(plan.chosen())}. Проверьте список и нажмите «Скачать выбранные».')
        page.run_task(bring_workspace_forward)
        if excluded:tell('Пропущено модов других игр: {}.'.format(excluded))
        return 200, {'mode': mode, 'accepted': len(items), 'total': len(entries)}

    def add_text(e=None):
        trace.emit('ui.action', step='links')
        links = extract_mod_links(link_field.value or '')
        if not links:
            tell('Не найдены страницы модов Nexus. Скопируйте URL из адресной строки браузера.')
            return
        if not add([{'url': u} for u in links]):
            return
        link_field.value = ''
        import_options.visible = False  # the list below is what matters now
        bookmark_options.visible = False
        redraw()

    def fill_titles(items):
        """A pasted link has no mod name. With an API key, ask Nexus for the names in the background."""
        apikey = (key.value or '').strip()
        missing = [item for item in items
                   if clean_mod_title(item.get('title'), item['game'], item['mod_id']) == f"Мод #{item['mod_id']}"]
        if not apikey or not missing:
            return
        def work():
            try:
                client = NexusClient(apikey)
                for item in missing:
                    if not any(item is current for current in plan.items):
                        break  # the list was replaced meanwhile
                    item['title'] = str(client.mod(item['game'], item['mod_id']).get('name') or '')[:160]
                    incoming.put(('workflow_refresh',))
            except Exception:
                pass  # only a nicer name: the number stays and nothing else depends on it
            return ('titles_filled',)
        background(work)

    def fold_setup_for_list():
        if plan.items:
            if not setup_opened['value']:
                browser_setup_panel.visible = False
            set_workspace_sources(False)
            import_options.visible=bookmark_options.visible=collection_panel.visible=False

    def look_up_mods(items):
        '''Names, sizes and requirements of the whole list in one request, no key needed. Only a convenience.'''
        wanted = [identity(item) for item in items if identity(item) not in mod_info and identity(item) not in info_state['asked']]
        if not wanted:
            return
        info_state['asked'].update(wanted)
        def work():
            try:
                return ('mod_info', mod_infos(wanted), '', wanted)
            except Exception as exc:  # whatever happens here, downloads do not depend on it
                return ('mod_info', {}, str(exc)[:160], wanted)
        background(work)

    def retry_look_up(e=None):
        info_state['error'] = ''
        look_up_mods(plan.items)
        refresh_workflow()

    def refresh_present():
        '''What is already here, off the window's thread: it reads folders of other programs.'''
        ini, vortex_root = mo2_ini.value or '', vortex_folder.value or ''
        epoch=profile_state['epoch']
        def work():
            downloaded = {(archive.game, archive.mod_id) for session in list_sessions(PATHS['sessions'])
                          for archive in session.archives if archive.game}
            return ('present', downloaded, installed_mods(ini, vortex_root),epoch)
        background(work)

    def requirement_targets():
        '''A requirement goes where the mod that needs it goes.'''
        targets = {}
        here = present_now()
        for item, target in plan.chosen():
            info = mod_info.get(identity(item))
            for need in (assess(info, here) if info else ()):
                targets.setdefault(need.key, target)
        return targets

    @workspace_action('import')
    def add_requirements(needs):
        '''Into the list as it stands: nothing else in it changes, and neither does a running download.'''
        allowed,_=profile_items([as_item(need) for need in needs])
        fresh = plan.append(allowed, requirement_targets())
        if fresh:
            entries[:] = plan.items
            persist()
            save_choices()
            look_up_mods(fresh)
            tell(f"Добавлено в список: {plural(len(fresh), 'мод', 'мода', 'модов')}.")
        refresh_workflow()
        return fresh

    def add_missing_requirements(e=None):
        add_requirements(requirement_overview().required)

    def run_outside_list(items, targets):
        '''A download of just these mods. Where a destination is not set up, the file simply stays in its session.'''
        valid, choices = [], {}
        for item in items:
            target = targets.get(identity(item), plan.default_target)
            try:
                validate_target(target, mo2_ini=mo2_ini.value or '', mo2_profile=mo2_profile.value or '',
                                vortex_folder=vortex_folder.value or '', game_folder=game_folder.value or '',
                                vortex_exe=vortex_exe.value or '', vortex_profile=vortex_profile.value or '')
            except (ValueError, OSError):
                target = 'library'
            valid.append(item)
            choices[identity(item)] = target
        persist_config(silent=True)
        launch_batch(valid, choices, pinned=True)

    def fetch_requirements(e=None):
        '''"Докачка": what the list is missing, as a download of its own.'''
        if workflow['running']:
            tell('Сейчас идёт загрузка: докачать можно, когда она закончится.')
            return
        needs = requirement_overview().required
        if not needs or not ready_to_download():
            return
        targets = requirement_targets()
        add_requirements(needs)
        wanted = {need.key for need in needs}
        trace.emit('ui.action', step='requirements')
        run_outside_list([item for item in plan.items if identity(item) in wanted], targets)

    def hide_requirements(e=None):
        found = requirement_overview()
        info_state['hidden'] = found.signature
        info_state['known_elsewhere'].update(need.name.casefold() for need in found.elsewhere)
        persist_config(silent=True)
        refresh_workflow()

    requirements_add.on_click = add_missing_requirements
    requirements_fetch.on_click = fetch_requirements
    requirements_retry.on_click = retry_look_up
    requirements_hide.on_click = hide_requirements

    def retry_job(jid):
        """A failed file goes through the same way as any download: a website link is short-lived."""
        old = jobs.items.get(jid)
        if old is None:
            return
        if workflow['running']:
            tell('Сейчас идёт другая загрузка. Повторите этот файл, когда она закончится.')
            return
        if not ready_to_download():
            return
        ident = (old.game, old.mod_id)
        listed = next((item for item in plan.items if identity(item) == ident), None)
        item = {**(listed or {'game': old.game, 'mod_id': old.mod_id,
                              'url': f'https://www.nexusmods.com/{old.game}/mods/{old.mod_id}'}),
                'file_ids': [old.file_id] if old.file_id else []}
        target = plan.choices[ident].target if listed else 'library'
        trace.emit('ui.action', step='retry')
        persist_config(silent=True)
        launch_batch([item], {ident: target}, pinned=True)
        refresh_jobs()

    def update_batch_progress():
        session=workflow['current']
        counts=session.task_counts() if session is not None and workflow['running'] else {}
        total=sum(counts.values())
        fraction=(counts['done']+counts['failed'])/total if total else 0
        text=('Обработано: {} из {} · Успешно: {} · Ошибок: {} · Осталось: {}'.format(
            counts['done']+counts['failed'],total,counts['done'],counts['failed'],counts['pending'])) if total else ''
        visible=bool(total)
        if visible and jobs is not None:
            transfers, waiting, occupied, reason, delay = jobs.scheduling_status()
            text += '\n' + 'Слоты: {} из {} · Передачи приложения: {} · Ожидают: {}'.format(occupied,jobs.max_workers,transfers,waiting)
            if reason == 'capacity':
                text += '\n' + 'Следующая загрузка ждёт свободного слота.'
            elif reason == 'resources':
                text += '\n' + 'Система не выделила дополнительные потоки. Очередь продолжится с доступными потоками.'
            elif reason in ('gap','cooldown'):
                text += '\n' + '{}: {}'.format(WAIT_TEXT[reason],clock_text(delay))
        summary=source_text(workflow_summary) if workflow['running'] else ''
        changed=(batch_progress.visible!=visible or batch_progress.value!=fraction
                 or source_text(workspace_batch_count)!=text or source_text(batch_text)!=summary)
        if source_text(batch_text)!=summary:batch_text.value=summary
        for bar in (batch_progress,batch_bar):
            bar.visible=visible
            bar.value=fraction
            bar.color=D.WARN if counts.get('failed') else D.ACCENT
        for label in (workspace_batch_count,batch_count):
            label.visible=visible
            label.value=text
        return changed

    def cached_job_rows(items,cache,*,archives=None,show_location=False):
        controls=[]
        retained={}
        locations=HistoryLocations(archives,PATHS['sessions']) if show_location and any(j.state=='finished' for j in items) else None
        for job in items:
            location=locations.locate(job) if locations else None
            stamp=(job,location)
            remembered=cache.get(job.id)
            if remembered is not None and remembered[0]==stamp:
                row=remembered[1]
            else:
                row=job_row(job,on_retry=retry_job,on_cancel=cancel_job,
                            archive_path=location,on_reveal=reveal_file,
                            on_open_folder=open_folder,show_location=show_location)
            retained[job.id]=(stamp,row)
            controls.append(row)
        cache.clear()
        cache.update(retained)
        return controls

    def refresh_jobs(*,archives=None):
        """What is happening now goes first; everything else waits folded in the history."""
        items = jobs.presentation_snapshot() if jobs else ()
        newest = {}
        for job in items:
            newest[(job.game, job.mod_id, job.file_id)] = job
        # A failure of this launch stays in sight until the file is tried again.
        now = [job for job in items if job.state in ('queued', 'downloading')]
        now += [job for job in newest.values() if job.state in RETRYABLE_STATES and job.id >= first_new_job]
        # Keep the actual transfer first; paging never reorders the worker queue.
        now.sort(key=lambda job: job.state!='downloading')
        page_size=50
        pages=max(1,(len(now)+page_size-1)//page_size)
        number=active_job_page['number']=max(1,min(active_job_page['number'],pages))
        start=(number-1)*page_size
        visible_jobs=now[start:start+page_size]
        active_job_summary.value='Очередь: {}–{} из {} · Страница {} из {}'.format(
            start+1 if now else 0,start+len(visible_jobs),len(now),number,pages)
        active_job_navigation.visible=bool(now)
        active_job_previous.disabled=number<=1
        active_job_next.disabled=number>=pages
        if active['tab']=='downloads':
            active_jobs.controls[:]=cached_job_rows(visible_jobs,active_job_rows)
        else:
            active_jobs.controls.clear()
            active_job_rows.clear()
        update_batch_progress()
        batch_card.visible = bool(workflow['running'])
        now_area.visible = bool(now) or batch_card.visible
        history_button.content = f'История загрузок ({len(items)})'
        if history_area.visible and active['tab']=='downloads':
            recent=tuple(reversed(items[-100:]))
            if archives is None:
                archives=ArchiveIndex(PATHS['sessions']).archives if any(j.state=='finished' for j in recent) else []
            history_area.controls[:]=cached_job_rows(recent,history_job_rows,archives=archives,show_location=True)
            if not items:
                history_area.controls.append(ft.Text('Загрузок пока нет.',color=D.SUBTLE))
            elif len(items)>len(recent):
                history_area.controls.insert(0,ft.Text('Показаны последние {} из {} загрузок.'.format(len(recent),len(items)),
                                                      size=D.CAPTION_SIZE,color=D.MUTED))
        else:
            history_area.controls.clear()
            history_job_rows.clear()
        redraw()

    def move_active_job_page(delta):
        active_job_page['number']+=delta
        refresh_jobs(archives=[r.archive for r in library_state['rows']])

    active_job_previous.on_click=lambda e:move_active_job_page(-1)
    active_job_next.on_click=lambda e:move_active_job_page(1)

    def toggle_history(e=None):
        trace.emit('ui.action', step='history')
        history_area.visible = not history_area.visible
        refresh_jobs()

    def cancel_job(jid):
        jobs.cancel(jid)
        refresh_jobs()

    batch_card = ft.Container(visible=False, bgcolor=D.SURFACE, border_radius=D.RADIUS,
                              padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                              content=ft.Column([
                                  ft.Row([batch_text,
                                          ft.TextButton('Отменить загрузку', icon=ft.Icons.CLOSE,
                                                        on_click=lambda e: cancel_workflow())],
                                         spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                                  batch_count,batch_bar], spacing=6))
    now_area = ft.Column([ft.Text('Текущая очередь', size=D.SECTION_SIZE, weight=ft.FontWeight.W_600),
                          batch_card,active_job_navigation,active_jobs], spacing=6, visible=False)
    history_button = ft.TextButton('История загрузок', icon=ft.Icons.HISTORY, on_click=toggle_history,
                                   tooltip='Показать или скрыть завершённые и неудачные загрузки.')

    def delivery_options():
        return {'staging_root': PATHS['staging'], 'journal': PATHS['managed'],
                'mo2_ini': mo2_ini.value or '', 'mo2_profile': mo2_profile.value or '',
                'vortex_folder': vortex_folder.value or '', 'game_folder': game_folder.value or '',
                'vortex_exe': vortex_exe.value or '', 'vortex_profile':vortex_profile.value or '', 'profile_game':active_profile_game()}

    def perform_download(job, progress):
        trace.emit('ui.transfer_started', mod_id=job.mod_id, file_id=job.file_id)
        # All remote API calls happen in the worker thread, never in the Flet UI.
        if job.url:
            # Signed CDN link that the website issued to the user's browser.
            url = job.url
        else:
            try:
                delay = pacer.api_delay()
                if delay and job.cancel.wait(delay):
                    raise DownloadCancelled('Загрузка отменена')
                client = NexusClient(job.apikey)
                if job.filename.endswith('.download'):
                    records = client.files(job.game, job.mod_id)
                    job.filename = next((f['file_name'] for f in records
                        if int(f.get('file_id', -1)) == job.file_id and f.get('file_name')), '')
                    if not job.filename:
                        raise NexusError('Не удалось получить имя выбранного файла Nexus. Загрузка отменена, чтобы не сохранить неправильный архив.')
                url = client.download_links(job.game, job.mod_id, job.file_id,
                                            job.key, job.expires, job.user_id)
            except NexusRateLimited:
                pacer.cool_down()
                trace.emit('ui.rate_limited', mod_id=job.mod_id, file_id=job.file_id)
                raise
            except NexusError:
                # The API refused: the website may still offer the file to the browser.
                if auto_free_opt.value:
                    job.fallback = 'browser'
                raise
        trace.emit('ui.transfer_link_acquired', mod_id=job.mod_id, file_id=job.file_id)
        try:
            saved = download(url, transfer_folder(job.game, job.mod_id, job.file_id), job.filename or None,
                             on_progress=progress, cancel=job.cancel,
                             file_identity=f'{job.game}-{job.mod_id}-{job.file_id}')
        except RateLimited:
            # The server keeps asking to slow down: hold the whole queue, then let
            # the browser fetch this file with a fresh link.
            pacer.cool_down()
            trace.emit('ui.rate_limited', mod_id=job.mod_id, file_id=job.file_id)
            if job.url:
                job.fallback = 'browser'
            raise
        except LinkRejected:
            if job.url:
                job.fallback = 'browser'
            raise
        finally:
            job.url = None  # short-lived link: never kept after the attempt
        transfer = saved.parent
        saved = place_archive(saved, job.directory,reuse_identical=False)
        job.filename = saved.name
        try:
            transfer.rmdir()
            transfer.parent.rmdir()
        except OSError:
            pass
        trace.emit('ui.transfer_finished', mod_id=job.mod_id, file_id=job.file_id)
        if job.export_directory:
            require_verified(saved,store=integrity_store,game=job.game)
            exported = export_archive(saved, job.export_directory)
            note_location(Path(exported).parent)

    job_notifications=JobNotifications(incoming)
    jobs = DownloadQueue(perform_download, job_notifications.publish,
                         history_path=PATHS['history'],
                         on_history_error=lambda exc: incoming.put(('history_write_failed', exc)),
                         workers=configured_slots(download_slots.value), start_interval=lambda: pacer.preset.gap,
                         start_hold=pacer.cooldown_delay)
    sync_history_notice()
    first_new_job = max(jobs.items, default=0) + 1
    auto_free.gate = jobs.has_capacity
    auto_free.reserve_slot = jobs.reserve_browser_slot
    auto_free.release_slot = jobs.release_browser_slot

    def background(fn):
        def work():
            try:
                result = fn()
                incoming.put(('result', result))
            except Exception as exc:
                incoming.put(('error', str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def account_context():
        # No account capability is shared across keys. Observe programmatic
        # settings changes as well as native text-field events.
        current=(key.value or '').strip()
        if current!=account_state['key']:
            account_state.update(key=current, revision=account_state['revision']+1, premium=None)
        return current, account_state['revision']

    def begin_account_check():
        apikey,_=account_context()
        account_state.update(revision=account_state['revision']+1,premium=None)
        return apikey,account_state['revision']

    def account_changed(e=None):
        account_context()
        redraw()

    key.on_change=account_changed

    def check_key(e=None):
        apikey,revision=begin_account_check()
        if not apikey:
            tell('Введите Personal API Key во вкладке «Настройки».')
            return
        tell('Проверяем аккаунт Nexus…')
        def task():
            try:
                result=account_is_premium(NexusClient(apikey))
                return ('account', revision, result, '')
            except Exception:
                # A server error must never make a stale key look authorized,
                # or expose a credential in the UI or diagnostic journal.
                return ('account', revision, None, 'Не удалось подтвердить аккаунт Nexus. Проверьте ключ, подключение и лимит API.')
        background(task)

    def destination_folder():
        if destination_mode.value == 'mo2' and mo2_ini.value:
            path = Path(mo2_ini.value.strip().strip('"')).expanduser()
            if path.is_dir() or path.name.lower() == 'modorganizer.exe':
                matches = find_mo2_instances([path])
                if len(matches) == 1:
                    mo2_ini.value = str(matches[0])
                elif len(matches) > 1:
                    raise DestinationError('Найдено несколько экземпляров MO2. Выберите нужный ModOrganizer.ini.')
        return str(resolve_destination(destination_mode.value, folder.value, mo2_ini.value))

    def validate_destination(e=None):
        try:
            result = destination_folder()
            tell(f'Папка назначения проверена: {result}')
        except DestinationError as exc:
            tell(f'Ошибка назначения: {exc}')

    def selected_browser_setup():
        return get_browser_setup(browser_guide_browser.value or 'edge')

    def open_selected_browser_extensions(e=None):
        setup = selected_browser_setup()
        try:
            open_extension_manager(setup.key, executable=(browser_guide_exe.value or "").strip())
            tell(f'Открываем расширения {setup.name}. Если страница не появилась, введите в адресной строке браузера: {setup.management_url}')
        except (OSError, ValueError) as exc:
            tell(str(exc))

    def show_selected_extension_folder(e=None):
        import os
        import subprocess
        import sys
        setup = selected_browser_setup()
        folder_path = application_root() / 'extensions' / setup.extension_dir
        if not folder_path.is_dir():
            tell(f'Не найдена папка расширения: {folder_path}')
            return
        try:
            if sys.platform == 'win32':
                os.startfile(str(folder_path))
                focus_explorer(folder_path)
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', str(folder_path)])
            else:
                subprocess.Popen(['xdg-open', str(folder_path)])
            tell(f'Папка расширения {setup.name} открыта. Укажите её в браузере.')
        except OSError as exc:
            tell(f'Не удалось открыть папку: {exc}')

    def open_browser_visual_guide(e=None):
        guide = application_root() / 'docs' / {'en': 'BROWSER_SETUP_GUIDE_EN.html', 'uk': 'BROWSER_SETUP_GUIDE_UK.html'}.get(screen.language, 'BROWSER_SETUP_GUIDE.html')
        if not guide.is_file():
            tell('Наглядная инструкция не найдена в папке docs.')
            return
        webbrowser.open(guide.as_uri())

    def check_browser_connection(e=None):
        # A fresh snapshot alone is not evidence that the same job channel responds.
        sources = snapshots.sources(max_age=120)
        summary = snapshots.summary(max_age=120)
        setup = selected_browser_setup()
        current, responding = connected_profile_counts(sources, auto_free.live_helpers(), setup.key)
        if current and responding == current:
            browser_guide_status.value = (
                f'✓ {setup.name}: подключено профилей {current}, модов найдено {summary.get(setup.key, 0)}. '
                'Все окна подключённого профиля проверяются без переключений.')
            browser_guide_status.color = D.GOOD
        elif current:
            browser_guide_status.value = '{}: вкладки получены от {} профилей, канал заданий отвечает у {}. Проверьте остальные расширения.'.format(setup.name,current,responding)
            browser_guide_status.color = D.WARN
        elif any(item['browser']==setup.key for item in pairing.pending()):
            browser_guide_status.value = 'Запрос от расширения получен. Нажмите «Разрешить браузер» вверху окна.'
            browser_guide_status.color = D.WARN
        else:
            browser_guide_status.value = (
                f'{setup.name} пока не отвечает. Откройте расширения браузера и проверьте, включён ли Nexus Tab Collector. '
                'Если появится запрос «Разрешить браузер», подтвердите его.')
            browser_guide_status.color = D.WARN
        redraw()

    def finish_browser_onboarding():
        # Keep a manually opened guide visible; close automatic onboarding only
        # after one browser profile has answered on both authenticated channels.
        if not browser_setup_panel.visible or setup_opened['value']:
            return False
        sources = snapshots.sources(max_age=120)
        helpers = auto_free.live_helpers()
        if not any(connected_profile_counts(sources, helpers, name)[1] for name in BROWSERS):
            return False
        browser_setup_panel.visible = False
        return True

    def render_browser_steps(e=None):
        setup = selected_browser_setup()
        if browser_guide_exe.data != setup.key:
            input_interactions.navigate()
            browser_guide_exe.value = ''
            browser_guide_exe.data = setup.key
        browser_guide_steps.controls.clear()
        for index, text in enumerate(setup.steps, 1):
            browser_guide_steps.controls.append(
                ft.Row([
                    ft.Container(width=26, height=26, bgcolor=D.SELECTED, border_radius=D.RADIUS,
                        alignment=ft.Alignment.CENTER,
                        content=ft.Text(str(index), color=D.MUTED, weight=ft.FontWeight.BOLD)),
                    ft.Text(text, color=D.TEXT, size=13, expand=True),
                ], vertical_alignment=ft.CrossAxisAlignment.START, spacing=12)
            )
        browser_guide_note.value = setup.note
        browser_guide_note.visible = bool(setup.note)
        browser_guide_path.value = f'Папка расширения: {application_root() / "extensions" / setup.extension_dir}'
        check_browser_connection()

    def open_browser_setup(e=None):
        set_workspace_sources(True)
        browser_setup_panel.visible = setup_opened['value'] = True
        layout['setup_hidden'] = False
        change_tab('start')
        render_browser_steps()

    def toggle_browser_setup(e=None):
        trace.emit('ui.action', step='instructions')
        browser_setup_panel.visible = not browser_setup_panel.visible
        setup_opened['value'] = browser_setup_panel.visible
        layout['setup_hidden'] = not browser_setup_panel.visible
        persist_config(silent=True)
        if browser_setup_panel.visible:
            render_browser_steps()
        redraw()

    def update_pairing_requests():
        requests = pairing.pending()
        browser_pair_requests.controls.clear()
        pairing_banner_content.controls.clear()
        pairing_banner.visible = bool(requests)

        def request_actions(request):
            rid = request['request_id']
            name = BROWSERS[request['browser']].name if request['browser'] in BROWSERS else request['browser']
            def approve(e, request_id=rid):
                if pairing.approve(request_id):
                    browser_guide_status.value = 'Разрешение принято. Браузер подключится в течение нескольких секунд.'
                    browser_guide_status.color = D.GOOD
                    tell('Разрешение выдано. Браузер подключится в течение нескольких секунд.')
                update_pairing_requests()
            def deny(e, request_id=rid):
                pairing.deny(request_id)
                update_pairing_requests()
            return ft.Column([
                ft.Text(f'Подключить {name}? Разрешить доступ к открытым модам Nexus Mods?',
                        color=D.TEXT, weight=ft.FontWeight.BOLD),
                ft.Text('Расширение передаст только ссылки на моды, а не остальные страницы браузера.',
                        size=12, color=D.TEXT),
                ft.Row([ft.Button('Разрешить браузер', icon=ft.Icons.CHECK, on_click=approve),
                        ft.TextButton('Отклонить', on_click=deny)], wrap=True)
            ], spacing=7)

        for request in requests:
            browser_pair_requests.controls.append(ft.Container(
                bgcolor=D.FIELD, border_radius=D.RADIUS, padding=12,
                content=request_actions(request)))
            pairing_banner_content.controls.append(request_actions(request))
        redraw()

    def update_helper_status():
        old_extension = auto_free.outdated_helper()
        if old_extension:
            helper_status.value = (f'Расширение браузера устарело: в браузере {old_extension}, нужна версия {REQUIRED_EXTENSION}. '
                                   'Если автоматическое обновление не произошло, откройте страницу расширений браузера '
                                   'и на карточке Nexus Tab Collector нажмите круглую стрелку или «Перезагрузить».')
            helper_status.color = D.WARN
            state = ('Расширение устарело', WARN)
        elif auto_free.has_live_helper():
            helper_status.value = 'Браузер подключён: файлы будут скачиваться автоматически.'
            helper_status.color = D.GOOD
            state = ('Браузер подключён', GOOD)
        else:
            helper_status.value = ('Расширение браузера пока не отвечает. Откройте браузер с установленным '
                                   f'Nexus Tab Collector (версия {REQUIRED_EXTENSION}). Если связь не восстановилась, проверьте, включено ли расширение, по инструкции подключения.')
            helper_status.color = D.WARN
            state = ('Браузер не отвечает', MUTED)
        side_browser_text.value, side_browser_dot.color = state
        side_browser_dot.icon = ft.Icons.SYSTEM_UPDATE_ALT if old_extension else ft.Icons.LINK if state[1]==GOOD else ft.Icons.LINK_OFF
        # In the way only while something is wrong: the side bar always shows how things stand.
        browser_line.visible = state[1] != GOOD
        changed = helper_state['value'] != source_text(helper_status)
        helper_state['value'] = source_text(helper_status)
        return changed

    def update_browser_status(*,draw=True):
        update_helper_status()
        sources = snapshots.summary(max_age=120)
        if sources:
            profiles = snapshots.profile_counts(max_age=120)
            browser_status.value = 'Подключено: ' + ', '.join(
                f'{name} — {profiles.get(name, 1)} проф., {number} модов' for name, number in sorted(sources.items()))
        else:
            browser_status.value = 'Режим Windows: часть фоновых вкладок может быть недоступна.'
        if draw:redraw()

    def scan_tabs(e=None):
        items = snapshots.collect()
        if not snapshots.sources():
            update_browser_status()
            tell('Нет связи с расширением. Установите его один раз и разрешите подключение на главном экране.')
            return 0
        if not items:
            update_browser_status()
            tell('Браузер подключён, но открытых страниц модов Nexus Mods не найдено.')
            return 0
        if not add(items, 'Источник списка: открытые вкладки'):
            return 0
        update_browser_status()
        return len(items)

    @workspace_action('scan')
    def begin_workflow_items(items, waiting_session=None):
        if waiting_session and (waiting_session is not workflow['current'] or
                                waiting_session.cancelled.is_set()):
            return
        auto_scan['done'] = True
        ui_actions.cancel()
        picker_request['id'] = None
        items,excluded=profile_items(items)
        if excluded and not items:
            workflow['running']=False
            workflow['current']=WorkflowSession(entries)
            workflow_summary.value='В импорте нет модов активной игры. Рабочий список сохранён.'
            refresh_workflow()
            return
        apply_workspace_items(items, 'Источник списка: открытые вкладки', source_mode.value == 'append')
        save_choices()
        row_memory.clear()
        persist()
        look_up_mods(plan.items)
        fold_setup_for_list()
        workflow['current'] = WorkflowSession(entries)
        workflow['running'] = False
        workflow_summary.value = (f'Найдено {len(entries)} модов во всех доступных окнах. '
                                  'Отметьте нужные и выберите назначение, затем нажмите «Скачать выбранные».')
        if excluded:workflow_summary.value+=' '+'Пропущено модов других игр: {}.'.format(excluded)
        refresh_workflow()

    def start_workflow(e=None):
        trace.emit('ui.action', step='scan')
        trace.emit('ui.scan_clicked')
        """Scan every browser source, aggregate windows and wait for explicit selection."""
        if workflow['running']:
            tell('Поиск или загрузка уже выполняется. Для остановки нажмите «Отмена».')
            return
        ui_actions.cancel()
        picker_request['id'] = None
        workflow['previous'] = workflow['current']
        workflow['running'] = True
        # Scanning is read-only: never discard previous Free download confirmations.
        waiting = WorkflowSession([])
        workflow['current'] = waiting
        workflow_summary.value = 'Сканируем все доступные окна и объединяем найденные моды…'
        refresh_workflow()
        # Extension URLs are authoritative for every tab in its browser profile.
        # Request a FRESH snapshot for each new scan. The previous code fell
        # back to Windows immediately after the 120s TTL expired, even though
        # a paired extension might still be installed and could read every tab.
        snapshot_mods = snapshots.collect(max_age=120)
        import time
        if snapshots.sources(max_age=86400):
            revision = snapshots.request_refresh()
            workflow_summary.value = 'Запрашиваем свежий список всех вкладок у подключённого расширения…'
            refresh_workflow()
            def await_extension():
                deadline = time.monotonic() + 15.0
                while time.monotonic() < deadline and not waiting.cancelled.is_set():
                    if snapshots.refresh_acknowledged(revision):
                        # Allow other independently connected profiles to reply.
                        time.sleep(0.6)
                        return ('extension_scanned', waiting, snapshot_mods)
                    time.sleep(0.2)
                return ('extension_timeout', waiting, revision, snapshots.refresh_progress(revision))
            background(await_extension)
            return
        if browser_paired['value']:
            # Connected in an earlier run but silent since this start. It usually
            # answers within seconds and, unlike Windows, sees every background tab.
            snapshots.request_refresh()
            workflow_summary.value = 'Ждём ответ расширения браузера, оно видит все вкладки…'
            refresh_workflow()
            def await_first_snapshot():
                deadline = time.monotonic() + FIRST_SNAPSHOT_WAIT
                while time.monotonic() < deadline and not waiting.cancelled.is_set():
                    if snapshots.sources(max_age=86400):
                        # Allow other independently connected profiles to reply.
                        time.sleep(0.6)
                        return ('extension_scanned', waiting, snapshot_mods)
                    time.sleep(0.2)
                scan = scan_open_windows(cancelled=waiting.cancelled.is_set)
                return ('windows_scanned', scan, waiting, snapshot_mods)
            background(await_first_snapshot)
            return
        def discover_tabs():
            # No extension has provided a snapshot recently; Windows provides
            # an explicitly incomplete fallback, not a full-tab scan.
            scan = scan_open_windows(cancelled=waiting.cancelled.is_set)
            return ('windows_scanned', scan, waiting, snapshot_mods)
        background(discover_tabs)

    def ready_to_download():
        if (key.value and key.value.strip()) or auto_free_opt.value:
            return True
        api_notice.visible = True
        api_notice_title.value = 'Невозможно скачать: нет API-ключа и выключено скачивание через браузер'
        workflow_summary.value = ('Введите Nexus API-ключ в настройках или включите «Скачивать автоматически '
                                  'через браузер». Список модов сохранён.')
        tell('Нужен Nexus API-ключ или включённое скачивание через браузер.')
        refresh_workflow()
        # Open the actual setup screen immediately instead of leaving the
        # user staring at a disabled operation and a status message.
        open_key_settings()
        return False

    def download_selected(e=None):
        if integrity_state['busy'] or integrity_state['maintenance'] or archive_check_state['busy']:
            tell('Сначала завершите текущую операцию с архивами.')
            return
        trace.emit('ui.action', step='download')
        trace.emit('ui.download_clicked', selected=len(plan.chosen()))
        if workflow['running']:
            return
        chosen = plan.chosen()
        if not chosen:
            tell('Поставьте галочки у модов, которые хотите скачать.')
            return
        if not ready_to_download():
            return
        # Preserve paths and opt-in API credential before leaving this workflow.
        persist_config(silent=True)
        valid = []
        choices = {}
        errors = []
        for item, target in chosen:
            try:
                validate_target(target, mo2_ini=mo2_ini.value or '',
                                mo2_profile=mo2_profile.value or '',
                                vortex_folder=vortex_folder.value or '',
                                game_folder=game_folder.value or '',
                                vortex_exe=vortex_exe.value or '', vortex_profile=vortex_profile.value or '')
                if target == 'game' and item['game'] != 'skyrimspecialedition':
                    raise ValueError('Автоустановка в Data поддерживается пока только для Skyrim SE')
                valid.append(item)
                choices[identity(item)] = target
            except (ValueError, OSError) as exc:
                errors.append(f"#{item['mod_id']}: {exc}")
        if not valid:
            settings_alert.visible = True
            trace.emit('ui.configuration_required', step='target')
            workflow_summary.value = 'Не настроен выбранный способ установки: ' + '; '.join(errors[:2])
            toggle_destination_options()
            tell(source_text(workflow_summary))
            refresh_workflow()
            return
        launch_batch(valid, choices, errors)

    @archive_operation
    def launch_batch(valid, choices, errors=(), pinned=False):
        """Start one download run. Everything it downloads goes into one session folder."""
        if integrity_state['maintenance']:
            tell('Сначала завершите текущую операцию с архивами.')
            return
        if manager_bridge.busy():
            tell('Сначала завершите команду менеджера модов.')
            return
        if active_profile_game() and any(item['game']!=active_profile_game() for item in valid):
            tell('Сначала переключитесь на профиль нужной игры.')
            return
        if profile_state['error']:
            tell('Хранилище игровых профилей недоступно. Загрузка заблокирована.')
            return
        try:
            if os.path.lexists(PATHS['unfinished']):
                load_recovery(PATHS['unfinished'],expected_profile=profile_state['registry']['active'],
                              expected_game=active_profile_game())
            if not save_active_profile():return
        except (OSError,ValueError,TypeError,RuntimeError):
            tell('Очередь принадлежит другому профилю или повреждена. Проверьте восстановление.')
            return
        # Explicitly pin the chosen IDs for this batch; later UI edits cannot
        # silently change which archive gets downloaded.
        chosen_file_choices = {identity(item): FileChoice() if pinned else FileChoice.from_dict(
            file_preferences.get(identity(item), FileChoice()).as_dict()) for item in valid}
        # Save the exact run before scheduling any downloads. If storage is
        # unavailable, do not start a batch that cannot be recovered.
        try:
            if profile_state['registry']['profiles']:
                save_recovery(PATHS['unfinished'], valid, choices, chosen_file_choices,profile_id=profile_state['registry']['active'])
            else:
                save_recovery(PATHS['unfinished'], valid, choices, chosen_file_choices)
        except (OSError, ValueError) as exc:
            trace.emit_exception(exc, area='queue')
            tell('Не удалось сохранить очередь для восстановления. Проверьте свободное место и доступ к папке data.')
            return
        listed = {identity(item) for item in plan.items}
        earlier = workflow['current'].snapshot()[0] if workflow['current'] else {}
        run = WorkflowSession([*plan.items, *(item for item in valid if identity(item) not in listed)])
        for item in plan.items:
            if identity(item) not in choices:
                if pinned:  # a retry, a requirement or an update does not concern the rest of the list
                    run.set_status(item, *earlier.get(identity(item), ('Готов к загрузке', '')))
                else:
                    run.set_status(item, 'Не выбрано' if not plan.choices[identity(item)].selected else 'Ошибка назначения')
        workflow['current'] = run
        disk_state['told'] = False
        run.collection = ModCollection.create(PATHS['sessions'], valid)
        run.collection.set_selection([(item, choices[identity(item)]) for item in valid])
        workflow['targets'] = choices
        workflow['file_choices'] = chosen_file_choices
        workflow['destination_options'] = delivery_options()
        workflow['running'] = True
        trace.emit('ui.download_preparing', selected=len(valid))
        undo_history.note('download_start', f'{len(valid)} модов')
        free_queue.clear()
        auto_free.stop()
        waiting_for_helper['value'] = False
        stall_warning['value'] = False
        browser_download_watcher.clear()
        free_count.value = 'Ожидают подтверждения: 0'
        workflow_summary.value = f'Подготавливаем {len(valid)} выбранных модов.'
        if errors: workflow_summary.value += ' Пропущены: ' + '; '.join(list(errors)[:2])
        refresh_workflow()
        prepare_downloads(valid, run)

    def forget_unfinished():
        try:
            PATHS['unfinished'].unlink(missing_ok=True)
        except OSError:
            pass

    def cancel_workflow(e=None):
        trace.emit('ui.action', step='cancel')
        session = workflow['current']
        if session is None or not workflow['running']:
            return
        session.stop(jobs.cancel)
        free_queue.clear()
        auto_free.stop()
        forget_unfinished()
        waiting_for_helper['value'] = False
        browser_download_watcher.clear()
        free_count.value = 'Ожидают подтверждения: 0'
        workflow['running'] = False
        if session.collection:
            session.collection.discard_if_empty()
        if session.collection:
            undo_history.note('batch_cancelled')
        workflow_summary.value = 'Операция отменена. Уже скачанные файлы сохранены.'
        tell(source_text(workflow_summary))
        refresh_workflow()
        refresh_jobs()

    def prepare_downloads(targets, session):
        """Choose the files of every selected mod and route each one.

        Premium + API key: direct Nexus API downloads. Free account or no API
        key: the paired browser downloads each file through the website.
        Files already in the library are reused without downloading again.
        """
        apikey, account_revision = begin_account_check()
        use_browser = bool(auto_free_opt.value)
        choices = dict(workflow.get('file_choices', {}))
        targets_by_mod = dict(workflow.get('targets', {}))
        destination_options = dict(workflow['destination_options'])
        def task():
            known = ArchiveIndex(PATHS['sessions'])
            records=integrity_store.snapshot()
            known.archives=[a for a in known.archives if integrity_store.status(a.path,records).state not in ('failed','changed','unavailable')]
            client = NexusClient(apikey) if apikey else None
            account_premium = None
            if client is not None:
                try:
                    account_premium = account_is_premium(client)
                except Exception as exc:
                    if not use_browser:
                        return ('latest_error', str(exc), session)
                    # A broken key must not stop browser downloads.
                    client = None
            queued, browser_specs, reused, misses, planned_kb = 0, [], [], [], 0
            for item in targets:
                if session.cancelled.is_set():
                    break
                session.set_status(item, 'Проверка файлов')
                incoming.put(('workflow_refresh',))
                try:
                    pref = choices.get(identity(item), FileChoice())
                    explicit = list(item.get('file_ids') or [])
                    available = None
                    if client is not None:
                        try:
                            available = client.files(item['game'], item['mod_id'])
                        except NexusRateLimited:
                            # The API budget is spent: stop asking. The website does not use it.
                            if not use_browser:
                                raise
                            client = None
                        except NexusError:
                            # Hidden mod, API limit, broken key: the website may still offer the file.
                            if not use_browser:
                                raise
                    if available is not None:
                        listed = catalog(available)
                        if pref.mode == 'manual':
                            chosen = pref.resolve(available)
                        elif explicit:
                            lookup = {f['file_id']: f for f in listed}
                            chosen = [lookup.get(fid, {'file_id': fid, 'file_name': '', 'size_kb': 0})
                                      for fid in explicit]
                        else:
                            chosen = pref.resolve(available)
                            if not chosen:
                                # A mod without MAIN files: its newest file that is not an old version.
                                rest = [f for f in listed if f['available'] and f['category_name'] != 'OLD_VERSION']
                                chosen = sorted(rest, key=lambda f: (f['uploaded_timestamp'], f['file_id']), reverse=True)[:1]
                    else:
                        ids = list(pref.file_ids) if pref.mode == 'manual' else explicit
                        chosen = [{'file_id': fid, 'file_name': '', 'size_kb': 0}
                                  for fid in (ids if pref.mode == 'manual' else ids or [0])]
                    if not chosen:
                        reason = ('Не выбран ни один файл' if pref.mode == 'manual' else
                                  'У мода нет доступных файлов.')
                        misses.append(f"{item['game']} #{item['mod_id']}: {reason}")
                        session.set_status(item, 'Ошибка', reason)
                        session.expect(item, f"{item['game']}:{item['mod_id']}:none")
                        session.fail_mod(item)
                        continue
                    archives_chosen = sum(not is_plain_file(f.get('file_name') or '') for f in chosen)
                    if archives_chosen > 1 and targets_by_mod.get(identity(item)) == 'game':
                        raise ValueError('Несколько архивов нельзя автоматически объединять в Data игры. Выберите MO2 или «Только скачать».')
                    waiting = 0
                    for f in chosen:
                        if session.cancelled.is_set():
                            break
                        fid = int(f['file_id'])
                        spec = {'game': item['game'], 'mod_id': item['mod_id'], 'file_id': fid,
                                'filename': f.get('file_name') or '', 'size_kb': int(f.get('size_kb') or 0),
                                'task': f"{item['game']}:{item['mod_id']}:{fid}"}
                        session.expect(item, spec['task'])
                        existing = known.find(item['game'], item['mod_id'], fid)
                        if existing is None and not fid:
                            existing = known.recent(item['game'], item['mod_id'], RECENT_ARCHIVE_SECONDS)
                            if existing is not None:
                                spec['file_id'] = existing.file_id
                        if existing is not None:
                            reused.append((item, spec, existing.path))
                            continue
                        info = mod_info.get(identity(item))
                        planned_kb += spec['size_kb'] or (info.size_kb if info else 0)
                        if available is not None and account_premium:
                            def register(job):
                                session.register_job(item, job)
                                job_routes[job.id] = (item, targets_by_mod.get(identity(item), 'library'), session, destination_options)
                            def enqueue(spec=spec):
                                return jobs.add(spec['game'], spec['mod_id'], spec['file_id'],
                                                spec['filename'],
                                                apikey=apikey, task=spec['task'],
                                                directory=str(session.collection.folder), before_enqueue=register)
                            job = session.attach_job(item, enqueue)
                            if job:
                                queued += 1
                            else:
                                session.finish(spec['task'], True)
                                session.set_status(item, 'Уже в очереди')
                        else:
                            browser_specs.append(spec)
                            waiting += 1
                    if waiting:
                        session.set_status(item, 'Ожидает браузер', f'{waiting} файл(ов)')
                    elif session.mod_counts(item)['pending']:
                        session.set_status(item, 'В очереди', f'{len(chosen)} файл(ов)')
                except Exception as exc:
                    misses.append(f"{item['game']} #{item['mod_id']}: {exc}")
                    session.set_status(item, 'Ошибка', str(exc)[:160])
                    session.expect(item, f"{item['game']}:{item['mod_id']}:none")
                    session.fail_mod(item)
                finally:
                    incoming.put(('workflow_refresh',))
            return ('prepared', queued, browser_specs, reused, misses, account_premium, session, planned_kb, account_revision)
        background(task)

    def note_location(path):
        try:
            remember_location(STATE_DIR/'history'/'used-locations.json', path)
        except (OSError,ValueError,TypeError):
            trace.emit('ui.user_warning')

    def integrity_busy():
        with integrity_state['lock']:
            return integrity_state['busy'] or integrity_state['maintenance'] or bool(integrity_state['active'])

    def library_contains(path):
        path=Path(path).expanduser().absolute()
        return PATHS['sessions'] in path.parents

    def manual_archive_game(path):
        canonical=path.resolve(strict=True)
        in_library=PATHS['sessions'].resolve() in canonical.parents
        registered=next((a for a in ArchiveIndex(PATHS['sessions']).archives
                         if a.path.resolve()==canonical),None) if in_library else None
        if in_library and not (registered and profiles.valid_game(registered.game)):
            raise MO2InstallError('Не удалось определить игру архива в библиотеке. Проверьте его запись в сессии.')
        return (registered.game if registered else None),in_library

    def declared_mo2_game(game):
        if game:return game
        value=(manual_mo2_game.value or '').strip().lower()
        if not profiles.valid_game(value):
            raise MO2InstallError('Укажите код игры внешнего архива или папки. Программа не может определить его автоматически.')
        return value

    def remember_stage_origin(location,game):
        try:return stage_origin.record(PATHS['staging'],PATHS['base']/'history'/'stage-origins',location,game)
        except (OSError,ValueError,TypeError,RuntimeError) as exc:
            raise MO2InstallError('Не удалось подтвердить происхождение staging. Подготовьте архив заново.') from exc

    def check_saved_archive(path,game=None):
        path=Path(path).absolute()
        with integrity_state['lock']:
            active=integrity_state['active']
            active[path]=active.get(path,0)+1
        try:
            result,_=integrity_store.check(path,game=game)
            trace.emit('ui.action',step='archive_auto_verify',status='ok' if result.state in ('verified','plain') else 'failed',reason=result.reason or None)
            return result
        finally:
            with integrity_state['lock']:
                active[path]-=1
                if not active[path]:
                    del active[path]

    delivery_lock = threading.Lock()

    def verify_for_delivery(path,item,target,options,session):
        path=Path(path).absolute()
        if target=='library':
            status=check_saved_archive(path,item['game'])
            if session.cancelled.is_set():
                return 'Отменено',''
            detail=f'В библиотеке: {path.name}'
            if status.state not in ('verified','plain'):
                detail='В библиотеке: {} · проверка не пройдена'.format(path.name)
            return 'Готово',detail
        with integrity_state['lock']:
            active=integrity_state['active']
            active[path]=active.get(path,0)+1
        try:
            # Concurrent downloads must not cause concurrent manager/game writes.
            with delivery_lock:
                if session.cancelled.is_set():return 'Отменено',''
                return deliver(path,item,target,integrity_store=integrity_store,cancelled=session.cancelled.is_set,**options)
        finally:
            with integrity_state['lock']:
                active[path]-=1
                if not active[path]:del active[path]

    def deliver_task(item, task_key, archive, target, options, session, file_id):
        """Record and deliver one archive (MO2 / Vortex / game / library) off the UI thread."""
        def work():
            if session.cancelled.is_set():
                return ('task_delivered', task_key, item, 'Отменено', '', session, False)
            try:
                record_archive(archive, item['game'], item['mod_id'], file_id)
                stage, detail = verify_for_delivery(archive,{**item,'download_file_id':file_id},target,options,session)
                try:
                    if target=='mo2' and stage in ('Установлен MO2','Требует MO2'):
                        note_location(mo2_downloads(options['mo2_ini']))
                        if stage=='Установлен MO2':
                            note_location(paths_from_ini(options['mo2_ini'])[0])
                    elif target=='game' and stage=='Установлен в игру':
                        note_location(options['game_folder'])
                    elif target=='vortex' and stage=='Передано Vortex':
                        root = options.get('vortex_folder') or vortex_link.default_downloads()
                        if root:
                            note_location(root)
                except (ValueError,OSError,KeyError):
                    trace.emit('ui.user_warning')
                return ('task_delivered', task_key, item, stage, detail, session, True)
            except Exception as exc:
                return ('task_delivered', task_key, item, 'Ошибка установки', str(exc), session, False)
        background(work)

    def session_item(session, game, mod_id):
        if session is None:
            return None
        return next((x for x in session.items if identity(x) == (game, int(mod_id))), None)

    def finish_if_done():
        """End the batch once every selected file is delivered or failed."""
        session = workflow['current']
        if session is None or not workflow['running'] or session.cancelled.is_set():
            return
        # A search has no files, and a lookup does not know them yet: no files here does not mean done.
        if workflow.get('prepared') is not session:
            return
        counts = session.task_counts()
        if counts['pending']:
            return
        if any(jobs.items.get(jid) and jobs.items[jid].state in ('queued', 'downloading')
               for jid in session.all_job_ids()):
            return
        if any(jid in installing_jobs for jid in session.all_job_ids()):
            return
        workflow['running'] = False
        forget_unfinished()
        if session.collection:
            session.collection.discard_if_empty()
        if auto_free.is_idle():
            auto_free.stop()
        total = counts['done'] + counts['failed']
        undo_history.note('batch_finished', f'{counts["done"]} / {total}')
        workflow_summary.value = (f'Готово: скачано и обработано {counts["done"]} из {total} файлов.' +
                                  (f' Ошибок: {counts["failed"]} — подробности в строках модов и во вкладке «Загрузки».'
                                   if counts['failed'] else ''))
        if counts['failed'] and not counts['done']:
            workflow_summary.value='Ошибка: не удалось обработать файлы (0 из {}). Подробности во вкладке «Загрузки».'.format(total)
            severity='error'
        else:
            severity='warning' if counts['failed'] else 'success'
        tell(source_text(workflow_summary),severity=severity)
        announce('Загрузка завершилась с ошибками' if counts['failed'] else 'Загрузка закончена', source_text(workflow_summary))
        refresh_present()
        refresh_workflow()

    def warn_about_disk(needed=0, through_browser=True):
        """Only says so. The download goes on, and the person can free some room or press «Отмена»."""
        folders = [PATHS['sessions'], *(browser_download_folders(browser_download_folder.value) if through_browser else ())]
        problems = shortages(folders, needed)
        if not problems:
            return
        folder, free = problems[0]
        message = (f'Мало места на диске {folder}: свободно {size_text(free)}, файлы займут примерно {size_text(needed)}.' if needed
                   else f'Мало места на диске {folder}: свободно {size_text(free)}.')
        disk_text.value = message + ' Загрузка продолжается: если места не хватит, файл закончится ошибкой. Можно освободить место или нажать «Отмена».'
        disk_notice.visible = True
        if not disk_state['told']:
            disk_state['told'] = True
            announce('Мало места на диске', message)
        redraw()

    def handle_auto_outcome(outcome):
        """A browser job finished: link, saved file, retry or failure."""
        kind, info = outcome.get('kind'), outcome.get('job', {})
        session = workflow['current']
        if session is None or session.collection is None or session.cancelled.is_set():
            return
        game, mod_id, fid = info.get('game'), int(info.get('mod_id') or 0), int(info.get('file_id') or 0)
        item = session_item(session, game, mod_id)
        if item is None:
            return
        task_key = info.get('task') or session.task_for(game, mod_id, fid)
        target = workflow.get('targets', {}).get(identity(item), 'library')
        options = workflow.get('destination_options', delivery_options())
        if kind == 'url':
            trace.emit('ui.auto_handoff', mod_id=mod_id, file_id=fid)
            free_queue.remove_file(game, mod_id, fid)
            def register(job):
                job_routes[job.id] = (item, target, session, options)
                session.register_job(item, job)
            job = jobs.add(game, mod_id, fid, info.get('filename') or '', url=outcome.get('url'),
                           task=task_key, directory=str(session.collection.folder), before_enqueue=register)
            if job is None:
                session.set_status(item, 'Уже в очереди')
                return
            session.set_status(item, 'Скачивается', job.filename or f'файл #{fid}')
        elif kind == 'file':
            trace.emit('ui.auto_handoff', mod_id=mod_id, file_id=fid)
            free_queue.remove_file(game, mod_id, fid)
            session.set_status(item, 'Получен файл из браузера')
            path = outcome.get('path', '')
            def work():
                try:
                    stored = store_browser_file(path, session.collection.folder)
                except Exception as exc:
                    return ('task_failed', task_key, item, 'Ошибка импорта', str(exc), session)
                trace.emit('ui.browser_file_imported', mod_id=mod_id, file_id=fid)
                return ('browser_file_stored', task_key, item, str(stored), target, options, session, fid)
            background(work)
        elif kind == 'retry':
            trace.emit('ui.auto_retry', mod_id=mod_id, file_id=fid)
            session.set_status(item, info.get('step') or 'Повторная попытка', info.get('error', ''))
        elif kind == 'paused':
            trace.emit('ui.auto_paused', mod_id=mod_id, file_id=fid)
            reason = auto_free.state()['pause_reason']
            session.set_status(item, 'Нужен вход в Nexus' if reason == 'login_required' else 'Загрузка остановлена',
                               info.get('error', ''))
            workflow_summary.value = 'Загрузка приостановлена, подробности вверху окна.'
        elif kind == 'cooldown':
            trace.emit('ui.auto_retry', mod_id=mod_id, file_id=fid)
            session.set_status(item, 'Пауза: Nexus просит подождать', info.get('error', ''))
        elif kind == 'failed':
            trace.emit('ui.auto_failed', mod_id=mod_id, file_id=fid)
            free_queue.remove_file(game, mod_id, fid)
            session.set_status(item, 'Ошибка', info.get('error', '')[:180])
            if task_key:
                session.finish(task_key, False)
            # The last failure of a run may have stopped the queue.
            stopped = auto_free.state()
            if stopped['paused']:
                workflow_summary.value = 'Загрузка приостановлена, подробности вверху окна.'
        free_count.value = f'Ожидают подтверждения: {len(free_queue)}'
        refresh_workflow()
        finish_if_done()

    def resume_auto(e=None):
        if auto_free.resume():
            workflow_summary.value = 'Продолжаем загрузку через браузер.'
            refresh_workflow()

    @archive_operation
    def import_nxm(e=None, uri=None):
        if profile_state['error']:
            tell('Хранилище игровых профилей недоступно. Загрузка заблокирована.')
            return False
        if integrity_state['busy'] or integrity_state['maintenance'] or archive_check_state['busy']:
            tell('Сначала завершите текущую операцию с архивами.')
            return False
        if manager_bridge.busy():
            tell('Сначала завершите команду менеджера модов.')
            return False
        trace.emit('ui.action', step='import')
        try:
            game, mod_id, file_id, keypart, expires, userid = nxm_parts(uri if uri is not None else nxm_field.value)
            if active_profile_game() and game!=active_profile_game():
                tell('Сначала переключитесь на профиль нужной игры.')
                return False
            if not key.value.strip():
                tell('Сначала введите Personal API Key для NXM-загрузки.')
                return False
            running_session = workflow['current']
            # Do not accept a random NXM file as part of a running selected batch.
            if (workflow['running'] and running_session and
                    not free_queue.contains_file(game, mod_id, file_id) and
                    not running_session.task_for(game, mod_id, file_id)):
                tell('NXM относится к файлу, не выбранному в текущей операции. Загрузка не запущена.')
                return False
            task_key = running_session.task_for(game, mod_id, file_id) if running_session else ''
            # A file outside the running download gets a folder of its own, shared until the program closes.
            if workflow['running'] and running_session and running_session.collection:
                batch = running_session.collection
            else:
                if collection['loose'] is None or not collection['loose'].folder.is_dir():
                    collection['loose'] = ModCollection.create(PATHS['sessions'], [])
                batch = collection['loose']
            # The worker resolves the real extension using the API, without
            # freezing Flet for up to 30 seconds on every incoming NXM.
            file_name = f'{game}-{mod_id}-{file_id}.download'
            # All files land in the portable library first. Only the per-mod
            # delivery step may copy/install into MO2, Vortex or a game.
            job = jobs.add(game, mod_id, file_id, file_name,
                     key=keypart, expires=expires, user_id=userid, task=task_key,
                     apikey=key.value.strip(), directory=str(batch.folder), export_directory='')
            nxm_field.value = ''
            auto_free.acknowledge_external(game, mod_id, file_id)
            browser_download_watcher.forget(game, mod_id, file_id)
            free_queue.remove_file(game, mod_id, file_id)
            if workflow['running'] and running_session and not running_session.cancelled.is_set():
                matching_item = next((x for x in running_session.items
                                      if identity(x) == (game, mod_id)), None)
                if matching_item:
                    running_session.set_status(matching_item, 'В очереди', file_name)
                    if job is not None:
                        job_routes[job.id] = (matching_item, workflow.get('targets', {}).get(identity(matching_item), 'library'), running_session, workflow.get('destination_options', delivery_options()))
                        # Attach the already-created NXM job for progress display.
                        running_session.register_job(matching_item, job)
            free_count.value = f'Ожидают подтверждения: {len(free_queue)}'
            trace.emit('ui.nxm_import_accepted', mod_id=mod_id, file_id=file_id)
            tell('NXM-ссылка принята. ' + ('Файл добавлен в очередь.' if job else 'Файл уже находится в очереди.'))
            refresh_jobs()
            if len(free_queue) and not auto_free_opt.value:
                next_free()
            return True
        except Exception as exc:
            trace.emit('ui.nxm_import_failed')
            tell(str(exc))
            return False

    def open_free(specs):
        """Hand Free / no-API files to the browser helper, or to the user."""
        if not specs:
            return
        trace.emit('ui.free_queue_created', count=len(specs))
        free_queue.add([file_page_url(s['game'], s['mod_id'], s['file_id']) for s in specs if s['file_id']])
        free_count.value = f'Ожидают подтверждения: {len(free_queue)}'
        if auto_free_opt.value:
            # Jobs wait in the batch until a browser profile asks for work, so
            # the queue starts by itself as soon as the extension connects.
            count = auto_free.start(specs)
            waiting_for_helper['value'] = not auto_free.has_live_helper()
            if waiting_for_helper['value']:
                workflow_summary.value = (
                    f"{plural(count, 'файл ждёт', 'файла ждут', 'файлов ждут')} браузер. Расширение Nexus Tab Collector пока не ответило: "
                    'откройте браузер с установленным расширением — загрузка начнётся сама.')
            else:
                workflow_summary.value = ('Подготовлено файлов: {}. До 3 одновременных загрузок. '
                                          'Не закрывайте браузер.').format(count)
            tell('Загрузка запущена.' if not waiting_for_helper['value'] else workflow_summary.value)
        else:
            waiting_for_helper['value'] = False
            workflow_summary.value = ('Скачивание через браузер выключено. Подтвердите каждый файл на сайте '
                                      '(Slow download) — программа заберёт архив из папки загрузок.')
            tell(f'Подготовлено {len(specs)} файлов. ' + workflow_summary.value)
            next_free()

    def next_free(e=None):
        url = free_queue.peek()
        if not url:
            tell('Нет ожидающих подтверждения файлов.')
            return
        # webbrowser.open_new() often OPENS A TAB in existing Edge/Chrome.
        # The native path requests a real new browser window; do not silently
        # fall back to the old behaviour or claim that the helper is running.
        opened, reason = open_nexus_window(url)
        if opened:
            tell(reason + ' После подтверждения Nexus приложение примет NXM или готовый архив.')
        else:
            tell(reason + ' Автоматические нажатия требуют подключённого расширения браузера.')

    def settings_controls():
        return {'folder': folder, 'destination_mode': destination_mode, 'mo2_ini': mo2_ini,
                'mo2_profile': mo2_profile, 'vortex_folder': vortex_folder, 'vortex_exe': vortex_exe, 'vortex_profile':vortex_profile,
                'game_folder': game_folder, 'pack_path': pack_path, 'browser_download_folder': browser_download_folder,
                'notify_enabled': notify_opt, 'auto_scan': auto_scan_opt, 'updates_auto': updates_auto,
                'requirements_mode': requirements_mode, 'download_pace': pace_choice, 'download_slots':download_slots,
                'pace_gap': pace_gap, 'pace_batch': pace_batch, 'pace_rest': pace_rest, 'pace_daily': pace_daily}

    def capture_settings():
        return ({name: ctrl.value for name,ctrl in settings_controls().items()}, dict(layout), screen.language, source_mode.value)

    def restore_settings(state):
        values, flags, language, mode = state
        for name, ctrl in settings_controls().items():
            ctrl.value = values[name]
        if mo2_ini.value:
            try:
                mo2_profile.options = [ft.dropdown.Option(p) for p in available_profiles(mo2_ini.value)]
            except (OSError,ValueError):
                mo2_profile.options = []
        else:
            mo2_profile.options = []
        layout.update(flags)
        workflow_rows.visible = not layout['list_collapsed']
        list_toggle.content = 'Показать список' if layout['list_collapsed'] else 'Скрыть список'
        list_toggle.icon = ft.Icons.EXPAND_MORE if layout['list_collapsed'] else ft.Icons.EXPAND_LESS
        download_panel.visible = not layout['download_panel_hidden']
        download_panel_toggle.content = 'Показать загрузку' if layout['download_panel_hidden'] else 'Скрыть загрузку'
        browser_setup_panel.visible = not layout['setup_hidden']
        setup_opened['value'] = browser_setup_panel.visible
        source_mode.value = mode
        ui_actions.cancel()
        picker_request['id'] = None
        pacer.set_preset(chosen_pace())
        apply_download_slots()
        pace_custom.visible = pace_warning.visible = pace_choice.value == CUSTOM
        describe_pace()
        set_language(language)
        persist_config(silent=True)

    def persist_config(*, silent=False):
        normalize_own_pace()
        if not silent:
            trace.emit('ui.action', step='settings')
        # All editable paths were previously dropped by settings.FIELDS.
        # Save on field blur and on navigation; never persist the API secret
        # without the opt-in checkbox.
        settings_payload={
            'game_folder': game_folder.value or '',
            'vortex_folder': vortex_folder.value or '',
            'mo2_profile': mo2_profile.value or '',
            'folder': portable_path(folder.value) or '',
            'destination_mode': destination_mode.value or 'folder',
            'mo2_ini': mo2_ini.value or '',
            'pack_path': portable_path(pack_path.value) or '',
            'remember_api_key': bool(remember_key.value),
            'api_key': key.value or '',
            'browser_token': token,
            'auto_free_enabled': bool(auto_free_opt.value),
            'browser_download_folder': browser_download_folder.value or '',
            'browser_paired': browser_paired['value'],
            'download_pace': pace_choice.value or DEFAULT_PRESET,
            'download_slots':download_slots.value,
            'pace_gap': pace_gap.value or '',
            'pace_batch': pace_batch.value or '',
            'pace_rest': pace_rest.value or '',
            'pace_daily': pace_daily.value or '',
            'vortex_exe': vortex_exe.value or '',
            'default_target': plan.default_target,
            'language': screen.language,
            'notify_enabled': bool(notify_opt.value),
            'auto_scan': bool(auto_scan_opt.value),
            'updates_auto': bool(updates_auto.value),
            'requirements_mode': requirements_mode.value or 'ask',
            'known_elsewhere': '\n'.join(sorted(info_state['known_elsewhere'])),
            'merge_sources': source_mode.value == 'append',
            **layout,
        }
        registry=profile_state['registry']
        if registry['active']!=profiles.DEFAULT:
            original=registry['profiles'][profiles.DEFAULT]['workspace']
            settings_payload.update(original['paths'])
            settings_payload['default_target']=original['default_target']
            settings_payload['merge_sources']=original['source_mode']=='append'
        save_settings(CONFIG_FILE,settings_payload)
        save_active_profile()
        new_state = capture_settings()
        old_state = settings_history['value']
        settings_history['value'] = new_state
        if old_state is not None and old_state != new_state and not undo_history.replaying and not workspace_depth['value']:
            undo_history.push(Action('settings', lambda: restore_settings(old_state), lambda: restore_settings(new_state)))
        if not silent:
            tell('Настройки сохранены.' + (' API-ключ сохранён в портативной папке без шифрования.' if remember_key.value else ' API-ключ не сохраняется.'))

    def store_config(e=None):
        persist_config()
        try:
            validate_target(target_for_all.value, mo2_ini=mo2_ini.value or '', mo2_profile=mo2_profile.value or '',
                            vortex_folder=vortex_folder.value or '', game_folder=game_folder.value or '', vortex_exe=vortex_exe.value or '', vortex_profile=vortex_profile.value or '')
            settings_alert.visible = False
        except (ValueError, OSError):
            settings_alert.visible = True
        redraw()

    # Automatic persistence makes changing a screen / importing a pack safe.
    for field in (key, folder, mo2_ini, pack_path, vortex_folder, vortex_exe, game_folder, browser_download_folder,
                  pace_gap, pace_batch, pace_rest, pace_daily):
        field.on_blur = lambda e: persist_config(silent=True)
    for ctrl in (remember_key, auto_free_opt, notify_opt, auto_scan_opt, updates_auto):
        ctrl.on_change = lambda e: persist_config(silent=True)
    for ctrl in (destination_mode, mo2_profile):
        ctrl.on_select = lambda e: persist_config(silent=True)

    def describe_pace():
        pace = pacer.preset
        long_pause = (f'после {pace.batch} файлов пауза {pace.rest // 60} минут' if pace.batch and pace.rest
                      else 'длинных пауз нет')
        ceiling = f'не больше {pace.daily} файлов в сутки' if pace.daily else 'предела в сутки нет'
        between = f'Файл раз в {pace.gap} секунд' if pace.gap else 'Без паузы между файлами'
        pace_hint.value = (f'{between}, {long_pause}, {ceiling}. '
                           f'100 файлов займут примерно {duration_text(pacer.estimate(100))} без учёта самих загрузок. '
                           'Nexus не публикует лимит скачивания с сайта: готовые варианты выбраны программой и не гарантируют '
                           'отсутствие блокировки. Пауза сохраняется и после перезапуска программы.')

    def set_pace(e=None):
        normalize_own_pace()
        pacer.set_preset(chosen_pace())
        pace_custom.visible = pace_warning.visible = pace_choice.value == CUSTOM
        describe_pace()
        persist_config(silent=True)
        redraw()

    def change_own_pace(e=None):
        normalize_own_pace(allow_blank=True)
        pacer.set_preset(chosen_pace())
        describe_pace()
        redraw()

    def apply_download_slots():
        limit=parse_slots(download_slots.value)
        jobs.set_workers(limit)
        download_slots_input.value=download_slots.value
        download_slots_current.value='Действующий лимит: {}'.format(limit)

    def change_download_slots(e=None):
        previous=download_slots.value
        try:
            value=str(parse_slots(download_slots_input.value))
        except ValueError:
            tell('Введите целое число от 1 до {}.'.format(MAX_DOWNLOAD_SLOTS))
            redraw()
            return
        if value==previous:
            apply_download_slots()
            tell('Лимит загрузок применён: {}.'.format(value),severity='success')
            return
        download_slots.value=value
        try:
            persist_config(silent=True)
        except (OSError,ValueError,TypeError):
            download_slots.value=download_slots_input.value=previous
            tell('Не удалось сохранить лимит загрузок.')
            redraw()
            return
        apply_download_slots()
        update_batch_progress()
        tell('Лимит загрузок применён: {}.'.format(value),severity='success')

    download_slots_input.on_submit=change_download_slots
    download_slots_apply.on_click=change_download_slots
    pace_choice.on_select = set_pace
    for field in (pace_gap, pace_batch, pace_rest, pace_daily):
        field.on_change = change_own_pace
    describe_pace()

    def pack_save(e=None):
        trace.emit('ui.action', step='json_save')
        try:
            save_pack(pack_path.value, entries)
            tell(f'Сборка сохранена: {pack_path.value}')
        except Exception as exc: tell(f'Не удалось сохранить: {exc}')

    def pack_load(e=None):
        trace.emit('ui.action', step='json_load')
        try:
            add(load_pack(pack_path.value))
        except Exception as exc: tell(f'Не удалось открыть сборку: {exc}')

    def change_requirements_mode(e=None):
        info_state['hidden'] = None
        persist_config(silent=True)
        refresh_present()
        refresh_workflow()

    requirements_mode.on_select = change_requirements_mode

    def paint_language_switch():
        for code, button in language_buttons.items():
            button.bgcolor = D.SELECTED if code == screen.language else D.SIDEBAR
            language_semantics[code].selected = code == screen.language

    def set_language(code, *, persist=True):
        screen.set(code)
        language_choice.value = screen.language
        paint_language_switch()
        change_tab(active['tab'],persist=persist)
        refresh_workflow()
        if active['tab'] == 'downloads':
            refresh_library()

    language_choice.on_select = lambda e: set_language(language_choice.value)

    def test_notification(e=None):
        trace.emit('ui.action', step='notification')
        notify(screen.text('Nexus Tab Installer'), screen.text('Так будет выглядеть уведомление.'), page.title)
        tell('Уведомление отправлено. Если его нет, проверьте режим «Не беспокоить» в Windows.')

    library_signature = {'value': None}
    library_pages=PageCache()
    library_poll={'generation':0,'pending':None}
    library_preferences_path=STATE_DIR/'config'/'library-view.json'
    library_state={'prefs':load_preferences(library_preferences_path),'rows':(), 'page':1,
                   'selected':{},'view':None,'opened':{},'delete_stamps':{}}
    lp=library_state['prefs']
    def library_dropdown(label,value,choices,width=180):
        return D.dropdown(label=label,value=value,options=[ft.dropdown.Option(k,v) for k,v in choices],
                           width=width,dense=True,text_size=12)
    library_query=D.text_field(label='Поиск в библиотеке',hint_text='Имя, игра, Mod ID, File ID',value=lp.query,
                               max_length=200,dense=True)
    library_game=library_dropdown('Игра',lp.game,[('all','Все игры'),('unknown','Игра не указана')])
    library_format=library_dropdown('Формат',lp.format,[('all','Все форматы'),('zip','ZIP'),('7z','7z'),('rar','RAR'),
                            ('other','Другие архивы'),('plain','Обычные файлы')])
    library_status=library_dropdown('Целостность',lp.status,[('all','Все статусы'),('attention','Требуют внимания'),
        ('verified','Целостность проверена'),('unchecked','Архив не проверен'),('changed','Архив изменился'),
        ('failed','Проверка не пройдена'),('unsupported','Формат не проверяется'),('unavailable','Журнал проверки недоступен'),
        ('checking','Проверяется архив'),('plain','Обычный файл')],240)
    library_sort=library_dropdown('Сортировка',lp.sort,[('newest','Сначала новые сессии'),('oldest','Сначала старые сессии'),
        ('name_asc','Имя: А–Я'),('name_desc','Имя: Я–А'),('size_desc','Сначала большие файлы'),('size_asc','Сначала маленькие файлы')],210)
    library_group=library_dropdown('Группировка',lp.group,[('session','По сессиям'),('game','По играм'),('flat','Без группировки')])
    library_match_summary=ft.Text('',size=12,color=D.MUTED)
    library_selection_summary=ft.Text('',size=12,color=D.MUTED)
    library_previous=ft.IconButton(ft.Icons.CHEVRON_LEFT,tooltip='Предыдущая страница библиотеки',disabled=True)
    library_next=ft.IconButton(ft.Icons.CHEVRON_RIGHT,tooltip='Следующая страница библиотеки',disabled=True)
    library_page_label=ft.Text('',size=12)
    library_save=ft.TextButton('Сохранить вид библиотеки',icon=ft.Icons.SAVE_OUTLINED)
    library_reset=ft.TextButton('Сбросить фильтры библиотеки')
    library_select_page=ft.TextButton('Выбрать файлы страницы',icon=ft.Icons.CHECKLIST)
    library_clear_selection=ft.TextButton('Снять выбор файлов')
    library_verify_selection=ft.Button('Проверить выбранные архивы',icon=ft.Icons.SHIELD_OUTLINED,disabled=True)
    library_filter_panel=ft.Container(data='library_filter_controls',bgcolor=D.SURFACE,border_radius=D.RADIUS,padding=10,content=ft.Column([
        library_query,
        ft.Row([library_save,library_reset],wrap=True),
        ft.Row([library_game,library_format,library_status,library_sort,library_group],wrap=True),
        library_match_summary,
        ft.Row([library_previous,library_page_label,library_next],wrap=True),
        ft.Row([library_select_page,library_clear_selection,library_verify_selection],wrap=True),
        library_selection_summary,
        ft.Text('Выбор действует только на текущей странице. Проверка всей библиотеки не зависит от фильтров.',size=11,color=D.MUTED),
    ],spacing=6))
    empty_filter_state={'opened':False}
    def toggle_empty_filters(e=None):
        empty_filter_state['opened']=not empty_filter_state['opened']
        render_library()
    empty_filter_toggle=ft.TextButton('Фильтры и вид библиотеки', icon=ft.Icons.EXPAND_MORE,
                                     data='library_empty_filter_toggle',on_click=toggle_empty_filters)
    library_filter_area=ft.Column([empty_filter_toggle,library_filter_panel],spacing=4)
    integrity_summary=ft.Text('',size=12,color=D.MUTED)
    integrity_notice=ft.Text('',size=12,color=D.WARN)
    integrity_scan=ft.TextButton('Проверить библиотеку',icon=ft.Icons.SHIELD_OUTLINED)
    integrity_panel=ft.Column([ft.Row([ft.Text('Целостность архивов',weight=ft.FontWeight.BOLD),integrity_scan],wrap=True),
                              integrity_summary,integrity_notice],spacing=4)

    def integrity_display(path,records):
        with integrity_state['lock']:
            if path in integrity_state['active']:return Integrity('checking')
        return integrity_store.status(path,records)

    def library_rows(sessions):
        records=integrity_store.snapshot()
        return collect_rows(sessions,lambda path:integrity_display(path,records))

    def library_sig(rows):
        return tuple((str(r.path),r.archive.size,r.archive.title,r.archive.game,r.archive.mod_id,r.archive.file_id,r.archive.origin,r.archive.local_sha256,
                      r.session.when,r.integrity.state,r.integrity.checked,r.integrity.sha256,r.integrity.baseline,r.integrity.identity,r.integrity.reason) for r in rows)

    @archive_operation
    def verify_library(e=None,path=None,selection=None):
        if integrity_busy() or archive_check_state['busy'] or workflow['running'] or jobs.busy() or installing_jobs or manager_bridge.busy() or undo_history.pending_move is not None or history_travel.active:
            tell('Сначала завершите текущую операцию с архивами.')
            return
        rows=[a for session in list_sessions(PATHS['sessions']) for a in session.archives if is_supported(a.path)]
        if selection is not None:
            rows=[a for a in rows if a.path in selection]
            try:
                if not rows or len(rows)!=len(selection) or any(
                        archive_identity(a.path)!=selection[a.path] for a in rows):
                    raise ValueError('Stale selection')
                for a in rows:integrity_store.key(a.path)
            except (OSError,ValueError,DownloadError,RuntimeError):
                tell('Выбранные архивы изменились. Проверьте выбор заново.')
                refresh_library()
                return
        elif path is not None:
            rows=[a for a in rows if a.path==path]
        total=len(rows)
        if path is None and selection is None:
            # Process unverified/changed/failed entries first, never silently reset baselines.
            records=integrity_store.snapshot()
            rows.sort(key=lambda a:integrity_store.status(a.path,records).checked)
        # Bound each requested batch by archive count and compressed input size.
        selected=[]
        remaining=8*1024**3
        for a in rows[:100]:
            if a.size>remaining:
                continue
            selected.append(a)
            remaining-=a.size
        rows=selected
        if not rows:
            tell('Нет доступных архивов в пределах лимита проверки.')
            return
        integrity_state['busy']=True
        integrity_scan.disabled=True
        library_state['selected'].clear()
        pending_delete['path']=None
        integrity_notice.value='Проверяется библиотека…'
        render_library()
        def work():
            counts={}
            deadline=time.monotonic()+60
            checked=0
            for a in rows:
                if checked and time.monotonic()>=deadline:break
                checked+=1
                with integrity_state['lock']:
                    integrity_state['active'][a.path]=integrity_state['active'].get(a.path,0)+1
                reason=None
                try:
                    if selection is not None and archive_identity(a.path)!=selection[a.path]:
                        state='changed'
                        reason='archive_changed'
                    else:
                        result,_=integrity_store.check(a.path,game=a.game or None,force=True,**({'expected_identity':selection[a.path]} if selection is not None else {}))
                        state=result.state
                        reason=result.reason or None
                except (OSError,ValueError,DownloadError,RuntimeError,TypeError) as exc:
                    state='unavailable'
                    reason=archive_failure_reason(exc)
                    if reason=='archive_unknown':reason='archive_unavailable'
                finally:
                    with integrity_state['lock']:
                        active_counts=integrity_state['active']
                        active_counts[a.path]-=1
                        if not active_counts[a.path]:del active_counts[a.path]
                trace.emit('ui.action',step='archive_verify',status='ok' if state=='verified' else 'failed',reason=reason)
                counts[state]=counts.get(state,0)+1
            return ('integrity_batch',counts,checked,total)
        background(work)
        redraw()

    def finish_integrity_batch(counts,checked,total):
        integrity_state['busy']=False
        integrity_scan.disabled=False
        integrity_notice.value='Проверено: {} из {} · успешно: {} · требуют внимания: {}'.format(
            checked,total,counts.get('verified',0),checked-counts.get('verified',0))
        undo_history.note('archive_verified' if counts.get('verified',0)==checked else 'archive_verify_failed',failed=counts.get('verified',0)!=checked)
        refresh_library()

    integrity_scan.on_click=verify_library

    def refresh_library(e=None, *, sessions=None, rows=None):
        library_poll['generation']+=1
        sessions = list_sessions(PATHS['sessions']) if sessions is None else sessions
        rows=library_rows(sessions) if rows is None else rows
        library_signature['value']=library_sig(rows)
        library_state['rows']=rows
        counts={}
        for r in rows:
            state=r.integrity.state
            counts[state]=counts.get(state,0)+1
        integrity_summary.value='Проверено: {} · не проверено: {} · требуют внимания: {}'.format(
            counts.get('verified',0),counts.get('unchecked',0)+counts.get('checking',0),
            sum(counts.get(k,0) for k in ('failed','changed','unsupported','unavailable')))
        library_summary.value = (f"{plural(len(sessions), 'сессия', 'сессии', 'сессий')} · "
                                 f"{plural(len(rows), 'файл', 'файла', 'файлов')} · "
                                 f"{size_text(sum(session.size for session in sessions))}"
                                 if sessions else 'Здесь появятся скачанные файлы: каждая загрузка в своей папке с датой и временем.')
        render_library(draw=False)
        archives=[r.archive for r in rows]
        refresh_updates(archives=archives)
        refresh_jobs(archives=archives)

    def poll_library_background():
        if library_poll['pending'] is not None:return
        generation=library_poll['generation']
        library_poll['pending']=generation
        def work():
            try:
                sessions=list_sessions(PATHS['sessions'])
                rows=library_rows(sessions)
                return ('library_polled',generation,sessions,rows)
            except Exception:
                return ('library_polled',generation,None,None)
        background(work)

    def finish_library_poll(generation,sessions,rows):
        if library_poll['pending']!=generation:return
        library_poll['pending']=None
        if (generation!=library_poll['generation'] or sessions is None or rows is None or
                active['tab']!='downloads'):return
        if library_sig(rows)!=library_signature['value'] or (library_state['selected'] and
                reconcile_selection(library_state['selected'],library_state['view'].rows,integrity_store)!=library_state['selected']):
            refresh_library(sessions=sessions,rows=rows)
        elif history_area.visible:
            refresh_jobs(archives=[r.archive for r in rows])

    def render_library(*,draw=True):
        prefs=library_state['prefs']
        rows=library_state['rows']
        # An empty library needs guidance, not a full panel of disabled file actions.
        # Saved filters remain visible so the user can always clear them.
        empty_filter_toggle.visible=not rows and not prefs.filtered
        empty_filter_toggle.content='Скрыть фильтры библиотеки' if empty_filter_state['opened'] else 'Фильтры и вид библиотеки'
        empty_filter_toggle.icon=ft.Icons.EXPAND_LESS if empty_filter_state['opened'] else ft.Icons.EXPAND_MORE
        library_filter_panel.visible=bool(rows) or prefs.filtered or empty_filter_state['opened']
        integrity_panel.visible=bool(rows) or bool(source_text(integrity_notice))
        games=[('all','Все игры'),('unknown','Игра не указана'),*game_choices(rows)]
        if prefs.game not in dict(games):
            games.append((prefs.game,prefs.game.removeprefix('game:')))
        if [o.key for o in library_game.options]!=[k for k,_ in games]:
            library_game.options=[ft.dropdown.Option(k,v) for k,v in games]
        library_game.value=prefs.game
        view=library_pages.page(rows,prefs,library_state['page'])
        library_state.update(view=view,page=view.number)
        previous=library_state['selected']
        selected=reconcile_selection(previous,view.rows,integrity_store)
        if len(selected)!=len(previous):
            integrity_notice.value='Изменённые или скрытые файлы исключены из выбора.'
        library_state['selected']=selected
        busy=integrity_busy() or archive_check_state['busy']
        library_match_summary.value='Найдено: {} из {} · {}'.format(view.matched,view.total,size_text(view.matched_bytes))
        library_page_label.value='Страница {} из {}'.format(view.number,view.pages)
        library_previous.disabled=view.number<=1
        library_next.disabled=view.number>=view.pages
        library_selection_summary.value='Выбрано для проверки: {} · {}'.format(len(selected),size_text(selection_size(selected)))
        library_verify_selection.disabled=busy or not selected
        library_select_page.disabled=busy or not any(r.selectable for r in view.rows)
        library_clear_selection.disabled=busy or not selected
        if active['tab']!='downloads':
            library.controls.clear()
            library_state['delete_stamps']={}
            pending_delete.update(path=None,stamp=None,fingerprint=None)
            if draw:redraw()
            return
        # A session delete is offered only for a complete, unfiltered session.
        groups={}
        for r in view.rows:
            group=r.session.folder.name if prefs.group=='session' else ('game',r.key) if prefs.group=='game' else ('flat','')
            groups.setdefault(group,[]).append(r)
        stamps={r.path:(r.archive.size,r.archive.game,r.archive.mod_id,r.archive.file_id) for r in view.rows}
        controls=[]
        opened={}
        selectable={r.path for r in view.rows if r.selectable}
        states={r.path:r.integrity for r in view.rows}
        ticket=pending_delete.get('ticket')
        common=dict(on_reveal=reveal_file,pending=pending_delete['path'],on_delete=ask_delete,
                    on_confirm=lambda:confirm_delete(ticket),on_cancel=lambda:cancel_delete(ticket),on_verify=lambda p:verify_library(path=p),
                    selected=selected,on_select=None if busy else select_library_file)
        if not view.rows and rows:
            controls.append(ft.Text('Нет файлов, соответствующих фильтрам.',color=D.MUTED))
        for index,(group,members) in enumerate(groups.items()):
            opened[group]=session_open.get(group,index==0 or prefs.filtered or prefs.group!='session')
            if prefs.group=='session':
                source=members[0].session
                full=not prefs.filtered and len(members)==len(source.archives)
                if full:
                    stamps[source.folder]=tuple(sorted((str(a.path),a.size,a.game,a.mod_id,a.file_id) for a in source.archives))
                controls.append(session_card(Session(source.folder,source.when,[r.archive for r in members]),
                    opened=opened[group],now=datetime.now(),on_toggle=toggle_session,on_open_folder=open_folder,
                    integrity=states.get,selectable=lambda p:p in selectable,allow_session_delete=full,total_files=len(source.archives),**common))
            else:
                title=('Все файлы страницы' if prefs.group=='flat' else
                       members[0].archive.game or 'Игра не указана')
                controls.append(library_group_card(title,members,opened=True if prefs.group=='flat' else opened[group],
                    on_toggle=None if prefs.group=='flat' else lambda g=group:toggle_session(g),
                    origin=lambda r:r.session.folder.name+' · '+(r.archive.game or screen.text('Игра не указана')),
                    **common))
            controls[-1].data=('library_card',prefs.group,group)
        library_state['opened']=opened
        library_state['delete_stamps']=stamps
        # If a concurrent refresh hid or changed a confirmation, remove it before rendering.
        pending=pending_delete['path']
        if pending is not None and stamps.get(pending)!=pending_delete.get('stamp'):
            pending_delete['path']=None
            render_library(draw=draw)
            return
        previous={c.data:c for c in library.controls if isinstance(c.data,tuple) and c.data[:1]==('library_card',)}
        library.controls[:]=[reuse_library_card(previous.get(c.data),c) if isinstance(c.data,tuple) and c.data[:1]==('library_card',) else c
                             for c in controls]
        if draw:redraw()

    def select_library_file(path,checked):
        if integrity_busy() or archive_check_state['busy']:
            return
        selected=library_state['selected']
        row=next((r for r in library_state['view'].rows if r.path==path),None)
        if row is None:return
        if not checked:
            selected.pop(path,None)
        else:
            try:library_state['selected']=add_selection(selected,row,integrity_store)
            except (OSError,ValueError,DownloadError,RuntimeError):
                tell('Файл недоступен или превышен лимит выбора: 100 архивов, 8 ГиБ.')
        render_library()

    def select_library_page(e=None):
        if integrity_busy() or archive_check_state['busy']:return
        selected=dict(library_state['selected'])
        eligible=[r for r in library_state['view'].rows if r.selectable]
        for row in eligible:
            try:selected=add_selection(selected,row,integrity_store)
            except (OSError,ValueError,DownloadError,RuntimeError):continue
        library_state['selected']=selected
        if len(selected)<len(eligible):
            tell('Часть файлов не выбрана: лимит 100 архивов, 8 ГиБ или недоступный путь.')
        render_library()

    def clear_library_selection(e=None):
        library_state['selected'].clear()
        render_library()

    def read_library_controls():
        return library_preferences(dict(query=library_query.value,game=library_game.value,
            format=library_format.value,status=library_status.value,sort=library_sort.value,group=library_group.value))

    def apply_library_filters(e=None):
        new=read_library_controls()
        if new!=library_state['prefs']:
            library_state.update(prefs=new,page=1,selected={})
            pending_delete['path']=None
            session_open.clear()
            render_library()

    def save_library_view(e=None):
        try:
            apply_library_filters()
            save_preferences(library_preferences_path,library_state['prefs'])
            tell('Вид библиотеки сохранён.')
        except (OSError,ValueError,TypeError,RuntimeError):
            tell('Не удалось сохранить вид библиотеки.')

    def reset_library_view(e=None):
        default=LibraryPreferences()
        for ctrl,value in ((library_query,default.query),(library_game,default.game),(library_format,default.format),
                           (library_status,default.status),(library_sort,default.sort),(library_group,default.group)):
            ctrl.value=value
        library_state.update(prefs=default,page=1,selected={})
        pending_delete['path']=None
        session_open.clear()
        render_library()

    def turn_library_page(delta):
        current=library_state['view']
        target=max(1,min(current.number+delta,current.pages))
        if target!=current.number:
            library_state.update(page=target,selected={})
            pending_delete['path']=None
            session_open.clear()
            render_library()

    library_query.on_change=apply_library_filters
    for ctrl in (library_game,library_format,library_status,library_sort,library_group):
        ctrl.on_select=apply_library_filters
    library_previous.on_click=lambda e:turn_library_page(-1)
    library_next.on_click=lambda e:turn_library_page(1)
    library_save.on_click=save_library_view
    library_reset.on_click=reset_library_view
    library_select_page.on_click=select_library_page
    library_clear_selection.on_click=clear_library_selection
    library_verify_selection.on_click=lambda e:verify_library(selection=dict(library_state['selected']))

    def ask_delete(path):
        trace.emit('ui.action', step='delete')
        stamp=library_state['delete_stamps'].get(path)
        if stamp is None:
            refresh_library()
            return
        try:
            fingerprint=session_trash.fingerprint(path)
        except (OSError,ValueError,RuntimeError):
            tell('Файл недоступен. Обновите список и повторите выбор.')
            refresh_library()
            return
        pending_delete.update(path=path,stamp=stamp,fingerprint=fingerprint,ticket=object())
        refresh_library()

    def cancel_delete(ticket):
        if ticket is None or ticket is not pending_delete.get('ticket'):return
        pending_delete.update(path=None,ticket=None)
        refresh_library()

    def remove_archive_for_history(path, candidate=None, redo_guard=None, *, expected_fingerprint=None):
        saved_updates = list(updates_state['found'])
        checked_at = updates_state['checked_at']
        if candidate is not None:
            validate_candidate(PATHS['sessions'], candidate)
        action = (session_trash.remove(path) if expected_fingerprint is None else
                  session_trash.remove(path,expected_fingerprint=expected_fingerprint))
        def undo_archive():
            if candidate is not None and cleanup_blocked(replay=True):
                raise OSError('Cleanup is blocked by another operation')
            action.undo()
            if updates_state['checked_at']==checked_at:
                updates_state['found'] = saved_updates
                try:
                    save_found(PATHS['updates'], saved_updates, now=checked_at)
                except OSError:
                    trace.emit('ui.user_warning')
        def redo_archive():
            if candidate is not None:
                if cleanup_blocked(replay=True):
                    raise OSError('Cleanup is blocked by another operation')
                validate_candidate(PATHS['sessions'], candidate, restored=True)
            if redo_guard is not None:redo_guard()
            action.redo()
        undo_history.push(Action('archive_delete', undo_archive, redo_archive, path.name))

    @archive_operation
    def confirm_delete(ticket):
        """Move to session trash only when no operation uses the archive."""
        if ticket is None or ticket is not pending_delete.get('ticket') or pending_delete['path'] is None:
            return
        if manager_bridge.busy():
            tell('Сначала завершите команду менеджера модов.')
            return
        path=pending_delete['path']
        pending_delete.update(path=None,ticket=None)
        session = workflow['current']
        running = session.collection.folder if workflow['running'] and session and session.collection else None
        if path is None:
            return
        if workflow['running'] or jobs.busy() or integrity_busy() or installing_jobs or archive_check_state['busy'] or (running is not None and running in (path, path.parent)):
            tell('Эта папка сейчас используется загрузкой. Удалить её можно, когда загрузка закончится.')
            refresh_library()
            return
        # Re-evaluate the exact session/file list before using the confirmation.
        stamp=pending_delete.get('stamp')
        fingerprint=pending_delete.get('fingerprint')
        refresh_library()
        if stamp is None or library_state['delete_stamps'].get(path)!=stamp:
            tell('Состав библиотеки изменился. Подтвердите удаление заново.')
            return
        try:
            if fingerprint is None or session_trash.fingerprint(path)!=fingerprint:
                tell('Состав библиотеки изменился. Подтвердите удаление заново.')
                return
            remove_archive_for_history(path,expected_fingerprint=fingerprint)
            trace.emit('ui.action', step='delete')
            tell('Удалено на время сессии. Ctrl+Z возвращает файлы; при закрытии приложения удаление станет окончательным.')
        except (OSError, ValueError) as exc:
            tell(f'Не удалось удалить: {exc}')
        refresh_library()
        refresh_present()

    def refresh_updates(*,archives=None):
        """The offer disappears by itself once the new file is here, or the mod itself is not."""
        if updates_state['found']:
            if archives is None:archives=ArchiveIndex(PATHS['sessions']).archives
            here={(archive.game,archive.mod_id) for archive in archives}
            files={(archive.game,archive.mod_id,archive.file_id) for archive in archives if archive.size>0 and archive.file_id}
            still=[update for update in updates_state['found']
                   if update.key in here and (update.game,update.mod_id,update.file_id) not in files]
            if len(still) != len(updates_state['found']):
                updates_state['found'] = still
                try:
                    save_found(PATHS['updates'], still, now=updates_state['checked_at'])
                except OSError:
                    pass
        found = updates_state['found']
        updates_area.controls[:] = [updates_card(found, on_fetch=lambda update: fetch_updates([update]),
                                                 on_fetch_all=lambda: fetch_updates(updates_state['found']),
                                                 on_page=lambda update: open_mod_page(f'https://www.nexusmods.com/{update.game}/mods/{update.mod_id}'))] if found else []
        updates_area.visible = bool(found)
        downloads_count.value = str(len(found))
        downloads_badge.visible = bool(found)

    @archive_operation
    def check_updates(e=None, quiet=False):
        if updates_state['checking']:
            return
        updates_state['checking'] = True
        if not quiet:
            tell('Проверяем новые версии скачанных модов…')
        def work():
            try:
                return ('updates', find_updates(list_sessions(PATHS['sessions']), mod_infos, mod_files), '', quiet)
            except Exception as exc:  # a check that failed changes nothing
                return ('updates', None, str(exc)[:160], quiet)
        background(work)

    def fetch_updates(updates):
        if workflow['running']:
            tell('Сейчас идёт другая загрузка. Новую версию можно скачать, когда она закончится.')
            return
        if not updates or not ready_to_download():
            return
        trace.emit('ui.action', step='update')
        items = normalize_entries([{'url': f'https://www.nexusmods.com/{update.game}/mods/{update.mod_id}?tab=files&file_id={update.file_id}',
                                    'title': update.title} for update in updates])
        run_outside_list(items, {identity(item): (plan.choices[identity(item)].target if identity(item) in plan.choices else plan.default_target)
                                 for item in items})

    def toggle_session(name):
        session_open[name]=not library_state['opened'].get(name,True)
        render_library()

    def reveal_file(path):
        trace.emit('ui.action', step='file_reveal')
        """Explorer with this very file selected."""
        path = Path(path)
        if not path.is_file():
            tell('Этого файла уже нет на диске. Список обновлён.')
            refresh_library()
            return
        try:
            if os.name == 'nt':
                subprocess.Popen(f'explorer /select,"{path}"')
                focus_explorer(path.parent)
            else:
                open_folder(path.parent)
        except OSError as exc:
            tell(f'Не удалось показать файл: {exc}')

    archive_field = D.text_field(label='Путь к архиву ZIP, 7z или RAR', hint_text='Вставьте путь к архиву (Ctrl+V)', expand=True)
    archive_result = ft.Text('Выберите ZIP, 7z или RAR для проверки.', color=D.MUTED, size=12)

    def clear_manual_archive_result(e=None):
        archive_result.value='Выберите ZIP, 7z или RAR для проверки.'
        archive_result.color=D.MUTED
        redraw()

    archive_field.on_change=clear_manual_archive_result
    archive_check_state={'busy':False}
    @archive_operation
    def start_archive_check(path,kind,context=None):
        if (archive_check_state['busy'] or integrity_busy()):
            tell('Проверка архива уже выполняется.')
            return False
        archive_check_state['busy']=True
        trace.emit('ui.action',step='archive_verify',status='pending')
        def work():
            try:
                game=context[1]['game'] if context else None
                if library_contains(path):
                    result,details=integrity_store.check(path,game=game,preview=True,force=True)
                    if result.state!='verified':
                        raise ArchiveVerificationError(result.reason or 'archive_unknown')
                else:
                    details=verify_archive(path,game=game)
                return ('archive_verified',kind,path,context,details,None)
            except (DownloadError,OSError,ValueError) as exc:
                return ('archive_verified',kind,path,context,None,archive_failure_reason(exc))
            except Exception:
                return ('archive_verified',kind,path,context,None,'archive_unknown')
        background(work)
        return True

    def check_archive(e=None):
        value=(archive_field.value or '').strip().strip('"')
        if not value:
            tell('Выберите ZIP, 7z или RAR для проверки.')
            return
        if start_archive_check(Path(value).expanduser().absolute(),'manual'):
            archive_result.value='Проверяется содержимое архива…'
            archive_result.color=D.WARN
        redraw()

    @archive_operation
    def unpack_archive(e=None):
        if integrity_busy() or archive_check_state['busy'] or workflow['running'] or jobs.busy() or manager_bridge.busy():
            tell('Сначала завершите текущую операцию с архивами.')
            return
        try:
            path=Path(archive_field.value.strip().strip('"')).expanduser().absolute()
            game,in_library=manual_archive_game(path)
            verified_identity=require_verified(path,store=integrity_store if in_library else None,game=game)
            location, details = stage_archive(path, PATHS['staging'],expected_identity=verified_identity)
            remember_stage_origin(location,game)
            install_stage.value=str(location)
            archive_result.value = f"Распаковано {details['files']} файлов в {location}. Файлы игры не изменены."
        except (DownloadError, OSError, ValueError) as exc:
            archive_result.value = f'Не удалось подготовить архив: {exc}'
        redraw()

    library = ft.Column(data='archive_library_rows',spacing=8)
    session_open = {}  # sessions the person folded or unfolded; the newest starts unfolded
    pending_delete = {'path': None}  # what is waiting for «В Корзину», right where it was asked
    updates_area = ft.Column(spacing=8, visible=False)
    checked_at, found_earlier = load_found(PATHS['updates'])
    updates_state = {'found': found_earlier, 'checked_at': checked_at, 'checking': False}

    def open_folder(folder_path):
        trace.emit('ui.action', step='folder_open')
        import os
        try:
            if not Path(folder_path).is_dir():
                if Path(folder_path) != PATHS['sessions']:
                    tell('Этой папки уже нет на диске. Список обновлён.')
                    refresh_library()
                    return
                Path(folder_path).mkdir(parents=True, exist_ok=True)
            if os.name == 'nt':
                os.startfile(str(folder_path))
                focus_explorer(folder_path)
            else:
                tell(f'Папка: {folder_path}')
        except OSError as exc:
            tell(f'Не удалось открыть папку: {exc}')

    def open_library(e=None):
        open_folder(PATHS['sessions'])

    def find_mo2(e=None):
        manually_selected = (mo2_ini.value or '').strip().strip('"')
        matches = find_mo2_instances([manually_selected]) if manually_selected else find_mo2_instances()
        if not matches and manually_selected:
            matches = find_mo2_instances()
        if not matches:
            tell('MO2 не найден автоматически. Вставьте папку его установки или путь ModOrganizer.ini.')
            return
        if len(matches) == 1:
            mo2_ini.value = str(matches[0])
            destination_mode.value = 'mo2'
            refresh_mo2_profiles()
            tell(f'Найден экземпляр MO2: {matches[0]}. Проверьте папку и сохраните настройки.')
        else:
            # Do not silently select the wrong game/profile.
            tell(f'Найдено {len(matches)} экземпляров MO2. Укажите нужный ModOrganizer.ini: ' + '; '.join(str(x) for x in matches[:4]))
        redraw()

    # Local intake shares the library and all existing archive-operation guards.
    local_import_paths=ft.TextField(label='Пути локальных архивов (по одному на строку)',multiline=True,min_lines=2,max_lines=5)
    local_import_game=ft.TextField(label='Код игры локальных архивов',hint_text='skyrimspecialedition',width=330)
    local_import_status=ft.Text('',size=12,selectable=True)
    local_import_results=ft.Column(spacing=2,scroll=ft.ScrollMode.AUTO,visible=False)
    local_import_confirm=D.confirmation_checkbox(label='Подтверждаю игру и копирование выбранных архивов в библиотеку',value=False)
    local_import_state={'receipt':None,'busy':False,'stop':None}
    local_import_preview=ft.Button('Проверить выбор архивов')
    local_import_start=ft.Button('Импортировать архивы',disabled=True)
    local_import_stop=ft.TextButton('Остановить после текущего архива',disabled=True)
    local_import_body=ft.Column(visible=False,spacing=6)
    local_import_toggle=ft.TextButton('Добавить локальные архивы',icon=ft.Icons.ADD)

    def local_import_inputs():
        return (local_import_paths.value or '',(local_import_game.value or '').strip().lower(),profile_state['epoch'])

    def local_import_changed(e=None):
        local_import_state['receipt']=None
        local_import_confirm.value=False
        local_import_start.disabled=True
        local_import_status.value=''
        local_import_results.controls.clear()
        local_import_results.visible=False
        redraw()

    def toggle_local_import(e=None):
        if local_import_state['busy']:return
        local_import_body.visible=not local_import_body.visible
        if local_import_body.visible:
            local_import_game.value=active_profile_game() or local_import_game.value or ''
        local_import_changed()

    def local_import_confirmed(e=None):
        receipt=local_import_state['receipt']
        local_import_start.disabled=not bool(receipt and receipt[0]==local_import_inputs() and local_import_confirm.value and not local_import_state['busy'])
        redraw()

    @archive_operation
    def preview_local_import(e=None):
        local_import_changed()
        if active['tab']!='downloads' or not local_import_body.visible or profiles_busy():
            return
        try:
            inputs=local_import_inputs()
            game=inputs[1]
            if not profiles.valid_game(game) or (active_profile_game() and active_profile_game()!=game):
                raise ValueError('Game required')
            paths=[Path(line.strip().strip('"')) for line in inputs[0].splitlines() if line.strip()]
            selected=select_local_archives(PATHS['sessions'],paths)
            local_import_state['receipt']=(inputs,selected)
            local_import_status.value='Выбрано локальных архивов: {} · {} · {}'.format(len(selected),size_text(sum(s.identity[2] for s in selected)),game)
        except (OSError,ValueError,DownloadError,TypeError):
            local_import_status.value='Проверьте код игры и пути ZIP, 7z или RAR. Нужны доступные внешние файлы без дубликатов.'
        local_import_confirmed()

    def set_local_import_busy(busy):
        local_import_state['busy']=busy
        archive_check_state['busy']=busy
        for c in (local_import_paths,local_import_game,local_import_preview,local_import_confirm,local_import_toggle):
            c.disabled=busy
        local_import_stop.disabled=not busy
        local_import_start.disabled=True

    @archive_operation
    def start_local_import(e=None):
        receipt=local_import_state['receipt']
        if (active['tab']!='downloads' or not local_import_body.visible or not receipt or
                not local_import_confirm.value or local_import_state['busy'] or profiles_busy()):
            return
        if receipt[0]!=local_import_inputs():
            local_import_changed();return
        inputs,selected=receipt
        if active_profile_game() and active_profile_game()!=inputs[1]:
            local_import_changed();return
        stop=threading.Event()
        local_import_state.update(receipt=None,stop=stop)
        local_import_confirm.value=False
        local_import_status.value='Проверяются и копируются локальные архивы…'
        local_import_results.controls.clear()
        local_import_results.visible=False
        set_local_import_busy(True)
        def work():
            try:return ('local_archive_import',import_local_archives(PATHS['sessions'],selected,inputs[1],stop=stop.is_set),None)
            except Exception as exc:return ('local_archive_import',(),archive_failure_reason(exc))
        try:background(work)
        except (OSError,RuntimeError):
            finish_local_import((),'archive_unavailable')
        redraw()

    def stop_local_import(e=None):
        if local_import_state['busy'] and local_import_state['stop'] is not None:
            local_import_state['stop'].set()
            local_import_stop.disabled=True
            local_import_status.value='Остановка после текущего архива запрошена.'
            redraw()

    def finish_local_import(results,error):
        set_local_import_busy(False)
        local_import_state['stop']=None
        count=sum(r.destination is not None for r in results)
        local_import_status.value=('Не удалось начать импорт. Проверьте выбор, свободное место и доступность файлов.' if error else
            'Импортировано: {} из {}. Исходные файлы сохранены.'.format(count,len(results)))
        labels={'duplicate':'Дубликат содержимого в выбранной группе','stopped':'Пропущено по запросу остановки'}
        local_import_results.controls=[ft.Text(r.source.name+' · '+('Добавлен в библиотеку' if r.destination else labels.get(r.reason,archive_message(r.reason))),
            size=12,selectable=True,color=D.GOOD if r.destination else D.WARN) for r in results]
        local_import_results.visible=bool(results)
        local_import_results.height=min(160,max(32,len(results)*26))
        undo_history.note('local_archive_import' if count else 'local_archive_import_failed',str(count),failed=not bool(count))
        if count and count<len(results):undo_history.note('local_archive_import_failed',str(len(results)-count),failed=True)
        local_import_paths.value=''
        refresh_library()
        refresh_native_archives()
        redraw()

    local_import_paths.on_change=local_import_game.on_change=local_import_changed
    local_import_confirm.on_change=local_import_confirmed
    local_import_preview.on_click=preview_local_import
    local_import_start.on_click=start_local_import
    local_import_stop.on_click=stop_local_import
    local_import_toggle.on_click=toggle_local_import
    local_import_panel=ft.Column([local_import_toggle,local_import_body],spacing=4)

    def make_downloads():
        local_import_body.controls=[ft.Text('Выберите архивы для одной игры. Будут созданы проверенные копии; оригиналы останутся на месте. Nexus ID не назначаются. Установка не запускается.',size=12,color=D.MUTED),
            input_interactions.path_row(local_import_paths,('zip','7z','rar'),'Выбрать локальные архивы',multiple=True),local_import_game,local_import_preview,
            local_import_confirm,ft.Row([local_import_start,local_import_stop],wrap=True),local_import_status,local_import_results]
        return downloads_view(nxm_field=nxm_field, import_nxm=import_nxm, next_free=next_free, free_count=free_count, archive_field=input_interactions.path_row(archive_field,('zip','7z','rar'),'Выбрать архив ZIP, 7z или RAR'), check_archive=check_archive, unpack_archive=unpack_archive, archive_result=archive_result, summary=library_summary, now_area=now_area, library=library, history_button=history_button, history_area=history_area, refresh_library=refresh_library, open_library=open_library, updates_area=updates_area, check_updates=check_updates, refresh=redraw, integrity_panel=integrity_panel,library_filter_panel=library_filter_area,open_pace_settings=open_pace_settings,local_import_panel=local_import_panel)

    def enable_nxm(e=None):
        try:
            register_nxm()
            tell('Обработчик nxm:// зарегистрирован для текущего пользователя Windows. Выберите Nexus Tab Installer, если браузер спросит, чем открыть ссылку.')
        except Exception as exc:
            tell(f'Не удалось зарегистрировать nxm://: {exc}')

    def detect_managers(e=None):
        try:
            root = (mo2_ini.value or '').strip().strip('\"')
            mo2_found = discover_mo2(roots=[root]) if root else discover_mo2()
            if not mo2_found and root:
                mo2_found = discover_mo2()
            found = mo2_found + discover_vortex()
        except (OSError, ValueError) as exc:
            tell(f'Не удалось выполнить поиск MO2/Vortex: {exc}')
            return
        detected_managers.controls.clear()
        if not found:
            detected_managers.controls.append(ft.Text('MO2/Vortex автоматически не найдены. Укажите папку вручную.'))
        for candidate in found:
            def choose(e, candidate=candidate):
                destination_mode.value = candidate.manager
                if candidate.manager == 'mo2':
                    mo2_ini.value = str(candidate.config)
                    tell('Найден экземпляр MO2. Проверьте Downloads перед сохранением.')
                    store_config()
                else:
                    # Vortex downloads path can be customized: never silently guess it.
                    if candidate.downloads:
                        folder.value = str(candidate.downloads)
                    tell('Vortex обнаружен. Подтвердите папку Downloads в Vortex → Settings → Download.')
                redraw()
            detected_managers.controls.append(ft.Row([
                ft.Text(candidate.label, expand=True, size=12),
                ft.Button('Выбрать', on_click=choose)
            ]))
        redraw()

    def describe_managers():
        lines = []
        try:
            info = instance_info(mo2_ini.value)
            lines.append(f"MO2 {info['version']}: {info['game']}, профиль {mo2_profile.value or 'не выбран'}.")
        except (OSError, ValueError):
            lines.append('MO2 не найден: укажите его папку и нажмите «Найти MO2».')
        exe = (vortex_exe.value or '').strip()
        lines.append(f'Vortex: {exe}.' if exe and Path(exe).is_file()
                     else 'Vortex не найден: укажите Vortex.exe.')
        manager_status.value = ' '.join(lines)

    def find_vortex_program(e=None):
        found = vortex_link.find_vortex()
        if found:
            vortex_exe.value = str(found)
            persist_config(silent=True)
        describe_managers()
        tell(f'Найден Vortex: {found}' if found else 'Vortex не найден в обычных местах. Укажите путь к Vortex.exe.')

    def check_vortex(e=None):
        exe = (vortex_exe.value or '').strip()
        if not exe or not Path(exe).is_file():
            tell('Сначала укажите Vortex.exe.')
            return
        tell('Проверяем Vortex…')
        background(lambda: ('vortex_checked', vortex_link.describe(exe)))

    def open_manager(program):
        trace.emit('ui.action', step='manager')
        """Starts the manager the person chose in the settings, nothing else."""
        if not program or not Path(program).is_file():
            tell('Программа не найдена. Проверьте её путь.')
            return
        try:
            os.startfile(str(program))
        except OSError as exc:
            tell(f'Не удалось запустить: {exc}')

    def open_mo2(e=None):
        try:
            open_manager(instance_info(mo2_ini.value)['exe'])
        except (OSError, ValueError):
            tell('Сначала укажите папку MO2. Если он установлен не портативно, запустите его сами.')

    def open_vortex(e=None):
        open_manager((vortex_exe.value or '').strip())

    def refresh_mo2_profiles(e=None):
        try:
            names=available_profiles(mo2_ini.value)
            mo2_profile.options=[ft.dropdown.Option(p) for p in names]
            preferred=mo2_profile.value or instance_info(mo2_ini.value)['profile']
            mo2_profile.value=preferred if preferred in names else (names[0] if len(names)==1 else None)
            managed_status.value=f'Профилей найдено: {len(names)}. Выберите профиль вручную.'
        except (OSError, ValueError) as exc:
            managed_status.value=f'Не удалось найти профили: {exc}'
        redraw()

    @archive_operation
    def install_archive_into_mo2(e=None):
        if integrity_busy() or archive_check_state['busy'] or workflow['running'] or jobs.busy():
            tell('Сначала завершите текущую операцию с архивами.')
            return
        if manager_bridge.busy():
            tell('Сначала завершите команду менеджера модов.')
            return
        try:
            if not mo2_profile.value: raise MO2InstallError('Сначала выберите профиль MO2')
            archive = archive_field.value.strip().strip('\"')
            if not archive: raise MO2InstallError('Выберите архив на вкладке Загрузки')
            path=Path(archive).expanduser().absolute()
            game,in_library=manual_archive_game(path)
            domain=declared_mo2_game(game)
            ini,profile,name=mo2_ini.value,mo2_profile.value,mo2_name.value or path.stem
            check_game(ini,domain)
            verified_identity=require_verified(path,store=integrity_store if in_library else None,game=game)
            location, info = stage_archive(path, PATHS['staging'],expected_identity=verified_identity)
            digest=remember_stage_origin(location,game)
            check_game(ini,domain)
            result=install_simple(location, ini, profile, name,expected_stage_digest=digest)
            manual_mo2_game.value=''
            install_stage.value=str(location)
            managed_status.value=f"Архив {info['name']} распакован. В MO2 включён {result['mod']} (профиль {result['profile']})."
        except (MO2InstallError, DownloadError, OSError, UnicodeError, ValueError) as exc:
            managed_status.value=f'Установка архива MO2 остановлена: {exc}'
        redraw()

    @archive_operation
    def install_into_mo2(e=None):
        if integrity_busy() or workflow['running'] or jobs.busy():
            tell('Сначала завершите текущую загрузку и установку.')
            return
        if manager_bridge.busy():
            tell('Сначала завершите команду менеджера модов.')
            return
        try:
            if not mo2_profile.value: raise MO2InstallError('Сначала выберите профиль MO2')
            stage=Path((install_stage.value or '').strip().strip('"')).expanduser().absolute()
            if not (install_stage.value or '').strip():
                raise MO2InstallError('Выберите подготовленную папку staging.')
            try:
                game,digest=stage_origin.read(PATHS['staging'],PATHS['base']/'history'/'stage-origins',stage)
            except (OSError,ValueError,TypeError,RuntimeError) as exc:
                raise MO2InstallError('Не удалось подтвердить происхождение staging. Подготовьте архив заново.') from exc
            domain=declared_mo2_game(game)
            ini,profile,name=mo2_ini.value,mo2_profile.value,mo2_name.value
            check_game(ini,domain)
            result=install_simple(stage,ini,profile,name,expected_stage_digest=digest)
            manual_mo2_game.value=''
            managed_status.value=f"Установлен и включён в профиле {result['profile']}: {result['mod']}"
        except (MO2InstallError, OSError, UnicodeError) as exc:
            managed_status.value=f'Установка MO2 отклонена: {exc}'
        redraw()

    @archive_operation
    def managed_install(e=None):
        if integrity_busy() or rollback_state['busy'] or workflow['running'] or jobs.busy():
            tell('Сначала завершите текущую загрузку и установку.')
            return
        if manager_bridge.busy():
            tell('Сначала завершите команду менеджера модов.')
            return
        try:
            if not (install_stage_custom.value or '').strip() or not (install_target.value or '').strip():
                tell('Укажите исходную и целевую папки.')
                return
            target=pending_install_recovery._absolute(Path(install_target.value.strip()).expanduser())
            stage=pending_install_recovery._absolute(Path(install_stage_custom.value.strip()).expanduser())
            # Do not let this installer manipulate known externally managed downloads.
            if target.resolve() == Path(destination_folder()).resolve():
                raise InstallError('Выбрана папка загрузок менеджера. Для MO2/Vortex установка выполняется внутри их интерфейса.')
            if fomod_blocked():
                tell('Сначала завершите текущую загрузку и установку.')
                return
            expected=fomod_target_state['report']
            if not (expected and expected.ready and expected.stage==stage and expected.target==target and
                    fomod_target_confirm.value and not fomod_target_state['busy']):
                tell('Сначала проверьте целевую папку и подтвердите изменения.')
                return
            clear_fomod_target()
            mid=deploy(stage,target,install_log,'Manual installation',expected_target=expected)
            undo_history.note('managed_install')
            install_id_field.value = mid
            clear_rollback()
            managed_status.value = f'Установлено. ID: {mid}. Резервные копии сохранены.'
            refresh_managed()
        except (fomod.FomodError,pending_install_recovery.RecoveryError):
            managed_status.value='План или подготовленные файлы изменены либо недоступны. Повторите проверку.'
        except (InstallError, OSError, ValueError, DestinationError) as exc:
            managed_status.value = f'Ошибка установки: {exc}'
        redraw()

    def invalidate_rollback():
        rollback_state['epoch']+=1
        rollback_state['receipt']=None
        rollback_confirm.value=False
        rollback_details.controls=[]
        rollback_info.value='Сначала проверьте план отката.'
        rollback_info.color=D.MUTED

    def clear_rollback(e=None):
        clear_install_audit()
        clear_pending_install()
        invalidate_rollback()
        redraw()

    def clear_install_audit():
        audit_state['report']=None
        audit_export.disabled=True
        audit_details.controls=[]
        audit_info.value='Выберите ID установки или прерванного плана.'

    @archive_operation
    def scan_install_audit(e=None):
        if audit_state['busy'] or rollback_state['busy'] or rollback_blocked() or app_update_state['busy']:
            tell('Сначала завершите текущую загрузку и установку.')
            return
        mid=(install_id_field.value or '').strip()
        clear_install_audit()
        audit_state['busy']=True
        audit_scan.disabled=True
        with integrity_state['lock']:integrity_state['maintenance']=True
        audit_info.value='Проверяются файлы и контрольные суммы SHA-256…'
        def work():
            try:return ('install_audit',mid,installation_audit.inspect(install_log,mid))
            except Exception:return ('install_audit',mid,None)
        background(work);redraw()

    def render_install_audit(e=None):
        report=audit_state['report']
        audit_details.controls=[]
        if report is None:return
        labels={'installed':'Установленная версия','original':'Исходная версия','both':'Обе версии совпадают',
                'absent_original':'Отсутствует как до установки','missing':'Отсутствует','changed':'Изменён или повреждён',
                'unsafe':'Небезопасный путь','valid':'SHA-256 совпадает','not_required':'Не требуется'}
        results={'expected':'Все проверяемые файлы совпадают с планом установки.',
                 'before':'Наблюдается исходное состояние файлов.',
                 'indistinguishable':'Исходная и ожидаемая версии неразличимы.',
                 'mixed':'Наблюдаются исходные и установленные файлы.',
                 'different':'Обнаружены расхождения с сохранённым планом.',
                 'unknown':'Полный результат не установлен.',
                 'rollback_pending':'Журнал отмечает прерванный откат.'}
        warnings={'overlap':'Другие установки могут использовать эти файлы.',
            'overlap_unknown':'Не удалось полностью проверить пересечения установок.',
            'journal_changed':'Журнал изменился во время проверки.',
            'target_changed':'Целевая папка больше не соответствует исходной установке. Верните исходную папку или подключите прежний накопитель.',
            'limit':'Достигнут лимит проверки.','journal':'Журнал повреждён или недоступен.'}
        audit_info.value=results[report.result]+' '+(
            'Проверено файлов: {} из {}.'.format(len(report.rows),report.total) if report.total
            else 'Состав файлов не подтверждён; проверка не выполнена.')
        audit_info.color=D.GOOD if report.result=='expected' and not report.warnings else D.WARN
        audit_details.controls.append(ft.Text('Последнее наблюдение: {}'.format(time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(report.observed))),size=11))
        if report.target:audit_details.controls.append(ft.Text(report.target,size=11,selectable=True))
        for warning in report.warnings:audit_details.controls.append(ft.Text(warnings[warning],size=12,color=D.WARN))
        counts=report.counts
        if report.rows:audit_details.controls.append(ft.Text('Установлено: {} · исходных: {} · совпали обе: {} · отсутствует: {} · изменено: {} · недоступно: {}'.format(
            counts.get('installed',0),counts.get('original',0)+counts.get('absent_original',0),counts.get('both',0),
            counts.get('missing',0),counts.get('changed',0),counts.get('unsafe',0)),size=12))
        problems=sum(r.backup not in ('not_required','valid') for r in report.rows)
        if report.rows:audit_details.controls.append(ft.Text('Проблем резервных копий: {}.'.format(problems),size=12,color=D.WARN if problems else D.MUTED))
        rows=[]
        for r in report.rows:
            matches=r.current in (r.expected,'both')
            if audit_only_changes.value and matches and r.backup in ('not_required','valid'):continue
            rows.append(ft.Column([ft.Text(r.path,size=12,selectable=True),ft.Text('Ожидалось: {} · наблюдается: {} · резервная копия: {}'.format(
                labels[r.expected],labels[r.current],labels[r.backup]),size=11,color=D.MUTED if matches else D.WARN)],spacing=1))
        if rows:audit_details.controls.append(ft.Column(rows[:100],height=min(300,max(50,len(rows)*60)),scroll=ft.ScrollMode.AUTO,spacing=4))
        if len(rows)>100:audit_details.controls.append(ft.Text('Показаны первые 100 строк отчёта.',size=12))
        redraw()

    def finish_install_audit(mid,report):
        with integrity_state['lock']:integrity_state['maintenance']=False
        audit_state['busy']=False
        audit_scan.disabled=False
        if mid!=(install_id_field.value or '').strip():
            clear_install_audit();redraw();return
        if report is None:
            audit_info.value='Не удалось проверить фактическую установку.'
        else:
            audit_state['report']=report
            audit_export.disabled=False
            render_install_audit()
        undo_history.note('installation_audit',failed=not report or not report.complete)
        redraw()

    @archive_operation
    def export_install_audit(e=None):
        report=audit_state['report']
        if not report or audit_state['busy'] or report.mid!=(install_id_field.value or '').strip():return
        try:
            path=STATE_DIR/'packs'/('installation-audit-'+secrets.token_hex(16)+'.json')
            installation_audit.export(path,report)
            tell('Отчёт установки сохранён: {}'.format(path))
        except (OSError,ValueError,TypeError):
            tell('Не удалось экспортировать отчёт установки.')

    audit_scan.on_click=scan_install_audit
    audit_only_changes.on_change=render_install_audit
    audit_export.on_click=export_install_audit

    def pending_install_key():
        mode=pending_install_mode.value
        return ((install_id_field.value or '').strip(),mode,
                (pending_install_source.value or '').strip().strip('"') if mode!='restore' else '',
                (pending_install_prefix.value or '').strip() if mode=='zip' else '')

    def clear_pending_install(e=None):
        pending_install_state.update(plan=None,key=None)
        pending_install_state['epoch']+=1
        pending_install_confirm.value=False
        pending_install_confirm.disabled=True
        pending_install_apply.disabled=True
        pending_install_source.visible=pending_install_mode.value!='restore'
        pending_install_prefix.visible=pending_install_mode.value=='zip'
        pending_install_rows.controls=[]
        pending_install_info.value='Выберите прерванную установку и режим восстановления.'
        pending_install_info.color=D.MUTED
        if e is not None:redraw()

    def pending_install_busy(value):
        pending_install_state['busy']=value
        with integrity_state['lock']:integrity_state['maintenance']=value
        for c in (pending_install_scan,pending_install_mode,pending_install_source,pending_install_prefix,install_id_field):
            c.disabled=value
        if value:
            pending_install_confirm.disabled=pending_install_apply.disabled=True

    def pending_install_blocked():
        return (pending_install_state['busy'] or profiles_busy() or app_update_state['busy']
                or maintenance_state['busy'])

    def confirm_pending_install(e=None):
        plan=pending_install_state['plan']
        pending_install_apply.disabled=not bool(plan and plan.ready and pending_install_confirm.value and
            pending_install_state['key']==pending_install_key() and not pending_install_state['busy'])
        redraw()

    @archive_operation
    def scan_pending_install(e=None):
        if pending_install_blocked():
            tell('Сначала завершите текущую загрузку и установку.')
            return
        clear_pending_install()
        key=pending_install_key()
        mid,mode,source,prefix=key
        if not pending_install_recovery.ID.fullmatch(mid) or mode not in ('restore','complete','zip') or (mode!='restore' and not source):
            pending_install_info.value='Укажите ID прерванной установки и требуемый источник.'
            redraw();return
        epoch=pending_install_state['epoch']
        pending_install_busy(True)
        pending_install_info.value='Проверяются файлы и контрольные суммы SHA-256…'
        def work():
            try:
                if mode=='zip':
                    prepared=recovery_archive.prepare_registered(install_log,mid,source,integrity_store,PATHS['staging'],prefix=prefix)
                    plan=prepared.plan
                else:
                    plan=pending_install_recovery.inspect(install_log,mid,mode,stage=source if mode=='complete' else None)
                return ('pending_install_preview',key,epoch,plan)
            except Exception:
                return ('pending_install_preview',key,epoch,None)
        background(work);redraw()

    def finish_pending_install_preview(key,epoch,plan):
        pending_install_busy(False)
        if key!=pending_install_key() or epoch!=pending_install_state['epoch']:
            clear_pending_install();redraw();return
        pending_install_state.update(plan=plan,key=key)
        if not plan:
            pending_install_info.value='План недоступен. Проверьте журнал, источник, резервные копии и пересечения установок.'
            pending_install_info.color=D.WARN
        else:
            actions={'keep':'Сохранить без изменений','copy':'Копировать проверенные байты','delete':'Удалить подтверждённый новый файл','blocked':'Заблокировано'}
            reasons={'target_not_original_or_expected':'Стороннее изменение целевого файла.',
                'stage_missing_or_changed':'Исходный файл staging отсутствует или изменён.',
                'backup_missing_or_changed':'Резервная копия отсутствует или изменена.'}
            pending_install_info.value=('План готов. Требуется отдельное подтверждение.' if plan.ready else
                'План заблокирован. Файлы игры не изменены.')
            pending_install_info.color=D.GOOD if plan.ready else D.WARN
            rows=[ft.Text('Целевая папка: {}'.format(plan.target),size=12,selectable=True)]
            if plan.stage:rows.append(ft.Text('Проверенный staging: {}'.format(plan.stage),size=12,selectable=True))
            counts={a:sum(r.action==a for r in plan.rows) for a in actions}
            rows.append(ft.Text('Файлов: {} · оставить: {} · копировать: {} · удалить: {} · блокировано: {}'.format(
                len(plan.rows),counts['keep'],counts['copy'],counts['delete'],counts['blocked']),size=12))
            for r in plan.rows[:100]:
                rows.append(ft.Text(r.path+' · '+screen.text(actions[r.action])+
                    (' · '+screen.text(reasons[r.reason]) if r.reason else ''),size=12,
                    selectable=True,color=D.WARN if r.action=='blocked' else D.MUTED))
            if len(plan.rows)>100:rows.append(ft.Text('Показаны первые 100 файлов; проверены все файлы отчёта.',size=12))
            pending_install_rows.controls=[ft.Column(rows,height=min(300,max(60,len(rows)*34)),scroll=ft.ScrollMode.AUTO)]
            pending_install_confirm.disabled=not plan.ready
        undo_history.note('pending_install_preview',failed=not plan or not plan.ready)
        confirm_pending_install()

    @archive_operation
    def apply_pending_install(e=None):
        if pending_install_blocked():
            tell('Сначала завершите текущую загрузку и установку.')
            return
        plan=pending_install_state['plan']
        key=pending_install_state['key']
        if not (plan and plan.ready and key==pending_install_key() and pending_install_confirm.value):return
        clear_pending_install()
        clear_install_audit()
        invalidate_rollback()
        pending_install_busy(True)
        pending_install_info.value='Выполняется подтверждённое восстановление; проверяется результат…'
        def work():
            try:status=pending_install_recovery.execute(plan,confirmed=True)
            except Exception:return ('pending_install_finished',plan.mid,None,None)
            try:report=installation_audit.inspect(install_log,plan.mid)
            except Exception:report=None
            return ('pending_install_finished',plan.mid,status,report)
        background(work);redraw()

    def finish_pending_install(mid,status,report):
        pending_install_busy(False)
        clear_pending_install()
        if status=='removed':
            pending_install_info.value='Исходные файлы восстановлены. Прерванный план закрыт.'
        elif status=='installed':
            pending_install_info.value='Установка завершена и проверена. Прерванный план закрыт.'
        else:
            pending_install_info.value='Восстановление остановлено. Повторно проверьте журнал; часть файлов могла измениться.'
        pending_install_info.color=D.GOOD if status else D.BAD
        tell(pending_install_info.value,severity='success' if status else 'error')
        undo_history.note('pending_install_recovery',failed=not status)
        refresh_managed()
        if report is not None and mid==(install_id_field.value or '').strip():
            audit_state['report']=report
            audit_export.disabled=False
            render_install_audit()
        redraw()

    pending_install_mode.on_select=clear_pending_install
    pending_install_source.on_change=pending_install_prefix.on_change=clear_pending_install
    pending_install_scan.on_click=scan_pending_install
    pending_install_confirm.on_change=confirm_pending_install
    pending_install_apply.on_click=apply_pending_install

    def rollback_blocked():
        return (workflow['running'] or jobs.busy() or bool(installing_jobs) or
                manager_bridge.busy() or (archive_check_state['busy'] or integrity_busy()) or history_travel.active or
                undo_history.pending_move is not None)

    def rollback_receipt():
        report=rollback_state['receipt']
        if report and report.ready and (report.install_id,report.mode)==((install_id_field.value or '').strip(),rollback_mode.value):
            return report
        return None

    def sync_rollback_controls():
        busy=rollback_state['busy'] or rollback_blocked() or audit_state['busy'] or app_update_state['busy']
        ready=rollback_receipt() is not None and not busy
        if not ready:
            rollback_confirm.value=False
        rollback_scan.disabled=busy
        rollback_confirm.disabled=not ready
        for mode,button in rollback_buttons.items():
            button.disabled=not (ready and rollback_confirm.value and rollback_mode.value==mode)
        # An explicit foreground color otherwise overrides the disabled theme.
        rollback_buttons['uninstall'].color=D.SUBTLE if rollback_buttons['uninstall'].disabled else D.BAD

    @archive_operation
    def scan_rollback(e=None):
        if rollback_state['busy'] or rollback_blocked() or audit_state['busy'] or app_update_state['busy']:
            tell('Сначала завершите текущую загрузку и установку.')
            return
        clear_rollback()
        mid=(install_id_field.value or '').strip()
        mode=rollback_mode.value
        epoch=rollback_state['epoch']
        rollback_state['busy']=True
        rollback_scan.disabled=True
        rollback_info.value='Проверяются файлы и контрольные суммы SHA-256…'
        def work():
            try:return ('rollback_preview',epoch,inspect_rollback(install_log,mid,mode))
            except Exception:return ('rollback_preview',epoch,None)
        background(work)
        redraw()

    def show_rollback_preview(epoch,report):
        rollback_state['busy']=False
        rollback_scan.disabled=False
        rollback_confirm.value=False
        rollback_state['receipt']=None
        rollback_details.controls=[]
        if epoch!=rollback_state['epoch'] or report is None or (report.install_id,report.mode)!=((install_id_field.value or '').strip(),rollback_mode.value):
            rollback_info.value='Сначала проверьте план отката.'
            rollback_info.color=D.MUTED
            redraw()
            return
        states={'installed':'Установленная версия','original':'Исходная версия','missing':'Отсутствует',
                'changed':'Изменён или повреждён','unsafe':'Небезопасный путь','valid':'SHA-256 совпадает','not_required':'Не требуется'}
        actions={'keep':'Без изменений','restore_mod':'Вернуть файл мода','restore_original':'Вернуть исходный файл','delete':'Удалить файл','blocked':'Заблокировано'}
        reasons={'state':'Состояние установки не соответствует операции.','snapshot_exists':'Обнаружен незавершённый снимок отката.',
                 'file':'Есть изменённые, отсутствующие или небезопасные файлы.','overlap':'Файлы используются другой установкой.',
                 'target_changed':'Целевая папка больше не соответствует исходной установке. Верните исходную папку или подключите прежний накопитель.',
                 'journal':'Журнал повреждён или недоступен.','limit':'Достигнут лимит проверки.'}
        if report.ready:
            rollback_info.value='План отката проверен. Файлов: {}.'.format(len(report.rows))
        elif not report.rows and not report.complete:
            rollback_info.value='План отката заблокирован. Проверка файлов не выполнена.'
        else:
            rollback_info.value='План отката заблокирован. Файлов проверено: {}.'.format(len(report.rows))
        rollback_info.color=D.GOOD if report.ready else D.WARN
        if report.target:
            rollback_details.controls.append(ft.Text(report.target,size=12,selectable=True))
        for reason in report.blockers:
            rollback_details.controls.append(ft.Text(reasons[reason],size=12,color=D.WARN))
        counts={key:sum(r.action==key for r in report.rows) for key in actions}
        if report.rows:rollback_details.controls.append(ft.Text('Удалить: {} · вернуть исходные: {} · вернуть мод: {} · без изменений: {} · заблокировано: {}'.format(
            counts['delete'],counts['restore_original'],counts['restore_mod'],counts['keep'],counts['blocked']),size=12))
        rows=[]
        for item in report.rows[:100]:
            rows.append(ft.Column([ft.Text(item.path,size=12,selectable=True),ft.Text(
                'Файл: {} · копия: {} · снимок: {} · действие: {}'.format(states[item.current],states[item.backup],states[item.snapshot],actions[item.action]),
                size=11,color=D.WARN if item.action=='blocked' else D.MUTED)],spacing=1))
        if rows:
            rollback_details.controls.append(ft.Column(rows,height=min(300,max(50,len(rows)*64)),scroll=ft.ScrollMode.AUTO,spacing=4))
        if len(report.rows)>100:
            rollback_details.controls.append(ft.Text('Показаны первые 100 файлов; проверены все файлы отчёта.',size=12))
        if report.ready:
            rollback_state['receipt']=report
        undo_history.note('rollback_preview',failed=not report.ready)
        # Refresh the journal from disk, never infer its state from preview success.
        refresh_managed(draw=False)
        redraw()

    @archive_operation
    def apply_rollback(mode):
        if rollback_blocked() or rollback_state['busy'] or audit_state['busy'] or app_update_state['busy']:
            tell('Сначала завершите текущую загрузку и установку.')
            return
        report=rollback_receipt()
        if not report or report.mode!=mode:
            tell('Сначала проверьте план отката.')
            return
        if not rollback_confirm.value:
            tell('Сначала подтвердите откат выбранной установки.')
            return
        clear_rollback()
        trace.emit('ui.recovery_requested' if mode=='recover' else 'ui.rollback_requested')
        try:
            execute_preview(install_log,report)
            if mode=='recover':
                managed_status.value='Прерванный откат восстановлен. Мод снова установлен.'
                trace.emit('ui.recovery_completed')
                undo_history.note('managed_recover')
            else:
                managed_status.value='Файлы этого мода удалены, исходные версии восстановлены.'
                trace.emit('ui.rollback_completed')
                undo_history.note('managed_uninstall')
            managed_status.color=D.GOOD
            tell(managed_status.value,severity='success')
            refresh_managed()
        except (InstallError,OSError,ValueError,TypeError,KeyError):
            trace.emit('ui.recovery_failed' if mode=='recover' else 'ui.rollback_failed',result='failed')
            managed_status.value='Откат остановлен. Повторно проверьте план и состояние журнала.'
            managed_status.color=D.BAD
            undo_history.note('rollback_failed',failed=True)
            refresh_managed()
        redraw()

    def refresh_managed(e=None,*,draw=True):
        managed_list.controls.clear()
        rows,partial=list_install_journals(install_log)
        labels={'installed':'Установлено','rollback_pending':'Прерванный откат','snapshot_exists':'Обнаружен незавершённый снимок отката.',
                'incomplete':'Неполный журнал или недоступная папка','invalid':'Журнал повреждён или недоступен.',
                'install_pending':'Прерванная установка: сохранён план','target_changed':'Целевая папка больше не соответствует исходной установке. Верните исходную папку или подключите прежний накопитель.'}
        for row in rows:
            def choose(e,row=row):
                if pending_install_state['busy']:return
                install_id_field.value=row.mid
                rollback_mode.value='recover' if row.state=='rollback_pending' else 'uninstall'
                clear_rollback()
            managed_list.controls.append(ft.Row([
                ft.Icon(ft.Icons.CHECK_CIRCLE_OUTLINE if row.state=='installed' else ft.Icons.WARNING_AMBER_ROUNDED,
                        color=D.GOOD if row.state=='installed' else D.WARN,size=18),
                ft.Column([ft.Text(row.name or row.mid,size=12),ft.Text(labels[row.state]+' · '+str(row.files)+' · '+row.target,size=12,max_lines=2)],expand=True),
                ft.Button('Выбрать',on_click=choose,disabled=row.state not in ('installed','rollback_pending','install_pending','snapshot_exists','target_changed'))]))
        if partial:managed_list.controls.append(ft.Text('Проверка журналов неполная.',size=12,color=D.WARN))
        if not managed_list.controls:
            managed_list.controls.append(ft.Text('Установок под управлением Nexus Tab Installer пока нет.'))
        if draw:redraw()

    def refresh_managed_requested(e=None):
        clear_rollback()
        refresh_managed()

    rollback_scan.on_click=scan_rollback
    rollback_confirm.on_change=lambda e:redraw()
    for mode,button in rollback_buttons.items():
        button.on_click=lambda e,mode=mode:apply_rollback(mode)
    rollback_mode.on_select=clear_rollback
    install_id_field.on_change=clear_rollback

    def reset_mo2_confirmation():
        mo2_confirm.value = False
        redraw()

    def refresh_profile_mods(e=None):
        mo2_confirm.value = False
        mo2_read_context['value'] = None
        try:
            rows = profile_mods(mo2_ini.value, mo2_profile.value)
            mo2_read_context['value'] = (str(Path(mo2_ini.value).resolve()), mo2_profile.value)
            mo2_mod_select.options = [ft.dropdown.Option(name, ('+ ' if enabled else '- ') + name) for name, enabled in rows]
            if mo2_mod_select.value not in {name for name, _ in rows}:
                mo2_mod_select.value = None
            mo2_mod_status.value = f'Модов в выбранном профиле: {len(rows)}'
            mo2_mod_status.color = D.MUTED
        except (ValueError, OSError, UnicodeError) as exc:
            mo2_mod_select.options = []
            mo2_mod_select.value = None
            mo2_mod_status.value = f'Не удалось прочитать профиль MO2: {exc}'
            mo2_mod_status.color = D.BAD
            trace.emit('ui.manager_failed', step='manager')
        redraw()

    def change_profile_mod(enabled):
        if workflow['running'] or jobs.busy() or manager_bridge.busy():
            tell('Сначала завершите текущую загрузку и установку.')
            return
        step = 'mo2_enable' if enabled else 'mo2_disable'
        trace.emit('ui.manager_action', step=step)
        try:
            if not mo2_mod_select.value:
                raise MO2InstallError('Выберите мод в профиле MO2')
            if mo2_read_context['value'] != (str(Path(mo2_ini.value).resolve()), mo2_profile.value):
                raise MO2InstallError('Профиль изменён. Прочитайте список модов MO2 заново.')
            if not mo2_confirm.value:
                raise MO2InstallError('Подтвердите изменение выбранного профиля MO2.')
            mo2_confirm.value = False
            ini, profile = mo2_read_context['value']
            name = mo2_mod_select.value
            old = dict(profile_mods(ini,profile)).get(name)
            if old is None:
                raise MO2InstallError('Выберите мод в профиле MO2')
            set_profile_mod_enabled(ini, profile, name, enabled)
            if old != enabled:
                def restore_profile(expected, value):
                    if dict(profile_mods(ini,profile)).get(name) != expected:
                        raise ValueError('Профиль изменён. Прочитайте список модов MO2 заново.')
                    set_profile_mod_enabled(ini,profile,name,value)
                    if mo2_read_context['value']==(ini,profile):
                        refresh_profile_mods()
                undo_history.push(Action(step, lambda: restore_profile(enabled,old), lambda: restore_profile(old,enabled), name))
            refresh_profile_mods()
            mo2_mod_status.value = 'Состояние мода изменено в выбранном профиле MO2.'
            mo2_mod_status.color = D.GOOD
            trace.emit('ui.manager_action', step=step, status='ok')
        except (ValueError, OSError, UnicodeError) as exc:
            mo2_mod_status.value = f'Изменение профиля остановлено: {exc}'
            mo2_mod_status.color = D.BAD
            trace.emit('ui.manager_failed', step=step)
        redraw()

    native_manager = D.dropdown(label='Менеджер модов', options=[ft.dropdown.Option('mo2','Mod Organizer 2'),ft.dropdown.Option('vortex','Vortex')], value='mo2',width=260)
    native_mod = D.dropdown(label='Установленный мод активного профиля', options=[], width=520)
    native_search = D.text_field(label='Найти установленный мод', width=380, dense=True)
    native_archive = D.dropdown(label='Архив из библиотеки для установки', options=[], width=520)
    native_archive_paths = {}
    native_queue_store=QueueStore(STATE_DIR/'queue'/'native-install.json',PATHS['sessions'])
    native_queue_storage_error=False
    try:
        native_install_queue=native_queue_store.load()
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
        native_install_queue=NativeInstallQueue()
        native_queue_storage_error=True
    if native_install_queue.pending_install:
        try:native_queue_store.reconcile(native_install_queue,manager_bridge.folder(native_install_queue.manager))
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):native_queue_storage_error=True
    native_preview_state={'receipt':None,'candidates':None,'request':None,'total':0,'dependencies':None,'details':None,'assessment':None}
    native_dependency_report=ft.Column(spacing=3)
    native_preflight_report=ft.Column(spacing=4)
    native_plan_report=ft.Column(spacing=4)
    native_preflight_button=ft.TextButton('Проверить возможные конфликты',on_click=lambda e:request_archive_preflight())
    native_preview_panel=ft.Column(visible=False,spacing=4)
    native_preview_status=ft.Text('',size=12,selectable=True)
    native_preview_confirm=D.confirmation_checkbox(label='Я просмотрел содержимое и разрешаю передать архив менеджеру',value=False,visible=False)

    def invalidate_native_preview(e=None):
        native_preview_state.update(receipt=None,candidates=None,request=None,total=0,dependencies=None,details=None,assessment=None)
        native_dependency_report.controls=[]
        native_preflight_report.controls=[]
        native_plan_report.controls=[]
        native_preflight_button.disabled=False
        native_preview_panel.visible=False
        native_preview_confirm.value=False
        native_preview_confirm.disabled=False
        native_preview_confirm.visible=False
        if e is not None:
            redraw()
    native_archive.on_select=invalidate_native_preview

    def native_context_matches(manager,context):
        if not isinstance(context,dict):return False
        game=active_profile_game()
        if game:
            expected=vortex_link.game_id(game) if manager=='vortex' else game
            if context.get('game','').casefold()!=expected.casefold():return False
            if manager=='vortex' and vortex_profile.value:
                return context.get('instance')=='Vortex' and context.get('profile')==vortex_profile.value
            if manager=='mo2':
                ini=(mo2_ini.value or '').strip().strip('"')
                selected=mo2_profile.value
                if ini or selected:
                    return matches_profile_context(ini,selected,game,context)
        return True

    manager_bridge.context_guard=native_context_matches

    def native_profile_snapshot():
        snap=manager_bridge.snapshot
        if not snap or snap['manager']!=native_manager.value or not native_context_matches(snap['manager'],snap['context']):
            return None
        return snap

    def archive_preview_context():
        snap=native_profile_snapshot()
        if snap is None:return None
        return (native_manager.value,dict(snap['context']),inventory_digest(snap['mods']))

    def preview_native_archive(e=None,*,batch=False):
        if batch and native_install_queue.phase!='checking':return False
        if native_install_queue.active and not batch:return False
        path=native_archive_paths.get(native_archive.value)
        context=archive_preview_context()
        if context is None:
            tell('Обновите список в менеджере и проверьте соответствие активному игровому профилю.')
            return
        if path is None:
            tell('Выберите архив из библиотеки.')
            return
        if manager_bridge.busy() or workflow['running'] or jobs.busy() or history_travel.active:
            tell('Сначала завершите текущую загрузку и установку.')
            return
        if (archive_check_state['busy'] or integrity_busy()):
            tell('Проверка архива уже выполняется.')
            return
        invalidate_native_preview()
        if start_archive_check(path,'native_batch' if batch else 'native',context):
            native_preview_panel.controls=[native_preview_status]
            native_preview_status.value='Проверяется содержимое архива…'
            native_preview_status.color=D.WARN
            native_preview_panel.visible=True
            redraw()
            return True
        redraw()
        return False

    def show_archive_dependencies(states=None):
        report=native_preview_state['dependencies']
        if report is None:
            native_dependency_report.controls=[ft.Text('Чтение зависимостей плагинов не поддерживается для этой игры.',size=12,color=D.MUTED)]
            return
        controls=[ft.Text('Требования плагинов ESP / ESM / ESL',weight=ft.FontWeight.BOLD),
            ft.Text('Прочитано заголовков: {} из {}.'.format(report['parsed'],report['total']),size=12),
            ft.Text('Только объявленные master-файлы. Наличие файла в архиве не гарантирует выбор компонента FOMOD или активацию.',size=12,color=D.WARN)]
        if report['partial']:
            controls.append(ft.Text('Проверка неполная: часть данных пропущена.',size=12,color=D.WARN))
        if report['masters']:
            controls.append(ft.Text('MO2: проверка состояния при сравнении конфликтов.' if native_manager.value=='mo2' else 'Vortex: состояние проверяется по развёрнутым плагинам; при неизвестном состоянии Deploy результат не подтверждается.',size=12,color=D.MUTED))
        if not report['masters']:
            controls.append(ft.Text('В прочитанных заголовках master-требования не обнаружены.',size=12,color=D.MUTED))
        rows=[]
        labels={'active':'Активен в профиле','inactive':'Отключён в профиле','missing':'Не найден в профиле','unknown':'Состояние не подтверждено'}
        for row in report['masters']:
            state=(states or {}).get(row['name'],'unknown')
            rows.append(ft.Column([ft.Text(row['name'],size=12,weight=ft.FontWeight.BOLD),
                ft.Text(labels[state],size=11,color=D.GOOD if state=='active' else D.WARN if state in ('unknown','inactive') else D.BAD),
                ft.Text('Также присутствует в архиве',size=11,visible=row['bundled']),
                *[ft.Text(p,size=11,color=D.MUTED) for p in row['required_by']]],spacing=1))
        if rows:
            controls.append(ft.Column(rows,height=min(180,max(40,len(rows)*64)),scroll=ft.ScrollMode.AUTO,spacing=4))
        native_dependency_report.controls=controls

    def show_install_plan(report=None):
        details=native_preview_state['details']
        if not details:return
        plan=assess_install_preflight(details,report)
        native_preview_state['assessment']=plan
        blocked=bool(plan['critical'] or (plan['required'] and not plan['guard_ready']))
        native_preview_confirm.value=False
        native_preview_confirm.disabled=blocked
        controls=[ft.Text('Предварительный план изменений',weight=ft.FontWeight.BOLD),
            ft.Text('Критические зависимости: {} · повышенный риск пересечений: {} · прочие пересечения: {}.'.format(
                len(plan['critical']),plan['high'],plan['overlaps']),size=12,color=D.BAD if plan['critical'] else D.WARN),
            ft.Text('Без обнаруженных пересечений: {} · не проверено: {}.'.format(plan['unmatched'],plan['unresolved']),size=12),
            ft.Text('Путей за пределами выборки: {}.'.format(plan['omitted']),size=12),
            ft.Text('Это сравнение путей, а не точный план установки или замены файлов.',size=11,color=D.MUTED)]
        if plan['critical']:
            controls.append(ft.Text('Установка заблокирована: неактивные или отсутствующие внешние master-файлы.',color=D.BAD,weight=ft.FontWeight.BOLD,size=12))
            controls.extend(ft.Text(n,size=12,color=D.BAD) for n in plan['critical'])
        elif plan['required'] and not plan['guard_ready']:
            controls.append(ft.Text('Для внешних master-файлов обязательна проверка плагином версии 0.1.2 или новее.',size=12,color=D.WARN))
        controls.append(ft.Text('Для защищённой установки требуется MO2 0.1.8 / Vortex 0.1.13 или новее. Старый коннектор отклонит команду.',size=12,color=D.MUTED))
        if plan['unknown']:
            controls.append(ft.Text('Внешние master-файлы с неизвестным состоянием: {}. Проверьте их в менеджере.'.format(len(plan['unknown'])),size=12,color=D.WARN))
        if plan['optional']:
            controls.append(ft.Text('Условные или входящие в архив зависимости: {}. Выбор компонентов не подтверждён.'.format(len(plan['optional'])),size=12,color=D.WARN))
        if plan['partial']:
            controls.append(ft.Text('Проверка неполная: часть данных пропущена.',size=12,color=D.WARN))
        labels={'high_overlap':'Повышенный риск','overlap':'Пересечение','not_matched':'Пересечение не обнаружено','unknown':'Не проверено'}
        colors={'high_overlap':D.WARN,'overlap':D.WARN,'not_matched':D.MUTED,'unknown':D.MUTED}
        controls.append(ft.Column([ft.Row([ft.Text(labels[row['kind']],size=11,color=colors[row['kind']],width=205),
            ft.Text(row['path'],size=11,selectable=True,expand=True)])
            for row in plan['paths']],height=min(220,max(32,len(plan['paths'])*28)),scroll=ft.ScrollMode.AUTO,spacing=2))
        if report and report.get('provider_report'):
            providers=report['providers']
            controls.append(ft.Text('Поставщики пересекающихся файлов',weight=ft.FontWeight.BOLD))
            controls.append(ft.Text('Показано путей с поставщиками: {} из {}. До 8 модов на путь.'.format(len(providers),report['matched']),size=12))
            mo2_provider=native_manager.value=='mo2'
            controls.append(ft.Text('MO2: текущий поставщик по виртуальной Data, не будущий победитель.' if mo2_provider else
                'Vortex: обнаруженные файлы в staging, не фактический результат Deploy.',size=11,color=D.MUTED))
            if not mo2_provider:
                deploy=report.get('deployment_pending')
                controls.append(ft.Text('Vortex: требуется Deploy.' if deploy is True else
                    'Vortex: ожидающий Deploy не заявлен.' if deploy is False else 'Vortex: состояние Deploy неизвестно.',size=12,color=D.WARN))
            provider_rows=[]
            for row in providers:
                items=[ft.Text(row['path'],size=12,weight=ft.FontWeight.BOLD,selectable=True),
                    ft.Text('Обнаруженные поставщики: {}'.format(' · '.join(row['sources'])),size=11,selectable=True)]
                if mo2_provider:
                    items.append(ft.Text('Текущий поставщик: {}'.format(row['current']) if row['current'] is not None else
                        'Текущий поставщик не подтверждён.',size=11,color=D.GOOD if row['current'] is not None else D.WARN))
                if row['truncated']:items.append(ft.Text('Список поставщиков ограничен.',size=11,color=D.WARN))
                provider_rows.append(ft.Column(items,spacing=2))
            if provider_rows:controls.append(ft.Column(provider_rows,height=min(250,max(50,len(provider_rows)*65)),scroll=ft.ScrollMode.AUTO,spacing=6))
        elif report and report['matched']:
            controls.append(ft.Text('Сведения о поставщиках доступны с плагином 0.1.3 или новее.',size=12,color=D.WARN))
        native_plan_report.controls=controls

    def archive_verification_result(kind,path,context,details,error):
        archive_check_state['busy']=False
        trace.emit('ui.action',step='archive_verify',status='ok' if details else 'failed',reason=error)
        undo_history.note('archive_verified' if details else 'archive_verify_failed',path.name,failed=not bool(details))
        if details:
            summary=f"Содержимое архива проверено: {details['files']} файлов, {details['bytes'] / 1024**2:.1f} МБ."
        else:
            summary='Проверка не пройдена: {}'.format(archive_message(error))
        if kind=='manual':
            value=(archive_field.value or '').strip().strip('"')
            if value and Path(value).expanduser().absolute()==path:
                archive_result.value=summary+(' SHA-256: '+details['sha256'] if details else '')
                archive_result.color=D.GOOD if details else D.BAD
        elif native_preview_panel.visible and native_archive_paths.get(native_archive.value)==path and archive_preview_context()==context:
            native_preview_status.value=summary
            native_preview_status.color=D.GOOD if details else D.BAD
            if details:
                native_preview_state.update(receipt=(path,context,details['identity']),candidates=details['candidates'],total=details['files'],dependencies=details['dependencies'],details=details,assessment=None)
                show_archive_dependencies()
                native_preview_confirm.value=False
                native_preview_confirm.visible=True
                show_install_plan()
                native_preflight_report.controls=[ft.Text('Предварительное сравнение ещё не выполнено.',size=12,color=D.WARN)]
                native_preview_panel.controls=[native_preview_status,
                    ft.Text('SHA-256: '+details['sha256'],size=11,selectable=True),
                    ft.Text('SHA-256 — локальный отпечаток, а не подтверждение подлинности или безопасности.',size=11,color=D.MUTED),
                    ft.Text('Список содержит до 30 имён файлов. Окончательный выбор FOMOD и конфликты проверяются в менеджере.',size=12,color=D.WARN),
                    ft.Text('Обнаружена конфигурация FOMOD.' if details['fomod'] else 'Конфигурация FOMOD не обнаружена.',size=12),
                    ft.Text('Исполняемых файлов и библиотек: {}'.format(details['executables']),size=12),
                    ft.Column([ft.Text(name,size=11,selectable=True) for name in details['samples']],height=min(160,max(32,len(details['samples'])*20)),scroll=ft.ScrollMode.AUTO,spacing=2),
                    native_dependency_report,native_preflight_button,native_preflight_report,native_plan_report,native_preview_confirm]
        if kind=='native_batch':
            finish_native_queue_check(path,context,details)
        if library_contains(path):
            refresh_library()
        redraw()

    @archive_operation
    def request_archive_preflight(*,batch=False):
        if batch and native_install_queue.phase!='checked':return
        if native_install_queue.active and not batch:return
        receipt=native_preview_state['receipt']
        path=native_archive_paths.get(native_archive.value)
        if not receipt or receipt[:2]!=(path,archive_preview_context()) or manager_bridge.busy() or workflow['running'] or jobs.busy() or history_travel.active or (archive_check_state['busy'] or integrity_busy()):
            return
        try:
            if archive_identity(path)!=receipt[2]:
                invalidate_native_preview()
                tell('Архив изменился после проверки.')
                return
            if not native_preview_state['candidates']:
                tell('Нет подходящих путей для предварительного сравнения.')
                return
            from nexus_tab_installer.downloads.plugin_masters import bridge_master_names
            show_archive_dependencies()
            show_install_plan()
            q=manager_bridge.request(native_manager.value,'preflight',archive=path,verified_identity=receipt[2],candidates=native_preview_state['candidates'],masters=bridge_master_names(native_preview_state['dependencies'],priority=native_preview_state['assessment']['required']))
            native_preview_state['request']=q['id']
            native_preview_confirm.value=False
            native_preview_confirm.disabled=True
            native_preflight_button.disabled=True
            native_preflight_report.controls=[ft.Text('Менеджер проверяет возможные пересечения файлов…',size=12,color=D.WARN)]
            if batch:native_install_queue.bind(q,'preflight')
            trace.emit('ui.manager_action',step='manager_bridge_preflight',status='pending')
        except (OSError,ValueError,TypeError,KeyError,DownloadError):
            show_install_plan()
            native_preview_confirm.value=False
            native_preflight_report.controls=[ft.Text('Не удалось начать предварительное сравнение. Обновите список и подключите плагин.',size=12,color=D.BAD)]
        redraw()

    def show_archive_preflight(q,ok):
        if native_preview_state['request']!=q['id']:
            return
        native_preview_state['request']=None
        native_preflight_button.disabled=False
        receipt=native_preview_state['receipt']
        path=native_archive_paths.get(native_archive.value)
        try:
            valid=receipt and receipt[:2]==(path,archive_preview_context()) and archive_identity(path)==receipt[2]
        except (OSError,DownloadError):
            valid=False
        if not valid:
            invalidate_native_preview()
            return
        report=manager_bridge.analysis if ok else None
        if not report:
            show_install_plan()
            native_preflight_report.controls=[ft.Text('Предварительное сравнение не подтверждено менеджером.',size=12,color=D.BAD)]
            return
        show_archive_dependencies(report.get('master_states'))
        show_install_plan(report)
        native_preflight_report.controls=[
            ft.Text('Возможные конфликты перед установкой',weight=ft.FontWeight.BOLD),
            ft.Text('Путей архива передано на сравнение: {} из {}.'.format(report['checked'],native_preview_state['total']),size=12),
            ft.Text('Уникальных путей с пересечениями: {}'.format(report['matched']),size=12,color=D.WARN if report['matched'] else D.MUTED),
            ft.Text('Модов с пересечениями: {}'.format(len(report['overlaps'])),size=12,color=D.WARN if report['overlaps'] else D.MUTED),
            ft.Text('Результат относится к снимку активного профиля. При изменении модов выполните проверку заново.',size=12,color=D.MUTED),
            ft.Text('Совпадение имени не означает замену файла. FOMOD, вложенные папки, зависимости и порядок развёртывания требуют отдельной проверки.',size=12,color=D.WARN)]
        if report['partial'] or report['checked']<native_preview_state['total']:
            native_preflight_report.controls.append(ft.Text('Проверка неполная: часть данных пропущена.',size=12,color=D.WARN))
        native_preflight_report.controls.append(ft.Column([
            ft.Column([ft.Text(f"{row['name']} · {row['count']}",size=12,color=D.WARN),
                       *[ft.Text(p,size=11,selectable=True) for p in row['samples']]],spacing=2)
            for row in report['overlaps']],height=min(160,max(32,len(report['overlaps'])*64)),scroll=ft.ScrollMode.AUTO,spacing=4))

    native_deploy = ft.TextButton('Развернуть моды Vortex',on_click=lambda e:native_request('deploy'),visible=False)
    native_status = ft.Text('Сначала подключите плагин менеджера.', color=D.MUTED, size=12, selectable=True)
    native_context = ft.Text('',size=12,color=D.MUTED,selectable=True)
    native_bind_vortex=ft.TextButton('Привязать текущий профиль Vortex',disabled=True)
    native_unbind_vortex=ft.TextButton('Снять привязку Vortex',disabled=True)
    native_binding_hint=ft.Text('',size=12,color=D.MUTED,selectable=True)
    native_binding_panel=ft.Column([native_binding_hint,vortex_profile,
        ft.Row([native_bind_vortex,native_unbind_vortex],wrap=True)],visible=False,spacing=4)
    native_analysis=ft.Column(visible=False,spacing=4)
    native_analysis_body=ft.Column(height=180,scroll=ft.ScrollMode.AUTO,spacing=4)
    physical_state={'report':None,'manager':None,'mod':None,'context':None}
    physical_info=ft.Text('Выберите мод из актуального списка менеджера.',size=12,color=D.MUTED)
    physical_details=ft.Column(spacing=3)
    physical_filter=ft.Checkbox(label='Только различия и неизвестные результаты',value=False)
    physical_export=ft.TextButton('Экспорт наблюдения файлов менеджера',disabled=True)

    def clear_physical_audit():
        physical_state.update(report=None,manager=None,mod=None,context=None)
        physical_info.value='Выберите мод из актуального списка менеджера.'
        physical_info.color=D.MUTED
        physical_details.controls=[]
        physical_export.disabled=True

    def physical_current():
        snap=native_profile_snapshot()
        return bool(physical_state['report'] and not manager_bridge.busy() and snap and
            physical_state['manager']==native_manager.value==snap['manager'] and
            physical_state['mod']==native_mod.value and physical_state['context']==snap['context'] and
            physical_state['report'] is manager_bridge.file_audit)

    def render_physical_audit(e=None):
        if not physical_current():
            clear_physical_audit()
            redraw();return
        report=physical_state['report']
        labels={'same':'Содержимое совпадает','different':'Содержимое отличается',
            'missing':'Файл отсутствует в проверяемой папке','unknown':'Результат неизвестен',
            'external':'Поставщик вне проверяемых модов'}
        counts=report['counts']
        physical_info.value='Наблюдение файлов: {} · совпадают: {} · отличаются: {} · отсутствуют: {} · неизвестно: {}'.format(
            len(report['files']),counts.get('same',0),counts.get('different',0),counts.get('missing',0),
            counts.get('unknown',0)+counts.get('external',0))
        physical_info.color=D.WARN if report['partial'] or not report['target_known'] or any(counts.get(k,0) for k in ('different','missing','unknown','external')) else D.MUTED
        controls=[ft.Text(report['selected_name'],weight=ft.FontWeight.BOLD),
            ft.Text('Последнее наблюдение: {}'.format(time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(report['observed']))),size=11)]
        if report['manager']=='mo2':
            controls.append(ft.Text('MO2: наблюдение резолвера виртуальных файлов, не доказательство состояния запущенной игры.',size=12,color=D.MUTED))
        else:
            controls.append(ft.Text('Vortex: сравнение одинаковых относительных путей, не доказательство принадлежности Deploy.',size=12,color=D.MUTED))
            pending=report['deployment_pending']
            controls.append(ft.Text('Vortex сообщает о необходимости Deploy.' if pending is True else
                'Vortex не заявляет ожидающий Deploy.' if pending is False else 'Vortex не предоставил определённый признак Deploy.',size=12))
        if not report['enabled']:controls.append(ft.Text('Выбранный мод отключён. Отсутствие или другая версия могут быть ожидаемыми.',size=12,color=D.WARN))
        if not report['target_known']:controls.append(ft.Text('Поддерживаемое назначение или резолвер не подтверждены.',size=12,color=D.WARN))
        if report['partial']:controls.append(ft.Text('Наблюдение ограничено: часть файлов или поставщиков не проверена.',size=12,color=D.WARN))
        controls.append(ft.Text('Записей просмотрено: {} · прочитано: {}'.format(report['scanned'],size_text(report['bytes_read'])),size=12))
        rows=[]
        for row in report['files']:
            if physical_filter.value and row['status']=='same':continue
            bits=[row['path'],screen.text(labels[row['status']])]
            if row['provider'] is not None:bits.append(screen.text('Поставщик: {}').format(row['provider']))
            if row['link']:bits.append(screen.text('Тот же файловый объект'))
            if row['matches']:bits.append(screen.text('Совпадающие альтернативные версии: {}').format(' · '.join(row['matches'])))
            rows.append(ft.Text(' · '.join(bits),size=12,selectable=True,color=D.MUTED if row['status']=='same' else D.WARN))
        if rows:controls.append(ft.Column(rows,height=min(300,max(50,len(rows)*34)),scroll=ft.ScrollMode.AUTO))
        physical_details.controls=controls
        physical_export.disabled=False
        redraw()

    @archive_operation
    def export_physical_audit(e=None):
        if not physical_current():return
        try:
            path=STATE_DIR/'packs'/('native-file-audit-'+secrets.token_hex(16)+'.json')
            native_file_audit.export(path,physical_state['report'])
            tell('Отчёт наблюдения сохранён: {}'.format(path))
        except (OSError,ValueError,TypeError):
            tell('Не удалось экспортировать наблюдение файлов.')

    physical_filter.on_change=render_physical_audit
    physical_export.on_click=export_physical_audit

    dependency_state={'report':None,'manager':None,'context':None}
    dependency_info=ft.Text('Прочитайте граф требований активного профиля.',size=12,color=D.MUTED)
    dependency_rows=ft.Column(spacing=3)
    dependency_node=D.dropdown(label='Компонент для анализа цепочки',options=[],width=320)
    dependency_preview=ft.TextButton('Просмотреть цепочку и решения',disabled=True)
    dependency_details=ft.Column(spacing=3)

    def clear_dependency():
        dependency_state.update(report=None,manager=None,context=None)
        dependency_info.value='Прочитайте граф требований активного профиля.'
        dependency_rows.controls=[]
        dependency_details.controls=[]
        dependency_node.options=[]
        dependency_node.value=None
        dependency_preview.disabled=True

    def dependency_current():
        snap=native_profile_snapshot()
        return bool(dependency_state['report'] is not None and snap and not manager_bridge.busy() and
            snap['manager']==native_manager.value==dependency_state['manager'] and
            snap['context']==dependency_state['context'] and dependency_state['report'] is manager_bridge.dependencies)

    def dependency_label(graph,n):
        return '…' if n is None else dependency_graph.label(graph,n)

    dependency_status={'active':'Активен','inactive':'Неактивен','unknown':'Неизвестно',
                       'not_installed':'ID не найден среди установленных модов','unlisted':'Master не найден в отчёте'}

    def render_dependency():
        if not dependency_current():clear_dependency();return
        g=dependency_state['report'];summary=dependency_graph.summarize(g)
        dependency_info.value='Компонентов: {} · требований: {} · проблем: {} · циклических групп: {}'.format(
            len(g['nodes']),len(g['edges']),len(summary['issues']),len(summary['cycles']))
        lines=[ft.Text('Vortex: только точные правила Requires; Before/After не являются требованиями.' if g['scope']=='vortex_requires' else
            'MO2/Vortex: граф объявленных master плагинов, не полный граф всех модов.',size=12)]
        if g['partial']:lines.append(ft.Text('Граф неполный. Неразрешённых записей: {}.'.format(g['unresolved']),size=12,color=D.WARN))
        for a,b,status in summary['issues'][:100]:
            lines.append(ft.Text(dependency_label(g,a)+' → '+dependency_label(g,b)+' · '+screen.text(dependency_status[status]),size=12,color=D.WARN,selectable=True))
        for component in summary['cycles'][:50]:
            names=[dependency_label(g,n) for n in component[:20]]
            lines.append(ft.Text(screen.text('Циклическая группа: {}').format(' · '.join(names)+(' …' if len(component)>20 else '')),size=12,color=D.WARN,selectable=True))
        links=g.get('provider_links',[])
        if links:
            lines.append(ft.Text('Связей между текущими поставщиками MO2: {}. Это не обязательные связи между ID модов.'.format(len(links)),size=12))
            for source,owner,master,provider in links[:50]:
                lines.append(ft.Text(owner+' ('+source+') → '+provider+' ('+master+')',size=12,selectable=True))
        if len(links)>50:lines.append(ft.Text('Отображается ограниченная выборка проблем.',size=12))
        if len(summary['issues'])>100 or len(summary['cycles'])>50:lines.append(ft.Text('Отображается ограниченная выборка проблем.',size=12))
        dependency_rows.controls=[ft.Column(lines,height=min(260,max(50,len(lines)*34)),scroll=ft.ScrollMode.AUTO)]
        dependency_node.options=[ft.dropdown.Option(k,v['name']) for k,v in sorted(g['nodes'].items(),key=lambda x:(x[1]['name'].casefold(),x[0]))]
        dependency_node.value=None
        dependency_preview.disabled=not bool(g['nodes'])

    def change_dependency_node(e=None):
        dependency_details.controls=[]
        redraw()

    def preview_dependencies(e=None):
        dependency_details.controls=[]
        if not dependency_current():clear_dependency();redraw();return
        g=dependency_state['report']
        try:report=dependency_graph.preview(g,dependency_node.value)
        except ValueError:return
        lines=[ft.Text('Требований в цепочке: {} · активных обратных зависимостей: {}'.format(len(report['required']),len(report['active_dependents'])),size=12)]
        for n,state,path in report['required'][:100]:
            chain=' → '.join(dependency_label(g,x) for x in path)
            lines.append(ft.Text(chain+' · '+screen.text(dependency_status[state]),size=12,selectable=True))
        if report['active_dependents']:
            lines.append(ft.Text('Перед отключением проверьте активные зависимые компоненты: {}.'.format(
                ' · '.join(dependency_label(g,n) for n in report['active_dependents'][:30])),size=12,color=D.WARN,selectable=True))
        if report['blockers'] or report['cycles'] or report['partial'] or report['protected_inactive']:
            lines.append(ft.Text('Однозначная последовательность решений недоступна: есть неизвестные требования, циклы, защищённые компоненты или неполный граф.',size=12,color=D.WARN))
        elif report['review_enable']:
            lines.append(ft.Text('Проверьте возможность включения в порядке требований: {}.'.format(
                ' → '.join(dependency_label(g,n) for n in report['review_enable'][:30])),size=12,color=D.WARN,selectable=True))
        else:lines.append(ft.Text('В наблюдаемой цепочке нет требований к включению.',size=12))
        if len(report['required'])>100 or len(report['active_dependents'])>30 or len(report['review_enable'])>30:
            lines.append(ft.Text('Отображается ограниченная выборка проблем.',size=12))
        lines.append(ft.Text('Только рекомендации: другие правила, профили, конфликты файлов и требования игры не проверены. Изменения не выполняются.',size=12))
        dependency_details.controls=[ft.Column(lines,height=min(300,max(50,len(lines)*34)),scroll=ft.ScrollMode.AUTO)]
        redraw()
    dependency_node.on_select=change_dependency_node
    dependency_preview.on_click=preview_dependencies

    plugin_state={'report':None,'manager':None,'context':None}
    plugin_info=ft.Text('Обновите список модов и прочитайте порядок плагинов.',size=12,color=D.MUTED)
    plugin_rows=ft.Column(spacing=3)
    plugin_source=D.dropdown(label='Плагин для моделирования',options=[],width=300)
    plugin_target=D.dropdown(label='Целевая позиция плагина',options=[],width=300)
    plugin_preview=ft.Text('',size=12,selectable=True)
    plugin_preview_button=ft.TextButton('Смоделировать порядок плагинов',disabled=True)
    plugin_issues=ft.Column(spacing=3)
    def clear_plugin_preview(e=None):
        plugin_preview.value=''
        if e is not None:redraw()
    def clear_plugin_order():
        clear_dependency()
        plugin_state.update(report=None,manager=None,context=None)
        plugin_info.value='Обновите список модов и прочитайте порядок плагинов.'
        plugin_rows.controls=[]
        plugin_issues.controls=[]
        plugin_source.options=[]
        plugin_target.options=[]
        plugin_source.value=plugin_target.value=None
        plugin_preview_button.disabled=True
        clear_plugin_preview()
    def plugin_current():
        snap=native_profile_snapshot()
        return bool(plugin_state['report'] and snap and not manager_bridge.busy() and
            plugin_state['manager']==snap['manager']==native_manager.value and
            plugin_state['context']==snap['context'] and plugin_state['report'] is manager_bridge.plugin_order)
    def render_plugin_order():
        if not plugin_current():clear_plugin_order();return
        report=plugin_state['report'];assessment=plugin_order.assess(report)
        plugin_info.value='Плагинов: {} · активных: {} · замечаний к зависимостям: {}'.format(
            len(report['plugins']),assessment['active'],len(assessment['issues']))
        if not assessment['complete']:plugin_info.value+=' '+'Полный порядок или зависимости не подтверждены.'
        rows=sorted(report['plugins'],key=lambda r:(r['order'] is None,r['order'] or 0,r['name'].casefold()))
        states={True:'Активен',False:'Неактивен',None:'Неизвестно'}
        lines=[]
        for r in rows[:200]:
            bits=[str(r['order']) if r['order'] is not None else '—',r['name'],screen.text(states[r['active']])]
            if r['protected']:bits.append(screen.text('Защищён от моделирования'))
            if r['masters'] is None:bits.append(screen.text('Master-зависимости неизвестны'))
            else:bits.append(screen.text('Master-зависимостей: {}').format(len(r['masters'])))
            lines.append(ft.Text(' · '.join(bits),size=12,selectable=True))
        if len(rows)>200:lines.append(ft.Text('Показаны первые 200 плагинов.',size=12))
        plugin_rows.controls=[ft.Column(lines,height=min(300,max(50,len(lines)*28)),scroll=ft.ScrollMode.AUTO)]
        messages={'unlisted':'Master не найден в отчёте','inactive':'Master неактивен','unknown':'Порядок или состояние master неизвестны','after':'Master расположен не раньше зависимого плагина'}
        issues=[ft.Text(a+' → '+b+' · '+screen.text(messages[c]),size=12,selectable=True,color=D.WARN) for a,b,c in assessment['issues'][:100]]
        if assessment['cycle']:issues.insert(0,ft.Text('Обнаружен цикл зависимостей плагинов.',size=12,color=D.WARN))
        if len(assessment['issues'])>100:issues.append(ft.Text('Показаны первые 100 замечаний.',size=12))
        plugin_issues.controls=[ft.Column(issues,height=min(240,max(40,len(issues)*30)),scroll=ft.ScrollMode.AUTO)] if issues else []
        available=[r for r in rows if r['active'] is True and not r['protected']]
        for c in (plugin_source,plugin_target):
            c.options=[ft.dropdown.Option(r['name'],str(r['order'])+' · '+r['name']) for r in available]
            c.value=None
        plugin_preview_button.disabled=not (report['scope']=='mo2' and assessment['complete'] and not assessment['issues'] and not assessment['cycle'] and len(available)>=2)
    def preview_plugin_order(e=None):
        clear_plugin_preview()
        if not plugin_current():clear_plugin_order();redraw();return
        try:result=plugin_order.preview(plugin_state['report'],plugin_source.value,plugin_target.value)
        except (ValueError,TypeError,KeyError):
            plugin_preview.value='Моделирование заблокировано: защищённая позиция или неполный порядок.'
        else:
            plugin_preview.value=('Модель удовлетворяет проверенным master-зависимостям. Запись не выполняется.' if result['allowed'] else
                'Модель нарушает master-зависимости. Запись не выполняется.')
            plugin_preview.value+='\n'+'\n'.join('{}: {} → {}'.format(*r) for r in result['changes'][:100])
            if len(result['changes'])>100:plugin_preview.value+='\n'+'Показаны первые 100 позиций; проверен весь диапазон.'
            if result['issues']:plugin_preview.value+='\n'+'\n'.join(a+' → '+b for a,b,c in result['issues'][:100])
        redraw()
    plugin_source.on_select=plugin_target.on_select=clear_plugin_preview
    plugin_preview_button.on_click=preview_plugin_order

    def hide_native_analysis(e=None):
        clear_physical_audit()
        native_analysis.visible=False
        redraw()
    native_mod.on_select=hide_native_analysis
    def show_native_analysis(report):
        native_analysis_body.controls=[ft.Text(report['selected'],weight=ft.FontWeight.BOLD),
            ft.Text('Сравнение имён файлов, а не содержимого. Результат относится к текущему снимку профиля.',size=12,color=D.MUTED),
            ft.Text('MO2: поставщик файла по виртуальной Data. Vortex: только прямые правила Before/After, не результат Deploy.',size=12,color=D.MUTED),
            ft.Text('Проверено записей: {}'.format(report['scanned']),size=12),
            ft.Text('Проверка неполная: часть данных пропущена.' if report['partial'] else 'Проверка завершена в доступной области.',color=D.WARN if report['partial'] else D.GOOD,size=12),
            ft.Text('Пересечения файлов: {}'.format(len(report['overlaps'])),weight=ft.FontWeight.BOLD)]
        if report.get('deployment_pending'):
            native_analysis_body.controls.append(ft.Text('Vortex сообщает, что требуется Deploy.',size=12,color=D.WARN))
        for row in report['overlaps']:
            native_analysis_body.controls.append(ft.Text(f"{row['name']} · {row['count']}",color=D.WARN,size=13))
            if 'relation' in row:
                label={'selected_before':'Выбранный мод загружается раньше по прямому правилу',
                       'selected_after':'Выбранный мод загружается позже по прямому правилу',
                       'contradictory':'Прямые правила противоречат друг другу',
                       'unknown':'Прямое правило не найдено'}[row['relation']]
                native_analysis_body.controls.append(ft.Text(label,size=12,color=D.BAD if row['relation']=='contradictory' else D.MUTED))
            if row.get('file_overrides'):
                native_analysis_body.controls.append(ft.Text('Есть индивидуальные переопределения файлов. Правило не гарантирует результат.',size=12,color=D.WARN))
            resolved={r['path']:r['provider'] for r in row.get('resolved',[])}
            for p in row['samples']:
                native_analysis_body.controls.append(ft.Text(p,size=11,selectable=True))
                if p in resolved:
                    provider=resolved[p]
                    native_analysis_body.controls.append(ft.Text(f'Поставщик файла: {provider}' if provider else 'Поставщик файла не определён среди включённых модов',size=11,color=D.GOOD if provider else D.WARN))
        if 'plugins' in report:
            native_analysis_body.controls.append(ft.Text('Порядок плагинов выбранного мода (MO2)',weight=ft.FontWeight.BOLD))
            for plugin in report['plugins']:
                native_analysis_body.controls.append(ft.Text(f"{plugin['priority']} · {plugin['name']} · "+('Включён' if plugin['active'] else 'Отключён'),size=12))
                if 'load_order' in plugin:
                    native_analysis_body.controls.append(ft.Text('Позиция загрузки: {}'.format(plugin['load_order']) if plugin['load_order']>=0 else 'Плагин не загружается игрой',size=11,color=D.MUTED))
        native_analysis_body.controls.append(ft.Text('Известные активные зависимости: {}'.format(len(report['dependents'])),weight=ft.FontWeight.BOLD))
        native_analysis_body.controls.extend(ft.Text(p,size=12,color=D.BAD) for p in report['dependents'])
        native_analysis.controls=[ft.Row([ft.Text('Анализ конфликтов и зависимостей',expand=True,weight=ft.FontWeight.BOLD),ft.TextButton('Скрыть',on_click=hide_native_analysis)]),native_analysis_body]
        native_analysis.visible=True
    native_connection = ft.Text('Связь с менеджером не подтверждена',size=12,color=D.WARN)
    native_connection_seen = {'value':None}
    native_reset_confirm = D.confirmation_checkbox(label='Менеджер закрыт; понимаю, что сброс не отменяет команду', value=False)
    native_recovery_info=ft.Column(spacing=4)
    native_recovery_button=ft.TextButton('Проверить сохранённый ответ',disabled=True)
    native_case_info=ft.Column(spacing=3)
    native_case_notice=ft.Text('',selectable=True,size=12,color=D.MUTED)
    native_case_compare=ft.TextButton('Сравнить фактическое состояние',disabled=True)
    native_case_export=ft.TextButton('Экспорт обезличенной диагностики',disabled=True)
    native_case_confirm=D.confirmation_checkbox(label='Закрыть прежние Undo/Redo обоих менеджеров, сохранив местную историю',value=False,visible=False)
    native_case_retire=ft.TextButton('Закрыть действия менеджеров в истории',disabled=True)
    native_case_state={'receipt':None}
    case_archive_state={'manager':None,'rows':{}}
    case_archive_select=D.dropdown(label='Сохранённая диагностическая карточка',options=[],width=360)
    case_archive_notice=ft.Text('',selectable=True,size=12)
    case_archive_export=ft.TextButton('Экспорт выбранной карточки',disabled=True)
    manager_history_labels={'manager_enable','manager_disable','manager_order_move','manager_rule_change'}
    native_recovery_labels={
        'idle':'Нет сохранённой операции','pending':'Ожидает проверки','uncertain':'Результат не подтверждён',
        'confirmed':'Результат подтверждён','reported_failure':'Менеджер сообщил об отказе или ошибке',
        'cancelled':'Запрос отменён','expired':'Запрос просрочен','reset':'Связь сброшена вручную',
        'claimed':'Команда захвачена или заблокирована','queued':'Запрос ожидает обработки',
        'response':'Сохранён ответ менеджера','invalid':'Журнал не удалось проверить'}
    native_op_labels={'list':'Чтение списка','authorize_install_queue':'Согласие группы архивов','install_checked_v4':'Установка из согласованной группы','enable_batch':'Массовая активация модов','disable_batch':'Массовое отключение модов','remove_batch':'Массовое удаление модов','remove_batch_v2':'Массовое удаление модов','enable':'Включение мода','disable':'Отключение мода',
        'remove':'Удаление мода','install':'Установка мода','install_checked':'Защищённая установка мода','install_checked_v2':'Защищённая установка мода','install_checked_v3':'Защищённая установка мода','deploy':'Развёртывание',
        'replay_enable':'Повторное включение','replay_disable':'Повторное отключение',
        'analyze':'Анализ конфликтов','preflight':'Предварительное сравнение','file_audit':'Наблюдение содержимого файлов','plugin_order':'Чтение порядка плагинов','dependency_graph':'Чтение графа требований',
        'order_list':'Чтение порядка модов','order_move':'Изменение приоритета MO2','replay_order':'Восстановление приоритета MO2',
        'rule_change':'Изменение правила Vortex','replay_rule':'Восстановление правила Vortex'}

    native_install_confirm = D.confirmation_checkbox(label='Разрешить установку или обновление плагина выбранного менеджера', value=False)

    order_state={'plan':None}
    order_source=D.dropdown(label='Мод для изменения порядка',options=[],width=300)
    order_target=D.dropdown(label='Второй мод Vortex',options=[],width=300)
    order_direction=D.dropdown(label='Изменение порядка',width=260,value='-1',options=[
        ft.dropdown.Option('-1','На одну позицию раньше'),ft.dropdown.Option('1','На одну позицию позже'),ft.dropdown.Option('position','На выбранную позицию')])
    order_position=D.dropdown(label='Целевая позиция MO2',width=300,options=[],visible=False)
    order_relation=D.dropdown(label='Правило Vortex',width=260,value='before',options=[
        ft.dropdown.Option('before','Before'),ft.dropdown.Option('after','After')])
    rule_operation=D.dropdown(label='Операция с правилом Vortex',width=260,value='add',options=[
        ft.dropdown.Option('add','Создать точное правило'),ft.dropdown.Option('remove','Удалить точное правило')])
    order_scope=ft.Text('',selectable=True,size=12,color=D.WARN)
    order_deploy_status=ft.Text('',size=12,color=D.WARN)
    order_confirm=D.confirmation_checkbox(label='Подтверждаю показанное изменение приоритета',value=False,visible=False)
    order_apply=ft.Button('Применить приоритет MO2',disabled=True,visible=False)
    order_preview=ft.Text('',selectable=True,size=12)
    order_report_text=ft.Text('',selectable=True,size=12)
    order_rows=ft.Column(height=200,scroll=ft.ScrollMode.AUTO,spacing=2,visible=False)
    order_preview_button=ft.TextButton('Просмотреть изменение порядка',disabled=True)

    def clear_order_preview(e=None):
        order_state['plan']=None
        order_confirm.value=order_confirm.visible=False
        order_apply.disabled=True
        order_preview.value=''
        order_scope.value=''
        if e is not None:redraw()

    def order_selection_changed(e=None):
        clear_order_preview()
        order_position.visible=native_manager.value=='mo2' and order_direction.value=='position'
        redraw()

    def selected_move(snap,report):
        direction=order_direction.value
        if direction=='position':
            source=next(m for m in snap['mods'] if m['id']==order_source.value)
            target=next(m for m in snap['mods'] if m['id']==order_position.value)
            direction=target['priority']-source['priority']
        else:direction=int(direction)
        return move_plan(snap,report,order_source.value,direction)

    def render_order_report():
        clear_order_preview()
        snap=native_profile_snapshot()
        report=manager_bridge.ordering
        active_report=bool(snap and report and snap['manager']==native_manager.value and report['kind']==native_manager.value and not manager_bridge.pending)
        is_mo2=native_manager.value=='mo2'
        order_direction.visible=is_mo2
        range_supported=bool(is_mo2 and active_report and report.get('range_move') is True)
        order_direction.options=[ft.dropdown.Option('-1','На одну позицию раньше'),ft.dropdown.Option('1','На одну позицию позже')]
        if range_supported:order_direction.options.append(ft.dropdown.Option('position','На выбранную позицию'))
        if not range_supported and order_direction.value=='position':order_direction.value='-1'
        order_position.visible=range_supported and order_direction.value=='position'
        order_position.options=[]
        order_apply.visible=active_report
        order_apply.content='Применить приоритет MO2' if is_mo2 else 'Применить правило Vortex'
        order_confirm.label='Подтверждаю показанное изменение приоритета' if is_mo2 else 'Подтверждаю изменение правила для всех профилей игры'
        order_target.visible=order_relation.visible=rule_operation.visible=not is_mo2
        order_deploy_status.value=''
        order_rows.controls=[]
        order_rows.visible=active_report
        order_preview_button.disabled=not active_report
        order_source.options=[]
        order_target.options=[]
        if not active_report:
            order_source.value=order_target.value=None
            order_report_text.value='Обновите список модов, затем прочитайте порядок через плагин MO2 0.1.4 / Vortex 0.1.5.'
            return
        mods=snap['mods']
        labels={m['id']:m['name'] for m in mods}
        # Display bounded rows; report validation and draft use the full bounded graph.
        if is_mo2:
            mods=sorted(mods,key=lambda m:m.get('priority',1000001))
        options=[ft.dropdown.Option(m['id'], ('[{}] '.format(m['priority']) if 'priority' in m else '')+m['name']) for m in mods]
        order_source.options=options
        if not is_mo2:order_target.options=[ft.dropdown.Option(o.key,o.text) for o in options]
        else:order_position.options=[ft.dropdown.Option(o.key,o.text) for o in options]
        if order_position.value not in labels:order_position.value=None
        if order_source.value not in labels:order_source.value=None
        if order_target.value not in labels:order_target.value=None
        if is_mo2:
            order_report_text.value=('MO2: доступны соседние перемещения и перенос внутри непрерывного диапазона обычных модов.' if report['editable'] else
                'MO2: изменение порядка недоступно — приоритеты или API не подтверждены.')
            order_preview_button.disabled=not report['editable']
            order_rows.controls=[ft.Text('[{}] {}'.format(m.get('priority','—'),m['name']),size=12,selectable=True) for m in mods]
        else:
            order_report_text.value='Vortex: явных правил — {}; неразрешённых ссылок — {}.'.format(len(report['edges']),report['unresolved'])
            if report['cycle']:order_report_text.value+=' '+'В графе обнаружен цикл.'
            elif report['partial'] or report['unresolved']:order_report_text.value+=' '+'Граф неполный.'
            else:order_report_text.value+=' '+'В явных правилах циклов не обнаружено.'
            edit=report.get('editing')
            if edit:
                order_rows.controls=[ft.Text(labels[a]+' '+relation.upper()+' '+labels[b],size=12,selectable=True) for a,relation,b in edit['rules']]
                order_report_text.value+=' '+'Профилей игры: {}.'.format(len(edit['profiles']))
                if edit['blocked']:order_report_text.value+=' '+'Модов с другими типами правил, недоступных для редактирования: {}.'.format(len(edit['blocked']))
                if not edit['editable']:order_report_text.value+=' '+'Запись недоступна: отключите Auto Deploy, завершите операции и обновите отчёт.'
            else:
                order_rows.controls=[ft.Text(labels[a]+' → '+labels[b],size=12,selectable=True) for a,b in report['edges']]
                order_report_text.value+=' '+'Точный снимок правил и профилей для записи недоступен.'
            deploy=report.get('deployment_pending')
            order_deploy_status.value=('Vortex: требуется Deploy.' if deploy is True else
                'Vortex: ожидающий Deploy не заявлен.' if deploy is False else 'Vortex: состояние Deploy неизвестно.')

    def preview_order_change(e=None):
        clear_order_preview()
        snap=manager_bridge.snapshot
        report=manager_bridge.ordering
        try:
            if manager_bridge.busy() or not snap or snap['manager']!=native_manager.value:
                raise ValueError('Refresh order')
            if native_manager.value=='mo2':
                plan=selected_move(snap,report)
                order_state['plan']=plan
                changes=priority_changes(snap['mods'],plan['mod'],plan['target_priority'])
                if not plan.get('range_move'):
                    order_preview.value='{}: {} → {}; {}: {} → {}.'.format(plan['name'],plan['source_priority'],
                        plan['target_priority'],plan['other_name'],plan['target_priority'],plan['source_priority'])
                else:
                    order_preview.value='\n'.join('{}: {} → {}'.format(m['name'],m['priority'],new) for m,new in changes[:100])
                    if len(changes)>100:order_preview.value+='\n'+'Показаны первые 100 позиций; проверен весь диапазон.'
                order_scope.value='Изменяются позиции {} модов. Приоритеты файлов могут изменить поставщиков плагинов; порядок ESP/ESM отдельно не редактируется.'.format(len(changes))
                order_confirm.visible=True
            else:
                draft=draft_rule(snap,report,order_source.value,order_target.value,order_relation.value)
                if rule_operation.value=='add':
                    order_preview.value=('В графе уже есть цикл. Проект правила не подтверждён.' if draft['existing_cycle'] else
                        'Проект правила создаёт цикл.' if draft['cycle'] else
                        'Такое направление уже существует.' if draft['existing'] else
                        'В явном графе проект правила не создаёт цикл.')
                else:
                    order_preview.value='Проект удаления точного правила Vortex.'
                if not draft['complete']:order_preview.value+=' '+'Граф неполный; безопасность правила не подтверждена.'
                try:
                    plan=rule_plan(snap,report,order_source.value,order_target.value,order_relation.value,rule_operation.value)
                except (ValueError,TypeError,KeyError):
                    order_preview.value+=' '+'Запись заблокирована: нет однозначного безопасного плана.'
                else:
                    order_state['plan']=plan
                    order_preview.value=('Создание правила: {}.' if plan['rule_action']=='add' else 'Удаление правила: {}.').format(
                        plan['name']+' '+plan['relation'].upper()+' '+plan['other_name'])
                    profiles=report['editing']['profiles']
                    affected=[p['name'] for p in profiles if plan['mod'] in p['enabled'] and plan['other'] in p['enabled']]
                    order_scope.value='Правило общее для {} профилей игры. Оба мода включены в {} профилях. Deploy не запускается.'.format(plan['profile_count'],plan['affected_count'])
                    if affected:
                        order_scope.value+='\n'+'Профили с обоими модами: {}.'.format(' · '.join(affected[:20]))
                        if len(affected)>20:order_scope.value+=' '+'Остальные профили: {}.'.format(len(affected)-20)
                    order_confirm.visible=True
        except (ValueError,TypeError,KeyError,OSError,StopIteration):
            order_preview.value='План недоступен. Выберите моды и обновите порядок; защищённые позиции пропускать нельзя.'
        redraw()

    def confirm_order_change(e=None):
        order_apply.disabled=not bool(order_state['plan'] and order_confirm.value)
        redraw()

    def apply_order_change(e=None):
        plan=order_state['plan']
        if not plan or not order_confirm.value:return
        try:
            if plan['manager']!=native_manager.value:raise ValueError('Stale manager')
            current=(selected_move(manager_bridge.snapshot,manager_bridge.ordering)
                if plan['manager']=='mo2' else rule_plan(manager_bridge.snapshot,manager_bridge.ordering,order_source.value,
                    order_target.value,order_relation.value,rule_operation.value))
            if current!=plan:raise ValueError('Stale plan')
        except (ValueError,TypeError,KeyError,StopIteration):
            clear_order_preview()
            order_preview.value='План недоступен. Выберите моды и обновите порядок; защищённые позиции пропускать нельзя.'
            redraw()
            return
        native_request('order_move' if plan['manager']=='mo2' else 'rule_change',order=plan)

    for ctrl in (order_source,order_target,order_direction,order_position,order_relation,rule_operation):ctrl.on_select=order_selection_changed
    order_confirm.on_change=confirm_order_change
    order_preview_button.on_click=preview_order_change
    order_apply.on_click=apply_order_change
    order_panel=ft.Container(bgcolor=D.SURFACE,border_radius=D.RADIUS,padding=10,content=ft.Column([
        ft.Text('Приоритеты и правила конфликтов',weight=ft.FontWeight.BOLD),
        ft.Text('MO2: приоритет модов, не порядок ESP/ESM. Vortex: точные Before/After для всей игры. Для записи отключите Auto Deploy.',size=11,color=D.MUTED),
        ft.TextButton('Прочитать порядок и правила',on_click=lambda e:native_request('order_list')),
        order_report_text,order_deploy_status,order_rows,
        ft.Row([order_source,order_target,order_direction,order_position,order_relation,rule_operation],wrap=True),
        order_preview_button,order_preview,order_scope,order_confirm,order_apply,
    ],spacing=5))
    render_order_report()

    def refresh_native_binding():
        game=active_profile_game()
        snap=manager_bridge.snapshot
        context=snap['context'] if snap and snap['manager']=='vortex' else None
        observed=bool(game and context and context.get('instance')=='Vortex' and
            context.get('game','').casefold()==vortex_link.game_id(game).casefold() and
            profiles.valid_vortex_profile(context.get('profile')))
        native_binding_panel.visible=bool(game and native_manager.value=='vortex')
        busy=profiles_busy() or profile_state['error']
        native_bind_vortex.disabled=not (native_binding_panel.visible and observed and not vortex_profile.value and not busy)
        native_unbind_vortex.disabled=not (native_binding_panel.visible and vortex_profile.value and not busy)
        native_binding_hint.value='Локальный профиль не привязан к конкретному профилю Vortex.' if not vortex_profile.value else 'Проверяется точный ID привязанного профиля Vortex.'
        if observed:
            native_binding_hint.value+=' '+'Текущий профиль Vortex: {} · ID {}'.format(
                context.get('profile_name',context['profile']),context['profile'])

    @archive_operation
    def change_vortex_binding(bind):
        if not active_profile_game() or native_manager.value!='vortex' or profiles_busy() or profile_state['error']:
            return
        refresh_native_binding()
        if (native_bind_vortex.disabled if bind else native_unbind_vortex.disabled):return
        previous=vortex_profile.value
        vortex_profile.value=manager_bridge.snapshot['context']['profile'] if bind else ''
        if not save_active_profile():
            vortex_profile.value=previous
            refresh_native_binding()
            redraw()
            return
        undo_history.retire({'settings'})
        settings_history['value']=capture_settings()
        clear_fomod()
        clear_order_preview()
        clear_plugin_order()
        clear_physical_audit()
        clear_dependency()
        native_analysis.visible=False
        refresh_native_archives()
        render_order_report()
        refresh_profile_panel(draw=False)
        fill_native_mods()
        tell('Привязка профиля Vortex сохранена.' if bind else 'Привязка профиля Vortex снята.',severity='success')

    native_bind_vortex.on_click=lambda e:change_vortex_binding(True)
    native_unbind_vortex.on_click=lambda e:change_vortex_binding(False)

    native_batch_state={'stamp':None,'ids':set(),'desired':True}
    native_batch_list=ft.ListView(height=230,spacing=2,build_controls_on_demand=True)
    native_batch_info=ft.Text('',size=12,color=D.MUTED)
    native_batch_search=D.text_field(label='Поиск для массовой активации',width=380,dense=True)
    native_batch_apply=ft.Button('Активировать выбранные моды',disabled=True)
    native_batch_disable=ft.Button('Отключить выбранные моды',disabled=True,visible=False)
    native_batch_remove=ft.Button('Удалить выбранные моды',disabled=True,visible=False)
    native_batch_remove_confirm=D.confirmation_checkbox(label='Подтверждаю удаление выбранных отключённых модов из менеджера. Проверил резервные копии',value=False,visible=False)
    native_batch_ack_index=ft.Checkbox(label='MO2: автоматически подтвердить известное сообщение о неверном индексе (с записью в журнал; Bridge 0.1.16)',value=False,visible=False)
    native_batch_remove_warning=ft.Text('Удаление затрагивает все профили игры. Только отключённые моды; менеджер проверяет известные зависимости. При ошибке группа остановится. Отмена удаления не гарантируется. Требуется MO2 Bridge 0.1.15 / Vortex Bridge 0.1.19.',size=12,color=D.WARN,visible=False)
    native_batch_title=ft.Text('Массовая активация модов',weight=ft.FontWeight.BOLD)
    native_batch_all=ft.TextButton('Выбрать найденные',disabled=True)
    native_batch_clear=ft.TextButton('Снять весь выбор',disabled=True)
    native_batch_selected=ft.Checkbox(label='Показать только выбранные',value=False)
    native_batch_panel=ft.Column(visible=False,spacing=4)

    def batch_stamp(snap):
        return (snap['manager'],dict(snap['context']),inventory_digest(snap['mods'])) if snap else None

    def render_native_batch(e=None):
        snap=native_profile_snapshot()
        stamp=batch_stamp(snap)
        if stamp!=native_batch_state['stamp']:
            native_batch_state.update(stamp=stamp,ids=set())
            native_batch_remove_confirm.value=False
            native_batch_ack_index.value=False
        if not native_batch_panel.visible:return
        ids=native_batch_state['ids']
        desired=native_batch_state['desired']
        removing=desired is None
        native_batch_title.value='Массовое удаление модов' if removing else 'Массовая активация модов' if desired else 'Массовое отключение модов'
        native_batch_search.label='Поиск для массового удаления' if removing else 'Поиск для массовой активации' if desired else 'Поиск для массового отключения'
        native_batch_apply.visible=desired is True
        native_batch_disable.visible=desired is False
        native_batch_remove.visible=native_batch_remove_confirm.visible=native_batch_remove_warning.visible=removing
        native_batch_ack_index.visible=removing and native_manager.value=='mo2'
        if not native_batch_ack_index.visible:native_batch_ack_index.value=False
        native_batch_ack_index.disabled=not ids or bool(manager_bridge.pending)
        query=(native_batch_search.value or '').strip().casefold()
        rows=[m for m in (snap['mods'] if snap else []) if (not m['enabled'] if removing else m['enabled']!=desired) and
              (m['id'] in ids if native_batch_selected.value else query in (m['name']+' '+m['id']).casefold())]
        visible=rows[:500]
        def select(e,ident):
            if (stamp!=batch_stamp(native_profile_snapshot()) or desired!=native_batch_state['desired']
                    or manager_bridge.pending or not native_batch_panel.visible):
                render_native_batch();redraw();return
            if e.control.value and len(ids)<500:ids.add(ident)
            elif not e.control.value:ids.discard(ident)
            native_batch_remove_confirm.value=False
            native_batch_ack_index.value=False
            render_native_batch();redraw()
        native_batch_list.controls=[ft.Checkbox(label=m['name']+(' · '+m['version'] if m['version'] else ''),
            value=m['id'] in ids,on_change=lambda e,i=m['id']:select(e,i)) for m in visible]
        native_batch_info.value=('Выбрано: {} · найдено отключённых: {} · показано: {}' if removing or desired else 'Выбрано: {} · найдено активных: {} · показано: {}').format(len(ids),len(rows),len(visible))
        native_batch_apply.disabled=native_batch_disable.disabled=not ids or not snap or bool(manager_bridge.pending)
        native_batch_remove.disabled=not ids or not snap or manager_bridge.busy() or not native_batch_remove_confirm.value or not manager_bridge.removal_supported(native_manager.value)
        native_batch_remove_confirm.disabled=not ids or bool(manager_bridge.pending)
        native_batch_all.disabled=not visible or native_batch_selected.value
        native_batch_clear.disabled=not ids
        def select_all(e):
            if stamp==batch_stamp(native_profile_snapshot()) and desired==native_batch_state['desired'] and not manager_bridge.pending and native_batch_panel.visible:
                for m in visible:
                    if len(ids)>=500:break
                    ids.add(m['id'])
                native_batch_remove_confirm.value=False
                native_batch_ack_index.value=False
            render_native_batch();redraw()
        native_batch_all.on_click=select_all

    def clear_native_batch(e=None):
        native_batch_state['ids'].clear()
        native_batch_remove_confirm.value=False
        native_batch_ack_index.value=False
        render_native_batch();redraw()

    def toggle_native_batch(e=None,*,desired=True):
        changed=native_batch_state['desired']!=desired
        native_batch_panel.visible=changed or not native_batch_panel.visible
        if changed or not native_batch_panel.visible:
            native_batch_state.update(desired=desired,ids=set())
            native_batch_remove_confirm.value=False
            native_batch_ack_index.value=False
            native_batch_search.value=''
            native_batch_selected.value=False
        render_native_batch();redraw()

    def refresh_native_batch_selection(e=None):
        render_native_batch();redraw()
    native_batch_search.on_change=refresh_native_batch_selection
    native_batch_selected.on_change=refresh_native_batch_selection
    native_batch_clear.on_click=clear_native_batch
    native_batch_apply.on_click=lambda e:native_request('enable_batch',mod_ids=sorted(native_batch_state['ids']))
    native_batch_disable.on_click=lambda e:native_request('disable_batch',mod_ids=sorted(native_batch_state['ids']))
    native_batch_remove.on_click=lambda e:native_request('remove_batch',mod_ids=sorted(native_batch_state['ids']))
    native_batch_remove_confirm.on_change=refresh_native_batch_selection
    native_batch_ack_index.on_change=refresh_native_batch_selection
    native_batch_panel.controls=[native_batch_title,
        ft.Text('Требуется MO2 Bridge 0.1.13 / Vortex Bridge 0.1.15. До 500 модов за команду (с учётом размера запроса). Выбор привязан к текущему снимку профиля. Установка и загрузка не запускаются.',size=12,color=D.MUTED),
        ft.Text('При отключении менеджер проверяет известные зависимости остающихся активными модов. Неизвестные зависимости могут требовать дополнительной проверки. Файлы модов не удаляются.',size=12,color=D.MUTED),
        native_batch_search,ft.Row([native_batch_all,native_batch_clear,native_batch_selected],wrap=True),
        native_batch_info,native_batch_list,native_batch_remove_warning,native_batch_ack_index,native_batch_remove_confirm,ft.Row([native_batch_apply,native_batch_disable,native_batch_remove],wrap=True)]

    native_queue_selection={'stamp':None,'paths':[]}
    native_queue_panel=ft.Column(visible=bool(native_install_queue.items) or native_queue_storage_error,spacing=4)
    native_queue_search=D.text_field(label='Поиск архивов для установки',width=380,dense=True)
    native_queue_only=ft.Checkbox(label='Показать только выбранные архивы',value=False)
    native_queue_list=ft.ListView(height=230,spacing=2,build_controls_on_demand=True)
    native_queue_results=ft.ListView(height=180,spacing=2,visible=False,build_controls_on_demand=True)
    native_queue_info=ft.Text('',size=12,selectable=True)
    native_queue_status=ft.Text('',size=12,selectable=True)
    native_queue_review=ft.Column(spacing=2,visible=False)
    native_queue_confirm=D.confirmation_checkbox(label='Разрешаю установку выбранных архивов по очереди, без автоматической активации',value=False)
    native_queue_group=ft.Checkbox(label='Одно подтверждение группы обычных архивов в менеджере',value=False)
    native_queue_start=ft.Button('Запустить очередь установки',disabled=True)
    native_queue_stop=ft.TextButton('Остановить после текущей операции',disabled=True)
    native_queue_skip=ft.TextButton('Пропустить текущий архив',disabled=True)
    native_queue_resume=ft.TextButton('Продолжить оставшиеся архивы',disabled=True)
    native_queue_activate=ft.TextButton('Выбрать установленные из очереди для активации',disabled=True)
    native_queue_all=ft.TextButton('Выбрать найденные архивы',disabled=True)
    native_queue_clear=ft.TextButton('Снять выбор архивов',disabled=True)
    native_queue_restore_info=ft.Text('',size=12,color=D.WARN,selectable=True,visible=False)
    native_queue_binding=ft.Text('',size=12,color=D.MUTED,selectable=True,visible=False)
    native_queue_forget_confirm=D.confirmation_checkbox(label='Проверил состояние менеджера. Разрешаю забыть сохранённую очередь, не удаляя моды',value=False,visible=False)
    native_queue_forget=ft.TextButton('Забыть сохранённую очередь',disabled=True,visible=False)
    native_queue_new_selection=ft.Column(spacing=4)

    def save_native_queue():
        nonlocal native_queue_storage_error
        if native_queue_storage_error:raise ValueError('Native queue storage unavailable')
        try:native_queue_store.save(native_install_queue)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            native_queue_storage_error=True
            raise

    def checkpoint_native_queue():
        try:save_native_queue()
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            native_install_queue.halt('unconfirmed' if native_install_queue.pending_install else 'failed')
            tell('Не удалось сохранить очередь установки. Продолжение заблокировано; проверьте журнал.')
            return False
        return True

    def reconcile_native_queue():
        nonlocal native_queue_storage_error
        task=native_install_queue
        if native_queue_storage_error or task.active or not task.pending_install:return
        try:native_queue_store.reconcile(task,manager_bridge.folder(task.manager))
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):native_queue_storage_error=True

    @archive_operation
    def forget_native_queue(e=None):
        if (native_queue_storage_error or native_install_queue.active or not native_install_queue.items
                or not native_queue_forget_confirm.value or profiles_busy(queue=False)):
            return
        try:
            native_queue_store.clear()
            native_install_queue.__init__()
            native_queue_selection['paths'].clear()
            native_queue_confirm.value=False
            native_queue_forget_confirm.value=False
        except (OSError,ValueError,TypeError,RuntimeError):
            tell('Не удалось сохранить очередь установки. Продолжение заблокировано; проверьте журнал.')
        render_native_install_queue();redraw()

    def render_native_install_queue(e=None):
        task=native_install_queue
        snap=native_profile_snapshot()
        stamp=batch_stamp(snap)
        if not task.active and stamp!=native_queue_selection['stamp']:
            native_queue_selection.update(stamp=stamp,paths=[])
            native_queue_confirm.value=False
        if not native_queue_panel.visible:return
        selection_locked=native_queue_storage_error or task.active or task.phase=='stopped'
        native_queue_new_selection.visible=not selection_locked
        paths=native_queue_selection['paths']
        known=set(native_archive_paths.values())
        if not task.active and any(p not in known for p in paths):
            paths[:]=[p for p in paths if p in known]
            native_queue_confirm.value=False
        query=(native_queue_search.value or '').strip().casefold()
        rows=[p for p in (paths if native_queue_only.value else native_archive_paths.values()) if native_queue_only.value or query in str(p.relative_to(PATHS['sessions'])).casefold()][:500]
        def choose(event,path):
            if native_queue_storage_error or task.active or task.phase=='stopped' or stamp!=batch_stamp(native_profile_snapshot()) or path not in native_archive_paths.values():return
            if event.control.value and path not in paths and len(paths)<500:paths.append(path)
            elif not event.control.value and path in paths:paths.remove(path)
            native_queue_confirm.value=False
            render_native_install_queue();redraw()
        native_queue_list.controls=[ft.Checkbox(label=str(p.relative_to(PATHS['sessions'])),value=p in paths,
            disabled=selection_locked,on_change=lambda e,p=p:choose(e,p)) for p in rows]
        native_queue_info.value='Архивов выбрано: {} · показано: {}'.format(len(paths),len(rows))
        native_queue_confirm.disabled=native_queue_group.disabled=selection_locked
        native_queue_start.disabled=native_queue_storage_error or task.active or task.phase=='stopped' or not paths or not native_queue_confirm.value or not snap
        native_queue_stop.disabled=not task.active or task.stop_requested
        native_queue_skip.disabled=task.phase!='review'
        workspace=profile_state['registry']['active']
        native_queue_resume.disabled=native_queue_storage_error or manager_bridge.busy() or not manager_bridge.connection_status(task.manager or native_manager.value) or not task.can_resume(snap,profile_state['epoch'],workspace=workspace)
        native_queue_activate.disabled=native_queue_storage_error or manager_bridge.busy() or not task.activation_ids(snap,profile_state['epoch'],workspace=workspace)
        native_queue_forget.visible=native_queue_forget_confirm.visible=bool(task.items and not task.active)
        native_queue_forget.disabled=native_queue_storage_error or task.active or manager_bridge.busy() or not native_queue_forget_confirm.value
        native_queue_binding.visible=bool(task.items)
        native_queue_binding.value=(('MO2' if task.manager=='mo2' else 'Vortex')+' · '+task.context['game']+' · '+(task.context.get('profile_name') or task.context['profile'])) if task.items else ''
        native_queue_restore_info.visible=native_queue_storage_error or bool(task.items and (task.restored or task.pending_install))
        native_queue_restore_info.value=('Журнал очереди недоступен или повреждён. Новая очередь заблокирована; файл сохранён.' if native_queue_storage_error else
            'Результат прерванной установки неизвестен. Проверьте сохранённый ответ менеджера; автоматический повтор запрещён.' if task.pending_install and not task.active else
            'Очередь восстановлена. Подключите исходный менеджер, обновите список и явно продолжите оставшиеся архивы.' if task.restored else '')
        native_queue_all.disabled=selection_locked or not rows or native_queue_only.value
        native_queue_clear.disabled=selection_locked or not paths
        native_queue_search.disabled=selection_locked
        native_queue_only.disabled=selection_locked
        native_archive.disabled=task.active
        def choose_all(e):
            if native_queue_storage_error or task.active or task.phase=='stopped' or stamp!=batch_stamp(native_profile_snapshot()):return
            for p in rows:
                if len(paths)>=500:break
                if p not in paths:paths.append(p)
            native_queue_confirm.value=False
            render_native_install_queue();redraw()
        native_queue_all.on_click=choose_all
        labels={'waiting':'Ожидает','next':'Ожидает','checking':'Проверка архива','checked':'Архив проверен',
                'preparing_consent':'Подготовка отпечатков группы','consent':'Подготовка согласия группы','authorizing':'Ожидание согласия группы',
                'preflight':'Сравнение с профилем','auto':'Готов к передаче','review':'Требуется просмотр',
                'installing':'Ожидание менеджера','confirmed':'Установка подтверждена','failed':'Не подтверждено',
                'unconfirmed':'Результат неизвестен','activation_changed':'Изменился набор активных модов',
                'stopped':'Остановлено','stale':'План устарел','skipped':'Пропущено'}
        native_queue_results.visible=bool(task.items)
        native_queue_results.controls=[ft.Text(labels[item.state]+' · '+str(item.path.relative_to(PATHS['sessions'])),
             size=12,selectable=True,color=D.GOOD if item.state=='confirmed' else D.BAD if item.state in ('failed','unconfirmed','activation_changed','stale') else D.MUTED) for item in task.items]
        if task.items:
            counts=sum(item.state=='confirmed' for item in task.items)
            state=('Очередь завершена.' if task.phase=='done' else 'Очередь остановлена. Проверьте результаты перед повторным выбором.' if task.phase=='stopped' else
                'Остановка после текущей операции запрошена.' if task.stop_requested else
                'Просмотрите архив и подтвердите установку выше либо пропустите его.' if task.phase=='review' else labels.get(task.phase,'Ожидает'))
            native_queue_status.value='Подтверждено установок: {} из {}. {}'.format(counts,len(task.items),state)
        else:native_queue_status.value=''
        reasons={'incomplete':'Неполное сравнение файлов.','earlier_layout':'Не подтверждена структура ранее переданного архива.',
            'queue_overlap':'Совпадают пути с архивами этой очереди.','complex':'FOMOD, плагины, скрипты или исполняемые файлы.',
            'dependencies':'Обнаружены требования других модов.','active_overlap':'Обнаружены пересечения с активными модами.',
            'deployment':'Состояние развёртывания Vortex не подтверждено.'}
        native_queue_review.visible=task.phase=='review'
        native_queue_review.controls=[ft.Text(reasons[k],size=12,color=D.WARN) for k in task.review_reasons] if native_queue_review.visible else []

    def clear_native_queue_selection(e=None):
        if native_queue_storage_error or native_install_queue.active or native_install_queue.phase=='stopped':return
        native_queue_selection['paths'].clear()
        native_queue_confirm.value=False
        render_native_install_queue();redraw()

    def toggle_native_install_queue(e=None):
        if native_install_queue.active and native_queue_panel.visible:return
        native_queue_panel.visible=not native_queue_panel.visible
        if native_queue_panel.visible:refresh_native_archives()
        render_native_install_queue();redraw()

    def native_queue_ready():
        task=native_install_queue
        try:
            return bool(task.active and task.matches(native_profile_snapshot(),profile_state['epoch']) and
                        native_archive_paths.get(native_archive.value)==task.current.path and task.intact())
        except (OSError,ValueError,DownloadError,TypeError,AttributeError):return False

    def stop_native_queue(state='stopped'):
        native_install_queue.halt(state)
        checkpoint_native_queue()
        native_preview_confirm.value=False
        native_queue_selection['paths'].clear()
        native_queue_confirm.value=False
        render_native_install_queue();redraw()


    @archive_operation
    def start_native_install_queue(e=None):
        task=native_install_queue
        snap=native_profile_snapshot()
        paths=list(native_queue_selection['paths'])
        try:
            if (native_queue_storage_error or task.active or task.phase=='stopped' or profiles_busy() or not native_queue_confirm.value or not snap or
                    batch_stamp(snap)!=native_queue_selection['stamp'] or not manager_bridge.connection_status(native_manager.value)):
                raise ValueError('Queue unavailable')
            entries={a.path:a.install_identity for a in ArchiveIndex(PATHS['sessions']).archives if a.install_identity}
            if not set(paths)<=set(native_archive_paths.values()) or not set(paths)<=set(entries):
                raise ValueError('Queue selection changed')
            if len({entries[p] for p in paths})!=len(paths):raise ValueError('Duplicate Nexus archive')
            task.start(snap,profile_state['epoch'],paths,group=bool(native_queue_group.value),workspace=profile_state['registry']['active'])
            if not checkpoint_native_queue():
                render_native_install_queue();redraw();return
            native_queue_forget_confirm.value=False
            native_queue_confirm.value=False
            native_queue_selection['paths'].clear()
        except (OSError,ValueError,DownloadError,TypeError,KeyError):
            tell('Не удалось начать очередь. Проверьте подключение, профиль и выбранные архивы.')
        render_native_install_queue();redraw()

    def finish_group_manifest(manifest):
        archive_check_state['busy']=False
        task=native_install_queue
        if task.phase!='preparing_consent':return
        if task.stop_requested:stop_native_queue();return
        if manifest is None or not task.matches(native_profile_snapshot(),profile_state['epoch']):
            stop_native_queue('failed');return
        task.manifest=manifest
        task.advance('consent')
        render_native_install_queue();redraw()

    def finish_group_authorization(q,ok):
        task=native_install_queue
        if task.phase!='authorizing' or task.request_id!=q['id']:return
        if not ok or task.stop_requested:
            # Authorizing a group is read-only. An explicit denial has not
            # installed the current archive, unlike a failed install reply.
            cancelled=not ok and manager_bridge.last_reason=='manager_cancelled'
            stop_native_queue('stopped' if cancelled or (task.stop_requested and ok) else 'failed');return
        try:task.authorized(q,native_profile_snapshot(),profile_state['epoch'],PATHS['sessions'])
        except (ValueError,TypeError,KeyError):stop_native_queue('failed');return
        render_native_install_queue()

    def finish_native_queue_check(path,context,details):
        task=native_install_queue
        if task.phase!='checking':return
        if task.stop_requested:stop_native_queue();return
        if (not native_queue_ready() or path!=task.current.path or context!=archive_preview_context()
                or not details or details['identity']!=task.current.identity or
                native_preview_state['receipt']!=(path,context,task.current.identity)):
            stop_native_queue('failed');return
        try:task.verify_group_digest(details['sha256'])
        except ValueError:stop_native_queue('stale');return
        task.advance('checked')
        render_native_install_queue()

    def finish_native_queue_preflight(q,ok):
        task=native_install_queue
        if task.phase!='preflight' or task.request_id!=q['id']:return
        if task.stop_requested:stop_native_queue();return
        if not ok or not native_queue_ready() or not manager_bridge.analysis or not native_preview_state['receipt']:
            stop_native_queue('failed');return
        if task.can_auto_install(native_preview_state['details'],manager_bridge.analysis,native_preview_state['assessment']):
            task.advance('auto')
        else:task.advance('review')
        render_native_install_queue()

    def finish_native_queue_install(q,ok):
        task=native_install_queue
        if task.phase!='installing' or task.request_id!=q['id']:return
        receipt=manager_bridge.last_install
        task.installed(q,ok,native_profile_snapshot(),profile_state['epoch'],
            receipt['installed_id'] if receipt and receipt['id']==q['id'] else None)
        checkpoint_native_queue()
        render_native_install_queue()

    @archive_operation
    def request_native_queue_stop(e=None):
        native_install_queue.stop()
        if not native_install_queue.active and native_install_queue.items:checkpoint_native_queue()
        native_preview_confirm.value=False
        render_native_install_queue();redraw()

    @archive_operation
    def resume_native_install_queue(e=None):
        task=native_install_queue
        try:
            if native_queue_storage_error or profiles_busy() or not manager_bridge.connection_status(native_manager.value):
                raise ValueError('Queue unavailable')
            task.resume(native_profile_snapshot(),profile_state['epoch'],workspace=profile_state['registry']['active'])
            native_queue_forget_confirm.value=False
            checkpoint_native_queue()
        except (OSError,ValueError,DownloadError,TypeError):
            tell('Продолжение невозможно: проверьте профиль и неизменность оставшихся архивов.')
        render_native_install_queue();redraw()

    @archive_operation
    def choose_queue_activation(e=None):
        snap=native_profile_snapshot()
        ids=native_install_queue.activation_ids(snap,profile_state['epoch'],workspace=profile_state['registry']['active'])
        if native_queue_storage_error or not ids or profiles_busy():return
        native_batch_state.update(stamp=batch_stamp(snap),ids=set(ids),desired=True)
        native_batch_remove_confirm.value=False
        native_batch_ack_index.value=False
        native_batch_panel.visible=True
        native_batch_selected.value=True
        render_native_batch();redraw()

    @archive_operation
    def skip_native_queue_item(e=None):
        task=native_install_queue
        if task.phase!='review' or not native_queue_ready():
            if task.active:stop_native_queue('stale')
            return
        task.grant_paths.discard(task.current.path)
        task.current.state='skipped'
        task.index+=1
        task.request_id=None
        task.phase='done' if task.index==len(task.items) else 'next'
        if task.phase=='done':task.revoke_consent()
        elif task.group and not task.group_ready():task.advance('consent')
        checkpoint_native_queue()
        invalidate_native_preview()
        render_native_install_queue();redraw()

    @archive_operation
    def advance_native_install_queue():
        task=native_install_queue
        if native_queue_storage_error or not task.active or task.phase in ('checking','preflight','installing','authorizing'):return
        if task.phase=='preparing_consent' and archive_check_state['busy']:return
        if not task.matches(native_profile_snapshot(),profile_state['epoch']):
            stop_native_queue('stale');return
        if task.phase=='review':
            if not native_queue_ready():stop_native_queue('stale')
            return
        if (manager_bridge.busy() or workflow['running'] or jobs.busy() or history_travel.active or
                undo_history.pending_move is not None or archive_check_state['busy'] or integrity_busy() or
                not manager_bridge.connection_status(task.manager)):
            stop_native_queue('stale');return
        if task.phase=='preparing_consent':
            if task.stop_requested:stop_native_queue();return
            archive_check_state['busy']=True
            def work():
                try:return ('native_queue_manifest',task.prepare_manifest())
                except Exception:return ('native_queue_manifest',None)
            try:background(work)
            except (RuntimeError,OSError):
                archive_check_state['busy']=False;stop_native_queue('failed')
            return
        if task.phase=='consent':
            try:
                q=manager_bridge.request(task.manager,'authorize_install_queue',manifest=task.remaining_manifest())
                task.bind(q,'authorizing')
            except (OSError,ValueError,DownloadError,TypeError,KeyError):
                stop_native_queue('failed');return
        elif task.phase=='next':
            refresh_native_archives(preferred=task.current.path)
            if not native_queue_ready():stop_native_queue('stale');return
            task.advance('checking')
            if not preview_native_archive(batch=True):stop_native_queue('failed');return
        elif task.phase=='checked':
            if not native_queue_ready():stop_native_queue('stale');return
            request_archive_preflight(batch=True)
            if task.phase!='preflight':stop_native_queue('failed');return
        elif task.phase=='auto':
            if not native_queue_ready() or native_preview_confirm.disabled:
                stop_native_queue('stale');return
            native_preview_confirm.value=True
            native_request('install',batch=True)
            if task.phase!='installing':stop_native_queue('failed');return
        render_native_install_queue();redraw()

    def native_queue_selection_changed(e=None):
        render_native_install_queue();redraw()
    native_queue_search.on_change=native_queue_selection_changed
    native_queue_only.on_change=native_queue_confirm.on_change=native_queue_selection_changed
    native_queue_clear.on_click=clear_native_queue_selection
    native_queue_start.on_click=start_native_install_queue
    native_queue_stop.on_click=request_native_queue_stop
    native_queue_skip.on_click=skip_native_queue_item
    native_queue_resume.on_click=resume_native_install_queue
    native_queue_forget.on_click=forget_native_queue
    native_queue_forget_confirm.on_change=native_queue_selection_changed
    native_queue_activate.on_click=choose_queue_activation
    native_queue_new_selection.controls=[native_queue_search,ft.Row([native_queue_all,native_queue_clear,native_queue_only],wrap=True),
        native_queue_info,native_queue_list,native_queue_confirm,native_queue_group,native_queue_start]
    native_queue_panel.controls=[ft.Text('Очередь установки архивов',weight=ft.FontWeight.BOLD),
        ft.Text('Архивы из библиотеки текущей игры. До 500 за очередь, по одному нативному запросу. Можно подтвердить группу обычных архивов (MO2 0.1.14 / Vortex 0.1.16). Большой список разбивается по размеру запроса. Сложные архивы требуют отдельного просмотра и подтверждения; после них нужно новое согласие группы. Очередь сохраняется. После перезапуска нужно обновить список и явно продолжить; согласие группы не сохраняется.',size=12,color=D.MUTED),
        native_queue_binding,native_queue_status,native_queue_restore_info,
        native_queue_new_selection,ft.Row([native_queue_stop,native_queue_skip,native_queue_resume],wrap=True),
        native_queue_review,native_queue_results,native_queue_activate,native_queue_forget_confirm,native_queue_forget]

    def fill_native_mods(e=None):
        snap=native_profile_snapshot()
        actual=manager_bridge.snapshot
        rows=snap['mods'] if snap else []
        query=(native_search.value or '').strip().casefold()
        rows=[m for m in rows if query in (m['name']+' '+m['id']).casefold()]
        native_mod.options=[ft.dropdown.Option(m['id'], ('+ ' if m['enabled'] else '- ')+(f"[{m['priority']}] " if 'priority' in m else '')+m['name']+(' · '+m['version'] if m['version'] else '')) for m in rows[:500]]
        if native_mod.value not in {m['id'] for m in rows[:500]}:
            native_mod.value=None
            native_analysis.visible=False
        if physical_state['report'] is not None and not physical_current():clear_physical_audit()
        if plugin_state['report'] is not None and not plugin_current():clear_plugin_order()
        if dependency_state['report'] is not None and not dependency_current():clear_dependency()
        if snap and snap['manager']==native_manager.value:
            ctx=snap['context']
            native_context.value=f'{ctx["game"]} · {ctx.get("profile_name",ctx["profile"])} · {len(rows)} модов'
        elif actual and actual['manager']==native_manager.value:
            ctx=actual['context']
            native_context.value='Менеджер: {} · {}. Профиль не соответствует активному рабочему пространству.'.format(
                ctx['game'],ctx.get('profile_name',ctx['profile']))
            native_status.value='Переключите профиль в менеджере и обновите список. Изменения заблокированы.'
            native_status.color=D.WARN
        else:
            native_context.value=''
        refresh_native_binding()
        refresh_vortex_catalog()
        render_native_batch()
        render_native_install_queue()
        redraw()

    def refresh_native_archives(preferred=None):
        previous = preferred if preferred is not None else native_archive_paths.get(native_archive.value)
        invalidate_native_preview()
        native_archive_paths.clear()
        snap=native_profile_snapshot()
        if snap:
            game=snap['context']['game']
            for i,archive in enumerate(ArchiveIndex(PATHS['sessions']).archives):
                domain=vortex_link.game_id(archive.game) if native_manager.value=='vortex' else archive.game
                if domain.casefold()==game.casefold() and archive.install_identity and is_supported(archive.path):
                    native_archive_paths[str(i)]=archive.path
        candidates=list(native_archive_paths.items())
        selected=next(((k,p) for k,p in candidates if p==previous),None)
        visible=candidates[:500]
        if selected is not None and selected not in visible:visible=[selected]+visible[:499]
        native_archive.options=[ft.dropdown.Option(k,p.name) for k,p in visible]
        native_archive.value=selected[0] if selected is not None else None
        native_deploy.visible=native_manager.value=='vortex'
        render_native_install_queue()

    def choose_native_manager(e=None):
        clear_plugin_order()
        clear_physical_audit()
        clear_order_preview()
        manager_bridge.ordering=None
        render_order_report()
        native_analysis.visible=False
        native_mod.value=None
        native_search.value=''
        native_archive.value=None
        native_install_confirm.value=False
        native_connection_seen['value']=None
        native_reset_confirm.value=False
        native_case_confirm.value=False
        native_case_notice.value=''
        clear_case_archive()
        refresh_native_recovery()
        refresh_native_archives()
        fill_native_mods()

    native_manager.on_select=choose_native_manager
    native_search.on_change=fill_native_mods

    def prepare_manager_plugin(e=None):
        try:
            package=manager_bridge.prepare(native_manager.value,screen.language)
            open_folder(package.parent)
            native_status.value='Плагин подготовлен. Установите папку NexusTabBridge в plugins выбранного менеджера и перезапустите его.'
            native_status.color=D.WARN
            trace.emit('ui.manager_action',step='manager_bridge_prepare',status='ok')
        except (OSError,ValueError,TypeError,KeyError):
            native_status.value='Не удалось подготовить плагин менеджера.'
            native_status.color=D.BAD
            trace.emit('ui.manager_failed',step='manager_bridge_prepare')
        redraw()

    @archive_operation
    def native_request(op,*,order=None,mod_ids=None,batch=False):
        queued=native_install_queue.active
        if batch and (not queued or native_install_queue.phase!='auto' or op!='install'):return
        if queued and not (op=='install' and (batch or native_install_queue.phase=='review')):
            tell('Сначала завершите или остановите очередь установки.')
            return
        if queued and (not native_queue_ready() or not manager_bridge.connection_status(native_install_queue.manager)):
            stop_native_queue('stale')
            return
        if history_travel.active:
            tell('Сначала завершите переход по истории.')
            return
        if (archive_check_state['busy'] or integrity_busy()):
            tell('Проверка архива уже выполняется.')
            return
        if manager_bridge.pending:
            return
        if manager_bridge.busy():
            tell('Сначала проверьте журнал команды или выполните безопасный сброс.')
            refresh_native_recovery()
            return
        if workflow['running'] or jobs.busy():
            tell('Сначала завершите текущую загрузку и установку.')
            return
        try:
            if undo_history.pending_move is not None:
                return
            snap=manager_bridge.snapshot
            if op!='list' and snap and snap['manager']==native_manager.value and not native_context_matches(snap['manager'],snap['context']):
                invalidate_native_preview()
                fill_native_mods()
                tell('Переключите профиль в менеджере и обновите список. Изменения заблокированы.')
                return
            if op in ('enable','disable','remove','analyze','file_audit') and not native_mod.value:
                tell('Выберите установленный мод.')
                return
            if op=='install' and native_archive.value not in native_archive_paths:
                tell('Выберите архив из библиотеки.')
                return
            verified_identity=None
            guard_options={}
            if op=='install':
                path=native_archive_paths[native_archive.value]
                receipt=native_preview_state['receipt']
                assessment=native_preview_state['assessment']
                if assessment and assessment['critical']:
                    tell('Установка заблокирована: неактивные или отсутствующие внешние master-файлы.')
                    return
                if assessment and assessment['required'] and not assessment['guard_ready']:
                    tell('Для внешних master-файлов обязательна проверка плагином версии 0.1.2 или новее.')
                    return
                if native_preview_confirm.disabled or not native_preview_confirm.value or not receipt or receipt[:2]!=(path,archive_preview_context()):
                    tell('Сначала проверьте архив и подтвердите предварительный просмотр.')
                    return
                try:
                    if archive_identity(path)!=receipt[2]:
                        raise DownloadError('Архив изменился после проверки.')
                except (OSError,DownloadError):
                    invalidate_native_preview()
                    tell('Архив изменился после проверки.')
                    return
                verified_identity=receipt[2]
                if assessment is None:raise ValueError('Missing installation assessment')
                if assessment['required'] and not assessment['guard']:raise ValueError('Missing master guard')
                # Every confirmed transfer binds the reviewed bytes, even if there
                # are no known mandatory external masters. No legacy fallback.
                op='install_checked_v3' if native_manager.value=='vortex' else 'install_checked_v2'
                guard_options={'master_guard':assessment['guard'] or {},
                               'archive_sha256':native_preview_state['details']['sha256']}
                if queued:
                    native_install_queue.verify_group_digest(guard_options['archive_sha256'])
                    if batch and native_install_queue.group:
                        if not native_install_queue.group_ready():raise ValueError('Group consent unavailable')
                        op='install_checked_v4'
                        guard_options['queue_id']=native_install_queue.grant_id
            if op in ('enable_batch','disable_batch','remove_batch'):
                expected_mode=None if op=='remove_batch' else op=='enable_batch'
                if (not mod_ids or expected_mode is not native_batch_state['desired'] or not native_batch_panel.visible
                        or (op=='remove_batch' and not native_batch_remove_confirm.value)
                        or batch_stamp(native_profile_snapshot())!=native_batch_state['stamp'] or set(mod_ids)!=native_batch_state['ids']):
                    render_native_batch()
                    tell('Выбор устарел. Обновите список и выберите моды снова.')
                    return
                if op=='remove_batch' and native_manager.value=='vortex' and not manager_bridge.removal_supported('vortex'):
                    native_status.value='Обновите Vortex Bridge до 0.1.19 и подключите его заново. Удаление не отправлено.'
                    native_status.color=D.BAD
                    render_native_batch();redraw();return
                manager_bridge.request(native_manager.value,op,mod_ids=mod_ids,acknowledge_index_warning=bool(op=='remove_batch' and native_manager.value=='mo2' and native_batch_ack_index.visible and native_batch_ack_index.value))
                native_batch_state['ids'].clear()
                native_batch_remove_confirm.value=False
                native_batch_ack_index.value=False
                render_native_batch()
            elif op in ('order_move','rule_change'):
                if not order or not order_confirm.value or order_state['plan']!=order:return
                if profiles_busy():raise ValueError('Busy')
                manager_bridge.request(native_manager.value,op,order['mod'],order=order)
            else:
                def checkpoint_publication(q):
                    native_install_queue.record_publication(q,native_preview_state['details'])
                    save_native_queue()
                if queued:
                    if native_queue_storage_error:raise ValueError('Queue journal unavailable')
                    if op!='install_checked_v4':native_install_queue.revoke_consent()
                    guard_options['before_publish']=checkpoint_publication
                q=manager_bridge.request(native_manager.value,op,native_mod.value,archive=native_archive_paths.get(native_archive.value),verified_identity=verified_identity,**guard_options)
                if queued:render_native_install_queue()
            render_order_report()
            invalidate_native_preview()
            native_analysis.visible=False
            clear_physical_audit()
            clear_plugin_order()
            native_status.value=('Ожидание отчёта. Проверка не изменяет моды.' if op in ('analyze','order_list','file_audit','plugin_order','dependency_graph') else 'Команда отправлена. Подключите Nexus Tab Installer в меню менеджера, если ещё не подключён. Изменения подтвердите в менеджере.')
            native_status.color=D.WARN
            trace.emit('ui.manager_action',step='manager_bridge_'+op,status='pending')
        except QueueReceiptRequired:
            native_status.value='Сохранённое подтверждение установки ещё нужно очереди. Журнал не изменён. Перезапустите программу и проверьте восстановление.'
            native_status.color=D.BAD
        except (OSError,ValueError,TypeError,KeyError):
            if queued and native_install_queue.phase=='installing':
                stop_native_queue('unconfirmed')
            native_status.value=('Группа не отправлена. Проверьте подключение, профиль, выбор и лимит размера запроса; при необходимости уменьшите группу.' if op in ('enable_batch','disable_batch','remove_batch') else 'Команда недоступна. Подключите плагин, обновите список и отключите мод перед удалением.')
            native_status.color=D.BAD
            trace.emit('ui.manager_failed',step='manager_bridge_'+op)
        if native_setup_panel.visible:
            refresh_native_recovery()
        redraw()

    def poll_manager_bridge():
        if manager_bridge.pending and order_state['plan'] is not None:
            render_order_report()
            redraw()
        connected=manager_bridge.connection_status(native_manager.value)
        removal_ready=manager_bridge.removal_supported(native_manager.value) if native_batch_panel.visible and native_batch_state['desired'] is None else False
        if connected!=native_connection_seen['value'] or removal_ready!=native_connection_seen.get('removal_ready'):
            native_connection_seen['removal_ready']=removal_ready
            native_connection_seen['value']=connected
            native_connection.value='Менеджер подключён' if connected else 'Связь с менеджером не подтверждена'
            native_connection.color=D.GOOD if connected else D.WARN
            render_native_install_queue()
            render_native_batch()
            redraw()
        if not manager_bridge.pending:
            return
        try:
            result=manager_bridge.poll()
        except (OSError,ValueError,TypeError,KeyError):
            q=manager_bridge.pending
            manager_bridge.cancel()
            manager_bridge.snapshot=None
            manager_bridge.last_reason='manager_uncertain'
            result=(q,False)
        if not result:
            return
        q,ok=result
        try:
            comparison_status=manager_bridge.advance_comparison(q,ok)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            comparison_status='error'
        if comparison_status:
            native_case_notice.value=('Список получен. Запрошен свежий порядок и правила.' if comparison_status=='waiting' else
                'Сравнение сохранено. Исходная команда не повторялась.' if comparison_status=='done' else
                'Не удалось сохранить результат сравнения. Исходная команда не повторялась.')
            native_status.value=native_case_notice.value
            native_status.color=D.WARN
            if comparison_status!='waiting':
                undo_history.note('manager_reconciled',failed=comparison_status=='error' or not ok)
            render_order_report()
            refresh_native_recovery()
            refresh_native_archives()
            fill_native_mods()
            return
        if native_setup_panel.visible:
            refresh_native_recovery()
        explanations={
            'manager_cancelled':'Действие отменено в менеджере.',
            'manager_profile_changed':'Игра, профиль или состояние мода изменились. Обновите список.',
            'manager_dependency':'Операция заблокирована: другой активный мод зависит от выбранного.',
            'manager_dependency_unknown':'Операция заблокирована: менеджер не смог проверить зависимости выбранных модов.',
            'manager_queue_consent':'Согласие группы недействительно или проверка изменилась. Очередь остановлена; обновите список и подтвердите новую группу.',
            'manager_master_changed':'Состояние master-файлов изменилось после проверки. Повторите анализ.',
            'manager_rule_cycle':'Правило заблокировано: обнаружен цикл в графе.',
            'manager_rule_changed':'Правила, профили или состояние Vortex изменились. Обновите отчёт.',
            'manager_other_profile':'Операция заблокирована: мод используется в другом профиле или его состояние неизвестно.',
            'manager_game_running':'Закройте игру и инструменты менеджера.',
            'manager_activity_busy':'Vortex занят или состояние операций неизвестно. Дождитесь завершения операций и обновите список.',
            'manager_archive_changed':'Архив изменился или не соответствует активной игре.',
            'manager_expired':'Истекло время ожидания. Проверьте подключение менеджера.',
            'manager_uncertain':'Результат операции неизвестен. Проверьте журнал восстановления.',
            'manager_duplicate':'Повторный ID команды заблокирован. Проверьте состояние менеджера.',
            'manager_partial':'Результат не подтверждён полностью. Изменения могли произойти. Проверьте профиль и журнал восстановления; история отмены не перемещена.',
        }
        native_status.value='Менеджер подтвердил результат.' if ok else explanations.get(manager_bridge.last_reason,'Менеджер не подтвердил результат. Проверьте его окно и обновите список.')
        if ok and q['op']=='enable_batch':
            native_status.value='Активация {} модов подтверждена менеджером. Размещение файлов и работоспособность игры не проверены.'.format(len(q['mod_ids']))
        if ok and q['op']=='disable_batch':
            native_status.value='Отключение {} модов подтверждено менеджером. Размещение файлов и работоспособность игры не проверены.'.format(len(q['mod_ids']))
        if ok and q['op'] in ('remove_batch','remove_batch_v2'):
            native_status.value='Удаление {} модов подтверждено менеджером. Проверьте файлы и профили; автоматическая отмена недоступна.'.format(len(q['mod_ids']))
        if not ok and (q['op'] in ('enable_batch','disable_batch','remove_batch','remove_batch_v2') and manager_bridge.last_reason=='manager_error'
                       or q['op']=='remove_batch_v2' and manager_bridge.last_reason=='manager_expired'):
            native_status.value='Групповая команда не подтверждена. Проверьте профиль и обновите коннектор. Не повторяйте команду без обновления списка.'
        if ok and q['op']=='deploy':
            native_status.value='Менеджер завершил команду Deploy; фактическое размещение файлов не проверено.'
        if not ok and q['op'] in ('authorize_install_queue','install_checked_v4') and manager_bridge.last_reason in ('manager_expired','manager_error'):
            native_status.value='Групповая установка не подтверждена. Проверьте подключение и версии MO2 0.1.14 / Vortex 0.1.16. Не повторяйте без обновления списка.'
        if not ok and q['op'] in ('install_checked_v2','install_checked_v3') and manager_bridge.last_reason in ('manager_expired','manager_error'):
            native_status.value='Защищённая установка не подтверждена. Проверьте подключение и обновите коннектор до MO2 0.1.8 / Vortex 0.1.13 или новее. Повторите предпросмотр.'
        if not ok and q['op'] in ('rule_change','replay_rule') and manager_bridge.last_reason=='manager_partial':
            native_status.value='Правило или признак Deploy могли измениться. Проверьте правила: история отмены не перемещена.'
        native_status.color=D.GOOD if ok else D.BAD
        if manager_bridge.last_index_warnings:
            record_index_warnings()
        trace.emit('ui.manager_action' if ok else 'ui.manager_failed',step='manager_bridge_'+q['op'],status='ok' if ok else 'failed',reason=manager_bridge.last_reason or 'manager_error' if not ok else None)
        if q['op'] in ('replay_enable','replay_disable','replay_order','replay_rule'):
            pending=undo_history.pending_move
            if pending is not None:
                redo,action=pending
                undo_history.finish_move(ok)
                was_travelling=history_travel.active
                history_travel.settle(ok)
                if was_travelling and not history_travel.active:
                    trace.emit('ui.action',step='history_travel',status='ok' if history_travel.state=='done' else 'failed')
                    action_view_revision['value']=-1
                if ok:
                    trace.emit('ui.action',step='redo' if redo else 'undo')
                    if was_travelling and history_travel.state=='done':
                        tell('Переход по истории завершён.',severity='success')
                    else:
                        tell('Действие повторено.' if redo else 'Действие отменено.')
                else:
                    undo_history.note('replay_failed',action.detail,failed=True)
                    tell(native_status.value)
        elif q['op']=='preflight':
            undo_history.note('manager_preflight' if ok else 'manager_command_failed',q['name'],failed=not ok)
            show_archive_preflight(q,ok)
            finish_native_queue_preflight(q,ok)
            render_order_report()
            fill_native_mods()
            return
        elif q['op']=='plugin_order':
            clear_plugin_order()
            if ok and manager_bridge.plugin_order is not None and native_manager.value==q['manager']:
                plugin_state.update(report=manager_bridge.plugin_order,manager=q['manager'],context=q['context'])
                render_plugin_order()
                dependency_state.update(report=manager_bridge.dependencies,manager=q['manager'],context=q['context'])
                render_dependency()
            undo_history.note('manager_plugin_order' if ok else 'manager_command_failed',q['name'],failed=not ok)
        elif q['op']=='dependency_graph':
            clear_dependency()
            if ok and manager_bridge.dependencies is not None and native_manager.value==q['manager']:
                dependency_state.update(report=manager_bridge.dependencies,manager=q['manager'],context=q['context'])
                render_dependency()
            undo_history.note('manager_dependency_graph' if ok else 'manager_command_failed',q['name'],failed=not ok)
        elif q['op']=='file_audit':
            clear_physical_audit()
            if ok and manager_bridge.file_audit and native_manager.value==q['manager'] and native_mod.value==q['mod']:
                physical_state.update(report=manager_bridge.file_audit,manager=q['manager'],mod=q['mod'],context=q['context'])
                native_status.value='Наблюдение получено. Выполнение Deploy или установки не доказано.'
                native_status.color=D.MUTED
                render_physical_audit()
            undo_history.note('manager_file_audit' if ok else 'manager_command_failed',q['name'],failed=not ok)
        elif q['op']=='analyze':
            if ok and manager_bridge.analysis and native_manager.value==q['manager'] and native_mod.value==q['mod']:
                show_native_analysis(manager_bridge.analysis)
            undo_history.note('manager_analyze' if ok else 'manager_command_failed',q['name'],failed=not ok)
        elif q['op']!='list':
            action=(manager_bridge.rule_action(q) if q['op']=='rule_change' else manager_bridge.order_action(q) if q['op']=='order_move' else manager_bridge.toggle_action(q)) if ok else None
            if action is not None:
                undo_history.push(action)
            else:
                undo_history.note(('manager_remove_batch' if q['op']=='remove_batch_v2' else 'manager_'+q['op']) if ok else 'manager_command_failed',q['name'],failed=not ok)
                if ok and q['op'] in ('enable','disable') and q['expected']!=(q['op']=='enable'):
                    native_status.value='Состояние изменено, но отдельная отмена не подтверждена менеджером.'
                    native_status.color=D.WARN
        if q['op']=='authorize_install_queue':finish_group_authorization(q,ok)
        finish_native_queue_install(q,ok)
        reconcile_native_queue()
        render_order_report()
        refresh_native_archives()
        fill_native_mods()

    def render_reconciliation(report):
        native_case_info.controls=[]
        native_case_state['receipt']=None
        native_case_confirm.value=native_case_confirm.visible=False
        native_case_retire.disabled=True
        native_case_compare.disabled=True
        native_case_export.disabled=True
        try:case=manager_bridge.reconciliation_case(native_manager.value)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            native_case_info.controls=[ft.Text('Карточка восстановления недоступна или повреждена.',size=12,color=D.BAD)]
            return
        failed=report['state']=='reported_failure' and report['op'] in reconciliation.MUTATIONS
        native_case_compare.disabled=bool(manager_bridge.pending or manager_bridge.busy() or not (case or failed))
        if not case:
            native_case_info.controls=[ft.Text('Нет сохранённой карточки прерванной операции.',size=12)]
            if failed:native_case_info.controls.append(ft.Text('Ошибка команды доступна для нового сравнения.',size=12,color=D.WARN))
            return
        native_case_state['receipt']=case
        native_case_export.disabled=False
        q=case['request'];observed=case['observation']
        marker_labels={'present':'ID команды зарезервирован плагином; выполнение не доказано.',
            'absent':'Метка резервирования не найдена; выполнение не исключено.',
            'unknown':'Метку резервирования не удалось проверить.'}
        controls=[ft.Text('Сохранённая прерванная операция: {}'.format(native_op_labels[q['op']]),weight=ft.FontWeight.BOLD,size=12),
            ft.Text('ID: '+q['id'],size=11,selectable=True),
            ft.Text('Игра: {} · профиль: {}'.format(q['context']['game'],q['context'].get('profile_name') or q['context']['profile']),size=12,selectable=True),
            ft.Text(marker_labels[case['marker']],size=12,color=D.WARN)]
        if failed and report['id']!=q['id']:
            controls.append(ft.Text('Есть более новая ошибка. Следующее сравнение будет относиться к ней.',size=12,color=D.WARN))
        if observed:
            status_labels={'before':'Наблюдаемое состояние совпадает с исходным.',
                'expected':'Наблюдаемое состояние совпадает с ожидаемым результатом.',
                'different':'Наблюдаемое состояние отличается от сохранённого плана.',
                'unknown':'По доступным данным результат установить нельзя.',
                'wrong_context':'Активная игра или профиль не совпадает.',
                'read_failed':'Свежий ответ для сравнения не получен.'}
            detail_labels={'exact_before':'Совпадает проверяемый исходный снимок.',
                'exact_expected':'Совпадает проверяемый ожидаемый снимок.',
                'selected_before':'Совпадает доступная исходная часть состояния.',
                'selected_expected':'Совпадает доступная ожидаемая часть состояния.',
                'selected_missing':'Выбранный мод не найден в списке.',
                'selected_changed':'Состояние или идентичность выбранного мода изменились.',
                'inventory_changed':'Снимок списка или порядка модов изменился.',
                'rule_before':'Совпадает исходный снимок правил.',
                'rule_expected':'Совпадает ожидаемая часть снимка правил; Deploy не подтверждён.',
                'rule_changed':'Снимок правил или охвата профилей изменился.',
                'removal_absent':'Мод отсутствует в списке; удаление файлов не доказано.',
                'removal_present':'Выбранный мод по-прежнему присутствует.',
                'unsupported':'Для установки архива и Deploy доказательного сравнения пока нет.',
                'install_inventory_same':'Список модов совпадает с исходным. Установка файлов не подтверждена.',
                'install_inventory_changed':'Список модов изменился. Причина изменений и файлы не подтверждены.',
                'install_activation_changed':'Набор активных модов отличается от согласованного. Причина изменений и установка файлов не подтверждены.',
                'deploy_pending':'Vortex сообщает о необходимости Deploy. Файлы не проверены.',
                'deploy_clear':'Vortex не заявляет ожидающий Deploy. Файлы не проверены.',
                'deploy_flag_unknown':'Vortex не предоставил определённый признак Deploy.',
                'deploy_inventory_changed':'Список модов изменился после команды Deploy. Файлы не проверены.',
                'missing_receipt':'Недостаточно данных сохранённого снимка.',
                'profile_changed':'Подключите исходный профиль и повторите сравнение.',
                'read_failed':'Повторите только чтение после устранения ошибки связи.',
                'unchanged_request':'Запрошенное состояние уже совпадало с исходным.'}
            controls.extend([ft.Text('Последнее наблюдение: {}'.format(time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(observed['observed']))),size=11,color=D.MUTED),
                ft.Text(status_labels[observed['status']],weight=ft.FontWeight.BOLD,size=12,color=D.WARN),
                ft.Text(detail_labels[observed['detail']],size=12),
                ft.Text('Это наблюдение, а не доказательство выполнения команды. История автоматически не изменяется.',size=11,color=D.MUTED)])
            native_case_confirm.visible=True
        else:controls.append(ft.Text('После сброса подключите исходный менеджер и сравните свежие данные.',size=12))
        try:count=bridge_recovery.index_warning_count(manager_bridge.folder(q['manager']),q)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):count=0
        if count:controls.append(ft.Text('MO2: зарегистрировано сообщений о неверном индексе: {}. Проверьте результат и журнал.'.format(count),size=12,color=D.WARN))
        removal=reconciliation.removal_observation(case,manager_bridge.snapshot)
        if removal is not None:
            controls.append(ft.Text('В полученном списке: отсутствуют {} из {} выбранных модов. Удаление файлов не доказано.'.format(sum(not present for _,present in removal),len(removal)),size=12,color=D.WARN))
            controls.append(ft.ListView(height=min(180,max(40,len(removal)*30)),spacing=2,build_controls_on_demand=True,controls=[
                ft.Text(('Присутствует' if present else 'Отсутствует')+' · '+ident,size=12,selectable=True,color=D.MUTED) for ident,present in removal]))
        native_case_info.controls=controls

    @archive_operation
    def begin_native_comparison(e=None):
        if profiles_busy(queue=False):
            tell('Сначала завершите текущую загрузку и установку.')
            return
        try:
            manager_bridge.begin_comparison(native_manager.value)
            invalidate_native_preview()
            render_order_report()
            native_analysis.visible=False
            native_case_notice.value='Запрошен свежий список модов. Исходная команда не повторяется.'
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            native_case_notice.value='Сравнение недоступно. Подключите менеджер, проверьте журнал или выполните сброс.'
        refresh_native_recovery()

    @archive_operation
    def export_native_comparison(e=None):
        try:
            path=STATE_DIR/'packs'/('manager-diagnostic-'+secrets.token_hex(16)+'.json')
            manager_bridge.export_comparison(native_manager.value,path)
            native_case_notice.value='Обезличенный отчёт сохранён: {}'.format(path)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            native_case_notice.value='Не удалось экспортировать диагностику.'
        redraw()

    def confirm_native_retire(e=None):
        native_case_retire.disabled=not bool(native_case_confirm.value and native_case_state['receipt'])
        redraw()

    @archive_operation
    def retire_native_history(e=None):
        if not native_case_confirm.value or not native_case_state['receipt'] or profiles_busy(queue=False):return
        try:
            case=manager_bridge.reconciliation_case(native_manager.value)
            if case!=native_case_state['receipt'] or not case['observation']:raise ValueError('Stale case')
            undo_history.retire(manager_history_labels)
            undo_history.note('manager_history_retired')
            native_case_notice.value='Прежние действия MO2/Vortex закрыты для Undo/Redo. Местные действия сохранены.'
            action_view_revision['value']=-1
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            native_case_notice.value='История не изменена. Обновите карточку восстановления.'
        refresh_native_recovery()

    def clear_case_archive():
        case_archive_state.update(manager=None,rows={})
        case_archive_select.options=[]
        case_archive_select.value=None
        case_archive_export.disabled=True
        case_archive_notice.value=''

    @archive_operation
    def read_case_archive(e=None):
        clear_case_archive()
        manager=native_manager.value
        try:
            rows,partial=reconciliation.archive_cases(manager_bridge.folder(manager))
            case_archive_state.update(manager=manager,rows={r['request']['id']:r for r in rows})
            case_archive_select.options=[ft.dropdown.Option(r['request']['id'],
                time.strftime('%Y-%m-%d %H:%M',time.localtime(r['captured']))+' · '+
                screen.text(native_op_labels[r['request']['op']])+' · '+r['request']['id'][:8]) for r in rows]
            case_archive_notice.value='Карточек в архиве: {}.'.format(len(rows))
            if partial:case_archive_notice.value+=' '+'Проверка неполная: часть файлов пропущена.'
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            case_archive_notice.value='Не удалось прочитать архив карточек.'
        redraw()

    def select_case_archive(e=None):
        row=case_archive_state['rows'].get(case_archive_select.value)
        case_archive_export.disabled=not bool(row and case_archive_state['manager']==native_manager.value)
        if row:
            observed=row['observation']
            case_archive_notice.value='Карточка: {} · наблюдение: {}.'.format(screen.text(native_op_labels[row['request']['op']]),
                screen.text('Сохранено' if observed else 'Не проверено'))
        redraw()

    @archive_operation
    def export_case_archive(e=None):
        manager=native_manager.value
        ident=case_archive_select.value
        if case_archive_state['manager']!=manager or not ident:return
        try:
            row=reconciliation.load_case(manager_bridge.folder(manager),ident)
            if row!=case_archive_state['rows'].get(ident):raise ValueError('Case changed')
            path=STATE_DIR/'packs'/('manager-diagnostic-'+secrets.token_hex(16)+'.json')
            reconciliation.export_report(path,row)
            case_archive_notice.value='Обезличенный отчёт сохранён: {}'.format(path)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            case_archive_notice.value='Карточка изменилась или недоступна. Обновите архив.'
        redraw()

    case_archive_select.on_select=select_case_archive
    case_archive_export.on_click=export_case_archive

    native_case_compare.on_click=begin_native_comparison
    native_case_export.on_click=export_native_comparison
    native_case_confirm.on_change=confirm_native_retire
    native_case_retire.on_click=retire_native_history

    def refresh_native_recovery(e=None):
        report=manager_bridge.recovery_diagnostic(native_manager.value)
        status=native_recovery_labels[report['state']]
        native_recovery_info.controls=[ft.Text('Журнал команды: {}'.format(status),size=12,
            color=D.GOOD if report['state'] in ('idle','confirmed','cancelled','expired','reset') else D.WARN)]
        if report['op']:
            native_recovery_info.controls.append(ft.Text('Операция: {}'.format(native_op_labels[report['op']]),size=12))
        if report['id']:
            native_recovery_info.controls.append(ft.Text('ID: '+report['id'],size=11,selectable=True))
        if report.get('index_warning_count'):
            native_recovery_info.controls.append(ft.Text('MO2: зарегистрировано сообщений о неверном индексе: {}. Проверьте результат и журнал.'.format(report['index_warning_count']),size=12,color=D.WARN))
        if report['game'] or report['profile']:
            native_recovery_info.controls.append(ft.Text('Игра: {} · профиль: {}'.format(report['game'] or '—',report['profile'] or '—'),size=12,selectable=True))
        if report['connected']:
            native_recovery_info.controls.append(ft.Text('Защита от повторного ID активна.' if report['protected'] else
                'Обновите плагин для защиты от повторного ID.',size=12,color=D.GOOD if report['protected'] else D.WARN))
        if report['can_recover'] and 'claimed.json' in report['artifacts']:
            native_recovery_info.controls.append(ft.Text('Для проверки ответа с оставшимся захватом закройте менеджер.',size=12,color=D.WARN))
        native_recovery_button.disabled=not report['can_recover'] or manager_bridge.pending is not None
        render_reconciliation(report)
        redraw()

    def record_index_warnings():
        count=manager_bridge.last_index_warnings
        if count:
            native_status.value+=' '+screen.text('MO2: зарегистрировано сообщений о неверном индексе: {}. Проверьте результат и журнал.').format(count)
            if native_status.color==D.GOOD:native_status.color=D.WARN
            undo_history.note('manager_index_warning',str(count))

    @archive_operation
    def native_recover_response(e=None):
        if workflow['running'] or jobs.busy() or history_travel.active or undo_history.pending_move is not None:
            tell('Сначала завершите текущую загрузку и установку.')
            return
        try:
            ok=manager_bridge.recover_response(native_manager.value)
            reconcile_native_queue()
            native_status.value=('Сохранённый ответ подтверждён. Обновите список в менеджере.' if ok else
                'Сохранённый ответ сообщает об ошибке. Проверьте профиль и обновите список.')
            native_status.color=D.GOOD if ok else D.WARN
            undo_history.note('manager_recovered_response',failed=not ok)
            record_index_warnings()
            trace.emit('ui.manager_action',step='manager_bridge_recover_response',status='ok' if ok else 'failed')
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):
            native_status.value='Сохранённый ответ не подтверждён. Команда не повторялась.'
            native_status.color=D.BAD
            undo_history.note('manager_recovered_response',failed=True)
        native_analysis.visible=False
        render_order_report()
        refresh_native_recovery()
        refresh_native_archives()
        fill_native_mods()

    native_recovery_button.on_click=native_recover_response

    @archive_operation
    def native_reset(e=None):
        if not native_reset_confirm.value or workflow['running'] or jobs.busy():
            tell('Закройте менеджер и подтвердите сброс связи.')
            return
        native_reset_confirm.value=False
        try:
            manager_bridge.reset_closed_manager(native_manager.value)
            clear_physical_audit()
            native_analysis.visible=False
            if undo_history.pending_move is not None and manager_bridge.pending is None:
                undo_history.finish_move(False)
                was_travelling=history_travel.active
                history_travel.settle(False)
                if was_travelling:
                    trace.emit('ui.action',step='history_travel',status='failed')
                    action_view_revision['value']=-1
                undo_history.note('replay_failed',failed=True)
            native_status.value='Связь сброшена. Снова подключите менеджер и обновите список.'
            native_status.color=D.WARN
            trace.emit('ui.manager_action',step='manager_bridge_reset',status='ok')
        except QueueReceiptRequired:
            native_status.value='Сохранённое подтверждение установки ещё нужно очереди. Журнал не изменён. Перезапустите программу и проверьте восстановление.'
            native_status.color=D.BAD
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            native_status.value=('Журнал повреждён или создан несовместимой версией. Сброс остановлен; сохраните записи и откройте их совместимой версией.'
                if manager_bridge.recovery_diagnostic(native_manager.value)['state']=='invalid' else
                'Сброс невозможен. Убедитесь, что менеджер закрыт.')
            native_status.color=D.BAD
            trace.emit('ui.manager_failed',step='manager_bridge_reset')
        render_order_report()
        refresh_native_recovery()
        refresh_native_archives()
        fill_native_mods()

    def native_open(e=None):
        (open_mo2 if native_manager.value=='mo2' else open_vortex)()

    def native_plugin_target():
        if native_manager.value=='mo2':
            exe=instance_info(mo2_ini.value)['exe']
            if not exe:
                raise ValueError('MO2 path required')
            return exe.parent/'plugins'
        base=os.environ.get('APPDATA')
        if not base or not Path(vortex_exe.value or '').is_file():
            raise ValueError('Vortex path required')
        return Path(base)/'Vortex'/'plugins'

    def native_install_plugin(e=None):
        if not native_install_confirm.value:
            tell('Подтвердите установку плагина и закройте менеджер.')
            return
        native_install_confirm.value=False
        try:
            target=native_plugin_target()
            package=manager_bridge.prepare(native_manager.value,screen.language)
            install_plugin(native_manager.value,package,target)
            native_status.value='Плагин установлен. Запустите менеджер и активируйте Nexus Tab Installer.'
            native_status.color=D.GOOD
            trace.emit('ui.manager_action',step='manager_bridge_install_plugin',status='ok')
        except ConnectorRecoveryError:
            native_status.value='Незавершённое обновление коннектора требует проверки. Журнал и оставшиеся резервные файлы сохранены. Не удаляйте их вручную.'
            native_status.color=D.BAD
            trace.emit('ui.manager_failed',step='manager_bridge_install_plugin')
        except (OSError,ValueError,TypeError,KeyError):
            native_status.value='Установка плагина остановлена. Закройте менеджер, проверьте его путь и существующие плагины.'
            native_status.color=D.BAD
            trace.emit('ui.manager_failed',step='manager_bridge_install_plugin')
        redraw()

    def native_plugin_folder(e=None):
        try:
            target=native_plugin_target()
            if not target.is_dir():
                tell('Папка плагинов не найдена. Откройте её в менеджере вручную.')
                return
            open_folder(target)
        except (OSError,ValueError):
            tell('Папка плагинов не найдена. Откройте её в менеджере вручную.')

    native_setup_panel=ft.Column([
        ft.Text('Закройте менеджер перед установкой плагина. Затем запустите его и активируйте Nexus Tab Installer.',size=12,color=D.WARN),
        native_install_confirm,
        ft.Row([ft.Button('Установить / обновить плагин',on_click=native_install_plugin),ft.TextButton('Подготовить плагин',on_click=prepare_manager_plugin),ft.TextButton('Папка плагинов',on_click=native_plugin_folder)],wrap=True),
        ft.Divider(color=D.BORDER),
        ft.Text('Восстановление связи с менеджером',weight=ft.FontWeight.BOLD),
        ft.Text('Сохранённый ответ можно проверить без повторной отправки команды. Сброс не отменяет изменения в менеджере.',size=12,color=D.WARN),
        ft.Row([ft.TextButton('Проверить журнал команды',on_click=refresh_native_recovery),native_recovery_button],wrap=True),
        native_recovery_info,
        ft.Row([native_reset_confirm,ft.TextButton('Сбросить связь после сбоя',on_click=native_reset)],wrap=True),
        ft.Divider(color=D.BORDER),
        ft.Text('Сравнение после прерванной операции',weight=ft.FontWeight.BOLD),
        ft.Text('Сброс закрытого менеджера сохраняет отдельную карточку. Новое сравнение только читает список и порядок.',size=11,color=D.MUTED),
        native_case_info,
        ft.Row([native_case_compare,native_case_export],wrap=True),
        ft.Row([native_case_confirm,native_case_retire],wrap=True),
        native_case_notice,
        ft.Divider(color=D.BORDER),
        ft.Text('Архив диагностических карточек',weight=ft.FontWeight.BOLD),
        ft.Text('Выбор старой карточки не меняет текущий журнал. Удаление карточек отключено.',size=11,color=D.MUTED),
        ft.Row([ft.TextButton('Прочитать архив карточек',on_click=read_case_archive),case_archive_select,case_archive_export],wrap=True),
        case_archive_notice,
    ],visible=False,spacing=4)
    native_setup_toggle=ft.TextButton('Настроить подключение',icon=ft.Icons.EXPAND_MORE)
    def toggle_native_setup(e=None):
        native_setup_panel.visible=not native_setup_panel.visible
        native_setup_toggle.icon=ft.Icons.EXPAND_LESS if native_setup_panel.visible else ft.Icons.EXPAND_MORE
        native_setup_toggle.content='Скрыть настройку подключения' if native_setup_panel.visible else 'Настроить подключение'
        if not native_setup_panel.visible:
            native_install_confirm.value=native_reset_confirm.value=native_case_confirm.value=False
            native_case_retire.disabled=True
        else:
            refresh_native_recovery()
        redraw()
    native_setup_toggle.on_click=toggle_native_setup

    fomod_state={'busy':False,'source':None,'selected':set(),'page':0,'plan':None,'epoch':0,'prepared':None,'key':None,'plan_page':0,'ticket':None,'choice_revision':0,'environment':None}
    fomod_path=D.text_field(label='Проверенный архив FOMOD (ZIP, 7z, RAR)',expand=True)
    fomod_recipe=D.text_field(label='Файл сохранённого выбора FOMOD (необязательно)',expand=True)
    fomod_local_game=D.text_field(label='Код другой игры Nexus (необязательно)',expand=True)
    fomod_local_root=D.text_field(label='Корневая папка другой игры',expand=True)
    fomod_local_exe=D.text_field(label='Относительный путь к EXE другой игры',expand=True)
    fomod_local_target=D.text_field(label='Целевая папка модов другой игры',expand=True)
    fomod_physical=D.confirmation_checkbox(label='Проверять физические файлы (только прямая установка без MO2/Vortex)',value=False)
    fomod_load=ft.Button('Открыть мастер FOMOD',icon=ft.Icons.FOLDER_OPEN)
    fomod_native=ft.TextButton('Продолжить в выбранном менеджере',icon=ft.Icons.ARROW_FORWARD)
    fomod_require_scan=ft.TextButton('Проверить внешние требования FOMOD')
    fomod_require_info=ft.Text('Проверка требований не разрешает установку неподдерживаемой конфигурации.',size=12,color=D.MUTED)
    fomod_require_rows=ft.Column(spacing=3)
    fomod_require_state={'busy':False,'snapshot':None,'report':None,'key':None,'environment':None}
    fomod_status=ft.Text('Выберите ранее проверенный архив из библиотеки.',size=12,color=D.MUTED,selectable=True)
    fomod_title=ft.Text('',weight=ft.FontWeight.BOLD)
    fomod_step=ft.Text('',size=13)
    fomod_options=ft.Column(spacing=4)
    fomod_previous=ft.TextButton('Назад',disabled=True)
    fomod_next=ft.TextButton('Далее',disabled=True)
    fomod_preview=ft.Button('Проверить размещение FOMOD',disabled=True)
    fomod_details=ft.Column(spacing=3)
    fomod_plan_prev=ft.TextButton('Предыдущие назначения',disabled=True)
    fomod_plan_next=ft.TextButton('Следующие назначения',disabled=True)
    fomod_plan_page=ft.Text('',size=12,color=D.MUTED)
    fomod_plan_pager=ft.Row([fomod_plan_prev,fomod_plan_page,fomod_plan_next],wrap=True,visible=False)
    fomod_confirm=D.confirmation_checkbox(label='Подтверждаю подготовку выбранных компонентов',value=False,disabled=True)
    fomod_prepare=ft.Button('Подготовить выбранные файлы FOMOD',disabled=True)
    fomod_use=ft.TextButton('Использовать staging для собственной установки',disabled=True)

    fomod_target_state={'report':None,'busy':False,'epoch':0,'page':0}
    fomod_target_scan=ft.Button('Проверить целевую папку',icon=ft.Icons.SEARCH)
    fomod_target_confirm=D.confirmation_checkbox(label='Подтверждаю показанные изменения целевой папки',disabled=True,value=False)
    fomod_target_info=ft.Text('Перед собственной установкой проверьте целевую папку и подтвердите изменения.',size=12,color=D.MUTED)
    fomod_target_details=ft.Column(spacing=3)
    fomod_target_prev=ft.TextButton('Предыдущие файлы',disabled=True)
    fomod_target_next=ft.TextButton('Следующие файлы',disabled=True)
    fomod_target_page=ft.Text('',size=12,color=D.MUTED)
    fomod_target_pager=ft.Row([fomod_target_prev,fomod_target_page,fomod_target_next],wrap=True,visible=False)

    def render_fomod_target_rows():
        report=fomod_target_state['report']
        if not report or not report.rows:return
        # Keep replacements first, while exposing every reviewed entry.
        ordered=sorted(report.rows,key=lambda x:(x.action!='replace',x.path.casefold(),x.path))
        start=fomod_target_state['page']*100
        end=min(start+100,len(ordered))
        labels={'add':'Добавить файл','same':'Совпадающий файл','replace':'Заменить существующий файл'}
        rows=[ft.Text(x.path+' · '+screen.text(labels[x.action]),size=12,selectable=True,
                      color=D.WARN if x.action=='replace' else D.MUTED) for x in ordered[start:end]]
        fomod_target_details.controls=[ft.Column(rows,height=min(260,max(50,len(rows)*34)),scroll=ft.ScrollMode.AUTO)]
        fomod_target_pager.visible=len(ordered)>100
        fomod_target_page.value='Файлы {}–{} из {}'.format(start+1,end,len(ordered))
        fomod_target_prev.disabled=start==0
        fomod_target_next.disabled=end==len(ordered)

    def move_fomod_target_page(delta):
        report=fomod_target_state['report']
        if not report or fomod_target_state['busy']:return
        fomod_target_state['page']=max(0,min((len(report.rows)-1)//100,fomod_target_state['page']+delta))
        render_fomod_target_rows();redraw()

    fomod_target_prev.on_click=lambda e:move_fomod_target_page(-1)
    fomod_target_next.on_click=lambda e:move_fomod_target_page(1)

    def clear_fomod_target(e=None):
        fomod_target_state['report']=None
        fomod_target_state['epoch']+=1
        fomod_target_confirm.value=False
        fomod_target_confirm.disabled=True
        fomod_target_details.controls=[]
        fomod_target_state['page']=0
        fomod_target_pager.visible=False
        fomod_target_prev.disabled=fomod_target_next.disabled=True
        fomod_target_info.value='Перед собственной установкой проверьте целевую папку и подтвердите изменения.'
        if e is not None:redraw()

    @archive_operation
    def scan_fomod_target(e=None):
        if fomod_blocked() or fomod_target_state['busy']:return
        clear_fomod_target()
        stage=(install_stage_custom.value or '').strip()
        target=(install_target.value or '').strip()
        if not stage or not target:return
        epoch=fomod_target_state['epoch']
        fomod_target_state['busy']=True
        with integrity_state['lock']:integrity_state['maintenance']=True
        for c in (fomod_target_scan,install_stage_custom,install_target):c.disabled=True
        fomod_target_info.value='Сравниваются контрольные суммы файлов целевой папки…'
        def work():
            try:
                source=Path(stage).expanduser()
                destination=Path(target).expanduser()
                inspect=fomod.inspect_target if source.name.casefold().startswith('.nexus-fomod-stage-') else inspect_direct_target
                return ('fomod_target',epoch,stage,target,inspect(source,destination))
            except Exception:return ('fomod_target',epoch,stage,target,None)
        background(work);redraw()

    def finish_fomod_target(epoch,stage,target,report):
        fomod_target_state['busy']=False
        with integrity_state['lock']:integrity_state['maintenance']=False
        for c in (fomod_target_scan,install_stage_custom,install_target):c.disabled=False
        if epoch!=fomod_target_state['epoch'] or stage!=(install_stage_custom.value or '').strip() or target!=(install_target.value or '').strip():
            clear_fomod_target();redraw();return
        fomod_target_state['report']=report
        if not report:
            fomod_target_info.value='Проверка целевой папки не пройдена. Файлы игры не изменены.'
            redraw();return
        counts={a:sum(x.action==a for x in report.rows) for a in ('add','same','replace')}
        fomod_target_info.value='Добавить: {} · совпадают: {} · заменить: {}'.format(counts['add'],counts['same'],counts['replace'])
        fomod_target_state['page']=0
        render_fomod_target_rows()
        fomod_target_confirm.disabled=False
        redraw()

    fomod_target_scan.on_click=scan_fomod_target
    install_stage_custom.on_change=install_target.on_change=clear_fomod_target

    def fomod_key():
        return ((fomod_path.value or '').strip().strip('"'),(fomod_recipe.value or '').strip().strip('"'))

    def fomod_invalidate_plan():
        prepared=fomod_state['prepared']
        if prepared and (install_stage_custom.value or '').strip()==str(prepared.stage):
            install_stage_custom.value=''
            clear_fomod_target()
        fomod_state.update(plan=None,prepared=None,ticket=None,plan_page=0)
        fomod_plan_pager.visible=False
        fomod_plan_prev.disabled=fomod_plan_next.disabled=True
        fomod_plan_page.value=''
        fomod_confirm.on_change=None
        fomod_prepare.on_click=lambda e:None
        fomod_confirm.value=False
        fomod_confirm.disabled=True
        fomod_prepare.disabled=True
        fomod_use.disabled=True
        fomod_details.controls=[]

    def clear_fomod_requirements():
        fomod_require_state.update(snapshot=None,report=None,key=None,environment=None)
        fomod_require_info.value='Проверка требований не разрешает установку неподдерживаемой конфигурации.'
        fomod_require_rows.controls=[]

    def clear_fomod(e=None):
        clear_fomod_requirements()
        fomod_state.update(source=None,selected=set(),page=0,key=None,environment=None)
        clear_fomod_target()
        fomod_state['epoch']+=1
        fomod_state['choice_revision']+=1
        fomod_invalidate_plan()
        fomod_title.value=fomod_step.value=''
        fomod_options.controls=[]
        fomod_previous.disabled=fomod_next.disabled=fomod_preview.disabled=True
        fomod_status.value='Выберите ранее проверенный архив из библиотеки.'
        fomod_status.color=D.MUTED
        if e is not None:redraw()

    def fomod_busy(value):
        fomod_state['busy']=value
        with integrity_state['lock']:integrity_state['maintenance']=value
        for c in (fomod_path,fomod_recipe,fomod_load,fomod_local_game,fomod_local_root,fomod_local_exe,fomod_local_target,fomod_physical,fomod_native):c.disabled=value
        if value:
            for c in (fomod_previous,fomod_next,fomod_preview,fomod_confirm,fomod_prepare,fomod_use):c.disabled=True
            for group in fomod_options.controls:
                for c in getattr(group,'controls',[]):
                    if isinstance(c,ft.Checkbox):c.disabled=True

    def fomod_blocked():
        return fomod_state['busy'] or profiles_busy() or app_update_state['busy'] or maintenance_state['busy']

    def fomod_environment():
        custom=tuple((field.value or '').strip().strip('"') for field in
            (fomod_local_game,fomod_local_root,fomod_local_exe,fomod_local_target))
        target=custom[3] if any(custom) else (game_folder.value or '').strip()
        return (target,active_profile_game(),profile_state['registry']['active'],custom,
                bool(fomod_physical.value),destination_mode.value or 'folder')

    def fomod_local_layout(environment):
        custom=environment[3]
        if not any(custom):return None
        if not all(custom):raise ValueError('Incomplete custom game layout')
        from nexus_tab_installer.integrations.game_adapters import explicit,resolve
        layout=explicit(*custom[:3])
        if resolve(layout.game,environment[0],layout) is None:raise ValueError('Invalid custom target')
        if environment[1] and environment[1]!=layout.game:raise ValueError('Profile game mismatch')
        return layout

    @archive_operation
    def scan_fomod_requirements(e=None):
        if fomod_blocked() or fomod_require_state['busy']:return
        key=fomod_key()
        if not key[0]:return
        clear_fomod_requirements()
        environment=fomod_environment()
        snapshot=manager_bridge.plugin_order if not environment[4] and plugin_current() else None
        context=manager_bridge.snapshot['context'] if snapshot is not None else None
        epoch=fomod_state['epoch']
        fomod_require_state['busy']=True
        with integrity_state['lock']:integrity_state['maintenance']=True
        fomod_require_scan.disabled=fomod_path.disabled=True
        for field in (fomod_local_game,fomod_local_root,fomod_local_exe,fomod_local_target,fomod_physical):field.disabled=True
        fomod_require_info.value='Читаются внешние требования ModuleConfig.xml…'
        def work():
            try:
                game=None
                if environment[0]:
                    try:game,_=manual_archive_game(Path(key[0]).expanduser().absolute())
                    except (OSError,ValueError,RuntimeError):pass
                    if environment[1] and game!=environment[1]:game=None
                    if context is not None and game and context['game']!=game:game=None
                layout=fomod_local_layout(environment)
                report=fomod_requirements.inspect_registered(key[0],integrity_store,snapshot,
                    staging_parent=PATHS['staging'],game=game,game_data=environment[0],layout=layout,
                    direct_files=environment[4] and environment[5]=='folder')
            except Exception:report=None
            return ('fomod_requirements',key,epoch,snapshot,context,report,environment)
        background(work);redraw()

    def finish_fomod_requirements(key,epoch,snapshot,context,report,environment):
        fomod_require_state['busy']=False
        with integrity_state['lock']:integrity_state['maintenance']=False
        fomod_require_scan.disabled=fomod_path.disabled=False
        for field in (fomod_local_game,fomod_local_root,fomod_local_exe,fomod_local_target,fomod_physical):field.disabled=False
        if key!=fomod_key() or epoch!=fomod_state['epoch'] or environment!=fomod_environment() or (snapshot is not None and (not plugin_current() or manager_bridge.plugin_order is not snapshot)):
            clear_fomod_requirements();redraw();return
        if report is None:
            fomod_require_info.value='Не удалось проверить требования FOMOD.'
            redraw();return
        evidence=integrity_store.status(Path(key[0]).expanduser().absolute())
        if (evidence.state!='verified' or evidence.sha256!=report.archive_sha256
                or evidence.baseline!=report.archive_sha256 or evidence.identity!=report.archive_identity):
            clear_fomod_requirements()
            fomod_require_info.value='Архив изменился после проверки требований. Повторите проверку.'
            redraw();return
        version=report.game_version
        if version is not None and not fomod_requirements.game_version.current(version,version.game,environment[0]):
            clear_fomod_requirements()
            fomod_require_info.value='Файл игры изменился после проверки требований. Повторите проверку.'
            redraw();return
        fomod_require_state.update(snapshot=snapshot,report=report,key=key,environment=environment)
        labels={'match':'Совпадает с наблюдением','mismatch':'Не совпадает с наблюдением','unknown':'Неизвестно','none':'Не объявлены'}
        fomod_require_info.value='Общие требования FOMOD: {}'.format(labels[report.module_result])
        lines=[ft.Text('Сравнение с последним снимком выбранного профиля; соответствие игры архива не подтверждается. Не является разрешением установки.',size=12,color=D.WARN)]
        if report.physical_files is not None:
            lines=[ft.Text('Проверены физические файлы выбранной папки. Наличие файла не означает, что плагин активен.',size=12,color=D.WARN),
                   ft.Text(str(report.physical_files.target),size=12,selectable=True)]
        elif environment[4]:
            lines=[ft.Text('Физическая проверка недоступна. Проверьте зарегистрированную игру, папку и режим назначения архивов.',size=12,color=D.WARN)]
        elif context:lines.append(ft.Text(context['game']+' · '+context.get('profile_name',context['profile']),size=12))
        else:lines.append(ft.Text('Нет снимка плагинов. Прочитайте порядок плагинов менеджера.',size=12))
        if version is not None:
            lines.append(ft.Text('Версия файла игры: {}'.format(version.display),size=12,weight=ft.FontWeight.W_600))
            lines.append(ft.Text(str(version.executable),size=12,selectable=True))
            if version.extender is not None:
                lines.append(ft.Text('Версия Script Extender: {}'.format(version.extender.display),size=12,weight=ft.FontWeight.W_600))
                lines.append(ft.Text(' · '.join(file.name for file in version.extender.files),size=12,selectable=True))
            elif any(row.kind in fomod_requirements.game_version.EXTENDER_TAGS for row in report.rows):
                lines.append(ft.Text('Версия Script Extender не подтверждена. Проверьте загрузчик и DLL для версии игры.',size=12,color=D.WARN))
            if version.layout is not None:
                lines.append(ft.Text('Версия прочитана из явно указанного EXE другой игры. Подлинность и правильность выбора файла не подтверждены.',size=12,color=D.WARN))
            else:lines.append(ft.Text('Версия прочитана из файла для настроенной папки Data. Подлинность и соответствие цели установки не подтверждены.',size=12,color=D.WARN))
        elif any(row.kind in ('gameDependency',)+fomod_requirements.game_version.EXTENDER_TAGS for row in report.rows):
            lines.append(ft.Text('Версия игры не определена. Проверьте зарегистрированную игру архива и папку Data в настройках.',size=12,color=D.WARN))
        condition_labels={'visibility':'Условие видимости шага','type':'Условие типа компонента','files':'Условие установки файлов'}
        for item in report.conditions[:30]:
            lines.append(ft.Text(condition_labels[item.kind]+' #'+str(item.ordinal)+' · '+item.operator+' · '+labels[item.result],
                                 size=12,weight=ft.FontWeight.W_600,selectable=True))
            if item.name:lines.append(ft.Text(item.name,size=12,selectable=True))
        for row in report.rows[:100]:
            scope='Общее требование' if row.scope=='module' else 'Условный предикат'
            if row.condition is not None:scope+=' #'+str(row.condition)
            lines.append(ft.Text(scope+' · '+row.kind+' · '+row.name+' '+row.expected+' · '+labels[row.result],size=12,selectable=True))
            if row.physical is not None:
                physical_labels={'present':'Физический файл существует','missing':'Физический файл отсутствует','unknown':'Физический файл не проверен'}
                lines.append(ft.Text(physical_labels[row.physical],size=11,color=D.MUTED))
        if len(report.rows)>100 or len(report.conditions)>30:lines.append(ft.Text('Отображается ограниченная выборка проблем.',size=12))
        fomod_require_rows.controls=[ft.Column(lines,height=min(260,max(50,len(lines)*34)),scroll=ft.ScrollMode.AUTO)]
        undo_history.note('fomod_requirements')
        redraw()
    fomod_require_scan.on_click=scan_fomod_requirements

    @archive_operation
    def load_fomod(e=None):
        if fomod_blocked():
            tell('Сначала завершите текущую загрузку и установку.')
            return
        clear_fomod()
        key=fomod_key()
        if not key[0]:return
        epoch=fomod_state['epoch']
        environment=fomod_environment()
        fomod_busy(True)
        fomod_status.value='Читается конфигурация ModuleConfig.xml и проверяется архив…'
        def work():
            try:
                layout=fomod_local_layout(environment)
                source=fomod.load_registered(key[0],integrity_store,staging_parent=PATHS['staging'],
                    game_data=environment[0],expected_game=environment[1],layout=layout,
                    direct_files=environment[4] and environment[5]=='folder')
                picks=fomod.from_recipe(source,fomod.read_recipe(key[1])).selected if key[1] else ()
                return ('fomod_loaded',key,epoch,source,picks,environment)
            except Exception:
                return ('fomod_loaded',key,epoch,None,(),environment)
        background(work);redraw()

    def finish_fomod_load(key,epoch,source,picks,environment):
        fomod_busy(False)
        if key!=fomod_key() or epoch!=fomod_state['epoch'] or environment!=fomod_environment():
            clear_fomod();redraw();return
        if source is None:
            fomod_status.value='Не удалось открыть FOMOD. Проверьте архив, доступность распаковщика RAR, сохранённый выбор и поддерживаемые условия XML.'
            fomod_status.color=D.WARN
            redraw();return
        fomod_state.update(source=source,selected=set(picks),page=0,key=key,environment=environment)
        fomod_title.value=source.config.title
        fomod_status.value='Конфигурация прочитана. Выберите компоненты; рекомендованные варианты не выбираются автоматически.'
        fomod_status.color=D.GOOD
        if source.config.module is not None and source.config.module.evaluate({},source.version,source.file_evidence) is not True:
            fomod_status.value='Общие требования FOMOD не подтверждены. Подготовка заблокирована.'
            fomod_status.color=D.WARN
        render_fomod_step()
        undo_history.note('fomod_open')

    def visible_fomod_steps():
        source=fomod_state['source']
        if not source:return (),None
        ev=fomod.evaluate(source.config,fomod_state['selected'],source.version,source.file_evidence)
        groups={}
        for title,group in ev.groups:
            index=int(group.id.split(':')[0])
            groups.setdefault(index,(title,[]))[1].append(group)
        return tuple(groups.values()),ev

    def change_fomod_choice(group,option,value,revision,box):
        if (fomod_state['busy'] or revision!=fomod_state['choice_revision'] or box.disabled
                or fomod_state['key']!=fomod_key()):return
        selected=fomod_state['selected']
        if option.kind in ('Required','NotUsable') or group.kind=='SelectAll':return
        if value:
            if group.kind in ('SelectExactlyOne','SelectAtMostOne'):
                selected.difference_update(o.id for o in group.options)
            selected.add(option.id)
        else:selected.discard(option.id)
        # Later choices may depend on previous flags. Reconfirm them.
        index=int(group.id.split(':')[0])
        selected.difference_update(x for x in tuple(selected) if int(x.split(':')[0])>index)
        fomod_invalidate_plan()
        render_fomod_step()

    def render_fomod_step():
        source=fomod_state['source']
        if not source:return
        pages,ev=visible_fomod_steps()
        index=min(fomod_state['page'],max(0,len(pages)-1))
        fomod_state['page']=index
        selected=set(ev.selected)
        busy=fomod_state['busy']
        fomod_state['choice_revision']+=1
        revision=fomod_state['choice_revision']
        fomod_options.controls=[]
        fomod_previous.disabled=busy or index==0
        fomod_next.disabled=busy or index+1>=len(pages)
        fomod_preview.disabled=busy
        if not pages:
            fomod_step.value='Нет доступных шагов выбора.'
            redraw();return
        title,groups=pages[index]
        fomod_step.value='Шаг {} из {}: {}'.format(index+1,len(pages),title)
        kinds={'SelectExactlyOne':'Ровно один вариант','SelectAtMostOne':'Не более одного варианта',
            'SelectAtLeastOne':'Не менее одного варианта','SelectAll':'Все варианты','SelectAny':'Любое количество вариантов'}
        types={'Required':'Обязательный','Recommended':'Рекомендованный','Optional':'Дополнительный','NotUsable':'Недоступный'}
        for group in groups:
            controls=[ft.Text(group.name,weight=ft.FontWeight.BOLD),ft.Text(kinds[group.kind],size=11,color=D.MUTED)]
            required=any(o.kind=='Required' for o in group.options)
            for option in group.options:
                box=ft.Checkbox(label=option.name,value=option.id in selected,
                    disabled=busy or group.kind=='SelectAll' or option.kind in ('Required','NotUsable') or
                        (required and group.kind in ('SelectExactlyOne','SelectAtMostOne')),
                    on_change=lambda e,g=group,o=option,rev=revision:change_fomod_choice(g,o,bool(e.control.value),rev,e.control))
                controls.extend([box,ft.Text(types[option.kind],size=11,color=D.MUTED)])
                if option.description:controls.append(ft.Text(option.description,size=11,selectable=True))
            fomod_options.controls.append(ft.Column(controls,spacing=2))
        redraw()

    def move_fomod_page(delta):
        if fomod_state['busy']:return
        fomod_state['page']=max(0,fomod_state['page']+delta)
        render_fomod_step()

    @archive_operation
    def preview_fomod(e=None):
        if fomod_blocked() or not fomod_state['source'] or fomod_state['key']!=fomod_key():return
        fomod_invalidate_plan()
        try:report=fomod.plan(fomod_state['source'],fomod_state['selected'])
        except Exception:
            fomod_status.value='Не удалось построить безопасный план FOMOD.'
            fomod_status.color=D.WARN;redraw();return
        fomod_state['plan']=report
        fomod_confirm.disabled=not report.ready
        fomod_confirm.on_change=lambda e:confirm_fomod(report)
        render_fomod_plan()
        undo_history.note('fomod_preview',failed=not report.ready)
        redraw()

    def render_fomod_plan():
        report=fomod_state['plan']
        if report is None:return
        errors={'unknown_flag':'Не определён флаг условия.',
            'external_dependency':'Внешнее условие FOMOD не подтверждено для цели установки.',
            'dependency_overlap':'План изменяет собственную файловую зависимость. Используйте установщик менеджера модов.',
            'module_dependency':'Общие требования FOMOD не подтверждены. Подготовка заблокирована.',
            'group_selection':'Не соблюдены ограничения выбора группы.',
            'unusable_selection':'Выбран недоступный компонент.',
            'conflicting_flags':'Выбранные компоненты задают противоречивые флаги.',
            'hidden_selection':'Выбран компонент скрытого шага.',
            'missing_source':'Файл или папка из конфигурации отсутствует.',
            'unsupported_destination':'Неподдерживаемое назначение или исполняемый установщик.',
            'case_collision':'Конфликт регистра путей назначения.',
            'equal_priority_collision':'Разные файлы имеют одинаковый максимальный приоритет назначения.',
            'path_collision':'Конфликт файла и каталога назначения.',
            'empty_plan':'Нет файлов для выбранных компонентов.',
            'size_limit':'Превышен лимит объёма подготовки.'}
        fomod_status.value='План FOMOD готов к подтверждению.' if report.ready else 'План FOMOD заблокирован.'
        fomod_status.color=D.GOOD if report.ready else D.WARN
        rows=[ft.Text('Компонентов: {} · файлов: {} · размер: {} · пересечений: {}'.format(
            len(report.selected),len(report.rows),size_text(report.bytes),sum(r.alternatives>0 for r in report.rows)),size=12)]
        if report.source.version is not None:
            rows.append(ft.Text('План привязан к версии игры: {}'.format(report.source.version.display),size=12,weight=ft.FontWeight.W_600))
            rows.append(ft.Text(str(report.source.version.data),size=12,selectable=True))
            if report.source.version.extender is not None:
                rows.append(ft.Text('Версия Script Extender: {}'.format(report.source.version.extender.display),size=12,weight=ft.FontWeight.W_600))
        if report.source.file_evidence is not None:
            rows.append(ft.Text('План привязан к физическим файлам: {}'.format(len(report.source.file_evidence.files)),size=12,weight=ft.FontWeight.W_600))
            rows.append(ft.Text(str(report.source.file_evidence.target),size=12,selectable=True))
        for error in report.errors:rows.append(ft.Text(errors[error],size=12,color=D.WARN))
        start=fomod_state['plan_page']*100
        end=min(start+100,len(report.rows))
        for r in report.rows[start:end]:
            rows.append(ft.Text('{} → {} · {}'.format(r.source,r.destination,size_text(r.size)),size=11,selectable=True))
            if r.alternatives:rows.append(ft.Text('Выбран приоритет {} · других вариантов: {}'.format(r.priority,r.alternatives),size=11,color=D.WARN))
        fomod_details.controls=[ft.Column(rows,height=min(300,max(50,len(rows)*34)),scroll=ft.ScrollMode.AUTO)]
        fomod_plan_pager.visible=len(report.rows)>100
        fomod_plan_page.value='Файлы {}–{} из {}'.format(start+1,end,len(report.rows)) if report.rows else ''
        fomod_plan_prev.disabled=start==0
        fomod_plan_next.disabled=end==len(report.rows)

    def move_fomod_plan_page(delta):
        report=fomod_state['plan']
        if not report or fomod_state['busy'] or not report.rows:return
        fomod_state['plan_page']=max(0,min((len(report.rows)-1)//100,fomod_state['plan_page']+delta))
        render_fomod_plan();redraw()

    fomod_plan_prev.on_click=lambda e:move_fomod_plan_page(-1)
    fomod_plan_next.on_click=lambda e:move_fomod_plan_page(1)

    def confirm_fomod(reviewed):
        report=fomod_state['plan']
        if reviewed is not report:return
        ready=bool(report and report.ready and fomod_confirm.value and not fomod_confirm.disabled
                   and not fomod_state['busy'] and fomod_state['key']==fomod_key())
        ticket=object() if ready else None
        fomod_state['ticket']=ticket
        fomod_prepare.disabled=not ready
        fomod_prepare.on_click=lambda e:prepare_fomod(ticket,reviewed)
        redraw()

    @archive_operation
    def prepare_fomod(ticket,reviewed):
        if fomod_blocked():return
        report=fomod_state['plan']
        if not (ticket is not None and ticket is fomod_state['ticket'] and reviewed is report
                and report and report.ready and fomod_confirm.value and fomod_state['key']==fomod_key()):return
        epoch=fomod_state['epoch']
        fomod_confirm.value=False
        fomod_state.update(plan=None,ticket=None,plan_page=0)
        fomod_plan_pager.visible=False
        fomod_plan_prev.disabled=fomod_plan_next.disabled=True
        fomod_plan_page.value=''
        fomod_busy(True)
        fomod_status.value='Подготавливаются выбранные файлы FOMOD…'
        def work():
            try:return ('fomod_prepared',epoch,fomod.prepare(report,PATHS['staging'],confirmed=True))
            except Exception:return ('fomod_prepared',epoch,None)
        background(work);redraw()

    def finish_fomod_prepare(epoch,prepared):
        fomod_busy(False)
        if epoch!=fomod_state['epoch']:
            clear_fomod();redraw();return
        fomod_state['prepared']=prepared
        render_fomod_step()
        if prepared:
            fomod_status.value='Подготовлено файлов FOMOD: {}. Игра не изменена.'.format(prepared.files)
            fomod_status.color=D.GOOD
            fomod_details.controls=[ft.Text('Проверенный staging: {}'.format(prepared.stage),size=12,selectable=True),
                ft.Text('Сохранённый выбор FOMOD: {}'.format(prepared.receipt),size=12,selectable=True)]
            fomod_use.disabled=False
        else:
            fomod_status.value='Подготовка FOMOD остановлена. Проверьте архив и staging; незавершённые данные сохранены.'
            fomod_status.color=D.WARN
        undo_history.note('fomod_prepare',failed=not prepared)
        redraw()

    def use_fomod_stage(e=None):
        prepared=fomod_state['prepared']
        if not prepared or fomod_blocked() or fomod_state['key']!=fomod_key():return
        clear_fomod_target()
        install_stage_custom.value=str(prepared.stage)
        source=fomod_state['source']
        if source is not None and source.version is not None:install_target.value=str(source.version.data)
        elif source is not None and source.file_evidence is not None:install_target.value=str(source.file_evidence.target)
        tell('Staging выбран. Укажите целевую папку и отдельно запустите собственную установку.')
        redraw()

    def continue_fomod_native(e=None):
        # Reuse the native manager's installer, not an unchecked direct stage.
        if (fomod_blocked() or fomod_require_state['busy'] or manager_bridge.busy()
                or workflow['running'] or jobs.busy() or history_travel.active
                or archive_check_state['busy'] or integrity_busy()):
            tell('Сначала завершите текущую загрузку и установку.')
            return
        raw=fomod_key()[0]
        if not raw:
            tell('Выберите архив из библиотеки.')
            return
        try:
            path=Path(raw).expanduser().absolute()
            game=fomod.registered_game(path)
            evidence=integrity_store.status(path)
            context=archive_preview_context()
            expected=vortex_link.game_id(game) if game and native_manager.value=='vortex' else game
            profile_game=active_profile_game()
            if not (game and context and (not profile_game or profile_game==game) and
                    context[1]['game'].casefold()==expected.casefold()):
                tell('Выберите менеджер и обновите список модов профиля игры этого архива.')
                return
            if evidence.state!='verified' or evidence.sha256!=evidence.baseline:
                tell('Сначала проверьте архив.')
                return
            refresh_native_archives(preferred=path)
            if native_archive_paths.get(native_archive.value)!=path:
                tell('Выберите архив из библиотеки.')
                return
        except (OSError,ValueError,TypeError,RuntimeError):
            tell('Выберите архив из библиотеки.')
            return
        # Merely select, navigate, and preview. No install request or consent.
        fomod_physical.value=False
        clear_fomod()
        settings_focus['value']='native-install'
        change_tab('settings')
        preview_native_archive()

    fomod_native.on_click=continue_fomod_native
    fomod_path.on_change=fomod_recipe.on_change=clear_fomod
    for field in (fomod_local_game,fomod_local_root,fomod_local_exe,fomod_local_target):field.on_change=clear_fomod
    fomod_physical.on_change=clear_fomod
    fomod_load.on_click=load_fomod
    fomod_previous.on_click=lambda e:move_fomod_page(-1)
    fomod_next.on_click=lambda e:move_fomod_page(1)
    fomod_preview.on_click=preview_fomod
    fomod_prepare.on_click=lambda e:None
    fomod_use.on_click=use_fomod_stage

    def manual_install_controls(*, recovery=False,native_install=False):
        connection_controls = [
            ft.Text('Управление установленными модами', weight=ft.FontWeight.BOLD, size=17),
            ft.Text('Подключение MO2 / Vortex через плагин (Beta)', weight=ft.FontWeight.BOLD),
            ft.Row([native_manager,native_connection,native_setup_toggle],wrap=True),
            native_setup_panel,
            ft.Row([ft.Button('Обновить установленные моды',on_click=lambda e:native_request('list')),ft.TextButton('Открыть менеджер',on_click=native_open)],wrap=True),
            native_status,
            native_context,native_binding_panel,
            ft.Row([native_search,native_mod],wrap=True),
            ft.TextButton('Проверить конфликты и зависимости',icon=ft.Icons.SEARCH,on_click=lambda e:native_request('analyze')),
            native_analysis,
        ]
        diagnostic_controls = [
            ft.Text('Диагностика фактических файлов менеджера',weight=ft.FontWeight.BOLD),
            ft.Text('Требуется обновлённый коннектор MO2 0.1.5 / Vortex 0.1.6. Закройте игру. Наблюдение ограничено выбранным модом; не запускает установку или Deploy.',size=12,color=D.MUTED),
            ft.Button('Проверить содержимое файлов мода',icon=ft.Icons.SEARCH,on_click=lambda e:native_request('file_audit')),
            physical_info,physical_filter,physical_details,physical_export,
            ft.Divider(color=D.BORDER),
            order_panel,
            ft.Text('Порядок ESP/ESM/ESL',weight=ft.FontWeight.BOLD),
            ft.Text('Наблюдение и моделирование, без записи порядка плагинов. Требуются MO2 0.1.6 / Vortex 0.1.7.',size=12,color=D.MUTED),
            ft.Button('Прочитать порядок плагинов',on_click=lambda e:native_request('plugin_order')),
            plugin_info,plugin_rows,plugin_issues,ft.Row([plugin_source,plugin_target],wrap=True),
            plugin_preview_button,plugin_preview,
            ft.Text('Граф обязательных зависимостей',weight=ft.FontWeight.BOLD),
            ft.Text('MO2: master плагинов; Vortex 0.1.8: точные Requires. Только чтение и предварительный анализ.',size=12,color=D.MUTED),
            ft.Button('Прочитать граф зависимостей',on_click=lambda e:native_request('plugin_order' if native_manager.value=='mo2' else 'dependency_graph')),
            dependency_info,dependency_rows,dependency_node,dependency_preview,dependency_details,
            ft.Divider(color=D.BORDER),
        ]
        manager_actions = [
            ft.Row([ft.Button('Включить мод',on_click=lambda e:native_request('enable')),ft.Button('Отключить мод',on_click=lambda e:native_request('disable')),ft.Button('Удалить мод через менеджер',color=D.BAD,on_click=lambda e:native_request('remove'))],wrap=True),
            ft.Row([native_archive,ft.TextButton('Проверить и просмотреть архив',on_click=preview_native_archive),ft.Button('Установить через менеджер',on_click=lambda e:native_request('install')),native_deploy],wrap=True),
            native_preview_panel,
            ft.TextButton('Выбрать архивы для массовой установки',on_click=toggle_native_install_queue),native_queue_panel,
            ft.Row([ft.TextButton('Выбрать несколько модов для активации',on_click=toggle_native_batch),ft.TextButton('Выбрать несколько модов для отключения',on_click=lambda e:toggle_native_batch(e,desired=False)),ft.TextButton('Выбрать несколько модов для удаления',on_click=lambda e:toggle_native_batch(e,desired=None))],wrap=True),native_batch_panel,
            ft.Text('Перед удалением отключите мод и проверьте зависимости. Удаление затрагивает все профили игры.',size=12,color=D.WARN),
            ft.Divider(color=D.BORDER),
        ]
        legacy_controls = [
            ft.Text('MO2: меняется только выбранный профиль при закрытом менеджере. Архивы и папки модов сохраняются. Проверяйте зависимости перед отключением.', color=D.WARN, size=12),
            ft.Row([ft.Button('Прочитать моды MO2', on_click=refresh_profile_mods),
                    ft.TextButton('Открыть MO2', on_click=open_mo2), ft.TextButton('Открыть Vortex', on_click=open_vortex)], wrap=True),
            mo2_mod_select,
            mo2_confirm,
            ft.Row([ft.Button('Отключить мод MO2', on_click=lambda e: change_profile_mod(False)),
                    ft.Button('Включить мод MO2', on_click=lambda e: change_profile_mod(True))], wrap=True),
            mo2_mod_status,
            ft.Text('Без плагина используйте сам менеджер для удаления. Не удаляйте папки вручную.', color=D.MUTED, size=12),
            ft.Text('Установка простого мода напрямую в MO2', weight=ft.FontWeight.BOLD),
            ft.Text('Закройте MO2. Для FOMOD и сложных установщиков используйте сам MO2. Из staging будут скопированы файлы в отдельный мод и активированы в выбранном профиле.', size=12),
            install_stage, mo2_name,manual_mo2_game,
            ft.Text('Код игры нужен только для внешних файлов без записи Nexus. Для архива из библиотеки используется сохранённая игра.',size=D.CAPTION_SIZE,color=D.MUTED),
            ft.Row([ft.Button('Распаковать архив и включить в MO2', on_click=install_archive_into_mo2),
                    ft.Button('Установить подготовленную папку в MO2', on_click=install_into_mo2)], wrap=True),
            ft.Divider(color=D.BORDER),
        ]
        managed_controls = [
            ft.Text('Собственная управляемая установка (экспериментально)', weight=ft.FontWeight.BOLD),
            ft.Text('Для папок, которыми НЕ управляют MO2/Vortex. Перед установкой создаются резервные копии, удаление восстанавливает их. Изменённые файлы не удаляются.', size=12),
            ft.Text('Мастер выбора компонентов FOMOD',weight=ft.FontWeight.BOLD),
            ft.Text('Стандартный XML-FOMOD из проверенного ZIP, 7z или RAR. Для сжатого RAR нужен совместимый распаковщик. Неподдерживаемые условия блокируют подготовку; изображения и скрипты не запускаются.',size=12,color=D.MUTED),
            input_interactions.path_row(fomod_path,('zip','7z','rar'),'Выбрать архив FOMOD'),input_interactions.path_row(fomod_recipe,('json',),'Выбрать рецепт FOMOD JSON'),fomod_native,
            ft.Text('Для другой игры с требованиями к версии укажите код Nexus, корень, относительный EXE и абсолютную папку назначения. Без этих полей используется встроенный адаптер. Обычным архивам адаптер не нужен.',size=12,color=D.MUTED),
            fomod_local_game,fomod_local_root,fomod_local_exe,fomod_local_target,
            fomod_physical,
            ft.Text('Физический режим проверяет только отсутствие обычных файлов. Активность плагинов и виртуальные папки проверяет менеджер модов.',size=12,color=D.MUTED),
            fomod_require_scan,fomod_require_info,fomod_require_rows,fomod_load,fomod_status,fomod_title,fomod_step,fomod_options,
            ft.Row([fomod_previous,fomod_next,fomod_preview],wrap=True),
            fomod_details,fomod_plan_pager,fomod_confirm,fomod_prepare,fomod_use,
            ft.Divider(color=D.BORDER),
            install_stage_custom, install_target,
            fomod_target_scan,fomod_target_info,fomod_target_details,fomod_target_pager,fomod_target_confirm,
            ft.Button('Установить с резервными копиями', on_click=managed_install),
        ]
        audit_controls=[
            ft.Text('Отчёт сравнивает сохранённые версии файлов, не изменяя игру. Экспорт содержит относительные имена файлов.',size=12,color=D.MUTED),
            audit_scan,audit_info,audit_only_changes,audit_details,audit_export,
        ]
        pending_controls=[
            ft.Text('Только собственные установки с сохранённым планом. Закройте игру и другие установщики. ZIP должен иметь проверенный эталон в библиотеке.',size=12,color=D.WARN),
            ft.Text('Подготовка ZIP создаёт отдельную папку staging. Файлы игры изменяются только после подтверждения.',size=12,color=D.MUTED),
            pending_install_mode,pending_install_source,pending_install_prefix,
            pending_install_scan,pending_install_info,pending_install_rows,pending_install_confirm,pending_install_apply,
        ]
        recovery_controls=[
            ft.Button('Обновить список моих установок', on_click=refresh_managed_requested),
            managed_list,install_id_field,
            rollback_mode,rollback_scan,rollback_info,rollback_details,
            rollback_confirm,
            ft.Row(list(rollback_buttons.values()),wrap=True),
            section('Диагностика фактической установки',audit_controls,opened=False,refresh=redraw,icon=ft.Icons.SEARCH),
            section('Восстановление прерванной установки',pending_controls,opened=False,refresh=redraw,icon=ft.Icons.RESTORE),
        ]
        own_recovery=section('Мои установки и откат',recovery_controls,opened=recovery,refresh=redraw,
            icon=ft.Icons.RESTORE,hint='Собственные установки, резервные копии и откат')
        return [
            *([own_recovery] if recovery else []),
            section('Подключение и список модов',connection_controls,opened=not recovery,refresh=redraw,
                    icon=ft.Icons.EXTENSION,hint='Выбор менеджера, профиля и установленного мода'),
            section('Диагностика и порядок загрузки',diagnostic_controls,opened=False,refresh=redraw,
                    icon=ft.Icons.SEARCH,hint='Проверки файлов, зависимостей и порядка без автоматической установки'),
            section('Действия с модами менеджера',manager_actions,opened=native_install,refresh=redraw,
                    icon=ft.Icons.BUILD_OUTLINED,hint='Включение, отключение, установка и удаление'),
            section('MO2 без коннектора',legacy_controls,opened=False,refresh=redraw,
                    icon=ft.Icons.FOLDER_OPEN,hint='Работа с профилем при закрытом MO2'),
            section('Прямая установка',managed_controls,opened=False,refresh=redraw,
                    icon=ft.Icons.BUILD_OUTLINED,hint='Установка из распакованной папки и FOMOD'),
            *([own_recovery] if not recovery else []),
            managed_status,
        ]

    location_select = D.dropdown(label='Расположение файлов', options=[], width=520, dense=True)
    location_info = ft.Text('', size=12, selectable=True, color=D.MUTED)
    location_rows = []
    storage_state={'busy':False,'report':None}
    storage_info=ft.Text('Нажмите «Оценить занятое место», чтобы проверить данные приложения.',size=12,color=D.MUTED)
    storage_rows=ft.Column(spacing=5)
    storage_volumes=ft.Column(spacing=5)
    storage_button=ft.Button('Оценить занятое место',icon=ft.Icons.STORAGE)
    storage_labels={
        'archives':'Скачанные архивы','library':'Библиотека и ручной импорт','queue':'Очередь и незавершённые файлы',
        'staging':'Временная распаковка','undo':'Временные действия сессии','backups':'Резервные копии установок',
        'logs':'Журнал и отчёты','history':'История загрузок','packs':'Списки модов',
        'config':'Сохранённые настройки','bridge':'Плагины менеджеров модов','nxm':'Входящие ссылки NXM',
        'quarantine':'Карантин временных данных','other':'Другие данные приложения'}

    def scan_storage_click(e=None):
        if storage_state['busy']:
            return
        storage_state.update(busy=True,report=None)
        storage_button.disabled=True
        storage_info.value='Подсчитывается занятое место…'
        storage_info.color=D.WARN
        storage_rows.controls=[]
        storage_volumes.controls=[]
        roots=tuple(path for _,path,exists in location_rows if exists)
        trace.emit('ui.action',step='storage_scan',status='pending')
        def work():
            try:
                return ('storage_scanned',scan_storage(STATE_DIR,roots))
            except Exception:
                return ('storage_scanned',None)
        background(work)
        redraw()
    storage_button.on_click=scan_storage_click

    def show_storage_report(report):
        storage_state.update(busy=False,report=report)
        storage_button.disabled=False
        trace.emit('ui.action',step='storage_scan',status='ok' if report else 'failed')
        if report is None:
            storage_info.value='Не удалось оценить занятое место.'
            storage_info.color=D.BAD
        else:
            storage_info.value='Данные приложения: {} · файлов: {}'.format(size_text(report.size),report.files)
            storage_info.color=D.WARN if report.partial else D.GOOD
            storage_rows.controls=[ft.Text('Размеры логические, без учёта сжатия и выделенных кластеров. Повторные жёсткие ссылки учитываются один раз.',size=12,color=D.MUTED)]
            if report.partial:
                storage_rows.controls.append(ft.Text('Подсчёт неполный: достигнут лимит или часть путей недоступна.',size=12,color=D.WARN))
            for row in report.rows:
                if not row.present and not row.partial:
                    continue
                def reveal(e,path=row.path):
                    open_folder(path)
                storage_rows.controls.append(ft.Row([
                    ft.Column([ft.Text(storage_labels[row.key],size=13),ft.ProgressBar(value=row.size/max(1,report.size),color=D.ACCENT,bgcolor=D.BORDER)],expand=True,spacing=3),
                    ft.Text(('≥ ' if row.partial else '')+size_text(row.size),size=12),
                    ft.IconButton(ft.Icons.FOLDER_OPEN,tooltip='Открыть расположение',on_click=reveal,disabled=not row.present)],spacing=8))
            storage_volumes.controls=[ft.Text('Диски приложения и известных расположений',weight=ft.FontWeight.BOLD)]
            for volume in report.volumes:
                storage_volumes.controls.append(ft.Column([
                    ft.Text(volume.path,size=12,selectable=True),
                    ft.ProgressBar(value=max(0,min(1,(volume.total-volume.free)/max(1,volume.total))),color=D.ACCENT if volume.free>volume.total*0.1 else D.WARN,bgcolor=D.BORDER),
                    ft.Text('Свободно {} из {}'.format(size_text(volume.free),size_text(volume.total)),size=12)],spacing=3))
        undo_history.note('storage_scan',failed=report is None)
        redraw()

    cleanup_state={'busy':False,'report':None}
    cleanup_checks=[]
    cleanup_status=ft.Text('Выберите только ненужные архивы. Исходные моды в менеджерах не затрагиваются.',size=12,color=D.MUTED)
    cleanup_plan=ft.Text('',size=12,color=D.WARN)
    cleanup_scan=ft.Button('Найти архивы для очистки',icon=ft.Icons.SEARCH)
    cleanup_list=ft.Column(spacing=4)
    cleanup_confirm=D.confirmation_checkbox(label='Подтверждаю удаление выбранных архивов после закрытия приложения',value=False,visible=False)
    cleanup_apply=ft.Button('Переместить выбранные архивы',color=D.BAD,disabled=True,visible=False)

    def cleanup_blocked(replay=False,scan=False):
        return (workflow['running'] or jobs.busy() or bool(installing_jobs) or
                bool(len(free_queue)) or PATHS['unfinished'].exists() or
                manager_bridge.busy() or undo_history.pending_move is not None or
                (archive_check_state['busy'] or integrity_busy()) or (not scan and updates_state['checking']) or
                (not replay and history_travel.active))

    def selected_cleanup():
        return [candidate for candidate,check in cleanup_checks if check.value]

    def cleanup_selection(e=None, reset=True):
        if reset:
            cleanup_confirm.value=False
        selected=selected_cleanup()
        remaining=max(0,session_trash.limit-len(session_trash.records))
        cleanup_plan.value='Выбрано архивов: {} · логический размер: {} · доступно операций: {}'.format(
            len(selected),size_text(sum(c.size for c in selected)),remaining)
        cleanup_confirm.visible=cleanup_apply.visible=bool(cleanup_checks)
        cleanup_apply.disabled=not (selected and len(selected)<=remaining and cleanup_confirm.value)
        redraw()

    @archive_operation
    def scan_cleanup_click(e=None):
        if cleanup_state['busy'] or integrity_state['maintenance']:
            return
        cleanup_state.update(busy=True,report=None)
        cleanup_scan.disabled=True
        cleanup_checks.clear()
        cleanup_list.controls=[]
        cleanup_plan.value=''
        cleanup_confirm.value=False
        cleanup_confirm.visible=cleanup_apply.visible=False
        cleanup_apply.disabled=True
        cleanup_status.value='Поиск архивов для очистки…'
        def work():
            try:
                return ('cleanup_scanned',scan_cleanup(PATHS['sessions']))
            except Exception:
                return ('cleanup_scanned',None)
        background(work)
        redraw()

    def show_cleanup_report(report):
        cleanup_state.update(busy=False,report=report)
        cleanup_scan.disabled=False
        cleanup_checks.clear()
        cleanup_list.controls=[]
        if report is None:
            cleanup_status.value='Не удалось найти архивы для очистки.'
        else:
            cleanup_status.value=('Список неполный: показаны доступные архивы в пределах лимита.' if report.partial else
                'Доступные архивы отсортированы по размеру.' if report.candidates else 'Подходящие архивы не найдены.')
            for candidate in report.candidates:
                label=str(candidate.path.relative_to(PATHS['sessions']))+' · '+size_text(candidate.size)
                check=ft.Checkbox(label=label,value=False,on_change=cleanup_selection)
                cleanup_checks.append((candidate,check))
            if cleanup_checks:
                cleanup_list.controls=[ft.Column([check for _,check in cleanup_checks],
                    height=min(250,max(40,len(cleanup_checks)*42)),scroll=ft.ScrollMode.AUTO,spacing=2)]
        cleanup_selection()

    @archive_operation
    def apply_cleanup(e=None):
        if cleanup_blocked() or cleanup_state['busy'] or storage_state['busy']:
            tell('Очистка недоступна, пока выполняются операции или сохранена незавершённая очередь.')
            return
        selected=selected_cleanup()
        if (not selected or not cleanup_confirm.value or
                len(selected)>session_trash.limit-len(session_trash.records)):
            return
        moved=0
        failed=False
        try:
            # Check every selected path before moving any file.
            for candidate in selected:
                validate_candidate(PATHS['sessions'],candidate)
            for candidate in selected:
                if cleanup_blocked():
                    raise OSError('Cleanup blocked')
                remove_archive_for_history(candidate.path,candidate)
                moved+=1
        except (OSError,ValueError):
            failed=True
        cleanup_state['report']=None
        cleanup_checks.clear()
        cleanup_list.controls=[]
        cleanup_selection()
        cleanup_status.value=('Очистка остановлена. Перемещено архивов: {}. Обновите список.'.format(moved) if failed else
            'Перемещено архивов: {}. Отмена доступна в истории текущей сессии.'.format(moved))
        cleanup_status.color=D.WARN if failed else D.GOOD
        trace.emit('ui.action',step='storage_cleanup',status='failed' if failed else 'ok')
        if failed:
            undo_history.note('storage_cleanup_failed',failed=True)
        refresh_library()
        refresh_present()
        if moved:
            scan_storage_click()
        redraw()

    cleanup_scan.on_click=scan_cleanup_click
    cleanup_confirm.on_change=lambda e:cleanup_selection(reset=False)
    cleanup_apply.on_click=apply_cleanup
    cleanup_panel=ft.Column([
        ft.Text('Выборочная очистка архивов',weight=ft.FontWeight.BOLD,size=16),
        ft.Text('Только зарегистрированные ZIP, 7z и RAR в библиотеке приложения. Файлы с жёсткими ссылками пропускаются.',size=12,color=D.MUTED),
        ft.Text('Место освобождается только после обычного закрытия приложения. Размер логический, не фактический. Отмена ограничена историей сессии; при аварии доступно восстановление.',size=12,color=D.WARN),
        cleanup_scan,cleanup_status,cleanup_list,cleanup_plan,cleanup_confirm,cleanup_apply],spacing=6)

    duplicate_state={'report':None,'busy':False,'plan':None}
    duplicate_checks=[]
    duplicate_scan=ft.Button('Найти дубликаты по SHA-256',icon=ft.Icons.SEARCH)
    duplicate_status=ft.Text('Поиск читает содержимое архивов, не меняя файлы и журнал целостности.',size=12,color=D.MUTED)
    duplicate_rows=ft.Column(spacing=4)
    duplicate_plan=ft.Text('',size=12,color=D.WARN)
    duplicate_confirm=D.confirmation_checkbox(label='Подтверждаю перемещение выбранных одинаковых копий',value=False,visible=False)
    duplicate_apply=ft.Button('Переместить выбранные дубликаты',disabled=True,visible=False,color=D.BAD)

    def duplicate_selection(e=None,reset=True):
        if reset:duplicate_confirm.value=False
        selected=[m.path for m,c in duplicate_checks if c.value]
        remaining=max(0,session_trash.limit-len(session_trash.records))
        try:
            plan=duplicates.choices_for(duplicate_state['report'],selected) if selected else ()
            allowed=bool(plan and len(plan)<=remaining and duplicates.validation_bytes(plan)<=duplicates.MAX_BYTES)
        except (ValueError,TypeError,AttributeError):allowed=False
        duplicate_plan.value='Выбрано копий: {} · потенциальная экономия: {}.'.format(len(selected),
            size_text(sum(m.size for m,c in duplicate_checks if c.value)))
        if selected and not allowed:
            duplicate_plan.value+=' '+'Превышен лимит проверки или доступных операций отмены.'
        duplicate_confirm.visible=duplicate_apply.visible=bool(duplicate_checks)
        duplicate_apply.disabled=not (allowed and duplicate_confirm.value and not duplicate_state['busy'])
        redraw()

    def duplicate_busy(value):
        duplicate_state['busy']=value
        with integrity_state['lock']:integrity_state['maintenance']=value
        duplicate_scan.disabled=value
        duplicate_confirm.disabled=value
        for _,check in duplicate_checks:check.disabled=value
        if value:duplicate_apply.disabled=True

    @archive_operation
    def scan_duplicate_click(e=None):
        if cleanup_blocked(scan=True) or cleanup_state['busy'] or recovery_state['busy'] or rollback_state['busy'] or app_update_state['busy']:
            tell('Очистка недоступна, пока выполняются операции или сохранена незавершённая очередь.')
            return
        duplicate_state.update(report=None,plan=None)
        duplicate_checks.clear()
        duplicate_rows.controls=[]
        duplicate_confirm.value=False
        duplicate_confirm.visible=duplicate_apply.visible=False
        duplicate_plan.value=''
        duplicate_busy(True)
        duplicate_status.value='Вычисляются SHA-256 для архивов одинакового размера…'
        def work():
            try:return ('duplicate_scanned',duplicates.scan_duplicates(PATHS['sessions']))
            except Exception:return ('duplicate_scanned',None)
        background(work)
        redraw()

    def show_duplicate_report(report):
        duplicate_busy(False)
        duplicate_state.update(report=report,plan=None)
        duplicate_checks.clear();duplicate_rows.controls=[]
        if report is None:duplicate_status.value='Не удалось проверить дубликаты.'
        else:
            duplicate_status.value='Групп совпадающих архивов: {} · прочитано: {} · потенциальная экономия: {}.'.format(
                len(report.groups),size_text(report.bytes_read),size_text(report.potential))
            if report.partial:duplicate_status.value+=' '+'Проверка неполная: часть файлов пропущена.'
            rows=[]
            for g in report.groups:
                group=[ft.Text('SHA-256: '+g.keeper.sha256,size=11,selectable=True),
                    ft.Text('Сохранить одну копию; остальные можно выбрать.' if g.eligible else
                        'Разные или неизвестные ID Nexus/форматы: очистка заблокирована.' if g.reason=='identity' else
                        'Журнал целостности требует внимания: очистка заблокирована.',size=12,color=D.WARN)]
                for index,m in enumerate(g.members):
                    label=str(m.path.relative_to(PATHS['sessions']))+' · '+size_text(m.size)
                    meta=('{} · mod {} · file {}'.format(*m.nexus[:3]) if m.nexus else 'ID Nexus не подтверждён.')
                    if g.eligible and index:
                        check=ft.Checkbox(label=label,value=False,on_change=duplicate_selection)
                        duplicate_checks.append((m,check));group.append(check)
                    else:
                        group.append(ft.Text(('Сохраняемая копия: ' if g.eligible else '')+label,size=12,selectable=True))
                    group.append(ft.Text(meta,size=11,color=D.MUTED))
                    if m.integrity=='verified':group.append(ft.Text('SHA-256 совпадает с ранее проверенным эталоном.',size=11,color=D.GOOD))
                rows.append(ft.Container(content=ft.Column(group,spacing=2),padding=6,border_radius=D.RADIUS,bgcolor=D.SURFACE))
            if rows:duplicate_rows.controls=[ft.Column(rows,height=300,scroll=ft.ScrollMode.AUTO,spacing=5)]
        duplicate_selection()

    @archive_operation
    def apply_duplicate_click(e=None):
        if cleanup_blocked() or cleanup_state['busy'] or storage_state['busy'] or recovery_state['busy'] or rollback_state['busy'] or app_update_state['busy']:
            tell('Очистка недоступна, пока выполняются операции или сохранена незавершённая очередь.')
            return
        if not duplicate_confirm.value or not duplicate_state['report']:return
        try:
            plan=duplicates.choices_for(duplicate_state['report'],[m.path for m,c in duplicate_checks if c.value])
            if len(plan)>session_trash.limit-len(session_trash.records) or duplicates.validation_bytes(plan)>duplicates.MAX_BYTES:
                raise ValueError('Duplicate cleanup limit')
        except (ValueError,TypeError):return
        duplicate_state['plan']=plan
        duplicate_busy(True)
        duplicate_status.value='Повторно проверяются выбранные копии и сохраняемые архивы…'
        def work():
            try:return ('duplicate_validated',plan,duplicates.validate_choices(PATHS['sessions'],plan))
            except Exception:return ('duplicate_validated',plan,None)
        background(work)
        redraw()

    @archive_operation
    def finish_duplicate_cleanup(plan,validated):
        if plan!=duplicate_state['plan']:return
        duplicate_busy(False)
        moved=0;failed=False
        try:
            if validated!=plan or cleanup_blocked() or cleanup_state['busy'] or recovery_state['busy'] or rollback_state['busy'] or app_update_state['busy']:
                raise OSError('Duplicate cleanup unavailable')
            if len(plan)>session_trash.limit-len(session_trash.records):raise OSError('Trash capacity changed')
            # All members and keepers were rehashed in the worker. Recheck all
            # metadata before any move, and again immediately before each move.
            records=integrity_store.snapshot()
            for c in plan:duplicates.validate_choice_metadata(PATHS['sessions'],c,records=records)
            for c in plan:
                if cleanup_blocked():raise OSError('Cleanup blocked')
                path=duplicates.validate_choice_metadata(PATHS['sessions'],c,records=records)
                def redo_guard(choice=c):
                    duplicates.validate_choices(PATHS['sessions'],(choice,),restored=True)
                remove_archive_for_history(path,c.member.candidate,redo_guard=redo_guard)
                moved+=1
        except (OSError,ValueError,TypeError,RuntimeError,RecursionError):failed=True
        duplicate_state.update(report=None,plan=None)
        duplicate_checks.clear();duplicate_rows.controls=[]
        duplicate_selection()
        duplicate_status.value=('Очистка дубликатов остановлена. Перемещено копий: {}.'.format(moved) if failed else
            'Перемещено одинаковых копий: {}. Отмена доступна в истории.'.format(moved))
        duplicate_status.color=D.WARN if failed else D.GOOD
        undo_history.note('duplicate_cleanup',failed=failed)
        refresh_library();refresh_present()
        if moved:scan_storage_click()
        redraw()

    duplicate_scan.on_click=scan_duplicate_click
    duplicate_confirm.on_change=lambda e:duplicate_selection(reset=False)
    duplicate_apply.on_click=apply_duplicate_click
    duplicate_panel=ft.Column([
        ft.Text('Дубликаты архивов',weight=ft.FontWeight.BOLD,size=16),
        ft.Text('Совпадение SHA-256 не доказывает исправность архива. Разные ID Nexus сохраняются отдельно.',size=12,color=D.MUTED),
        ft.Text('До 1000 архивов, 8 ГиБ чтения, 30 секунд проверки. Одна копия группы защищена; выбор по умолчанию пуст.',size=12,color=D.MUTED),
        ft.Text('Место освобождается только после обычного закрытия приложения. Размер логический, не фактический.',size=12,color=D.WARN),
        duplicate_scan,duplicate_status,duplicate_rows,duplicate_plan,duplicate_confirm,duplicate_apply],spacing=6)

    maintenance_state={'busy':False,'report':None,'candidates':(), 'items':()}
    temporary_trash=quarantine.Quarantine(STATE_DIR)
    maintenance_scan=ft.Button('Проверить временные файлы и резервные копии',icon=ft.Icons.SEARCH)
    maintenance_status=ft.Text('Возраст файла не доказывает, что он больше не используется.',size=12,color=D.MUTED)
    maintenance_rows=ft.Column(spacing=4)
    maintenance_checks=[]
    maintenance_days=D.dropdown(label='Срок хранения в карантине',value='30',width=240,
        options=[ft.dropdown.Option(str(d),'{} дней'.format(d)) for d in quarantine.DAYS])
    maintenance_plan=ft.Text('',size=12,color=D.WARN)
    maintenance_confirm=D.confirmation_checkbox(label='Подтверждаю перемещение временных данных и потерю текущего продолжения загрузки',value=False,disabled=True)
    maintenance_apply=ft.Button('Переместить в карантин',disabled=True)
    quarantine_scan=ft.TextButton('Обновить карантин')
    quarantine_status=ft.Text('',size=12,color=D.MUTED)
    quarantine_rows=ft.Column(spacing=3)
    quarantine_checks=[]
    quarantine_plan=ft.Text('',size=12,color=D.WARN)
    quarantine_restore_confirm=D.confirmation_checkbox(label='Подтверждаю восстановление из карантина без перезаписи',value=False,disabled=True)
    quarantine_purge_confirm=D.confirmation_checkbox(irreversible=True,label='Подтверждаю окончательное удаление просроченных записей',value=False,disabled=True)
    quarantine_restore=ft.Button('Восстановить из карантина',disabled=True)
    quarantine_purge=ft.Button('Удалить просроченные записи',disabled=True,color=D.BAD)

    def temporary_busy(value):
        maintenance_state['busy']=value
        maintenance_scan.disabled=quarantine_scan.disabled=value
        maintenance_days.disabled=value
        for _,check in maintenance_checks+quarantine_checks:check.disabled=value
        if value:
            for confirm in (maintenance_confirm,quarantine_restore_confirm,quarantine_purge_confirm):
                confirm.value=False
                confirm.disabled=True
            maintenance_apply.disabled=quarantine_restore.disabled=quarantine_purge.disabled=True
        # Report handlers recompute consent availability from their current selections.

    def temporary_mutation_blocked():
        return (cleanup_blocked() or cleanup_state['busy'] or storage_state['busy'] or recovery_state['busy']
                or rollback_state['busy'] or app_update_state['busy'] or maintenance_state['busy'])

    def maintenance_selection(e=None,reset=True):
        if reset:maintenance_confirm.value=False
        selected=[c for c,box in maintenance_checks if box.value]
        maintenance_plan.value='Выбрано временных записей: {} · логический размер: {}.'.format(len(selected),size_text(sum(c.size for c in selected)))
        allowed=0<len(selected)<=quarantine.MAX_BATCH and not maintenance_state['busy']
        maintenance_confirm.disabled=not allowed
        if not allowed:maintenance_confirm.value=False
        maintenance_apply.disabled=not (allowed and maintenance_confirm.value)
        redraw()

    def quarantine_selection(e=None,reset=True,action=None):
        if reset:quarantine_restore_confirm.value=quarantine_purge_confirm.value=False
        else:
            if action=='restore' and quarantine_restore_confirm.value:
                quarantine_purge_confirm.value=False
            elif action=='purge' and quarantine_purge_confirm.value:
                quarantine_restore_confirm.value=False

        selected=[item for item,box in quarantine_checks if box.value]
        expired=bool(selected) and all(item.expires<=time.time() for item in selected)
        allowed=0<len(selected)<=quarantine.MAX_BATCH and not maintenance_state['busy']
        quarantine_plan.value='Выбрано записей карантина: {} · логический размер: {}.'.format(len(selected),size_text(sum(item.size for item in selected)))
        if expired:quarantine_plan.value+=' '+'К освобождению после окончательного удаления: {}.'.format(size_text(sum(item.size for item in selected)))
        quarantine_restore_confirm.disabled=not allowed
        quarantine_purge_confirm.disabled=not (allowed and expired)
        if not allowed:quarantine_restore_confirm.value=False
        if not (allowed and expired):quarantine_purge_confirm.value=False
        quarantine_restore.disabled=not (allowed and quarantine_restore_confirm.value and not quarantine_purge_confirm.value)
        quarantine_purge.disabled=not (allowed and expired and quarantine_purge_confirm.value and not quarantine_restore_confirm.value)
        redraw()

    @archive_operation
    def inspect_maintenance_click(e=None):
        if maintenance_state['busy']:return
        temporary_busy(True)
        maintenance_state.update(report=None,candidates=())
        maintenance_checks.clear()
        maintenance_confirm.value=False
        maintenance_status.value='Проверяются временные файлы и защищённые данные…'
        maintenance_rows.controls=[]
        def work():
            try:
                report=inspect_maintenance(STATE_DIR)
                candidates,partial=quarantine.candidates(STATE_DIR,report)
                return ('maintenance_scanned',(report,candidates,partial))
            except Exception:return ('maintenance_scanned',None)
        background(work);redraw()

    def show_maintenance_report(result):
        temporary_busy(False)
        maintenance_checks.clear()
        maintenance_rows.controls=[]
        if not result:
            maintenance_state.update(report=None,candidates=())
            maintenance_status.value='Не удалось оценить временные и защищённые данные.'
        else:
            report,candidates,partial=result
            maintenance_state.update(report=report,candidates=candidates)
            eligible={c.original:c for c in candidates}
            maintenance_status.value='Записей для анализа: {} · логический размер: {}.'.format(len(report.rows),size_text(sum(r.size for r in report.rows)))
            if report.partial or partial:maintenance_status.value+=' '+'Проверка неполная: часть файлов пропущена.'
            labels={'partial_download':'Частичная загрузка старше 7 дней','temporary_stage':'Временная распаковка старше 7 дней',
                'install_backup':'Защищённая резервная копия установки','session_recovery':'Защищённые данные отмены и восстановления',
                'diagnostic_case':'Защищённая карточка диагностики','diagnostic_export':'Обезличенный отчёт старше 7 дней'}
            rows=[]
            for r in report.rows:
                relative=r.path.relative_to(STATE_DIR).as_posix()
                controls=[ft.Text(labels[r.category],weight=ft.FontWeight.BOLD,size=12),
                    ft.Text(relative,size=11,selectable=True),
                    ft.Text('{} · {} · {}'.format(size_text(r.size),r.files,time.strftime('%Y-%m-%d',time.localtime(r.modified))),size=11)]
                if relative in eligible:
                    check=ft.Checkbox(label='Выбрать: {}'.format(relative),value=False,on_change=maintenance_selection)
                    maintenance_checks.append((eligible[relative],check))
                    controls.append(check)
                rows.append(ft.Column(controls,spacing=2))
            if rows:maintenance_rows.controls=[ft.Column(rows,height=300,scroll=ft.ScrollMode.AUTO,spacing=5)]
        maintenance_selection()
        quarantine_selection()

    @archive_operation
    def refresh_quarantine_click(e=None):
        if maintenance_state['busy']:return
        temporary_busy(True)
        quarantine_status.value='Читается журнал карантина…'
        quarantine_checks.clear();quarantine_rows.controls=[]
        quarantine_restore_confirm.value=quarantine_purge_confirm.value=False
        def work():
            try:return ('quarantine_scanned',temporary_trash.scan())
            except Exception:return ('quarantine_scanned',None)
        background(work);redraw()

    def show_quarantine_report(result):
        temporary_busy(False)
        quarantine_checks.clear();quarantine_rows.controls=[]
        if result is None:
            maintenance_state['items']=()
            quarantine_status.value='Не удалось прочитать карантин.'
        else:
            items,partial=result
            maintenance_state['items']=items
            quarantine_status.value='Записей карантина: {} · доступно к восстановлению: {}.'.format(len(items),sum(i.status=='ready' for i in items))
            quarantine_status.value+=' '+'Размер просроченных доступных записей: {}.'.format(size_text(sum(i.size for i in items if i.status=='ready' and i.expires<=time.time())))
            if partial:quarantine_status.value+=' '+'Проверка неполная: часть файлов пропущена.'
            labels={'ready':'Доступно к восстановлению','occupied':'Исходный путь занят','restored':'Восстановлено ранее','not_moved':'Перемещение не подтверждено; исходный файл на месте',
                'purged':'Удалено окончательно','unsafe':'Требуется ручная проверка'}
            rows=[]
            for item in items:
                text=labels[item.status]
                if item.status=='ready' and item.expires<=time.time():text+=' · '+screen.text('Срок хранения истёк')
                controls=[ft.Text(text,weight=ft.FontWeight.BOLD,size=12,color=D.WARN if item.status in ('unsafe','occupied') else D.MUTED),
                    ft.Text(item.candidate.original,size=11,selectable=True),
                    ft.Text('Срок до: {} · {}'.format(time.strftime('%Y-%m-%d %H:%M',time.localtime(item.expires)),size_text(item.size)),size=11)]
                if item.status=='ready':
                    check=ft.Checkbox(label='Запись: {}'.format(item.candidate.original),value=False,on_change=quarantine_selection)
                    quarantine_checks.append((item,check));controls.append(check)
                rows.append(ft.Column(controls,spacing=2))
            if rows:quarantine_rows.controls=[ft.Column(rows,height=300,scroll=ft.ScrollMode.AUTO,spacing=4)]
        quarantine_selection()
        maintenance_selection()

    @archive_operation
    def move_temporary(e=None):
        if temporary_mutation_blocked():
            tell('Очистка недоступна, пока выполняются операции или сохранена незавершённая очередь.')
            return
        selected=tuple(c for c,box in maintenance_checks if box.value)
        if not (0<len(selected)<=quarantine.MAX_BATCH and maintenance_confirm.value):return
        try:days=int(maintenance_days.value)
        except (ValueError,TypeError):return
        maintenance_confirm.value=False
        temporary_busy(True)
        with integrity_state['lock']:integrity_state['maintenance']=True
        maintenance_status.value='Проверяются открытые файлы и исходные пути…'
        def work():
            try:done,failed=temporary_trash.move(selected,days)
            except Exception:done,failed=(),True
            try:report=temporary_trash.scan()
            except Exception:report=None
            return ('quarantine_action','move',len(done),failed,report)
        background(work);redraw()

    @archive_operation
    def act_temporary(purge=False):
        if temporary_mutation_blocked():
            tell('Очистка недоступна, пока выполняются операции или сохранена незавершённая очередь.')
            return
        selected=tuple(i for i,box in quarantine_checks if box.value)
        if not (0<len(selected)<=quarantine.MAX_BATCH and (quarantine_purge_confirm.value if purge else quarantine_restore_confirm.value)):return
        if quarantine_restore_confirm.value and quarantine_purge_confirm.value:
            quarantine_selection()
            return
        if purge and any(i.expires>time.time() for i in selected):return
        quarantine_restore_confirm.value=quarantine_purge_confirm.value=False
        temporary_busy(True)
        with integrity_state['lock']:integrity_state['maintenance']=True
        quarantine_status.value='Проверяются открытые файлы и журнал карантина…'
        def work():
            try:done,failed=temporary_trash.act(selected,purge=purge)
            except Exception:done,failed=(),True
            try:report=temporary_trash.scan()
            except Exception:report=None
            return ('quarantine_action','purge' if purge else 'restore',len(done),failed,report)
        background(work);redraw()

    def finish_temporary_action(kind,count,failed,report):
        with integrity_state['lock']:integrity_state['maintenance']=False
        temporary_busy(False)
        maintenance_state.update(report=None,candidates=())
        maintenance_checks.clear();maintenance_rows.controls=[]
        maintenance_confirm.value=False
        show_quarantine_report(report)
        labels={'move':'Перемещено в карантин: {}.','restore':'Восстановлено из карантина: {}.','purge':'Окончательно удалено записей: {}.'}
        message=labels[kind].format(count)
        if failed:message+=' '+'Операция остановлена: проверьте журнал и открытые файлы.'
        maintenance_status.value=message
        quarantine_status.value=message+' '+quarantine_status.value
        undo_history.note({'move':'temporary_quarantine','restore':'temporary_restore','purge':'temporary_purge'}[kind],failed=failed)
        if count:scan_storage_click()
        redraw()

    maintenance_scan.on_click=inspect_maintenance_click
    maintenance_confirm.on_change=lambda e:maintenance_selection(reset=False)
    maintenance_days.on_select=maintenance_selection
    maintenance_apply.on_click=move_temporary
    quarantine_scan.on_click=refresh_quarantine_click
    quarantine_restore_confirm.on_change=lambda e:quarantine_selection(reset=False,action='restore')
    quarantine_purge_confirm.on_change=lambda e:quarantine_selection(reset=False,action='purge')
    quarantine_restore.on_click=lambda e:act_temporary(False)
    quarantine_purge.on_click=lambda e:act_temporary(True)
    maintenance_panel=ft.Column([ft.Text('Временные файлы и данные восстановления',weight=ft.FontWeight.BOLD,size=16),
        ft.Text('Только временные данные старше 7 дней и обезличенные отчёты. Резервные копии и приватные карточки защищены.',size=12,color=D.WARN),
        ft.Text('Карантин сохраняется между запусками. Автоматического удаления нет. После истечения срока требуется отдельное подтверждение.',size=12,color=D.MUTED),
        maintenance_scan,maintenance_status,maintenance_rows,maintenance_days,maintenance_plan,maintenance_confirm,maintenance_apply,
        ft.Divider(color=D.BORDER),ft.Text('Журнал карантина',weight=ft.FontWeight.BOLD,size=16),
        ft.Text('Перемещение не освобождает место на диске. Восстановление возможно, если исходный путь свободен. Удаление необратимо.',size=12,color=D.WARN),
        quarantine_scan,quarantine_status,quarantine_rows,quarantine_plan,quarantine_restore_confirm,quarantine_restore,
        quarantine_purge_confirm,quarantine_purge],spacing=6)

    recovery_overview=ft.Column(spacing=5)
    recovery_state={'busy':False,'report':None,'ticket':None}
    recovery_checks=[]
    recovery_scan=ft.Button('Проверить файлы для восстановления',icon=ft.Icons.SEARCH)
    recovery_info=ft.Text('Выполните проверку, чтобы увидеть файлы прошлых аварийных сессий.',size=12,color=D.MUTED)
    recovery_items=ft.Column(spacing=5)
    recovery_plan=ft.Text('',size=12,color=D.WARN)
    recovery_confirm=D.confirmation_checkbox(label='Подтверждаю восстановление выбранных записей без перезаписи',value=False,visible=False)
    recovery_apply=ft.Button('Восстановить выбранные записи',disabled=True,visible=False)
    recovery_result=ft.Column(spacing=4)
    recovery_status_labels={'ready':'Готово к восстановлению','occupied':'Путь назначения занят',
                            'unsafe':'Небезопасный путь или метаданные','overlap':'Пересечение путей восстановления'}

    def recovery_blocked():
        return (workflow['running'] or jobs.busy() or bool(installing_jobs) or
                manager_bridge.busy() or undo_history.pending_move is not None or
                (archive_check_state['busy'] or integrity_busy()) or updates_state['checking'] or history_travel.active)

    def recovery_selection(e=None, reset=True):
        if reset:
            recovery_confirm.value=False
        selected=[item for item,check in recovery_checks if check.value and item.status=='ready']
        recovery_plan.value='Выбрано записей: {} · файлов: {} · логический размер: {}'.format(
            len(selected),sum(r.files for r in selected),size_text(sum(r.size for r in selected)))
        recovery_confirm.visible=recovery_apply.visible=any(r.status=='ready' for r,_ in recovery_checks)
        ready=0<len(selected)<=10 and recovery_confirm.value and not recovery_state['busy']
        ticket=object() if ready else None
        recovery_state['ticket']=ticket
        recovery_apply.disabled=not ready
        recovery_apply.on_click=lambda e:apply_recovery(ticket,tuple(selected))
        redraw()

    def show_recovery_report(report):
        recovery_state.update(busy=False,report=report)
        recovery_scan.disabled=False
        recovery_checks.clear()
        recovery_items.controls=[]
        if report is None:
            recovery_info.value='Не удалось проверить журнал восстановления.'
        else:
            recovery_info.value='Записей: {} · непроверенных: {} · активных сессий: {}'.format(len(report.rows),report.uncertain,report.live)
            recovery_info.color=D.WARN if report.partial else D.GOOD
            if report.partial:
                recovery_items.controls.append(ft.Text('Проверка неполная: достигнут лимит или часть журналов небезопасна.',size=12,color=D.WARN))
            rows=[]
            for item in report.rows:
                check=ft.Checkbox(label=str(item.original.relative_to(PATHS['sessions'])),value=False,
                    disabled=item.status!='ready',on_change=recovery_selection)
                recovery_checks.append((item,check))
                rows.append(ft.Column([check,ft.Text(
                    ('Папка' if item.kind=='directory' else 'Файл')+' · '+size_text(item.size)+' · '+recovery_status_labels[item.status],
                    size=12,color=D.MUTED if item.status=='ready' else D.WARN)],spacing=1))
            if rows:
                recovery_items.controls.append(ft.Column(rows,height=min(300,max(55,len(rows)*60)),scroll=ft.ScrollMode.AUTO,spacing=4))
        recovery_selection()

    @archive_operation
    def scan_recovery_click(e=None):
        if recovery_state['busy']:
            return
        recovery_state.update(busy=True,report=None,ticket=None)
        recovery_scan.disabled=True
        recovery_checks.clear()
        recovery_items.controls=[]
        recovery_confirm.value=False
        recovery_confirm.visible=recovery_apply.visible=False
        recovery_apply.disabled=True
        recovery_plan.value=''
        recovery_info.value='Проверяются журналы и пути восстановления…'
        def work():
            try:
                return ('recovery_scanned',scan_recovery(session_trash))
            except Exception:
                return ('recovery_scanned',None)
        background(work)
        redraw()

    @archive_operation
    def apply_recovery(ticket,reviewed):
        if ticket is None or ticket is not recovery_state['ticket']:
            return
        if recovery_blocked() or recovery_state['busy']:
            tell('Сначала завершите текущую загрузку и установку.')
            return
        selected=[r for r,c in recovery_checks if c.value and r.status=='ready']
        if not (0<len(selected)<=10 and recovery_confirm.value and tuple(selected)==reviewed):
            return
        recovery_state['ticket']=None
        recovery_confirm.value=False
        recovery_apply.disabled=True
        recovery_result.controls=[]
        moved=0
        stopped=False
        dirty=0
        try:
            for item in selected:
                validate_recovery(session_trash,item)
            for item in selected:
                if recovery_blocked():
                    raise OSError('Recovery blocked')
                clean=restore_item(session_trash,item)
                moved+=1
                dirty+=not clean
                undo_history.note('recovery',item.original.name)
                recovery_result.controls.append(ft.Text('Восстановлено: {}'.format(item.original.relative_to(PATHS['sessions'])),size=12,color=D.GOOD))
        except (OSError,ValueError,TypeError,RuntimeError):
            stopped=True
            undo_history.note('recovery_failed',item.original.name,failed=True)
            recovery_result.controls.append(ft.Text('Запись не восстановлена: {}'.format(item.original.relative_to(PATHS['sessions'])),size=12,color=D.BAD))
        recovery_result.controls.insert(0,ft.Text(
            'Восстановление остановлено. Выполнено: {} из {}.'.format(moved,len(selected)) if stopped else
            'Восстановлено записей: {} из {}.'.format(moved,len(selected)),size=12,color=D.WARN if stopped else D.GOOD))
        if dirty:
            recovery_result.controls.append(ft.Text('Файлы возвращены, но часть журналов не удалось очистить.',size=12,color=D.WARN))
        trace.emit('ui.action',step='recovery_batch',status='failed' if stopped else 'ok')
        if moved:
            refresh_library()
            refresh_present()
        refresh_locations()
        scan_recovery_click()

    recovery_scan.on_click=scan_recovery_click
    recovery_confirm.on_change=lambda e:recovery_selection(reset=False)
    recovery_apply.on_click=lambda e:None
    recovery_panel=ft.Column([
        ft.Text('Восстановление файлов прошлой сессии',weight=ft.FontWeight.BOLD),
        ft.Text('Выберите до 10 готовых записей. Существующие файлы не перезаписываются. Восстановление не является обратимым действием истории.',size=12,color=D.MUTED),
        recovery_scan,recovery_info,recovery_items,recovery_plan,recovery_confirm,recovery_apply,recovery_result],spacing=6)

    def refresh_locations(e=None):
        configured = [('Папка экспорта архивов', folder.value), ('Загрузки браузера', browser_download_folder.value),
                      ('Загрузки Vortex', vortex_folder.value), ('Программа Vortex', vortex_exe.value),
                      ('Папка Data игры', game_folder.value), ('Настройки MO2', mo2_ini.value)]
        try:
            if mo2_ini.value:
                mods, profiles = paths_from_ini(mo2_ini.value)
                configured.extend([('Моды MO2', mods), ('Профили MO2', profiles), ('Загрузки MO2', mo2_downloads(mo2_ini.value))])
                exe = instance_info(mo2_ini.value)['exe']
                if exe:
                    configured.append(('Программа MO2',exe))
        except (ValueError, OSError):
            pass
        history = used_locations(STATE_DIR/'history'/'used-locations.json')
        with jobs.lock:
            for job in list(jobs.items.values()):
                if job.state=='finished':
                    # Session subfolders are covered by the application directory.
                    for raw in (job.directory, job.export_directory):
                        if raw and Path(raw).is_absolute() and STATE_DIR.resolve() not in Path(raw).resolve().parents:
                            history.append(raw)
        if not vortex_folder.value:
            default_vortex = vortex_link.default_downloads()
            if default_vortex:
                configured.append(('Загрузки Vortex', default_vortex))
        if not browser_download_folder.value:
            configured.extend(('Загрузки браузера', path) for path in browser_download_folders())
        location_rows[:] = catalogue(application_root(), STATE_DIR, configured, history)
        location_select.options = [ft.dropdown.Option(str(i), label) for i,(label,path,exists) in enumerate(location_rows)]
        location_select.value = '0'
        pending,uncertain=recovery_installations(STATE_DIR/'managed-installs')
        install_rows,install_partial=list_install_journals(install_log,max_entries=200,max_seconds=0.5)
        pending_install=sum(row.state=='install_pending' for row in install_rows)
        queue_state,queue_count=queue_journal(PATHS['unfinished'])
        has_queue=queue_state!='absent'
        manager_states={m:manager_bridge.recovery_diagnostic(m)['state'] for m in ('mo2','vortex')}
        case_rows=[]
        for k,m in (('mo2','MO2'),('vortex','Vortex')):
            try:
                case=manager_bridge.reconciliation_case(k)
                label=('Сохранено наблюдение по прерванной операции.' if case and case['observation'] else
                    'Есть карточка прерванной операции; требуется сравнение.' if case else 'Карточек восстановления нет.')
            except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
                label='Карточка восстановления недоступна или повреждена.'
            case_rows.append(ft.Text(m+': '+label,size=12,color=D.WARN if label!='Карточек восстановления нет.' else D.MUTED))
        journal_labels=native_recovery_labels
        bridge_busy=manager_bridge.busy()
        recovery_overview.controls=[
            ft.Text('Центр восстановления',weight=ft.FontWeight.BOLD,size=16),
            ft.Text('Сохранена незавершённая очередь.' if has_queue else 'Файл незавершённой очереди не обнаружен.',size=12,color=D.WARN if has_queue else D.MUTED),
            ft.TextButton('Перейти к списку модов',on_click=lambda e:change_tab('start')),
            ft.Text('Модов в сохранённой очереди: {}'.format(queue_count) if queue_state=='saved' else 'Журнал очереди не удалось проверить.' if queue_state=='unknown' else '',size=12,color=D.WARN,visible=has_queue),
            ft.Text('Прерванных откатов установки: {}'.format(pending),size=12,color=D.WARN if pending else D.MUTED),
            ft.Text('Прерванных установок с планом: {}'.format(pending_install),size=12,color=D.WARN if pending_install else D.MUTED),
            ft.Text('Не все журналы установки удалось проверить.',size=12,color=D.WARN,visible=uncertain or install_partial),
            ft.Text('Есть незавершённая команда менеджера или связь требует проверки.' if bridge_busy else 'Активная команда менеджера не обнаружена.',size=12,color=D.WARN if bridge_busy else D.MUTED),
            *[ft.Text(m+': '+journal_labels[manager_states[k]],size=12,color=D.MUTED if manager_states[k] in ('idle','confirmed','cancelled','expired','reset') else D.WARN) for k,m in (('mo2','MO2'),('vortex','Vortex'))],
            *case_rows,
            ft.Row([ft.TextButton('Восстановление MO2',on_click=lambda e:open_manager_recovery('mo2')),
                    ft.TextButton('Восстановление Vortex',on_click=lambda e:open_manager_recovery('vortex'))],wrap=True),
            ft.TextButton('Перейти к управлению установками',on_click=open_recovery_management),
            ft.TextButton('Перейти к диагностике файлов MO2/Vortex',on_click=open_manage_installations),
            ft.TextButton('Перейти к графу зависимостей',on_click=open_manage_installations),
            ft.TextButton('Перейти к резервным копиям',on_click=open_backup_center),
            ft.Text('После разрешения журнала команды обновите список менеджера и выполните наблюдение файлов. Оно не восстанавливает и не повторяет команду.',size=12,color=D.MUTED),
            ft.Text('Временные данные и резервные копии не удаляются автоматически из этого центра.',size=12,color=D.MUTED)]
        show_location()

    def show_location(e=None):
        try:
            _,path,exists = location_rows[int(location_select.value)]
            location_info.value = str(path) + (' ' if exists else '\nПуть отсутствует')
            location_info.color = D.MUTED if exists else D.WARN
        except (ValueError, TypeError, IndexError):
            location_info.value = ''
        redraw()

    def open_location(e=None):
        try:
            _,path,_ = location_rows[int(location_select.value)]
            if path.is_file():
                reveal_file(path)
            elif path.is_dir():
                open_folder(path)
            else:
                tell('Этой папки уже нет на диске. Список обновлён.')
        except (ValueError, TypeError, IndexError, OSError):
            tell('Не удалось открыть выбранное расположение.')

    location_select.on_select = show_location

    def open_manager_recovery(manager):
        native_manager.value=manager
        choose_native_manager()
        native_setup_panel.visible=True
        native_setup_toggle.icon=ft.Icons.EXPAND_LESS
        native_setup_toggle.content='Скрыть настройку подключения'
        refresh_native_recovery()
        settings_focus['value']='manual'
        change_tab('settings')

    def open_recovery_management(e=None):
        invalidate_rollback()
        refresh_managed()
        refresh_native_recovery()
        trace.emit('ui.action',step='manage_installations')
        settings_focus['value']='recovery'
        change_tab('settings')

    def open_backup_center(e=None):
        settings_focus['value']='backup'
        change_tab('settings')

    def open_locations(e=None):
        trace.emit('ui.action', step='locations')
        settings_focus['value'] = 'locations'
        change_tab('settings')

    def make_settings():
        # One scroll for everything: nested scrolling panels can render as a grey Flutter error rectangle.
        focus, settings_focus['value'] = settings_focus['value'], None
        refresh_locations()
        app_update_status()
        return settings_view(focus='manual' if focus in ('recovery','native-install') else focus, locations=[location_select, location_info,
            ft.Row([ft.Button('Открыть расположение', icon=ft.Icons.FOLDER_OPEN, on_click=open_location),
                    ft.TextButton('Обновить расположения', on_click=refresh_locations)], wrap=True),
            ft.Divider(color=D.BORDER),
            ft.Text('Центр управления хранилищем',weight=ft.FontWeight.BOLD,size=16),storage_button,storage_info,storage_rows,storage_volumes,
            ft.Text('Внешние папки не сканируются: для них показывается только свободное место на диске.',size=12,color=D.MUTED),
            ft.Divider(color=D.BORDER),cleanup_panel,
            ft.Divider(color=D.BORDER),duplicate_panel,
            ft.Divider(color=D.BORDER),maintenance_panel,
            ft.Divider(color=D.BORDER),recovery_overview,recovery_panel],
            maintenance_groups=[
                ('backup','Резервное копирование и перенос',[backup_panel,transfer_panel],ft.Icons.SAVE_OUTLINED,
                 'Экспорт, проверка и восстановление настроек и профилей'),
                ('hotkeys','Горячие клавиши',[shortcut_settings.panel],ft.Icons.KEYBOARD_OUTLINED,
                 'Настройка сочетаний клавиш приложения'),
                ('update','Обновление приложения',[app_update_panel],ft.Icons.SYSTEM_UPDATE_ALT,
                 'Проверка локального пакета и подготовка обновления')],
            general=[language_choice,
                     ft.Row([notify_opt, ft.TextButton('Проверить уведомление', on_click=test_notification)], wrap=True),
                     auto_scan_opt, updates_auto, requirements_mode,
                     ft.Text('Метаданные модов запрашиваются у Nexus пакетами до 50 идентификаторов без API-ключа. Сервер получает обычные сетевые данные.', size=12, color=D.MUTED)],
            auto_free_opt=auto_free_opt, pace_choice=pace_choice, download_slots=ft.Column([ft.Row([download_slots_input,download_slots_apply],wrap=True),download_slots_current],spacing=4), pace_custom=pace_custom, pace_hint=pace_hint, pace_warning=pace_warning,
            browser_download_folder=browser_download_folder,
            open_browser_setup=open_browser_setup, enable_nxm=enable_nxm,
            destination_panel=destination_options_panel.content, destination_mode=destination_mode,
            mo2_ini_note=ft.Text('Если MO2 портативный, вставьте в «Куда устанавливать» папку установки или ModOrganizer.exe.', color=D.MUTED, size=12),
            folder=folder, destination_hint=destination_hint, find_managers=detect_managers, detected_managers=detected_managers,
            validate_destination=validate_destination, store_config=store_config,
            pack_path=pack_path, pack_save=pack_save, pack_load=pack_load,
            manual_install=manual_install_controls(recovery=focus=='recovery',native_install=focus=='native-install'), refresh=redraw)

    @workspace_action('select')
    def select_all_workflow(value):
        if workflow['running']:
            return
        trace.emit('ui.action', step='select')
        plan.set_all(value)
        save_choices()
        refresh_workflow()

    def change_source_mode(e=None):
        trace.emit('ui.action', step='source_mode')
        ui_actions.cancel()
        picker_request['id'] = None
        bookmark_options.visible = False
        persist_config(silent=True)
        redraw()

    @workspace_action('remove_mod')
    def remove_from_workspace(item):
        trace.emit('ui.action', step='remove_mod', mod_id=item['mod_id'])
        if workflow['running']:
            return
        ident = identity(item)
        entries[:] = plan.replace([row for row in plan.items if identity(row) != ident])
        imported_bookmarks.discard(ident)
        for label in list(source_members):
            source_members[label].discard(ident)
            if not source_members[label]:
                del source_members[label]
        if not entries:
            list_source.value = 'Источник списка: пока не выбран'
        workflow['current'] = WorkflowSession(entries)
        row_memory.clear()
        save_choices()
        persist()
        workflow_summary.value = 'Мод убран из рабочего списка. Скачанные файлы и сохранённые списки не удалены.'
        refresh_workflow()

    def toggle_workspace_list(e=None):
        trace.emit('ui.action', step='workspace_list')
        layout['list_collapsed'] = not layout['list_collapsed']
        workflow_rows.visible = not layout['list_collapsed']
        list_toggle.content = 'Показать список' if layout['list_collapsed'] else 'Скрыть список'
        list_toggle.icon = ft.Icons.EXPAND_MORE if layout['list_collapsed'] else ft.Icons.EXPAND_LESS
        persist_config(silent=True)
        refresh_workflow()

    def active_profile_game():
        registry=profile_state['registry']
        return registry['profiles'].get(registry['active'],{}).get('game','')

    def profile_items(items):
        mods=normalize_entries(items)
        game=active_profile_game()
        allowed=[item for item in mods if not game or item['game']==game]
        return allowed,len(mods)-len(allowed)

    def profile_paths():
        values={k:settings_controls()[k].value or '' for k in profiles.PATH_FIELDS}
        values['folder']=portable_path(values['folder']) or ''
        values['destination_mode']=destination_mode.value or 'folder'
        return values

    def current_profile_snapshot():
        choices={ident:(choice.selected,choice.target,file_preferences.get(ident,FileChoice()))
                 for ident,choice in plan.choices.items()}
        state=profiles.workspace(active_profile_game(),plan.items,choices,plan.default_target,source_mode.value,profile_paths())
        return profiles.snapshot_active(profile_state['registry'],state)

    def profile_commit(next_registry):
        profile_state['registry']=profile_store.commit(profile_state['registry'],next_registry)

    def save_active_profile():
        if profile_state['error']:
            return False
        if not profile_state['ready'] or profile_state['saving'] or not profile_state['registry']['profiles']:
            return True
        try:
            profile_state['saving']=True
            profile_commit(current_profile_snapshot())
            return True
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):
            profile_state['error']=True
            profile_notice.value='Не удалось сохранить игровые профили. Исходный файл не перезаписан; перезапустите приложение.'
            update_profile_buttons()
            redraw()
            return False
        finally:
            profile_state['saving']=False

    profile_name=D.text_field(label='Название игрового профиля',max_length=80,dense=True,width=330)
    profile_edit_name=D.text_field(label='Новое имя выбранного профиля',max_length=80,dense=True,width=330)
    profile_game=D.text_field(label='Код игры Nexus',hint_text='skyrimspecialedition, fallout4',max_length=80,dense=True,width=235)
    profile_picker=D.dropdown(label='Игровые профили',width=330,dense=True,options=[])
    profile_active=D.summary_text(weight=ft.FontWeight.W_600)
    profile_notice=ft.Text('',color=D.WARN,size=D.CAPTION_SIZE,selectable=True,visible=False)
    profile_create=ft.TextButton('Создать профиль',icon=ft.Icons.ADD)
    profile_switch=ft.Button('Переключить профиль',icon=ft.Icons.SWAP_HORIZ)
    profile_rename=ft.TextButton('Переименовать профиль')
    profile_copy=ft.TextButton('Копировать профиль')
    profile_export=ft.TextButton('Экспорт профиля',icon=ft.Icons.SAVE_OUTLINED)
    profile_delete=ft.TextButton('Удалить игровой профиль',icon=ft.Icons.DELETE_OUTLINE,disabled=True)
    profile_delete_confirm=D.confirmation_checkbox(label='Подтверждаю удаление выбранного неактивного профиля',value=False,visible=False)
    profile_delete_state={'review':None}
    profile_delete_note=ft.Text('Удаляется только сохранённый список и настройки этого профиля. Архивы и установленные моды остаются.',size=11,color=D.MUTED,visible=False)
    profile_discard_confirm=D.confirmation_checkbox(label='Отказаться от восстановления очереди',value=False)
    profile_discard=ft.TextButton('Сбросить незавершённую очередь',disabled=True)
    profile_context=D.summary_text(data='workspace_profile',size=D.CAPTION_SIZE,color=D.MUTED)
    profile_context_notice=ft.Text('',size=12,color=D.WARN,visible=False)
    profile_detail_title=D.summary_text(lines=1,size=D.SECTION_SIZE,weight=ft.FontWeight.W_600,selectable=True)
    profile_detail_state=ft.Text('',size=12,color=D.MUTED)
    bound_mo2_state={'context':None}
    bound_mo2_status=ft.Text('',size=D.CAPTION_SIZE,color=D.MUTED,selectable=True)
    bound_mo2_list=ft.ListView(data='bound_mo2_mods',height=200,spacing=4,visible=False)
    bound_mo2_refresh=ft.TextButton('Обновить установленные моды MO2',icon=ft.Icons.REFRESH)
    bound_mo2_panel=ft.Column([
        ft.Text('Установленные моды MO2',size=D.SECTION_SIZE,weight=ft.FontWeight.W_600),
        ft.Text('Чтение локального профиля MO2, без коннектора. Это не список загрузок. + включён, - отключён.',size=D.CAPTION_SIZE,color=D.MUTED),
        bound_mo2_status,bound_mo2_list,bound_mo2_refresh,
    ],visible=False)
    profile_details={key:ft.Text('',size=13,selectable=True) for key in ('game','count','selected','target','mode')}
    profile_path_rows={key:D.summary_text(data={'kind':'profile_path','field':key},size=D.CAPTION_SIZE,selectable=True) for key in profiles.PATH_FIELDS}
    def open_profile_paths(e=None):
        if profile_picker.value!=profile_state['registry']['active'] or profiles_busy() or profile_state['error']:
            return
        settings_focus['value']='destination'
        change_tab('settings')
    profile_paths_button=ft.TextButton('Настроить пути активного профиля',icon=ft.Icons.SETTINGS,
        tooltip='Изменение путей применяется только к активному профилю.',on_click=open_profile_paths)
    profile_busy_hint=ft.Text('Управление профилями недоступно во время операций с модами, архивами или настройками.',size=D.CAPTION_SIZE,color=D.WARN,visible=False)
    profile_paths_section=section('Локальные пути профиля', [
        profile_paths_button,
        *[ft.Column([ft.Text(label,size=D.CAPTION_SIZE,color=D.MUTED),profile_path_rows[key]],spacing=2)
          for key,label in (('folder','Папка для копий архивов'),('mo2_ini','Mod Organizer 2'),('mo2_profile','Профиль MO2'),
                            ('vortex_folder','Папка Vortex'),('vortex_exe','Путь к Vortex'),('vortex_profile','Привязанный ID профиля Vortex'),('game_folder','Папка Data игры'))],
        ft.Text('Показаны сохранённые настройки профиля, а не проверка наличия файлов или установленной игры.',size=D.CAPTION_SIZE,color=D.MUTED),
    ],opened=False,refresh=redraw,icon=ft.Icons.FOLDER_OUTLINED,hint='Папки игры, MO2, Vortex и копий архивов')
    profile_discard_row=ft.Row([profile_discard_confirm,profile_discard],wrap=True,visible=False)
    profile_delete_row=ft.Row([profile_delete_confirm,profile_delete],wrap=True,visible=False)
    profile_create_section=section('Создание профиля', [
        ft.Text('Укажите имя и код игры Nexus. Новый профиль будет активирован автоматически.',size=D.CAPTION_SIZE,color=D.MUTED),
        ft.Row([profile_name,profile_game],wrap=True),
        profile_create,
    ],opened=True,refresh=redraw,icon=ft.Icons.PERSON_ADD_OUTLINED,hint='Новый список модов для отдельной игры')
    manager_profile_state={'rows':{}}
    manager_profile_picker=D.dropdown(label='Существующие профили MO2',width=480,dense=True,options=[])
    manager_profile_status=ft.Text('',size=D.CAPTION_SIZE,color=D.MUTED,selectable=True)
    manager_profile_open=ft.Button('Открыть профиль MO2',disabled=True,icon=ft.Icons.FOLDER_OPEN_OUTLINED)
    manager_profile_refresh=ft.TextButton('Обновить профили MO2',icon=ft.Icons.REFRESH)
    manager_profile_path=D.text_field(label='Дополнительная папка MO2 или ModOrganizer.ini',width=480,dense=True)
    vortex_catalog_picker=D.dropdown(label='Существующие профили Vortex',width=480,dense=True,options=[])
    vortex_catalog_game=D.text_field(label='Код игры Nexus для профиля Vortex',width=380,dense=True)
    vortex_catalog_status=ft.Text('',size=D.CAPTION_SIZE,color=D.MUTED,selectable=True)
    vortex_catalog_refresh=ft.TextButton('Обновить профили Vortex',icon=ft.Icons.REFRESH)
    vortex_catalog_open=ft.Button('Открыть профиль Vortex',disabled=True,icon=ft.Icons.FOLDER_OPEN_OUTLINED)
    profile_select_section=section('Выбор профиля', [
        ft.Row([profile_picker,profile_switch],wrap=True),
        ft.Text('Выберите профиль для просмотра. Чтобы открыть его список модов, нажмите «Переключить профиль».',size=D.CAPTION_SIZE,color=D.MUTED),
        ft.Divider(color=D.BORDER),
        ft.Text('Существующие профили менеджера',size=D.SECTION_SIZE,weight=ft.FontWeight.W_600),
        ft.Text('Откройте найденный профиль MO2. Существующие моды и профиль менеджера не изменяются; сохраняется только привязка. Назначение установки выбирается отдельно.',size=D.CAPTION_SIZE,color=D.MUTED),
        ft.Row([manager_profile_picker,manager_profile_open,manager_profile_refresh],wrap=True),
        manager_profile_status,
        manager_profile_path,
        ft.Text('Vortex: список профилей поступает от подключённого коннектора 0.1.12 или новее. Открывается локальное рабочее пространство, а не меняется активный профиль в Vortex.',size=D.CAPTION_SIZE,color=D.MUTED),
        ft.Row([vortex_catalog_picker,vortex_catalog_refresh],wrap=True),
        ft.Row([vortex_catalog_game,vortex_catalog_open],wrap=True),
        vortex_catalog_status,
        ft.Divider(color=D.BORDER),
        ft.Text('Сведения о выбранном профиле',size=D.SECTION_SIZE,weight=ft.FontWeight.W_600),
        profile_detail_title,profile_detail_state,
        ft.Row(list(profile_details.values()),wrap=True,spacing=16,run_spacing=8),
        bound_mo2_panel,
        ft.Divider(color=D.BORDER),
        ft.Text('Управление выбранным профилем',size=D.SECTION_SIZE,weight=ft.FontWeight.W_600),
        ft.Text('Введите новое имя для переименования или создания копии выбранного профиля.',size=D.CAPTION_SIZE,color=D.MUTED),
        profile_edit_name,
        ft.Row([profile_rename,profile_copy,profile_export],wrap=True),
        profile_delete_note,profile_delete_row,
        ft.Text('Списки и назначения сохраняются отдельно. Архивы общие. При переключении отмена действий списка и настроек предыдущего профиля закрывается.',size=D.CAPTION_SIZE,color=D.MUTED),
    ],opened=True,refresh=redraw,icon=ft.Icons.ACCOUNT_CIRCLE_OUTLINED,hint='Выбор, переключение и управление существующим профилем')
    profile_nexus_section=nexus_account_section(key=key,remember_key=remember_key,check_key=check_key,
        open_api_help=lambda e:open_nexus_key_page(e),refresh=redraw)

    profile_picker.tooltip='Выбор не переключает активный профиль.'
    profile_name.tooltip='Уникальное имя для создания профиля.'
    profile_edit_name.tooltip='Новое имя для переименования или копирования выбранного профиля.'
    profile_game.tooltip='Код игры из адреса Nexus Mods. Например: fallout4.'
    profile_create.tooltip='Создать пустой профиль и активировать его.'
    profile_switch.tooltip='Сохранить текущий список и открыть выбранный профиль.'

    profile_rename.tooltip='Изменить имя выбранного профиля, сохранив моды и пути.'
    profile_copy.tooltip='Копировать список и выбор файлов без локальных путей.'
    profile_export.tooltip='Экспортировать профиль в JSON без ключей, токенов и локальных путей.'
    profile_discard_confirm.tooltip='Подтвердить отказ от восстановления очереди.'
    profile_discard.tooltip='Сбросить очередь, не удаляя скачанные архивы.'

    profile_details['game'].tooltip='Именованный профиль принимает моды только своей игры.'
    profile_details['count'].tooltip='Число записей в списке, а не установленных модов.'
    profile_details['selected'].tooltip='Число отмеченных модов, а не файлов.'
    profile_details['target'].tooltip='Назначение для новых модов; отдельные моды могут иметь другое.'
    profile_details['mode'].tooltip='Заменять список при импорте или объединять источники.'

    def profiles_busy(*,queue=True):
        return (workflow['running'] or jobs.busy() or bool(installing_jobs) or integrity_busy() or
                archive_check_state['busy'] or manager_bridge.busy() or native_install_queue.active or history_travel.active or
                undo_history.pending_move is not None or rollback_state['busy'] or storage_state['busy'] or
                cleanup_state['busy'] or recovery_state['busy'] or (queue and (PATHS['unfinished'].exists() or len(free_queue))))

    def refresh_profile_panel(*,draw=True):
        registry=profile_state['registry']
        records=registry['profiles']
        active=registry['active']
        options=[ft.dropdown.Option(profiles.DEFAULT,'Общий рабочий список')]
        options.extend(ft.dropdown.Option(ident,record['name']+' · '+record['game'])
                       for ident,record in sorted(records.items(),key=lambda x:x[1]['name'].casefold()) if ident!=profiles.DEFAULT)
        profile_picker.options=options
        if profile_picker.value not in {o.key for o in options}:profile_picker.value=active
        label=records.get(active,{}).get('name') if active!=profiles.DEFAULT else 'Общий рабочий список'
        profile_active.value='Активный профиль: {}'.format(label)
        profile_context.value=profile_active.value
        refresh_profile_details()
        update_profile_buttons()
        if draw:redraw()

    def refresh_bound_mo2(selected,game,paths):
        ini=paths.get('mo2_ini') or ''
        profile=paths.get('mo2_profile') or ''
        context=(selected,game,ini,profile)
        if bound_mo2_state['context']==context:return
        bound_mo2_state['context']=context
        bound_mo2_list.controls.clear()
        bound_mo2_list.visible=False
        bound_mo2_panel.visible=bool(ini and profile)
        bound_mo2_status.value=''
        bound_mo2_status.color=D.MUTED
        if not bound_mo2_panel.visible:return
        try:
            if game:check_game(ini,game)
            rows=profile_mods(ini,profile)
            bound_mo2_status.value='Модов в MO2: {} · включено: {}'.format(len(rows),sum(enabled for _,enabled in rows))
            bound_mo2_list.controls=[ft.Text(('+ ' if enabled else '- ')+name,size=13,selectable=True) for name,enabled in rows]
            bound_mo2_list.visible=bool(rows)
        except (OSError,ValueError,RuntimeError,UnicodeError):
            bound_mo2_status.value='Не удалось прочитать список модов MO2.'
            bound_mo2_status.color=D.BAD

    def refresh_bound_mo2_clicked(e=None):
        bound_mo2_state['context']=None
        refresh_profile_details()
        redraw()

    bound_mo2_refresh.on_click=refresh_bound_mo2_clicked

    def refresh_profile_details():
        registry=profile_state['registry']
        records=registry['profiles']
        active_id=registry['active']
        selected=profile_picker.value
        record=records.get(selected,{})
        profile_detail_title.value=record.get('name','') if selected!=profiles.DEFAULT else 'Общий рабочий список'
        profile_detail_title.tooltip=source_text(profile_detail_title)
        profile_detail_state.value='Профиль активен' if selected==active_id else 'Профиль не активен'
        if selected==active_id:
            game=active_profile_game()
            count=len(plan.items)
            checked=sum(c.selected for c in plan.choices.values())
            default,mode,paths=plan.default_target,source_mode.value,profile_paths()
        else:
            state=record.get('workspace',{})
            game=record.get('game','')
            count=len(state.get('mods',[]))
            checked=sum(c['selected'] for c in state.get('choices',{}).values())
            default,mode,paths=state.get('default_target','library'),state.get('source_mode','replace'),state.get('paths',{})
        profile_details['game'].value='Игра Nexus: {}'.format(game or 'Все игры')
        profile_details['count'].value='Модов в списке: {}'.format(count)
        profile_details['selected'].value='Выбрано для загрузки: {}'.format(checked)
        target_label=next((o.text for o in target_options() if o.key==default),default)
        profile_details['target'].value='Назначение по умолчанию: {}'.format(target_label)
        profile_details['mode'].value='Сбор списка: {}'.format('Заменять список' if mode=='replace' else 'Объединять источники')
        for key,field in profile_path_rows.items():
            field.value=paths.get(key) or 'Не настроено'
            field.tooltip=field.value
        if active['tab']=='profiles':
            refresh_bound_mo2(selected,game,paths)

    def update_profile_buttons():
        active=profile_state['registry']['active']
        blocked=profile_state['error'] or profiles_busy()
        profile_busy_hint.visible=bool(blocked and not profile_state['error'] and not (PATHS['unfinished'].exists() or len(free_queue)))
        for button in (profile_create,profile_switch,profile_rename,profile_copy,profile_export):
            button.disabled=blocked
        named=profile_picker.value not in (None,profiles.DEFAULT)
        profile_rename.disabled=profile_copy.disabled=profile_export.disabled=blocked or not named
        profile_switch.disabled=blocked or profile_picker.value==active
        ident=profile_picker.value
        record=profile_state['registry']['profiles'].get(ident)
        removable=named and ident!=active and record is not None
        reviewed=profile_delete_state['review']
        if blocked or not removable or reviewed!=(ident,record):
            profile_delete_confirm.value=False
            profile_delete_state['review']=None
        profile_delete_row.visible=removable
        profile_delete.visible=profile_delete_confirm.visible=profile_delete_note.visible=removable
        profile_delete_confirm.disabled=blocked
        profile_delete.disabled=blocked or not removable or not profile_delete_confirm.value
        profile_paths_button.disabled=blocked or profile_picker.value!=active
        chosen=manager_profile_state['rows'].get(manager_profile_picker.value)
        manager_profile_open.disabled=blocked or not chosen or not chosen.game
        refresh_vortex_catalog()
        pending=PATHS['unfinished'].exists() or bool(len(free_queue))
        profile_discard_row.visible=pending
        profile_discard_confirm.visible=profile_discard.visible=pending
        profile_discard.disabled=not profile_discard_confirm.value or not pending or profiles_busy(queue=False)
        if profile_state['error']:
            profile_notice.value='Хранилище игровых профилей недоступно. Исходный файл сохранён.'
        elif pending and not workflow['running']:
            profile_notice.value='Сначала завершите или явно сбросьте незавершённую очередь.'
        elif source_text(profile_notice)=='Сначала завершите или явно сбросьте незавершённую очередь.':
            profile_notice.value=''
        profile_notice.visible=bool(source_text(profile_notice))
        profile_context_notice.visible=profile_state['error'] or pending
        profile_context_notice.value=source_text(profile_notice) if profile_context_notice.visible else ''

    def apply_profile_record(record):
        mods,choices,default,mode,paths=profiles.decode_workspace(record['game'],record['workspace'])
        profile_state['epoch']+=1
        ui_actions.cancel()
        picker_request['id']=None
        auto_scan['done']=True
        plan.items=mods
        plan.choices={ident:PlanChoice(selected,target) for ident,(selected,target,_) in choices.items()}
        plan.default_target=default
        entries[:]=mods
        file_preferences.clear()
        file_preferences.update({ident:pref for ident,(_,_,pref) in choices.items()})
        for name,value in paths.items():
            settings_controls()[name].value=saved_path(value) if name=='folder' and value else value
        try:names=available_profiles(mo2_ini.value) if mo2_ini.value else []
        except (OSError,ValueError):names=[]
        mo2_profile.options=[ft.dropdown.Option(n) for n in names]
        if mo2_profile.value not in names:mo2_profile.value=None
        target_for_all.value=default
        source_mode.value=mode
        source_members.clear()
        imported_bookmarks.clear()
        list_source.value='Источник списка: игровой профиль'
        workflow.update(current=WorkflowSession(entries),targets={},file_choices={},destination_options={})
        row_memory.clear()
        file_expanded.clear()
        requirement_open.clear()
        workspace_query.value=''
        workspace_game.value=workspace_selected.value='all'
        workspace_sort.value='original'
        workspace_page_state['number']=1
        info_state.update(installed={},hidden=None,error='')
        mo2_read_context['value']=None
        manual_mo2_game.value=''
        mo2_mod_select.value=None
        mo2_mod_select.options=[]
        mo2_confirm.value=False
        manager_bridge.snapshot=None
        manager_bridge.analysis=None
        invalidate_native_preview()
        clear_rollback()
        fomod_physical.value=False
        for field in (fomod_local_game,fomod_local_root,fomod_local_exe,fomod_local_target):
            field.value=''
        clear_fomod()
        if paths['destination_mode'] in ('mo2','vortex'):
            native_manager.value=paths['destination_mode']
        elif paths['vortex_profile']:
            native_manager.value='vortex'
        choose_native_manager()
        collection_selection['name']=None
        if collection_panel.visible:refresh_collection_picker()
        workflow_summary.value='Игровой профиль загружен. Проверьте назначения перед скачиванием.'
        look_up_mods(entries)
        refresh_present()
        refresh_workflow()

    def restore_initial_profile():
        registry=profile_state['registry']
        if registry['profiles'] and not profile_state['error']:
            apply_profile_record(registry['profiles'][registry['active']])
        profile_state['ready']=True
        profile_picker.value=registry['active']
        refresh_profile_panel()

    def change_profile_registry(operation):
        if profile_state['error']:
            tell('Хранилище игровых профилей недоступно. Исходный файл сохранён.')
            return
        if profiles_busy():
            tell('Сначала завершите или явно сбросьте незавершённую очередь.')
            return
        with undo_history.lock:
            current=profile_state['registry']['active']
            try:
                proposed,ident=operation(current_profile_snapshot())
                profile_commit(proposed)
                if proposed['active']!=current:
                    undo_history.retire({'import','bookmark_import','scan','remove_mod','select','file','target','settings'})
                    history_selection.update(sequence=None,plan=None)
                    history_travel_confirm.value=False
                    profile_state['ready']=False
                    try:apply_profile_record(proposed['profiles'][proposed['active']])
                    finally:profile_state['ready']=True
                    settings_history['value']=capture_settings()
                    undo_history.note('profile_switch',proposed['profiles'][proposed['active']]['name'])
                else:
                    undo_history.note('profile_save',proposed['profiles'][ident]['name'])
                profile_picker.value=ident
                profile_name.value=''
                profile_edit_name.value=''
                profile_notice.value='Игровые профили сохранены.'
                tell(profile_notice.value,severity='success')
            except (OSError,ValueError,TypeError,KeyError,RuntimeError):
                if profile_state['registry']['active']!=current:
                    profile_state['error']=True
                tell('Не удалось изменить игровые профили. Проверьте имя, код игры и доступ к хранилищу.')
            refresh_profile_panel()

    def refresh_manager_profiles(e=None,*,draw=True):
        registry=profile_state['registry']
        roots=[mo2_ini.value,manager_profile_path.value]
        roots.extend(r['workspace']['paths']['mo2_ini'] for r in registry['profiles'].values())
        try:
            instances=list(find_mo2_instances())
            for root in dict.fromkeys(r for r in roots if r and r.strip()):
                instances.extend(find_mo2_instances([root.strip().strip('"')]))
            rows=mo2_profiles(instances)
        except (OSError,ValueError,RuntimeError):
            rows=[]
        old=manager_profile_state['rows'].get(manager_profile_picker.value)
        manager_profile_state['rows']={str(i):row for i,row in enumerate(rows)}
        manager_profile_picker.options=[ft.dropdown.Option(k,row.name+' · '+(row.game or '?')+' · '+str(row.ini.parent))
                                        for k,row in manager_profile_state['rows'].items()]
        manager_profile_picker.value=next((k for k,row in manager_profile_state['rows'].items()
                                           if old and (row.ini,row.name,row.game)==(old.ini,old.name,old.game)),None)
        show_manager_profile(draw=draw)

    def show_manager_profile(e=None,*,draw=True):
        chosen=manager_profile_state['rows'].get(manager_profile_picker.value)
        if chosen:
            if not chosen.game:
                manager_profile_status.value='Код игры не определён. Укажите профиль вручную в настройках MO2.'
            else:
                try:
                    rows=profile_mods(chosen.ini,chosen.name)
                    manager_profile_status.value='Модов в MO2: {} · включено: {}'.format(len(rows),sum(enabled for _,enabled in rows))
                except (OSError,ValueError,RuntimeError,UnicodeError):
                    manager_profile_status.value='Не удалось прочитать список модов MO2.'
        else:
            manager_profile_status.value='Найдено профилей MO2: {}'.format(len(manager_profile_state['rows']))
        update_profile_buttons()
        if draw:redraw()

    def vortex_catalog_rows():
        snap=manager_bridge.snapshot
        return snap.get('profile_catalog',[]) if snap and snap['manager']=='vortex' else []

    def selected_vortex_catalog_row():
        return next((row for row in vortex_catalog_rows() if row['id']==vortex_catalog_picker.value),None)

    def refresh_vortex_catalog():
        rows=vortex_catalog_rows()
        snap=manager_bridge.snapshot
        active_id=snap['context']['profile'] if snap and snap['manager']=='vortex' else None
        options=[ft.dropdown.Option(row['id'],('● ' if row['id']==active_id else '')+
                    row['name']+' · '+row['game']+' · '+row['id']) for row in rows]
        if [(o.key,o.text) for o in vortex_catalog_picker.options]!=[(o.key,o.text) for o in options]:
            vortex_catalog_picker.options=options
        chosen=selected_vortex_catalog_row()
        if chosen is None:
            vortex_catalog_picker.value=None
            vortex_catalog_game.value=''
        busy=profiles_busy() or profile_state['error']
        vortex_catalog_refresh.disabled=bool(busy)
        game=(vortex_catalog_game.value or '').strip().lower()
        vortex_catalog_open.disabled=bool(busy or chosen is None or not profiles.valid_game(game)
            or vortex_link.game_id(game)!=chosen['game'])
        if manager_bridge.pending and manager_bridge.pending['manager']=='vortex':
            vortex_catalog_status.value='Ожидание списка профилей Vortex.'
        elif rows:
            vortex_catalog_status.value='Получено профилей Vortex: {}. ● — активный при последнем чтении.'.format(len(rows))
            if chosen and chosen['id']!=active_id:
                vortex_catalog_status.value+=' '+'После открытия переключите профиль в Vortex и обновите список модов.'
        elif snap and snap['manager']=='vortex':
            vortex_catalog_status.value='Каталог профилей не предоставлен. Обновите коннектор Vortex до 0.1.12 и повторите чтение.'
        else:
            vortex_catalog_status.value='Подключите Vortex и обновите список его профилей.'

    def select_vortex_catalog(e=None):
        row=selected_vortex_catalog_row()
        if row:
            # Only the existing forward alias table; the code remains explicit.
            game=next((k for k,v in vortex_link.GAME_IDS.items() if v==row['game']),row['game'])
            vortex_catalog_game.value=game
        else:vortex_catalog_game.value=''
        refresh_vortex_catalog()
        redraw()

    @archive_operation
    def read_vortex_catalog(e=None):
        if profiles_busy() or profile_state['error']:return
        native_manager.value='vortex'
        choose_native_manager()
        native_request('list')
        refresh_vortex_catalog()
        redraw()

    @archive_operation
    def open_vortex_catalog(e=None):
        refresh_vortex_catalog()
        row=selected_vortex_catalog_row()
        if vortex_catalog_open.disabled or row is None:return
        game=(vortex_catalog_game.value or '').strip().lower()
        change_profile_registry(lambda registry:profiles.open_vortex_profile(registry,row,game))
        refresh_vortex_catalog()
        redraw()

    vortex_catalog_picker.on_select=select_vortex_catalog
    vortex_catalog_game.on_change=lambda e:(refresh_vortex_catalog(),redraw())
    vortex_catalog_refresh.on_click=read_vortex_catalog
    vortex_catalog_open.on_click=open_vortex_catalog

    @archive_operation
    def open_existing_manager_profile(e=None):
        chosen=manager_profile_state['rows'].get(manager_profile_picker.value)
        if not chosen or not chosen.game:return
        change_profile_registry(lambda registry:profiles.open_mo2_profile(registry,chosen))
        show_manager_profile()

    @archive_operation
    def create_game_profile(e=None):
        def operation(registry):
            updated,ident=profiles.create_profile(registry,profile_name.value or '',(profile_game.value or '').strip().lower())
            updated['active']=ident
            return updated,ident
        change_profile_registry(operation)

    @archive_operation
    def switch_game_profile(e=None):
        def operation(registry):
            ident=profile_picker.value
            if ident not in registry['profiles']:raise ValueError('Unknown profile')
            registry['active']=ident
            return registry,ident
        change_profile_registry(operation)

    @archive_operation
    def rename_game_profile(e=None):
        change_profile_registry(lambda registry:(profiles.rename_profile(registry,profile_picker.value,profile_edit_name.value or ''),profile_picker.value))

    @archive_operation
    def copy_game_profile(e=None):
        def operation(registry):
            ident=profile_picker.value
            return profiles.create_profile(registry,profile_edit_name.value or '',registry['profiles'][ident]['game'],copy_from=ident)
        change_profile_registry(operation)

    @archive_operation
    def export_game_profile(e=None):
        if profiles_busy() or profile_state['error'] or not save_active_profile():return
        try:
            import uuid
            ident=profile_picker.value
            path=STATE_DIR/'packs'/('profile-'+uuid.uuid4().hex+'.json')
            profiles.export_profile(profile_state['registry']['profiles'][ident],path)
            profile_notice.value='Профиль экспортирован: {}'.format(path)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):
            profile_notice.value='Не удалось экспортировать игровой профиль.'
        refresh_profile_panel()

    def review_profile_delete(e=None):
        ident=profile_picker.value
        registry=profile_state['registry']
        record=registry['profiles'].get(ident)
        if (profile_delete_confirm.value and record is not None and
                ident not in (profiles.DEFAULT,registry['active']) and
                not profile_state['error'] and not profiles_busy()):
            import copy
            profile_delete_state['review']=(ident,copy.deepcopy(record))
        else:
            profile_delete_state['review']=None
        refresh_profile_panel()

    @archive_operation
    def delete_game_profile(e=None):
        reviewed=profile_delete_state['review']
        confirmed=profile_delete_confirm.value
        profile_delete_state['review']=None
        profile_delete_confirm.value=False
        if not confirmed or reviewed is None or profile_state['error'] or profiles_busy():
            refresh_profile_panel()
            return
        ident,record=reviewed
        if ident!=profile_picker.value:
            refresh_profile_panel()
            return
        with undo_history.lock:
            try:
                proposed=profiles.remove_profile(current_profile_snapshot(),ident,record)
                profile_commit(proposed)
                undo_history.note('profile_delete',record['name'])
                profile_picker.value=proposed['active']
                profile_notice.value='Игровой профиль удалён. Архивы и установленные моды сохранены.'
                tell(profile_notice.value,severity='success')
            except (OSError,ValueError,TypeError,KeyError,RuntimeError):
                profile_notice.value='Не удалось удалить игровой профиль. Повторите проверку выбранного профиля.'
            refresh_profile_panel()

    @archive_operation
    def discard_profile_queue(e=None):
        if not profile_discard_confirm.value or profiles_busy(queue=False):return
        try:
            free_queue.clear()
            auto_free.stop()
            PATHS['unfinished'].unlink(missing_ok=True)
            profile_discard_confirm.value=False
            free_count.value='Ожидают подтверждения: 0'
            profile_notice.value='Очередь сброшена. Скачанные файлы сохранены.'
        except OSError:
            profile_notice.value='Не удалось сбросить очередь.'
        refresh_profile_panel()

    profile_picker.on_select= lambda e:refresh_profile_panel()
    manager_profile_picker.on_select=show_manager_profile
    manager_profile_open.on_click=open_existing_manager_profile
    manager_profile_refresh.on_click=refresh_manager_profiles
    profile_create.on_click=create_game_profile
    profile_switch.on_click=switch_game_profile
    profile_rename.on_click=rename_game_profile
    profile_copy.on_click=copy_game_profile
    profile_export.on_click=export_game_profile
    profile_delete_confirm.on_change=review_profile_delete
    profile_delete.on_click=delete_game_profile
    profile_discard_confirm.on_change=lambda e:refresh_profile_panel()
    profile_discard.on_click=discard_profile_queue

    # Portable settings transfer operates only on global allowlisted fields.
    transfer_state={'plan':None,'backup':None}
    transfer_path=D.text_field(label='Файл переноса настроек JSON',expand=True,dense=True)
    transfer_groups={n:ft.Checkbox(label=label,value=True) for n,label in (
        ('general','Общие параметры'),('pace','Темп загрузок'),('layout','Внешний вид'))}
    transfer_info=ft.Text('',size=12,selectable=True,color=D.MUTED)
    transfer_changes=ft.Column(spacing=3)
    transfer_confirm=D.confirmation_checkbox(label='Подтверждаю показанные изменения настроек',value=False,visible=False)
    transfer_apply=ft.Button('Применить перенос настроек',disabled=True)
    transfer_restore=ft.TextButton('Просмотреть последнюю резервную копию',disabled=True)

    def transfer_values():
        values={k:settings_controls()[k].value for k in (
            'notify_enabled','auto_scan','updates_auto','requirements_mode','download_pace',
            'pace_gap','pace_batch','pace_rest','pace_daily','download_slots')}
        values['language']=screen.language
        values.update(layout)
        return values

    def transfer_categories():
        return tuple(n for n,ctrl in transfer_groups.items() if ctrl.value)

    def clear_transfer(e=None):
        transfer_state['plan']=None
        transfer_confirm.value=False
        transfer_confirm.visible=False
        transfer_apply.disabled=True
        transfer_changes.controls=[]
        if e is not None:
            transfer_info.value=''
            redraw()

    @archive_operation
    def export_transfer(e=None):
        if profiles_busy():
            tell('Сначала завершите текущую загрузку и установку.')
            return
        try:
            import uuid
            dest=STATE_DIR/'packs'/('settings-'+uuid.uuid4().hex+'.json')
            transfers.export_settings(dest,transfer_values(),transfer_categories())
            clear_transfer()
            transfer_path.value=str(dest)
            transfer_info.value='Настройки экспортированы: {}'.format(dest)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            transfer_info.value='Не удалось экспортировать настройки. Проверьте выбранные категории и значения.'
        redraw()

    @archive_operation
    def preview_transfer(e=None):
        clear_transfer()
        try:
            if profiles_busy():raise ValueError('Busy')
            path=Path((transfer_path.value or '').strip().strip('"')).expanduser().absolute()
            report=transfers.inspect_import(path,CONFIG_FILE,transfer_values(),transfer_categories())
            transfer_state['plan']=report
            transfer_info.value='Проверены настройки. Изменений: {}.'.format(len(report.changes))
            for k,old,new in report.changes:
                labels={'language':'Язык / Language','notify_enabled':'Уведомления','auto_scan':'Автопоиск вкладок',
                        'updates_auto':'Автопроверка обновлений модов','requirements_mode':'Требования модов',
                        'download_pace':'Темп скачивания','download_slots':'Одновременные загрузки','pace_gap':'Интервал между стартами, секунд',
                        'pace_batch':'Файлов до длинной паузы','pace_rest':'Длинная пауза, минут',
                        'pace_daily':'Файлов за сутки, не больше','list_collapsed':'Список свёрнут',
                        'setup_hidden':'Инструкция скрыта','download_panel_hidden':'Панель загрузки скрыта'}
                def display(value):
                    return 'Да' if value is True else 'Нет' if value is False else str(value)
                transfer_changes.controls.append(ft.Row([ft.Text(labels[k],size=12),
                    ft.Text(display(old),size=12,color=D.MUTED),ft.Icon(ft.Icons.ARROW_FORWARD,size=14),
                    ft.Text(display(new),size=12,color=D.GOOD)],wrap=True))
            transfer_confirm.visible=bool(report.changes)
            transfer_apply.disabled=True
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            transfer_info.value='Не удалось прочитать перенос настроек. Проверьте формат, категории и состояние очереди.'
        redraw()

    def update_transfer_confirm(e=None):
        transfer_apply.disabled=not bool(transfer_state['plan'] and transfer_state['plan'].changes and transfer_confirm.value)
        redraw()

    def apply_transfer_values(values):
        for k,v in values.items():
            if k in layout:layout[k]=v
            elif k!='language':settings_controls()[k].value=v
        workflow_rows.visible=not layout['list_collapsed']
        list_toggle.content='Показать список' if layout['list_collapsed'] else 'Скрыть список'
        list_toggle.icon=ft.Icons.EXPAND_MORE if layout['list_collapsed'] else ft.Icons.EXPAND_LESS
        download_panel.visible=not layout['download_panel_hidden']
        download_panel_toggle.content='Показать загрузку' if layout['download_panel_hidden'] else 'Скрыть загрузку'
        browser_setup_panel.visible=not layout['setup_hidden']
        setup_opened['value']=browser_setup_panel.visible
        ui_actions.cancel()
        picker_request['id']=None
        # Applying preferences must not replace the current workspace from an
        # automatic browser scan; the saved preference takes effect next launch.
        auto_scan['done']=True
        pacer.set_preset(chosen_pace())
        apply_download_slots()
        pace_custom.visible=pace_warning.visible=pace_choice.value==CUSTOM
        describe_pace()
        if 'language' in values:set_language(values['language'],persist=False)
        settings_history['value']=capture_settings()
        refresh_workflow()

    @archive_operation
    def apply_transfer(e=None):
        report=transfer_state['plan']
        if not report or not transfer_confirm.value or not report.changes or profiles_busy():
            return
        committed=False
        try:
            if Path((transfer_path.value or '').strip().strip('"')).expanduser().absolute()!=report.path or transfer_categories()!=report.categories:
                raise ValueError('Stale transfer controls')
            with undo_history.lock:
                backup=transfers.apply_import(report,CONFIG_FILE,transfer_values(),STATE_DIR/'config'/'settings-backups')
                committed=True
                transfer_state['backup']=backup
                transfer_restore.disabled=backup is None
                clear_transfer()
                undo_history.retire({'settings'})
                history_selection.update(sequence=None,plan=None)
                history_travel_confirm.value=False
                apply_transfer_values(dict(report.after))
                undo_history.note('settings_import')
                transfer_info.value='Настройки применены. Резервная копия: {}'.format(backup)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            clear_transfer()
            transfer_info.value=('Настройки записаны, но интерфейс не обновлён. Перезапустите приложение.' if committed else
                                 'Перенос остановлен. Повторите предварительный просмотр; исходная конфигурация не заменена.')
        redraw()

    def restore_transfer_preview(e=None):
        backup=transfer_state['backup']
        if not backup:return
        try:
            data,_=transfers.read_json(backup)
            groups=transfers.validate_payload(data)['categories']
            for n,ctrl in transfer_groups.items():ctrl.value=n in groups
            transfer_path.value=str(backup)
            preview_transfer()
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):
            clear_transfer()
            transfer_info.value='Резервная копия недоступна.'
            redraw()

    transfer_path.on_change=clear_transfer
    for ctrl in transfer_groups.values():ctrl.on_change=clear_transfer
    transfer_confirm.on_change=update_transfer_confirm
    transfer_apply.on_click=apply_transfer
    transfer_restore.on_click=restore_transfer_preview
    transfer_panel=ft.Container(bgcolor=D.SURFACE,border_radius=D.RADIUS,padding=10,content=ft.Column([
        ft.Text('Перенос настроек',weight=ft.FontWeight.BOLD,size=16),
        ft.Text('API-ключ, токен браузера, локальные пути, очереди и разрешение автоматического скачивания не переносятся.',size=12,color=D.MUTED),
        ft.Row(list(transfer_groups.values()),wrap=True),
        ft.Row([ft.Button('Экспорт настроек',icon=ft.Icons.SAVE_OUTLINED,on_click=export_transfer),transfer_restore],wrap=True),
        input_interactions.path_row(transfer_path,('json',),'Выбрать файл настроек JSON'),
        ft.Button('Просмотреть импорт настроек',icon=ft.Icons.FIND_IN_PAGE_OUTLINED,on_click=preview_transfer),
        transfer_info,transfer_changes,transfer_confirm,transfer_apply,
        ft.Text('Перед применением создаётся копия выбранных категорий. Новый темп не сбрасывает накопленные ограничения загрузок.',size=11,color=D.MUTED),
    ],spacing=6))

    profile_import_state={'receipt':None}
    profile_import_path=D.text_field(label='Файл игрового профиля JSON',dense=True)
    profile_import_name=D.text_field(label='Имя импортируемого профиля',max_length=80,dense=True)
    profile_import_info=ft.Text('',size=12,color=D.MUTED,selectable=True)
    profile_import_confirm=D.confirmation_checkbox(label='Подтверждаю создание нового профиля без локальных путей',value=False,visible=False)
    profile_import_apply=ft.Button('Импортировать игровой профиль',disabled=True)

    profile_import_path.tooltip='Путь к ранее экспортированному JSON-файлу профиля.'
    profile_import_name.tooltip='Уникальное имя. Если пусто, используется имя из файла.'
    profile_import_confirm.tooltip='Подтвердить создание отдельного профиля без замены существующих.'
    profile_import_apply.tooltip='Импортировать проверенный профиль без автоматической активации.'

    def clear_profile_import(e=None):
        profile_import_state['receipt']=None
        profile_import_confirm.visible=profile_import_confirm.value=False
        profile_import_apply.disabled=True
        if e is not None:
            profile_import_info.value=''
            redraw()

    @archive_operation
    def preview_profile_import(e=None):
        clear_profile_import()
        try:
            if profile_state['error'] or profiles_busy():raise ValueError('Busy')
            path=Path((profile_import_path.value or '').strip().strip('"')).expanduser().absolute()
            record,stamp=profiles.inspect_export(path)
            name=profiles.name_of(profile_import_name.value or record['name'])
            registry=current_profile_snapshot()
            profiles.import_profile(registry,record,name)
            profile_import_name.value=name
            profile_import_state['receipt']=(path,record,stamp,name,registry)
            profile_import_info.value='Новый профиль: {} · игра: {} · модов: {} · выбрано: {}.'.format(
                name,record['game'],len(record['workspace']['mods']),
                sum(c['selected'] for c in record['workspace']['choices'].values()))
            profile_import_confirm.visible=True
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            profile_import_info.value='Не удалось проверить игровой профиль. Проверьте формат, уникальность имени и состояние очереди.'
        redraw()

    @archive_operation
    def apply_profile_import(e=None):
        receipt=profile_import_state['receipt']
        if not receipt or not profile_import_confirm.value or profile_state['error'] or profiles_busy():return
        try:
            path,record,stamp,name,registry=receipt
            with undo_history.lock:
                if (Path((profile_import_path.value or '').strip().strip('"')).expanduser().absolute()!=path or
                        profiles.name_of(profile_import_name.value)!=name or current_profile_snapshot()!=registry or
                        profiles.inspect_export(path)!=(record,stamp)):
                    raise ValueError('Stale profile import')
                updated,ident=profiles.import_profile(registry,record,name)
                profile_commit(updated)
                undo_history.note('profile_save',name)
                clear_profile_import()
                profile_import_info.value='Игровой профиль импортирован. Активный профиль не изменён.'
                profile_picker.value=ident
                refresh_profile_panel()
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            clear_profile_import()
            profile_import_info.value='Импорт профиля остановлен. Повторите предварительный просмотр.'
        redraw()

    profile_import_path.on_change=clear_profile_import
    profile_import_name.on_change=clear_profile_import
    def confirm_profile_import(e=None):
        profile_import_apply.disabled=not bool(profile_import_state['receipt'] and profile_import_confirm.value)
        redraw()
    profile_import_confirm.on_change=confirm_profile_import
    profile_import_apply.on_click=apply_profile_import
    profile_import_panel=section('Импорт игрового профиля', [
        input_interactions.path_row(profile_import_path,('json',),'Выбрать файл игрового профиля JSON'),profile_import_name,
        ft.Button('Просмотреть импорт профиля',icon=ft.Icons.FIND_IN_PAGE_OUTLINED,on_click=preview_profile_import),
        profile_import_info,profile_import_confirm,profile_import_apply,
        ft.Text('Создаётся отдельный профиль. Существующие профили не заменяются; пути нужно настроить вручную.',size=D.CAPTION_SIZE,color=D.MUTED),
    ],opened=False,refresh=redraw,icon=ft.Icons.FILE_OPEN_OUTLINED,hint='Загрузить сохранённый профиль из JSON')

    # Offline application update: the helper is not imported from the selected ZIP.
    try:app_updater=load_helper()
    except (OSError,ImportError):app_updater=None
    app_update_state={'plan':None,'busy':False,'revision':0}
    app_update_path=D.text_field(label='Пакет обновления ZIP',expand=True,dense=True)
    app_update_hash=D.text_field(label='Ожидаемый SHA-256 пакета',max_length=64,expand=True,dense=True)
    app_update_version=ft.Text('',size=13,weight=ft.FontWeight.W_600)
    app_update_notice=ft.Text('',size=12,color=D.MUTED,selectable=True)
    app_update_rows=ft.Text('',size=11,color=D.MUTED,selectable=True)
    app_update_confirm=D.confirmation_checkbox(label='Подтверждаю подготовку показанного обновления',value=False,visible=False)
    app_update_source=D.confirmation_checkbox(label='SHA-256 получен отдельно из доверенного источника',value=False,visible=False)
    app_update_proof=ft.Text('',size=11,color=D.MUTED,selectable=True,visible=False)
    app_update_apply=ft.Button('Подготовить обновление',disabled=True)
    app_update_check=ft.Button('Проверить пакет обновления',icon=ft.Icons.FIND_IN_PAGE_OUTLINED)

    def app_update_status(e=None):
        if e is not None:clear_app_update()
        try:
            if app_updater is None:raise ValueError('Updater unavailable')
            root=application_root()
            current=app_updater.root_manifest(root)
            state=app_updater.status(root)
            pending=(app_updater.state_dir(root)/'request.json').is_file()
            app_update_version.value='Установлена версия 1.0.0 · Preview {}'.format(current['preview'])
            blocked=pending or state['state'] not in ('idle','installed','rolled_back')
            app_update_check.disabled=app_update_state['busy'] or blocked
            if blocked:clear_app_update()
            if pending:app_update_notice.value='Запрос подготовлен. Закройте приложение и запустите scripts/UPDATE.bat apply.'
            elif state['state']=='installed':
                app_update_notice.value='Обновление завершено. Доступен откат к Preview {} через scripts/UPDATE.bat rollback.'.format(state['old']['preview'])
            elif state['state']=='rolled_back':
                app_update_notice.value='Предыдущая версия восстановлена.'
            elif state['state']!='idle':
                app_update_notice.value='Обнаружено прерванное обновление. Закройте приложение и запустите scripts/UPDATE.bat rollback.'
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):
            clear_app_update()
            app_update_version.value='Обновление доступно только для совместимой portable-сборки Preview 34 или новее.'
            app_update_check.disabled=True
        if e is not None:redraw()

    def clear_app_update(e=None):
        app_update_state['revision']+=1
        app_update_state['plan']=None
        app_update_source.value=app_update_source.visible=False
        app_update_proof.value=''
        app_update_proof.visible=False
        app_update_confirm.value=app_update_confirm.visible=False
        app_update_apply.disabled=True
        app_update_rows.value=''
        if e is not None:
            app_update_notice.value=''
            redraw()

    @archive_operation
    def preview_app_update(e=None):
        if app_updater is None or app_update_check.disabled or app_update_state['busy'] or profiles_busy():
            tell('Сначала завершите текущую загрузку и установку.')
            return
        clear_app_update()
        root=application_root()
        path=Path((app_update_path.value or '').strip().strip('"')).expanduser().absolute()
        digest=(app_update_hash.value or '').strip().lower()
        app_update_state['busy']=True
        app_update_check.disabled=True
        app_update_notice.value='Проверяется пакет обновления и установленные компоненты…'
        revision=app_update_state['revision']
        def work():
            try:return ('app_update_preview',app_updater.inspect(root,path,digest),None,revision)
            except Exception:return ('app_update_preview',None,'invalid',revision)
        background(work)
        redraw()

    def finish_app_update_preview(report,error,revision):
        app_update_state['busy']=False
        app_update_check.disabled=False
        stale=revision!=app_update_state['revision']
        clear_app_update()
        app_update_status()
        if app_update_check.disabled:
            redraw()
            return
        if stale:
            app_update_notice.value='Параметры изменились. Проверьте пакет заново.'
        elif error or report is None:
            app_update_notice.value='Пакет отклонён. Проверьте SHA-256, версию, совместимость runtime и неизменность установленных файлов.'
        elif (str(Path((app_update_path.value or '').strip().strip('"')).expanduser().absolute())!=report['package'] or
                (app_update_hash.value or '').strip().lower()!=report['sha256']):
            app_update_notice.value='Параметры изменились. Проверьте пакет заново.'
        else:
            app_update_state['plan']=report
            rows=report['changes']
            added=sum(r['old'] is None for r in rows)
            removed=sum(r['new'] is None for r in rows)
            app_update_notice.value='Preview {} → {} · новых: {} · замен: {} · удалений: {}.'.format(
                report['old']['preview'],report['new']['preview'],added,len(rows)-added-removed,removed)
            app_update_rows.value='\n'.join(('+' if r['old'] is None else '−' if r['new'] is None else '~')+' '+r['path'] for r in rows)
            app_update_proof.value='SHA-256: '+report['sha256']
            app_update_proof.visible=True
            app_update_source.visible=True
            app_update_confirm.visible=True
        redraw()

    def confirm_app_update(e=None):
        if app_update_state['busy']:
            app_update_state['revision']+=1
        app_update_apply.disabled=not bool(app_update_source.value and app_update_confirm.value
            and app_update_state['plan'] and not app_update_state['busy'])
        redraw()

    @archive_operation
    def stage_app_update(e=None):
        report=app_update_state['plan']
        if not report or not app_update_source.value or not app_update_confirm.value or profiles_busy() or app_update_state['busy']:return
        try:
            if (str(Path((app_update_path.value or '').strip().strip('"')).expanduser().absolute())!=report['package'] or
                    (app_update_hash.value or '').strip().lower()!=report['sha256']):
                raise ValueError('Stale preview')
            root=application_root()
            revision=app_update_state['revision']
            app_update_state['busy']=True
            app_update_check.disabled=app_update_apply.disabled=True
            app_update_notice.value='Повторно проверяется пакет перед подготовкой обновления…'
            def work():
                try:
                    current=app_updater.inspect(root,Path(report['package']),report['sha256'])
                    return ('app_update_stage',current,None,revision)
                except Exception:
                    return ('app_update_stage',None,'invalid',revision)
            background(work)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):
            clear_app_update()
            app_update_notice.value='Не удалось подготовить обновление. Проверьте пакет и состояние журнала.'
        redraw()

    def finish_app_update_stage(current,error,revision):
        app_update_state['busy']=False
        app_update_status()
        if app_update_check.disabled:
            redraw()
            return
        report=app_update_state['plan']
        try:
            if (error or report is None or current!=report or revision!=app_update_state['revision']
                    or not app_update_source.value or not app_update_confirm.value or profiles_busy()
                    or str(Path((app_update_path.value or '').strip().strip('"')).expanduser().absolute())!=report['package']
                    or (app_update_hash.value or '').strip().lower()!=report['sha256']):
                raise ValueError('Stale or changed update plan')
            app_updater.stage_request(application_root(),report)
            clear_app_update()
            app_update_status()
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):
            clear_app_update()
            app_update_notice.value='Не удалось подготовить обновление. Проверьте пакет и состояние журнала.'
        redraw()

    app_update_path.on_change=clear_app_update
    app_update_hash.on_change=clear_app_update
    app_update_source.on_change=confirm_app_update
    app_update_confirm.on_change=confirm_app_update
    app_update_apply.on_click=stage_app_update
    app_update_check.on_click=preview_app_update
    app_update_panel=ft.Container(bgcolor=D.SURFACE,border_radius=D.RADIUS,padding=10,content=ft.Column([
        ft.Text('Обновление приложения',weight=ft.FontWeight.BOLD,size=16),
        app_update_version,
        ft.Text('Укажите ZIP новой сборки и SHA-256 из доверенного источника. Runtime и загрузчик должны совпадать.',size=12,color=D.MUTED),
        ft.Text('SHA-256 проверяет целостность, но не подтверждает издателя. Подпись пакета не проверяется.',size=12,color=D.WARN),
        input_interactions.path_row(app_update_path,('zip',),'Выбрать пакет обновления ZIP'),app_update_hash,
        ft.Row([app_update_check,ft.TextButton('Обновить статус приложения',on_click=app_update_status)],wrap=True),
        app_update_notice,app_update_proof,app_update_rows,app_update_source,app_update_confirm,app_update_apply,
        ft.Text('Перед откатом завершите операции менеджеров. Старые версии могут не читать новые журналы. Не сбрасывайте неизвестный журнал в старой версии; сохраните записи и используйте совместимую версию.',size=11,color=D.WARN),
        ft.Text('После подготовки завершите все операции, закройте приложение и запустите scripts/UPDATE.bat. Команды apply, rollback, cancel, status. Папка data не заменяется; откат возвращает только программные файлы.',size=11,color=D.MUTED)
    ],spacing=6))
    app_update_status()

    def update_hotkey_tooltips(values):
        undo_button.tooltip=('Отменить действие ({})'.format(values['undo']) if values['undo'] else 'Отменить действие')
        redo=values['redo'] or values['redo_alt']
        redo_button.tooltip=('Повторить действие ({})'.format(redo) if redo else 'Повторить действие')
        nav_map={'start':'mods','downloads':'downloads','settings':'settings','logs':'logs'}
        for tab,button in nav_buttons:
            label=next(label for name,label,_ in tab_controls if name==tab)
            shortcut=values[nav_map[tab]] if tab in nav_map else ''
            button.tooltip=label+(' ('+shortcut+')' if shortcut else '')

    shortcut_settings=ShortcutSettings(STATE_DIR, path_row=input_interactions.path_row,
        guard=archive_operation, redraw=redraw, tell=tell, note=undo_history.note,
        on_bindings_changed=update_hotkey_tooltips)

    # One independently reviewed section per portable restore.
    backup_directory=STATE_DIR/'config'/'portable-backups'
    backup_legacy=STATE_DIR/'config'/'settings-backups'
    backup_state={'source':None,'plan':None,'rows':(), 'busy':False}
    backup_labels={'general':'Общие параметры','pace':'Темп загрузок','layout':'Внешний вид',
                   'hotkeys':'Горячие клавиши','profiles':'Игровые профили','collections':'Именованные подборки'}
    backup_export_labels={'general':'В копию: общие параметры','pace':'В копию: темп загрузок',
                          'layout':'В копию: внешний вид','hotkeys':'В копию: горячие клавиши',
                          'profiles':'В копию: игровые профили','collections':'В копию: подборки'}
    backup_groups={n:ft.Checkbox(label=label,value=True) for n,label in backup_export_labels.items()}
    backup_path=D.text_field(label='Файл резервной копии JSON',expand=True,dense=True)
    backup_info=ft.Text('Выберите разделы экспорта или откройте существующий пакет.',size=12,color=D.MUTED,selectable=True)
    backup_catalog_info=ft.Text('',size=12,color=D.MUTED)
    backup_picker=D.dropdown(label='Каталог резервных копий',width=450,options=[])
    backup_catalog_refresh=ft.TextButton('Обновить каталог копий')
    backup_pick=ft.TextButton('Открыть выбранную копию',disabled=True)
    backup_section=D.dropdown(label='Раздел для восстановления',options=[],width=300)
    backup_details=ft.Column(spacing=3)
    backup_confirm=D.confirmation_checkbox(label='Подтверждаю восстановление показанного раздела',value=False,visible=False)
    backup_apply=ft.Button('Восстановить раздел копии',disabled=True)

    def backup_blocked():
        return backup_state['busy'] or profiles_busy() or app_update_state['busy'] or maintenance_state['busy']

    def clear_backup_plan(e=None):
        backup_state['plan']=None
        backup_details.controls=[]
        backup_confirm.visible=backup_confirm.value=False
        backup_apply.disabled=True
        if e is not None:redraw()

    def clear_backup_source(e=None):
        clear_backup_plan()
        backup_state['source']=None
        backup_section.options=[]
        backup_section.value=None
        if e is not None:
            backup_info.value='Откройте пакет для проверки формата и SHA-256.'
            redraw()

    def backup_source_path():
        return Path((backup_path.value or '').strip().strip('"')).expanduser().absolute()

    def backup_current(section):
        if section in transfers.CATEGORIES:return backups.settings_current(CONFIG_FILE,transfer_values(),section)
        if section=='hotkeys':
            return shortcut_settings.backup_current()
        if section=='profiles':
            if profile_state['error'] or profile_store.load()!=profile_state['registry']:raise ValueError('Profile storage changed')
            return backups.profile_current(profile_store,profile_state['registry'],current_profile_snapshot())
        if section=='collections':return named_collections.portable_snapshot()
        raise ValueError('Unsupported section')

    def show_backup_source():
        clear_backup_source()
        try:
            path=backup_source_path()
            doc,stamp=backups.read(path)
            backup_state['source']=(path,stamp)
            backup_section.options=[ft.dropdown.Option(n,backup_labels[n]) for n in backups.SECTIONS if n in doc['sections']]
            backup_section.value=backup_section.options[0].key
            names=' · '.join(screen.text(backup_labels[n]) for n in backups.SECTIONS if n in doc['sections'])
            backup_info.value='Пакет версии 1: SHA-256 совпадает. Разделы: {}'.format(names)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError,OverflowError):
            backup_info.value='Пакет отклонён: несовместимый формат, повреждение или недоступный файл.'
        redraw()

    @archive_operation
    def open_backup_source(e=None):
        if backup_blocked():return
        show_backup_source()

    @archive_operation
    def export_backup(e=None):
        if backup_blocked():return
        try:
            selected=tuple(n for n,ctrl in backup_groups.items() if ctrl.value)
            values=transfer_values() if any(n in transfers.CATEGORIES for n in selected) else {}
            bindings=backup_current('hotkeys')['values'] if 'hotkeys' in selected else {}
            registry=backup_current('profiles')['registry'] if 'profiles' in selected else {}
            records=backup_current('collections')['records'] if 'collections' in selected else {}
            doc=backups.capture(selected,values,bindings,registry,records)
            dest=backups.publish(backup_directory,doc)
            backup_path.value=str(dest)
            show_backup_source()
            undo_history.note('backup_export')
            backup_catalog_info.value='Резервная копия создана: {}'.format(dest)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError,OverflowError):
            backup_catalog_info.value='Не удалось создать копию. Проверьте разделы, настройки и сохранённые данные.'
        redraw()

    @archive_operation
    def refresh_backup_catalog(e=None):
        if backup_blocked():return
        backup_state['busy']=True
        backup_catalog_refresh.disabled=True
        backup_pick.disabled=True
        backup_catalog_info.value='Проверяется каталог резервных копий…'
        def work():
            try:return ('backup_catalog',*backups.catalog(backup_directory,backup_legacy,legacy_packs=STATE_DIR/'packs'))
            except Exception:return ('backup_catalog',(),True)
        background(work);redraw()

    def finish_backup_catalog(rows,partial):
        backup_state['busy']=False
        backup_catalog_refresh.disabled=False
        backup_state['rows']=rows
        states={'verified':'SHA-256 совпадает','legacy':'Старый формат без контрольной суммы',
                'invalid':'Повреждено или несовместимо','unchecked':'Не проверено'}
        backup_picker.options=[]
        for i,row in enumerate(rows):
            date=time.strftime('%Y-%m-%d %H:%M',time.localtime(row.modified))
            backup_picker.options.append(ft.dropdown.Option(str(i),date+' · '+size_text(row.size)+' · '+screen.text(states[row.state])+' · '+row.path.name))
        backup_picker.value=None
        backup_pick.disabled=True
        backup_catalog_info.value='Копий в отчёте: {} · размер: {}'.format(len(rows),size_text(sum(row.size for row in rows)))
        if partial:backup_catalog_info.value+=' · '+screen.text('Каталог проверен частично.')
        redraw()

    def selected_backup():
        try:
            index=int(backup_picker.value)
            return backup_state['rows'][index] if index>=0 else None
        except (TypeError,ValueError,IndexError):return None

    def choose_backup(e=None):
        row=selected_backup()
        backup_pick.disabled=not bool(row and row.state in ('verified','legacy'))
        redraw()

    @archive_operation
    def open_catalog_backup(e=None):
        if backup_blocked():return
        row=selected_backup()
        if row is None:return
        try:
            if row.state=='verified':
                if backups.read(row.path)[1]!=row.stamp:raise ValueError('Stale catalog')
                backup_path.value=str(row.path)
                show_backup_source()
            elif row.state=='legacy':
                data,stamp=transfers.read_json(row.path)
                if stamp!=row.stamp:raise ValueError('Stale catalog')
                groups=transfers.validate_payload(data)['categories']
                for n,ctrl in transfer_groups.items():ctrl.value=n in groups
                transfer_path.value=str(row.path)
                preview_transfer()
                backup_catalog_info.value='Старая копия открыта в разделе переноса настроек.'
            else:return
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            backup_catalog_info.value='Копия изменилась или недоступна. Обновите каталог.'
        redraw()

    @archive_operation
    def preview_backup_restore(e=None):
        clear_backup_plan()
        try:
            if backup_blocked():raise ValueError('Busy')
            path=backup_source_path()
            section=backup_section.value
            report=backups.inspect(path,section,backup_current(section))
            if backup_state['source']!=(path,report.stamp):raise ValueError('Stale source')
            backup_state['plan']=report
            backup_info.value='Изменений: {} · новых записей: {} · пропущено: {}'.format(len(report.changes),len(report.additions),len(report.skipped))
            field_labels={'language':'Язык / Language','notify_enabled':'Уведомления','auto_scan':'Автопоиск вкладок',
                'updates_auto':'Автопроверка обновлений модов','requirements_mode':'Требования модов','download_pace':'Темп скачивания','download_slots':'Одновременные загрузки',
                'pace_gap':'Интервал между стартами, секунд','pace_batch':'Файлов до длинной паузы','pace_rest':'Длинная пауза, минут',
                'pace_daily':'Файлов за сутки, не больше','list_collapsed':'Список свёрнут','setup_hidden':'Инструкция скрыта','download_panel_hidden':'Панель загрузки скрыта'}
            field_labels.update(shortcut_settings.labels)
            def display(v):return screen.text('Да' if v is True else 'Нет' if v is False else str(v))
            lines=[ft.Text(screen.text(field_labels.get(k,k))+' · '+display(old)+' → '+display(new),size=12,selectable=True) for k,old,new in report.changes]
            if report.additions:
                doc,stamp=backups.read(path)
                if stamp!=report.stamp:raise ValueError('Stale source')
                selected_names=set(report.additions)
                for row in doc['sections'][section]:
                    if row['name'] not in selected_names:continue
                    state=row['workspace'] if section=='profiles' else row['record']
                    games=' · '.join(sorted({m['game'] for m in state['mods']}))
                    if section=='profiles':games=row['game']
                    lines.append(ft.Text(screen.text('Добавить: {} · игра: {} · модов: {} · выбрано: {}').format(
                        row['name'],games,len(state['mods']),sum(v['selected'] for v in state['choices'].values())),size=12,color=D.GOOD,selectable=True))
            reasons={'duplicate':'Такая запись уже есть','duplicate_content':'Такое содержимое уже есть',
                     'name_conflict':'Конфликт имени; перезапись запрещена','limit':'Достигнут лимит записей'}
            lines.extend(ft.Text(name+' · '+screen.text(reasons[reason]),size=12,color=D.WARN,selectable=True) for name,reason in report.skipped)
            if lines:backup_details.controls=[ft.Column(lines,height=min(300,max(50,len(lines)*28)),scroll=ft.ScrollMode.AUTO)]
            backup_confirm.visible=report.actionable
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError,OverflowError):
            clear_backup_plan()
            backup_info.value='Предпросмотр недоступен. Повторно откройте пакет и проверьте состояние приложения.'
        redraw()

    def confirm_backup_restore(e=None):
        report=backup_state['plan']
        backup_apply.disabled=not bool(report and report.actionable and backup_confirm.value)
        redraw()

    @archive_operation
    def restore_backup(e=None):
        report=backup_state['plan']
        if not (report and report.actionable and backup_confirm.value) or backup_blocked():return
        committed=False
        try:
            section=report.section
            if backup_source_path()!=report.path or backup_section.value!=section:raise ValueError('Stale controls')
            with undo_history.lock:
                current=backup_current(section)
                if section in transfers.CATEGORIES:
                    previous,values=backups.restore_settings(report,CONFIG_FILE,transfer_values(),backup_directory)
                    committed=True
                    undo_history.retire({'settings'})
                    history_selection.update(sequence=None,plan=None)
                    history_travel_confirm.value=False
                    clear_transfer()
                    apply_transfer_values(values)
                elif section=='hotkeys':
                    previous,(bindings,stamp)=shortcut_settings.restore_backup(report,backup_directory)
                    committed=True
                    shortcut_settings.accept_saved(bindings,stamp)
                elif section=='profiles':
                    previous,registry=backups.restore_profiles(report,profile_store,profile_state['registry'],current,backup_directory)
                    committed=True
                    profile_state['registry']=registry
                    clear_profile_import()
                    refresh_profile_panel()
                elif section=='collections':
                    previous=backups.restore_collections(report,named_collections,current,backup_directory)
                    committed=True
                    if collection_panel.visible:refresh_collection_picker()
                else:raise ValueError('Unsupported section')
                undo_history.note('backup_restore')
                clear_backup_plan()
                backup_state['rows']=()
                backup_picker.options=[];backup_picker.value=None;backup_pick.disabled=True
                backup_info.value='Раздел восстановлен. Копия перед изменением: {}'.format(previous)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError,OverflowError):
            clear_backup_plan()
            backup_info.value=('Раздел записан, но интерфейс не обновлён. Перезапустите приложение.' if committed else
                'Восстановление остановлено. Повторите предварительный просмотр.')
        redraw()

    backup_picker.on_select=choose_backup
    backup_pick.on_click=open_catalog_backup
    backup_catalog_refresh.on_click=refresh_backup_catalog
    backup_path.on_change=clear_backup_source
    backup_section.on_select=clear_backup_plan
    backup_confirm.on_change=confirm_backup_restore
    backup_apply.on_click=restore_backup
    backup_panel=ft.Container(bgcolor=D.SURFACE,border_radius=D.RADIUS,padding=10,content=ft.Column([
        ft.Text('Менеджер резервных копий',weight=ft.FontWeight.BOLD,size=16),
        ft.Text('Переносимые копии не содержат полей ключей, токенов, локальных путей, очередей и журналов. Имена и ссылки модов сохраняются. SHA-256 проверяет целостность, а не автора.',size=12,color=D.MUTED),
        ft.Row(list(backup_groups.values()),wrap=True),
        ft.Button('Создать резервную копию разделов',icon=ft.Icons.SAVE_OUTLINED,on_click=export_backup),
        ft.Row([backup_catalog_refresh,backup_picker,backup_pick],wrap=True),
        backup_catalog_info,backup_path,
        ft.Button('Проверить пакет резервной копии',on_click=open_backup_source),
        backup_section,ft.Button('Просмотреть восстановление раздела',on_click=preview_backup_restore),
        backup_info,backup_details,backup_confirm,backup_apply,
        ft.Text('Один раздел за подтверждение. Профили и подборки только добавляются без активации и замены. Копия перед изменением не удаляет добавленные записи. Старые копии настроек открываются в прежнем разделе.',size=12,color=D.MUTED),
    ],spacing=6))

    def paint_collection_rows():
        chosen = collection_selection['name']
        existing={row.content.data:row for row in collection_rows.controls
                  if isinstance(row,ft.Semantics) and isinstance(row.content,ft.Button)}
        rows=[]
        for name,count in collection_records:
            row=existing.get(name)
            if row is None:
                button=ft.Button(data=name,tooltip=name,style=D.navigation_style(),
                    elevation=0,height=44,on_click=lambda e,name=name:choose_collection(name),
                    content=ft.Row([ft.Icon(ft.Icons.FOLDER_OUTLINED,size=18,color=D.ACCENT),
                        ft.Text(name,expand=True,max_lines=1,overflow=ft.TextOverflow.ELLIPSIS,color=D.TEXT),
                        ft.Text(str(count),size=12,color=D.MUTED)],spacing=8))
                row=ft.Semantics(content=button,selected=False)
            row.selected=name==chosen
            button=row.content
            button.bgcolor=D.SELECTED if row.selected else D.FIELD
            button.content.controls[0].icon=ft.Icons.CHECK_CIRCLE if row.selected else ft.Icons.FOLDER_OUTLINED
            button.content.controls[2].value=str(count)
            rows.append(row)
        if len(collection_rows.controls)!=len(rows) or any(a is not b for a,b in zip(collection_rows.controls,rows)):
            collection_rows.controls[:]=rows
        if not collection_records:
            collection_rows.controls[:] = [ft.Container(padding=8, content=ft.Text(
                'Пока нет сохранённых списков', size=13, color=D.MUTED))]
        collection_rows.height = min(188, max(52, len(collection_records)*48 + 8))
        update_workflow_controls()

    def choose_collection(name):
        if name in {name for name, _ in collection_records}:
            collection_selection['name'] = name
            paint_collection_rows()
            redraw()

    def refresh_collection_picker():
        try:
            collection_records[:]=named_collections.summaries(game=active_profile_game())
            names = [name for name, _ in collection_records]
            if collection_selection['name'] not in names:
                collection_selection['name'] = names[0] if names else None
            collection_status.value = '' if names else 'Соберите моды и сохраните список под именем.'
        except (OSError, ValueError):
            collection_records.clear()
            collection_selection['name'] = None
            collection_status.value = 'Не удалось прочитать сохранённые списки. Исходный файл не изменён.'
        collection_status.visible = bool(collection_status.value)
        paint_collection_rows()

    def toggle_collections(e=None):
        trace.emit('ui.action', step='collections')
        collection_panel.visible = not collection_panel.visible
        if collection_panel.visible:
            bookmark_options.visible = import_options.visible = False
            ui_actions.cancel()
            picker_request['id'] = None
            refresh_collection_picker()
        redraw()

    def save_named_collection(update=False):
        trace.emit('ui.action', step='collection_update' if update else 'collection_save')
        if workflow['running']:
            tell('Поиск или загрузка уже выполняется. Для остановки нажмите «Отмена».')
            return
        name = collection_selection['name'] if update else (collection_name.value or '').strip()
        if not name or not plan.items:
            tell('Введите название списка и добавьте хотя бы один мод.')
            return
        choices = {ident: (choice.selected, choice.target, file_preferences.get(ident, FileChoice()))
                   for ident, choice in plan.choices.items()}
        try:
            before = named_collections.record(name) if update else None
            name = named_collections.save(name, plan.items, choices, update=update)
            after = named_collections.record(name)
            if before != after:
                def restore_collection(expected, replacement):
                    named_collections.restore_record(name, expected, replacement)
                    refresh_collection_picker()
                undo_history.push(Action('collection_update' if update else 'collection_save', lambda: restore_collection(after,before), lambda: restore_collection(before,after), name))
            collection_selection['name'] = name
            refresh_collection_picker()
            collection_name.value = ''
            tell('Список сохранён. Галочки, версии и назначения сохранены вместе с ним.')
        except FileExistsError:
            tell('Список с таким именем уже существует. Выберите его и нажмите «Сохранить изменения списка».')
        except (OSError, ValueError, KeyError):
            tell('Не удалось сохранить список. Проверьте имя и доступ к папке программы.')

    def load_named_collection(e=None):
        trace.emit('ui.action', step='collection_load')
        if workflow['running']:
            tell('Поиск или загрузка уже выполняется. Для остановки нажмите «Отмена».')
            return
        if not collection_selection['name']:
            tell('Выберите сохранённый список.')
            return
        try:
            items, choices = named_collections.load(collection_selection['name'])
            if add(items, 'Источник списка: мои списки', saved=choices):
                collection_panel.visible = False
                refresh_workflow()
        except (OSError, ValueError, KeyError):
            tell('Не удалось открыть сохранённый список. Исходный файл не изменён.')

    def toggle_help(e=None):
        trace.emit('ui.action', step='help')
        help_panel.visible = not help_panel.visible
        redraw()

    def open_pace_settings(e=None):
        settings_focus['value']='pace'
        change_tab('settings')

    def open_key_settings(e=None):
        persist_config(silent=True)
        for panel,opened in ((profile_create_section,False),(profile_select_section,False),(profile_nexus_section,True)):
            sem,body=panel.content.controls
            body.visible=sem.expanded=opened
            sem.content.content.controls[0].icon=ft.Icons.EXPAND_MORE if opened else ft.Icons.CHEVRON_RIGHT
        change_tab('profiles')

    async def bring_workspace_forward():
        # Only an explicit import asks to raise the desktop window, never a snapshot.
        try:
            page.window.minimized = False
            page.update()
            await page.window.to_front()
        except Exception:
            pass
        focus_workspace(page.title)

    def show_bookmark_import(e=None):
        trace.emit('ui.action', step='bookmark_picker')
        if workflow['running']:
            tell('Поиск или загрузка уже выполняется. Для остановки нажмите «Отмена».')
            return
        bookmark_options.visible = not bookmark_options.visible
        if bookmark_options.visible:
            import_options.visible = False
            collection_panel.visible = False
            sources = snapshots.sources(max_age=120)
            request = ui_actions.request(sources, mode=source_mode.value)
            trace.emit('ui.bookmark_open_requested' if request else 'ui.bookmark_open_unavailable', profile_count=len(sources))
            picker_request['id'] = request
            picker_status.value = ('Открываем закладки в подключённом браузере…' if request else
                                   'Откройте меню расширения и выберите закладки нужного профиля.')
        else:
            ui_actions.cancel()
            picker_request['id'] = None
        redraw()

    def show_import_options(e=None):
        trace.emit('ui.action', step='links')
        import_options.visible = not import_options.visible
        if import_options.visible:
            collection_panel.visible = False
            bookmark_options.visible = False
            ui_actions.cancel()
            picker_request['id'] = None
        redraw()

    def bookmark_browser_setup(e=None):
        ui_actions.cancel()
        picker_request['id'] = None
        bookmark_options.visible = False
        import_options.visible = False
        open_browser_setup()

    def toggle_destination_options(e=None):
        trace.emit('ui.action', step='destination_settings')
        describe_managers()
        settings_focus['value'] = 'destination'
        change_tab('settings')

    def open_manage_installations(e=None):
        invalidate_rollback()
        trace.emit('ui.action', step='manage_installations')
        settings_focus['value'] = 'manual'
        refresh_managed()
        change_tab('settings')

    def toggle_download_panel(e=None):
        layout['download_panel_hidden'] = not layout['download_panel_hidden']
        trace.emit('ui.action', step='download_panel', state='hidden' if layout['download_panel_hidden'] else 'shown')
        download_panel.visible = not layout['download_panel_hidden']
        download_panel_toggle.content = 'Показать загрузку' if layout['download_panel_hidden'] else 'Скрыть загрузку'
        persist_config(silent=True)
        redraw()

    def open_nexus_key_page(e=None):
        open_mod_page('https://www.nexusmods.com/settings/api-keys')

    # Short help belongs behind Info, not in the primary working area.
    help_panel = ft.Container(visible=False, border_radius=D.RADIUS, padding=16,
        bgcolor=D.SURFACE, content=ft.Column([
            ft.Row([ft.Text('Как пользоваться', weight=ft.FontWeight.BOLD, size=16, expand=True),
                    ft.TextButton('Закрыть', on_click=toggle_help)]),
            ft.Text('1. Выберите источник модов и режим списка.', size=13),
            ft.Text('2. Выберите нужные моды и назначение для каждого.', size=13),
            ft.Text('3. Нажмите «Скачать выбранные».', size=13),
            ft.Divider(color=D.BORDER),
            ft.Text('Для фоновых вкладок подключите расширение браузера. Автоматические действия на сайте требуют разрешения Nexus Mods. Вход и проверку выполняет пользователь.',
                    size=12, color=D.MUTED),
            ft.TextButton('Где получить API-ключ Nexus', on_click=open_nexus_key_page),
        ], spacing=8))
    api_notice_title = ft.Text('API-ключ Nexus не обязателен', size=15, weight=ft.FontWeight.BOLD,
                               color=D.WARN)
    api_notice = ft.Container(visible=False,
        bgcolor=D.ERROR_SURFACE, border_radius=D.RADIUS, padding=14,
        border=ft.Border.all(1, D.ERROR_BORDER),
        content=ft.Column([
            api_notice_title,
            ft.Row([
                ft.Button('Настроить Nexus', icon=ft.Icons.SETTINGS, on_click=open_key_settings),
                ft.TextButton('Получить API-ключ', on_click=open_nexus_key_page),
            ], spacing=8),
        ], spacing=9))
    bookmark_options = ft.Container(visible=False, border_radius=D.RADIUS, bgcolor=D.SURFACE, padding=14,
        content=ft.Column([
            ft.Text('Импорт из закладок', weight=ft.FontWeight.W_600, size=16),
            picker_status,
            ft.Text('Откройте Nexus Tab Collector в браузере → «Выбрать моды из закладок». Читайте закладки браузера или откройте экспортированный HTML-файл. Найдите и отметьте нужные моды, затем передайте список в программу.', size=13, color=D.MUTED),
            ft.Row([
                ft.TextButton('Настроить подключение браузера', icon=ft.Icons.EXTENSION, on_click=bookmark_browser_setup),
                ft.TextButton('Закрыть', on_click=show_bookmark_import),
            ], wrap=True, spacing=8),
        ], spacing=8))
    import_options = ft.Container(visible=False, border_radius=D.RADIUS,
        bgcolor=D.SURFACE, padding=14,
        content=ft.Column([
            ft.Row([ft.Text('Добавить моды вручную', weight=ft.FontWeight.W_600, expand=True),
                    ft.TextButton('Закрыть', on_click=show_import_options)]),
            link_field,
            ft.Button('Добавить ссылки', icon=ft.Icons.ADD_LINK, on_click=add_text),
            ft.Divider(color=D.BORDER),
            ft.Text('Загрузить или сохранить список JSON', size=12, color=D.MUTED),
            pack_path,
            ft.Button('Открыть JSON', on_click=pack_load),
            ft.Button('Сохранить список JSON', on_click=pack_save),
        ], spacing=9))
    collection_panel = ft.Container(visible=False, bgcolor=D.SURFACE, padding=14, border_radius=D.RADIUS,
        content=ft.Column([
            ft.Row([ft.Text('Мои сохранённые списки', weight=ft.FontWeight.W_600, expand=True),
                    ft.TextButton('Закрыть', on_click=toggle_collections)]),
            collection_status,
            ft.Container(content=collection_rows, bgcolor=D.SURFACE, border_radius=D.RADIUS, border=ft.Border.all(1, D.BORDER)),
            ft.Row([collection_load_button, collection_update_button], wrap=True, spacing=8),
            ft.Divider(color=D.BORDER, height=10),
            ft.Row([ft.Container(content=collection_name, expand=True),
                    ft.Button('Сохранить новый список', icon=ft.Icons.SAVE, on_click=lambda e: save_named_collection())], wrap=False, spacing=8),
            ft.Text('Сохраняются моды, галочки, версии и назначения.', size=12, color=D.MUTED),
        ], spacing=8))
    destination_options_panel = ft.Container(visible=False, bgcolor=D.SURFACE,
        border_radius=D.RADIUS, padding=16,
        content=ft.Column([
            ft.Text('Настроить место установки', weight=ft.FontWeight.BOLD, size=15),
            manager_status,
            ft.Text('Mod Organizer 2', weight=ft.FontWeight.W_600),
            ft.Text('Файл появляется во вкладке Downloads с данными Nexus. Простой мод сразу ставится и включается, если MO2 закрыт. '
                    'Мод с установщиком или при открытом MO2 ждёт двойного щелчка в Downloads.', color=D.MUTED, size=12),
            mo2_ini,
            ft.Row([ft.Button('Найти MO2', icon=ft.Icons.SEARCH, on_click=find_mo2),
                    ft.Button('Открыть MO2', icon=ft.Icons.OPEN_IN_NEW, on_click=open_mo2)], spacing=10, wrap=True),
            mo2_profile,
            ft.Button('Найти профили MO2', on_click=refresh_mo2_profiles),
            ft.Text('Vortex', weight=ft.FontWeight.W_600),
            ft.Text('Закрытый Vortex запускается с нужной игрой и сам устанавливает файл. Открытый на этой игре тоже. Если в нём открыта '
                    'другая игра, файл кладётся в загрузки нужной, а Install нажимаете вы. Так мод не попадёт в чужую игру.',
                    color=D.MUTED, size=12),
            vortex_exe,
            ft.Row([ft.Button('Найти Vortex', icon=ft.Icons.SEARCH, on_click=find_vortex_program),
                    ft.Button('Проверить Vortex', on_click=check_vortex),
                    ft.Button('Открыть Vortex', icon=ft.Icons.OPEN_IN_NEW, on_click=open_vortex)], spacing=10, wrap=True),
            vortex_folder,
            ft.Text('Папка игры', weight=ft.FontWeight.W_600),
            game_folder,
            ft.Button('Сохранить пути', on_click=store_config),
        ], spacing=10))

    browser_guide_browser = D.dropdown(
        label='Какой браузер подключить?', value='edge', width=270,
        options=[ft.dropdown.Option(code, setup.name) for code, setup in BROWSERS.items()],
        # Flet 0.80+: Dropdown selection uses on_select; on_change was removed.
        on_select=render_browser_steps)
    browser_guide_exe = D.text_field(label='EXE браузера (необязательно)',
        hint_text='Укажите файл, если браузер установлен в нестандартной папке', expand=True, data='edge')
    browser_guide_steps = ft.Column(spacing=10)
    browser_guide_note = ft.Text('', size=12, color=D.WARN)
    browser_guide_path = ft.Text('', size=12, color=D.MUTED, selectable=True)
    # Open by itself on the first start, when the browser has never been connected.
    browser_setup_panel = ft.Container(
        visible=not browser_paired['value'] and not layout['setup_hidden'], bgcolor=D.SURFACE, border_radius=D.RADIUS, padding=18,
        content=ft.Column([
            ft.Row([
                ft.Icon(ft.Icons.EXTENSION, color=D.ACCENT),
                ft.Text('Подключение браузера — один раз', weight=ft.FontWeight.BOLD, size=17, expand=True),
                ft.TextButton('Скрыть инструкцию', icon=ft.Icons.CLOSE, on_click=toggle_browser_setup),
            ], spacing=10),
            ft.Text('Расширение передаёт программе только ссылки на моды Nexus Mods. Код копировать не нужно. '
                    'Если вы перенесли папку программы, загрузите расширение заново из нового места.',
                    color=D.MUTED, size=13),
            browser_guide_browser,
            input_interactions.path_row(browser_guide_exe, ('exe',), 'Выбрать EXE браузера'),
            ft.TextButton('Наглядная инструкция с примерами экранов',
                icon=ft.Icons.MENU_BOOK, on_click=open_browser_visual_guide),
            browser_guide_steps,
            browser_guide_note,
            browser_guide_path,
            ft.Row([
                ft.Button('Открыть расширения', icon=ft.Icons.OPEN_IN_BROWSER,
                          on_click=open_selected_browser_extensions),
                ft.Button('Показать папку', icon=ft.Icons.FOLDER_OPEN,
                          on_click=show_selected_extension_folder),
                ft.Button('Проверить связь', icon=ft.Icons.REFRESH,
                          on_click=check_browser_connection),
            ], wrap=True, spacing=8),
            browser_guide_status,
        ], spacing=13))

    browser_line = ft.Container(padding=ft.Padding.symmetric(horizontal=12, vertical=6), bgcolor=D.SURFACE, border_radius=D.RADIUS,
        content=ft.Column([
            helper_status,
        ], spacing=0))

    manager_button = ft.IconButton(ft.Icons.SETTINGS, tooltip='Настроить MO2 / Vortex / папку игры',
                                   on_click=toggle_destination_options)
    source_mode.on_select = change_source_mode
    list_toggle.on_click = toggle_workspace_list
    collection_load_button.on_click = load_named_collection
    collection_update_button.on_click = lambda e: save_named_collection(update=True)

    download_panel_toggle = ft.TextButton('Показать загрузку' if layout['download_panel_hidden'] else 'Скрыть загрузку',
                                         icon=ft.Icons.EXPAND_MORE, on_click=toggle_download_panel)
    download_panel = ft.Container(bgcolor=D.SURFACE, padding=12, border_radius=D.RADIUS,
                                  visible=not layout['download_panel_hidden'])

    download_section_title=ft.Text('3. Загрузка',size=14,weight=ft.FontWeight.W_600)
    def make_start():
        update_browser_status(draw=False)
        start_button.content = 'Вкладки'
        start_button.tooltip = 'Открытые вкладки'
        start_button.icon = ft.Icons.SEARCH
        start_button.bgcolor = D.FIELD
        start_button.color = D.TEXT
        start_button.on_click = start_workflow
        download_selected_button.on_click = download_selected
        select_all_button.on_click = lambda e: select_all_workflow(len(plan.chosen()) != len(plan.items))
        cancel_button.on_click = cancel_workflow
        resume_button.on_click = resume_auto
        secondary_style = ft.ButtonStyle(bgcolor=D.FIELD, color=D.TEXT)
        download_panel.content = ft.Column([
            ft.Row([download_section_title, target_for_all,
                    download_selected_button, cancel_button, manager_button,
                    ft.IconButton(ft.Icons.SPEED,tooltip='Настроить темп скачивания',on_click=open_pace_settings)], wrap=True, spacing=8),
            ft.Row([ft.Container(content=workflow_summary, expand=True),
                    ft.TextButton('Скачанные файлы', icon=ft.Icons.FOLDER_OPEN_OUTLINED,
                                  on_click=lambda e: change_tab('downloads'))], spacing=8),
            workspace_batch_count,batch_progress,
        ], spacing=6)
        workspace_sources.controls=[
            source_mode,
            ft.Row([start_button,
                    ft.TextButton('Закладки', icon=ft.Icons.FOLDER_OUTLINED, tooltip='Закладки браузера',
                                  style=secondary_style, on_click=show_bookmark_import),
                    ft.Button('Ссылки / JSON', icon=ft.Icons.ADD_LINK, on_click=show_import_options,
                              bgcolor=D.FIELD, color=D.TEXT),
                    ft.TextButton('Мои списки', icon=ft.Icons.LIST_ALT,
                                  style=secondary_style, on_click=toggle_collections)],
                   wrap=True, spacing=8),
            ft.Row([ft.TextButton('Подключить браузер (инструкция)',icon=ft.Icons.EXTENSION,on_click=toggle_browser_setup)],wrap=True,spacing=D.GAP),
            list_source,
            bookmark_options,
            import_options,
            collection_panel,
            browser_line,
        ]
        return ft.Column([
            ft.Column(data='workspace_scroll',controls=[
                ft.Row([
                    ft.Text('Мои моды',size=D.TITLE_SIZE,weight=ft.FontWeight.BOLD),
                    ft.Container(expand=True,content=profile_context),
                    ft.TextButton('Профили',tooltip='Открыть отдельный раздел управления профилями.',on_click=lambda e:change_tab('profiles')),
                    ft.IconButton(ft.Icons.INFO_OUTLINE,tooltip='Как пользоваться',on_click=toggle_help),
                ],spacing=D.GAP),
                profile_context_notice,
                ft.Container(bgcolor=D.SURFACE,padding=8,border_radius=D.RADIUS,
                    content=ft.Column([
                        ft.Row([ft.Text('1. Источники модов',size=14,weight=ft.FontWeight.W_600,expand=True),
                                workspace_source_toggle],spacing=D.GAP),
                        workspace_sources,
                    ],spacing=6)),
                premium_notice,
                api_notice,
                disk_notice,
                requirements_banner,
                help_panel,
                browser_setup_panel,
                ft.Container(bgcolor=D.SURFACE, padding=10, border_radius=D.RADIUS,
                    content=ft.Row([ft.Text('2. Рабочий список', size=14, weight=ft.FontWeight.W_600),
                                    workflow_count, select_all_button, list_toggle],
                                   wrap=True, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)),
                workspace_navigation,
                workflow_rows,
            ], scroll=ft.ScrollMode.AUTO, expand=True, spacing=8, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
            ft.Row([download_panel_toggle,
                    ft.TextButton('Управление установленными модами', icon=ft.Icons.BUILD_OUTLINED, on_click=open_manage_installations),
                    ft.TextButton('Мои установки и откат',icon=ft.Icons.RESTORE,on_click=open_recovery_management)],
                   wrap=True, spacing=6),
            download_panel,
        ], expand=True, spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)


    # A dedicated, simple support-oriented log screen. No live API keys,
    # full URLs, filenames or cookies can appear: TraceLog stores allowlisted data.
    log_filter = D.dropdown(label='Показать', width=185, value='main',
        options=[ft.dropdown.Option('main', 'Главное'),
                 ft.dropdown.Option('all', 'Все события'),
                 ft.dropdown.Option('error', 'Ошибки'),
                 ft.dropdown.Option('warning', 'Предупреждения'),
                   ft.dropdown.Option('success', 'Успешные события'),
                   ft.dropdown.Option('info', 'Информация'),
                 ft.dropdown.Option('browser', 'Браузер'),
                 ft.dropdown.Option('download', 'Загрузки'),
                 ft.dropdown.Option('app', 'Программа')])
    log_filter.tooltip='Фильтр событий журнала; не влияет на очередь загрузки.'
    log_current_only=ft.Checkbox(label='Только текущий запуск',value=False,
                                 tooltip='Скрыть события предыдущих запусков, не удаляя журнал.')
    log_headline = ft.Text('', color=D.MUTED, size=13)
    log_badge_text = ft.Text('', size=11, color=D.ON_PRIMARY, weight=ft.FontWeight.BOLD)
    log_badge = ft.Container(content=log_badge_text, bgcolor=D.ERROR_SOLID, border_radius=D.RADIUS, visible=False,
                             padding=ft.Padding.symmetric(horizontal=6, vertical=0), tooltip='Новые события журнала')
    seen_log = {'keys': set()}

    def refresh_log_badge(records=None, acknowledge=False):
        records = trace.read_recent(350) if records is None else records
        current = {(r.get('ts'), r.get('event'), str(r.get('data'))) for r in records
                   if event_severity(r) in ('error','warning')}
        if acknowledge or active['tab']=='logs':
            seen_log['keys'] = current
        unread = current - seen_log['keys']
        errors = sum(1 for r in records if event_severity(r)=='error' and
                     (r.get('ts'),r.get('event'),str(r.get('data'))) in unread)
        label = str(min(len(unread),99)) + ('+' if len(unread)>99 else '')
        color = D.ERROR_SOLID if errors else D.WARNING_SOLID
        changed = (log_badge.visible != bool(unread) or log_badge_text.value != label or log_badge.bgcolor != color)
        log_badge.visible = bool(unread)
        log_badge_text.value = label
        log_badge.bgcolor = color
        return changed
    log_diagnosis = ft.Text('', color=D.MUTED, size=13)
    log_live=ft.Text('',color=D.TEXT,size=D.BODY_SIZE,weight=ft.FontWeight.W_600)
    log_wait=ft.Text('',color=D.MUTED,size=D.CAPTION_SIZE,visible=False)
    log_advice=ft.Text('',color=D.MUTED,size=D.CAPTION_SIZE,selectable=True)
    log_advice_area=ft.Column([ft.Text('Рекомендация для последнего показанного события:',size=D.CAPTION_SIZE,weight=ft.FontWeight.W_600),log_advice],spacing=3,visible=False)
    log_stage_panel=ft.Container(bgcolor=D.SURFACE,border_radius=D.RADIUS,padding=12,content=ft.Column([
        ft.Text('Состояние загрузок сейчас',weight=ft.FontWeight.W_600,size=D.SECTION_SIZE),
        log_live,log_wait],spacing=4))
    log_details_panel=ft.Column([log_diagnosis,log_advice_area],spacing=4,visible=False)
    def toggle_log_details(e=None):
        log_details_panel.visible=not log_details_panel.visible
        log_details_toggle.icon=ft.Icons.EXPAND_LESS if log_details_panel.visible else ft.Icons.EXPAND_MORE
        log_details_semantics.expanded=log_details_panel.visible
        redraw()
    log_details_toggle=ft.TextButton('Последний этап и рекомендации',icon=ft.Icons.EXPAND_MORE,on_click=toggle_log_details)
    log_details_semantics=ft.Semantics(content=log_details_toggle,expanded=False)
    log_rows = ft.Column(data='log_event_rows',spacing=7)
    log_row_cache={}
    log_empty=ft.Container(padding=15,bgcolor=D.SURFACE,border_radius=D.RADIUS,
        content=ft.Text('Пока нет событий для этого фильтра.',color=D.MUTED))
    log_hint = ft.Text('События записываются автоматически при работе программы.',
                       size=12, color=D.MUTED)

    def refresh_log_view(e=None,*,draw=True):
        if active['tab']!='logs':return
        if e is not None:
            trace.emit('ui.log_refresh')
        try:
            all_records = trace.read_recent(350)
            changed=refresh_log_badge(all_records, acknowledge=True)
            current_records=[r for r in all_records if r.get('run_id')==trace.run_id]
            records = current_records if log_current_only.value else all_records
            scoped=records
            chosen = log_filter.value or 'main'
            if chosen == 'main':
                records = [r for r in records if is_main_event(r.get('event', ''))]
            elif chosen in ('error','warning','success','info'):
                records = [r for r in records if event_severity(r)==chosen]
            elif chosen != 'all':
                records = [r for r in records if classify_event(r.get('event','')) == chosen]
            visible = records[-90:]
            total_errors = sum(event_severity(r)=='error' for r in scoped)
            total_warnings = sum(event_severity(r)=='warning' for r in scoped)
            headline='Событий по фильтру: {} из {} · Ошибок: {} · Предупреждений: {} · На экране: {}'.format(len(records),len(scoped),total_errors,total_warnings,len(visible))
            diagnosis='Последний записанный этап текущего запуска: '+last_download_stage(current_records)
            transfers,waiting,occupied,reason,delay=jobs.scheduling_status()
            live='Слоты: {} из {} · Передачи приложения: {} · Ожидают: {}'.format(occupied,jobs.max_workers,transfers,waiting)
            if not workflow['running'] and not occupied and not waiting:
                live='Нет активных загрузок.'
            wait_text=''
            if reason=='capacity':
                wait_text='Следующая загрузка ждёт свободного слота.'
            elif reason=='resources':
                wait_text='Система не выделила дополнительные потоки. Очередь продолжится с доступными потоками.'
            elif reason in ('gap','cooldown'):
                wait_text='{}: {}'.format(WAIT_TEXT[reason],clock_text(delay))
            if workflow['running'] and auto_free.remaining() and not auto_free.has_leased():
                browser_delay,browser_reason=auto_free.wait_status()
                if browser_delay>0 and browser_reason in WAIT_TEXT:
                    wait_text='{}: {}'.format(WAIT_TEXT[browser_reason],clock_text(browser_delay))
                elif not wait_text and not jobs.has_capacity():
                    wait_text='Следующая загрузка ждёт свободного слота.'
            advice=''
            if records and (action:=log_action(records[-1])):
                advice=action
            for field,value in ((log_headline,headline),(log_diagnosis,diagnosis),(log_live,live),(log_wait,wait_text),(log_advice,advice)):
                if source_text(field)!=value:
                    field.value=value
                    changed=True
            for field,value in ((log_wait,wait_text),(log_advice_area,advice)):
                if field.visible!=bool(value):
                    field.visible=bool(value)
                    changed=True
            retained={}
            rows=[]
            occurrences={}
            for rec in reversed(visible):
                # Full record and duplicate ordinal, not timestamp alone.
                signature=json.dumps(rec,sort_keys=True,ensure_ascii=False)
                ordinal=occurrences.get(signature,0)
                occurrences[signature]=ordinal+1
                key=(signature,ordinal)
                if key in log_row_cache:
                    retained[key]=log_row_cache[key]
                    rows.append(retained[key])
                    continue
                severity = event_severity(rec)
                color = D.BAD if severity == 'error' else D.WARN if severity == 'warning' else D.GOOD if severity == 'success' else D.MUTED
                stamp = local_clock(rec.get('ts', ''))
                level={'error':'Ошибка','warning':'Предупреждение','success':'Успешно','info':'Информация'}[severity]
                glyph={'error':ft.Icons.ERROR_OUTLINE,'warning':ft.Icons.WARNING_AMBER_ROUNDED,'success':ft.Icons.CHECK_CIRCLE_OUTLINE,'info':ft.Icons.INFO_OUTLINE}[severity]
                details = rec.get('data',{})
                fields = []
                for field_name in ('job_id','mod_id','file_id','step','state','result','reason','http_status','area'):
                    if field_name in details:
                        val = str(details[field_name])
                        if field_name == 'job_id': val = val[:8]
                        fields.append(f'{field_name}: {val}')
                if 'frames' in rec:
                    fields += [f"{x['file']}:{x['line']}" for x in rec['frames'] if isinstance(x,dict)]
                row=ft.Container(
                    bgcolor=D.ERROR_SURFACE if severity=='error' else D.WARNING_SURFACE if severity=='warning' else D.SURFACE, border_radius=D.RADIUS, padding=10,
                    content=ft.Column([
                        ft.Row([ft.Text(stamp, color=D.SUBTLE, width=68, size=12),
                                ft.Icon(glyph,size=16,color=color,tooltip=level),
                                ft.Text(describe_event(rec), color=D.TEXT, size=13,expand=True)], spacing=7),
                        ft.Text(level, color=color, size=D.CAPTION_SIZE),
                        ft.Text('  ·  '.join(fields), visible=bool(fields),
                                color=D.SUBTLE, size=11, selectable=True)
                    ],spacing=3))
                retained[key]=row
                rows.append(row)
            if not rows:rows=[log_empty]
            if len(rows)!=len(log_rows.controls) or any(a is not b for a,b in zip(rows,log_rows.controls)):
                log_rows.controls[:]=rows
                changed=True
            log_row_cache.clear()
            log_row_cache.update(retained)
            hint = ('События автоматически записываются в data/logs/download-trace.jsonl. '
                              'Отчёт ZIP предназначен для передачи специалисту; приватные ссылки не сохраняются.')
            if source_text(log_hint)!=hint:
                log_hint.value=hint
                changed=True
            if draw and changed and active['tab']=='logs':redraw()
        except Exception as exc:
            trace.emit_exception(exc, area='ui')
            log_headline.value = 'Не удалось прочитать журнал. Проверьте папку data/logs.'
            log_diagnosis.value=''
            log_live.value='Не удалось обновить состояние загрузок.'
            log_wait.visible=log_advice_area.visible=False
            log_rows.controls.clear()
            log_row_cache.clear()
            if draw and active['tab']=='logs':redraw()

    log_filter.on_select = refresh_log_view
    log_current_only.on_change = refresh_log_view

    def make_logs():
        trace.emit('ui.log_opened')
        refresh_log_view(draw=False)
        return ft.Column([
            ft.Text('Журнал работы', size=D.TITLE_SIZE, weight=ft.FontWeight.BOLD),
            ft.Text('Здесь видно, что делает программа и на каком этапе остановилось скачивание.',
                    size=13, color=D.MUTED),
            ft.Row([log_filter,log_current_only],wrap=True,spacing=D.GAP),
            ft.Row([ft.Button('Обновить',icon=ft.Icons.REFRESH,on_click=refresh_log_view,tooltip='Обновить список'),
                    ft.Button('Сохранить отчёт ZIP',icon=ft.Icons.SAVE,on_click=export_diagnostics),log_details_semantics],wrap=True,spacing=D.GAP),
            log_stage_panel,log_details_panel,
            log_headline,
            log_rows,
            section('Как получить отчёт об ошибке',[
                ft.Text('1. Запустите скачивание.  2. При остановке откройте «Журнал».  '
                        '3. Проверьте последние строки.  '
                        '4. Нажмите «Сохранить отчёт ZIP» и отправьте файл diagnostics-for-support.zip.',
                        size=D.CAPTION_SIZE,color=D.TEXT),
                log_hint,
            ],opened=False,refresh=redraw),
        ],data='log_screen',expand=True,scroll=ft.ScrollMode.AUTO,spacing=D.GAP,horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    def make_profiles():
        return ft.Column([
            ft.Row([ft.Text('Управление игровыми профилями',size=D.TITLE_SIZE,weight=ft.FontWeight.BOLD,expand=True),
                    ft.TextButton('Мои моды',icon=ft.Icons.VIEW_LIST_ROUNDED,
                                  tooltip='Открыть рабочий список активного профиля.',on_click=lambda e:change_tab('start'))],spacing=8),
            ft.Text('Список, выбор файлов и назначения сохраняются для каждого профиля отдельно. Скачанные архивы остаются общими.',
                    color=D.MUTED,size=13),
            ft.Column([profile_active,profile_busy_hint,profile_notice,profile_discard_row,profile_create_section,profile_select_section,profile_nexus_section,profile_paths_section,profile_import_panel],scroll=ft.ScrollMode.AUTO,expand=True,
                      horizontal_alignment=ft.CrossAxisAlignment.STRETCH,spacing=12),
        ],expand=True,spacing=10,horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    tab_controls = [
        ('start','Мои моды',ft.Icons.VIEW_LIST_ROUNDED),
        ('profiles','Профили',ft.Icons.ACCOUNT_CIRCLE_OUTLINED),
        ('downloads','Загрузки',ft.Icons.DOWNLOADING_ROUNDED),
        ('settings','Настройки',ft.Icons.TUNE_ROUNDED),
        ('logs','Журнал',ft.Icons.RECEIPT_LONG),
    ]
    nav_buttons = []
    nav_semantics = {}
    def change_tab(tab, *, persist=True):
        # No surprise loss of fields when moving between screens.
        if persist:persist_config(silent=True)
        input_interactions.navigate()
        invalidate_rollback()
        active['tab'] = tab
        if tab!='start':
            workflow_rows.controls.clear()
            row_memory.clear()
        if tab!='downloads':
            library.controls.clear()
            library_state['delete_stamps']={}
            pending_delete.update(path=None,stamp=None,fingerprint=None)
            active_jobs.controls.clear()
            active_job_rows.clear()
            history_area.controls.clear()
            history_job_rows.clear()
        if tab!='logs':
            log_rows.controls.clear()
            log_row_cache.clear()
        trace.emit('ui.navigation', step=tab)
        main_area.controls.clear()
        main_area.controls.append({'start':make_start,'profiles':make_profiles,'downloads':make_downloads,'settings':make_settings,'logs':make_logs}[tab]())
        for name, b in nav_buttons:
            b.bgcolor = D.SELECTED if name == tab else D.SIDEBAR
            nav_semantics[name].selected = name == tab
            b.content.controls[0].color = D.ACCENT if name == tab else D.MUTED
            b.content.controls[1].color = D.TEXT if name == tab else D.MUTED
        if tab=='profiles':
            bound_mo2_state['context']=None
            refresh_manager_profiles(draw=False)
        if tab in ('profiles','start'):
            refresh_profile_panel(draw=False)
        if tab == 'downloads':
            refresh_library()
        elif tab=='start':
            refresh_workflow()
        else:
            redraw()

    def navigate_sidebar(tab):
        # Internal navigation may deliberately rebuild the current screen
        # (language or settings changes). Re-selecting a sidebar tab does not.
        if tab!=active['tab']:
            change_tab(tab)

    downloads_count = ft.Text('', size=11, color=D.CANVAS, weight=ft.FontWeight.BOLD)
    downloads_badge = ft.Container(content=downloads_count, bgcolor=ACCENT, border_radius=D.RADIUS, visible=False,
                                   padding=ft.Padding.symmetric(horizontal=6, vertical=0), tooltip='Вышли новые версии')
    for name, label, icon in tab_controls:
        marks = [downloads_badge] if name == 'downloads' else [log_badge] if name=='logs' else [settings_alert] if name=='settings' else []
        nav_buttons.append((name, ft.Button(data={'kind':'navigation','tab':name},tooltip=label,
            content=ft.Row([ft.Icon(icon, color=D.MUTED, size=19,tooltip=label),
                ft.Text(label, size=D.BODY_SIZE, weight=ft.FontWeight.W_600,expand=True,
                        max_lines=2,overflow=ft.TextOverflow.ELLIPSIS), *marks], spacing=D.GAP),
            style=D.navigation_style(), bgcolor=D.SIDEBAR, elevation=0,
            on_click=lambda e, t=name: navigate_sidebar(t))))
        nav_semantics[name]=ft.Semantics(content=nav_buttons[-1][1],label=label,selected=False)

    language_buttons = {code: ft.Button(content=ft.Text(label, size=12, weight=ft.FontWeight.W_600),
                                           data={'kind':'language','code':code}, style=D.navigation_style(language=True), elevation=0,
                                           tooltip={'en':'English','uk':'Українська','ru':'Русский'}[code], on_click=lambda e, chosen=code: set_language(chosen))
                        for code, label in (('en', 'EN'), ('uk', 'UA'), ('ru', 'RU'))}
    language_semantics={code:ft.Semantics(content=button,label=button.tooltip,selected=False)
                        for code,button in language_buttons.items()}
    paint_language_switch()
    brand_text=ft.Column([ft.Text('NEXUS TAB',size=18,weight=ft.FontWeight.BOLD),
                         ft.Text('INSTALLER',size=10,color=D.SUBTLE)],spacing=0)
    brand=ft.Row([ft.Icon(ft.Icons.EXTENSION_ROUNDED,color=D.ACCENT,size=27,
                         tooltip='Nexus Tab Installer'),brand_text],spacing=D.GAP)
    language_row=ft.Row(list(language_semantics.values()),wrap=True,spacing=4,run_spacing=4)
    version_label=ft.Text(PORTABLE_LABEL,color=D.SUBTLE,size=12)
    sidebar_browser_label=ft.Container(expand=True,content=side_browser_text)
    sidebar_browser_button=ft.Button(data='sidebar_browser_setup',on_click=lambda e: open_browser_setup(),style=D.navigation_style(),bgcolor=D.SIDEBAR,elevation=0,
        tooltip='Подключить браузер (инструкция)',content=ft.Row([side_browser_dot,sidebar_browser_label],spacing=6))
    sidebar=ft.Container(data='main_sidebar',width=D.SIDEBAR_WIDTH,bgcolor=D.SIDEBAR,padding=12,
        content=ft.Column([
            brand,
            ft.Container(height=14),
            *nav_semantics.values(),
            ft.Container(expand=True),
            sidebar_browser_button,
            language_row,version_label,
        ],expand=True,spacing=6))
    compact_state={'value':None}

    def resize_navigation(e=None,*,draw=True):
        width=getattr(e,'width',None) if e is not None else page.width
        if type(width) not in (int,float) or width<=0:
            width=page.window.width
        compact=D.compact_navigation(width)
        if compact_state['value']==compact:return
        compact_state['value']=compact
        workflow_summary.max_lines=1 if compact else 2
        download_section_title.visible=not compact
        download_panel.padding=8 if compact else 12
        status.max_lines=1 if compact else 2
        sidebar.width=D.COMPACT_SIDEBAR_WIDTH if compact else D.SIDEBAR_WIDTH
        sidebar.padding=8 if compact else 12
        brand_text.visible=not compact
        brand.alignment=ft.MainAxisAlignment.CENTER if compact else ft.MainAxisAlignment.START
        for name,button in nav_buttons:
            # Flutter merges the icon tooltip and visible caption into the
            # native button name. Keep the icon name only when caption hidden.
            # Use the original source for ScreenLanguage on every resize.
            button.content.controls[0].tooltip=next(label for tab,label,_ in tab_controls if tab==name) if compact else None
            label=button.content.controls[1]
            label.visible=not compact
            label.expand=not compact
            button.style=D.navigation_style(compact=compact)
            button.content.spacing=4 if compact else D.GAP
            button.content.alignment=ft.MainAxisAlignment.CENTER if compact else ft.MainAxisAlignment.START
        sidebar_browser_label.visible=not compact
        sidebar_browser_label.expand=not compact
        sidebar_browser_button.style=D.navigation_style(compact=compact)
        sidebar_browser_button.content.alignment=ft.MainAxisAlignment.CENTER if compact else ft.MainAxisAlignment.START
        sidebar_browser_button.content.spacing=0 if compact else 6
        side_browser_dot.tooltip=(source_text(side_browser_text) or None) if compact else None
        language_row.spacing=2 if compact else 4
        language_row.alignment=ft.MainAxisAlignment.CENTER if compact else ft.MainAxisAlignment.START
        for button in language_buttons.values():
            button.style=D.navigation_style(compact=compact,language=True)
            button.width=28 if compact else None
            button.height=32 if compact else None
        version_label.value=VERSION_LABEL if compact else PORTABLE_LABEL
        version_label.tooltip=PORTABLE_LABEL
        if draw:redraw()

    frame = ft.Row([
        sidebar,
        ft.Container(expand=True, padding=D.PAGE_PADDING,
            content=ft.Column([
                ft.Row([undo_button, redo_button, ft.TextButton('История действий', icon=ft.Icons.HISTORY, on_click=toggle_action_history),
                        ft.TextButton('Расположение файлов', icon=ft.Icons.FOLDER_OPEN_OUTLINED, on_click=open_locations)], wrap=True, spacing=4, run_spacing=4),
                action_panel,
                server_notice,
                history_notice,
                pairing_banner,
                attention_banner,
                main_area,
                ft.Container(padding=ft.Padding.symmetric(horizontal=12, vertical=8), bgcolor=D.SURFACE, border_radius=D.RADIUS,
                    content=ft.Semantics(live_region=True,content=ft.Row([status_icon,status],spacing=D.GAP,vertical_alignment=ft.CrossAxisAlignment.CENTER))),
            ], expand=True, spacing=10))
    ], expand=True, spacing=0)
    screen_roots.append(frame)
    resize_navigation(draw=False)
    page.on_resize=resize_navigation
    page.add(frame)
    source_mode.tooltip='При замене новый источник заменяет список. При объединении моды добавляются без дублей.'
    workspace_query.tooltip='Фильтр по названию, игре или ID мода. Не удаляет моды из списка.'
    target_for_all.tooltip='Назначение для всех модов списка. Проверьте путь и профиль менеджера.'
    link_field.tooltip='Вставьте ссылки на страницы модов Nexus Mods, по одной на строку.'
    pack_path.tooltip='JSON-файл списка модов для сохранения или загрузки.'

    collection_name.tooltip='Имя сохраняемого списка. Архивы не копируются.'
    download_selected_button.tooltip='Начать загрузку отмеченных модов с выбранными версиями и назначениями.'
    select_all_button.tooltip='Изменить выбор всех модов рабочего списка, включая другие страницы.'
    key.tooltip='Личный ключ Nexus Mods для разрешённых API-запросов. Не передавайте его другим.'
    remember_key.tooltip='Сохранённый ключ хранится без шифрования в папке data.'

    auto_free_opt.tooltip='Разрешение автоматических действий сайта. Включайте только с разрешения Nexus Mods.'
    folder.tooltip='Дополнительная папка для копирования скачанных архивов.'
    mo2_ini.tooltip='Путь к установленному MO2 или его файлу конфигурации.'
    mo2_profile.tooltip='Профиль Mod Organizer 2 для выбранного назначения установки.'
    vortex_exe.tooltip='Путь к исполняемому файлу установленного Vortex.'

    vortex_folder.tooltip='Общая папка Downloads Vortex: файлы распределяются по игровым подпапкам. Допустима папка нужной игры. Пустое значение использует стандартное расположение при подключении EXE.'
    game_folder.tooltip='Папка Data игры для поддерживаемой прямой установки. Проверьте путь перед установкой.'
    pace_choice.tooltip='Паузы между загрузками. Ни один режим не гарантирует отсутствие ограничений сайта.'
    browser_download_folder.tooltip='Папка, куда браузер сохраняет скачанные файлы.'
    language_choice.tooltip='Язык интерфейса сохраняется между запусками.'


    workspace_game.tooltip='Показывать моды только выбранной игры. Скрытые моды остаются в списке.'
    workspace_selected.tooltip='Показывать все, отмеченные или неотмеченные моды. Выбор не изменяется.'
    workspace_sort.tooltip='Меняет порядок отображения, а не сохранённый список или очередь.'
    workspace_reset.tooltip='Очистить поиск и фильтры, восстановить исходный порядок.'



    library_query.tooltip='Поиск по имени файла, названию мода, игре и идентификаторам Nexus.'
    library_game.tooltip='Показать файлы выбранной игры. Файлы на диске не изменяются.'
    library_format.tooltip='Фильтр по формату файла, не проверка содержимого архива.'
    library_status.tooltip='Фильтр по результатам проверки целостности, не по безопасности модов.'
    library_sort.tooltip='Изменить порядок файлов только на экране.'

    library_group.tooltip='Показать архивы по сессиям, играм или единым списком.'
    library_save.tooltip='Сохранить фильтры и сортировку для следующих запусков, без выбора файлов.'
    library_reset.tooltip='Вернуть исходный вид библиотеки и снять выбор файлов.'
    library_select_page.tooltip='Отметить доступные архивы текущей страницы для проверки, не для удаления.'
    library_clear_selection.tooltip='Снять отметки проверки, не удаляя файлы.'

    library_verify_selection.tooltip='Проверить целостность выбранных архивов. Это не антивирусная проверка.'
    integrity_scan.tooltip='Проверить поддерживаемые архивы библиотеки независимо от фильтров.'



    def keyboard_action(e):
        command=shortcut_settings.action(e,editing=input_interactions.editing_active)
        if command in ('undo','redo'):
            replay_action(command=='redo')
        elif command in ('mods','downloads','settings','logs'):
            tab='start' if command=='mods' else command
            if active['tab']!=tab:change_tab(tab)
        elif command=='history':
            toggle_action_history()
        elif command in ('select_all','clear_selection'):
            if active['tab']=='start' and not profiles_busy(queue=False):
                select_all_workflow(command=='select_all')
        elif command=='refresh_library':
            if active['tab']=='downloads':refresh_library()
    page.on_keyboard_event = keyboard_action
    update_hotkey_tooltips(shortcut_settings.active_bindings)
    if browser_setup_panel.visible:
        render_browser_steps()
    restore_initial_profile()
    change_tab('start')
    refresh_library()
    refresh_present()
    if moved_archives:
        tell(f"Старые файлы разложены по папкам сессий: {plural(moved_archives, 'файл', 'файла', 'файлов')}.")
    # Restore before the loopback server accepts new imports or snapshots.
    if os.path.lexists(PATHS['unfinished']):
        try:
            if profile_state['error']:raise ValueError('Recovery owner mismatch')
            unfinished,resume_choices=load_recovery(PATHS['unfinished'],
                expected_profile=profile_state['registry']['active'],expected_game=active_profile_game())
            if unfinished:
                trace.emit('ui.mods_restored', count=len(unfinished))
                scoped=profile_state['registry']['active']!=profiles.DEFAULT
                add(unfinished, 'Источник списка: восстановленная очередь', append=scoped)
                pending_keys={identity(item) for item in unfinished}
                for item in plan.items:
                    choice = resume_choices.get(identity(item))
                    plan.update(item, selected=identity(item) in pending_keys, target=choice[0] if choice else None)
                    if choice:
                        file_preferences[identity(item)] = choice[1]
                auto_scan['done'] = True
                save_choices()
                workflow_summary.value = (f'Прошлая загрузка не закончилась, её список восстановлен: {len(unfinished)} модов. '
                                          'Нажмите «Скачать выбранные», уже скачанные файлы будут пропущены.')
                refresh_workflow()
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            trace.emit_exception(exc, area='startup')
            auto_scan['done'] = True
            tell('Не удалось восстановить очередь. Файл восстановления сохранён; проверьте журнал.')
    refresh_profile_panel()
    render_native_install_queue()
    redraw()
    server = None
    try:
        server = ImportServer(('127.0.0.1', PORT), server_factory(token, incoming, snapshots, pairing, auto_free, trace,
                                                                  language=lambda: screen.language, ui_actions=ui_actions))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        trace.emit('server.started')
    except OSError as exc:
        trace.emit('server.start_failed', reason='port_unavailable')
        server_notice.visible = True
        server_notice.content.value = (f'Не удалось запустить подключение браузеров (порт {PORT}). '
                                       'Закройте старые окна Nexus Tab Installer и перезапустите программу. '
                                       f'Подробности: {exc}')
        tell(f'Не удалось запустить импорт вкладок: порт {PORT} занят. {exc}')
        redraw()

    async def process_queue():
        import asyncio
        import time
        browser_poll_tick = 0
        last_redraw = 0.0
        progress_dirty=False
        attention_said = {'value': ''}
        while True:
            try:
                browser_poll_tick += 1
                if browser_poll_tick % 3 == 0:
                    poll_manager_bridge()
                    advance_native_install_queue()
                advance_history_travel()
                if picker_request['id']:
                    result = ui_actions.status(picker_request['id'])
                    if result in ('opened', 'failed', 'expired'):
                        picker_request['id'] = None
                        trace.emit('ui.bookmark_opened' if result=='opened' else 'ui.bookmark_open_failed', status='ok' if result=='opened' else 'timeout' if result=='expired' else 'failed')
                        if result == 'opened':
                            focus_bookmark_picker()
                        picker_status.value = ('Закладки открыты в браузере. Отметьте моды и нажмите «Передать выбранные моды».' if result == 'opened' else
                                               'Браузер не подтвердил открытие. Откройте закладки через значок расширения.')
                        redraw()
                if workflow['running'] != awake['value']:
                    # A batch of many files takes hours: Windows must not fall asleep.
                    awake['value'] = workflow['running']
                    set_keep_awake(awake['value'])
                if browser_poll_tick % 3 == 0:
                    if sync_history_notice():redraw()
                    needed = auto_free.attention() if workflow['running'] else ''
                    account_context()
                    premium_now = account_state['premium'] is True or (workflow['running'] and auto_free.premium_seen)
                    progress_changed=update_batch_progress()
                    if (needed != attention_said['value'] or premium_now != premium_notice.visible or progress_changed):
                        if needed and needed != attention_said['value']:
                            announce('Нужно ваше действие', needed)
                        attention_said['value'] = needed
                        attention_text.value = needed
                        attention_banner.visible = bool(needed)
                        premium_notice.visible = premium_now
                        update_workflow_controls()
                        redraw()
                if browser_poll_tick % 3 == 0 and workflow['running'] and not auto_free.has_leased():
                    pause_seconds, pause_reason = auto_free.wait_status()
                    left = auto_free.remaining()
                    if pause_seconds > 0 and left:
                        workflow_summary.value = (f'{WAIT_TEXT[pause_reason]}: {clock_text(pause_seconds)}. Осталось файлов: {left}, '
                                                  f'примерно {duration_text(pacer.estimate(left))} без учёта самих загрузок.')
                        redraw()
                if browser_poll_tick % DISK_WATCH_TICKS == 0 and workflow['running']:
                    warn_about_disk(through_browser=bool(auto_free_opt.value))
                if browser_poll_tick % 3 == 0 and active['tab'] == 'downloads' and (workflow['running'] or now_area.visible):
                    refresh_jobs(archives=[r.archive for r in library_state['rows']])
                if browser_poll_tick % 15 == 0 and active['tab']=='downloads':
                    poll_library_background()
                if browser_poll_tick % 15 == 0:
                    if active['tab'] == 'logs':
                        refresh_log_view()
                    elif refresh_log_badge():
                        redraw()
                if browser_poll_tick % 10 == 0 and workflow['running']:
                    state = auto_free.state()
                    trace.emit('ui.heartbeat', count=len(state['jobs']), stage='active' if state['enabled'] else 'waiting')
                if browser_poll_tick % 15 == 0:
                    helper_changed = update_helper_status()
                    if active['tab'] == 'start':
                        if helper_changed and auto_free.has_live_helper() and source_text(status).startswith(('Разрешение выдано', 'Разрешение принято')):
                            tell('Канал загрузок отвечает. Теперь можно запускать выбранные файлы.',severity='success')
                        onboarding_closed = finish_browser_onboarding()
                        if browser_setup_panel.visible:
                            check_browser_connection()
                        elif helper_changed or onboarding_closed:
                            redraw()
                    elif helper_changed:
                        redraw()
                # With a connected extension the browser reports its files itself;
                # polling Downloads as well could deliver the same archive twice.
                if (browser_poll_tick % 7 == 0 and len(free_queue) and browser_download_watcher.pending
                        and not auto_free.has_live_helper()):
                    for game, mid, fid, path in browser_download_watcher.poll():
                        incoming.put(('browser_archive', game, mid, fid, path))
                # Browser protocol handler writes validated links to a local inbox.
                # Polling keeps all UI modifications on the Flet event loop.
                # Do not consume expiring NXM links before an API key is available.
                if key.value and key.value.strip() and not (workflow['current'] and workflow['current'].cancelled.is_set()):
                    for path, nxm_uri in pending_nxm():
                        if import_nxm(uri=nxm_uri):
                            acknowledge_nxm(path)
                if waiting_for_helper['value'] and workflow['running'] and auto_free.has_live_helper():
                    # Pending jobs are claimed by the extension on its own poll.
                    waiting_for_helper['value'] = False
                    workflow_summary.value = 'Расширение подключено: браузер начинает скачивание файлов.'
                    refresh_workflow()
                if browser_poll_tick % 10 == 0:
                    # A browser that stopped answering: retry its file elsewhere.
                    expired = auto_free.tick()
                    if expired:
                        handle_auto_outcome(expired)
                    # Safety net: an error in one handler must not leave the batch open.
                    finish_if_done()
                if auto_free.stalled_page(threshold=45) and not stall_warning['value']:
                    stall_warning['value'] = True
                    pending_step = next((j['step'] for j in auto_free.state()['jobs']
                                         if j['state'] == 'leased'), 'Открываем страницу')
                    workflow_summary.value = (
                        f'Браузер давно не сообщал о ходе загрузки (этап «{pending_step}»). '
                        'Если окно браузера закрыто или свёрнуто, откройте его — задание будет повторено автоматически.')
                    refresh_workflow()
                elif stall_warning['value'] and not auto_free.stalled_page(threshold=45):
                    stall_warning['value'] = False
                if (auto_free.needs_browser(grace=45) and workflow['running']
                        and not waiting_for_helper['value']):
                    waiting_for_helper['value'] = True
                    workflow_summary.value = ('Файлы ждут браузер, но расширение Nexus Tab Collector не отвечает. '
                                              f'Откройте браузер с установленным расширением (версия {REQUIRED_EXTENSION}) — '
                                              'загрузка продолжится сама.')
                    refresh_workflow()
                changed = library_changed = list_changed = False
                drain_deadline=time.monotonic()+.045
                for event_index in range(128):
                    if event_index and time.monotonic()>=drain_deadline:break
                    try:
                        value = incoming.get_nowait()
                    except queue.Empty:
                        break
                    if isinstance(value, list):
                        add(value)
                    elif isinstance(value, tuple):
                        typ, *args = value
                        if typ == 'bookmark_import':
                            items, mode, result = args
                            if result.set_running_or_notify_cancel():
                                try:
                                    result.set_result(import_bookmarks(items, mode))
                                except Exception as exc:
                                    result.set_result((500, {'error': 'import_failed'}))
                                    trace.emit_exception(exc, area='bookmark_import')
                        elif typ == 'pair_request':
                            update_pairing_requests()
                            check_browser_connection()
                        elif typ == 'browser_sync':
                            trace.emit('ui.browser_sync_received')
                            if not browser_paired['value']:
                                browser_paired['value'] = True
                                persist_config(silent=True)
                            # Pairing status must update immediately after a
                            # successful snapshot. Previously the onboarding
                            # screen could keep saying 'not connected' until
                            # the user pressed Check connection again.
                            finish_browser_onboarding()
                            if browser_setup_panel.visible:
                                check_browser_connection()
                            if snapshots.sources(max_age=120) and not plan.items and not workflow['running']:
                                tell('Получены свежие вкладки расширения. Можно нажать «Вкладки».',severity='success')
                                # Once per launch: later the person decides when the list changes.
                                found_tabs = snapshots.collect(max_age=120) if auto_scan_opt.value and not auto_scan['done'] else []
                                if found_tabs:
                                    auto_scan['done'] = True
                                    add(found_tabs, 'Источник списка: открытые вкладки')
                            update_browser_status()  # last: it also sends all of the above to the window
                        elif typ == 'auto_free_update':
                            state = auto_free.state()
                            trace.emit('ui.auto_update', count=len(state['jobs']))
                            session = workflow['current']
                            if session is not None and workflow['running'] and not session.cancelled.is_set():
                                total = len(state['jobs'])
                                finished = sum(1 for j in state['jobs'] if j['state'] in ('confirmed', 'failed'))
                                for j in state['jobs']:
                                    if j['state'] != 'leased':
                                        continue
                                    item = session_item(session, j['game'], j['mod_id'])
                                    detail = f"попытка {j['attempts']}" if j['attempts'] > 1 else ''
                                    if j['total']:
                                        detail = f"{j['bytes'] * 100 // j['total']} %"
                                    if item is not None:
                                        session.set_status(item, 'Браузер: ' + (j['step'] or 'работает'), detail)
                                    workflow_summary.value = (f'Браузер: файл {min(finished + 1, total)} из {total}. '
                                                              + ('Нужно ваше действие, подробности вверху окна.'
                                                                 if auto_free.attention() else (j['step'] or '')))
                                if state['paused']:
                                    workflow_summary.value = 'Загрузка приостановлена, подробности вверху окна.'
                            refresh_workflow()
                        elif typ == 'auto_outcome':
                            handle_auto_outcome(args[0])
                        elif typ == 'history_write_failed':
                            # Disk failure must not stop a batch or crash the diagnostics handler.
                            try:
                                trace.emit_exception(args[0], area='queue')
                            except OSError:
                                pass
                            sync_history_notice()
                            redraw()
                        elif typ == 'job':
                            changed = True
                            jobid = args[0]
                            # Acknowledge before inspecting the mutable job state,
                            # so a concurrent transfer can schedule another wake-up.
                            job_notifications.acknowledge(jobid)
                            job = jobs.items.get(jobid)
                            # A final state is handled exactly once.
                            settled_now = (job is not None and jobid not in settled_jobs
                                           and job.state in ('finished','failed','cancelled','interrupted'))
                            if settled_now:
                                settled_jobs.add(jobid)
                                library_changed = True
                                trace.emit('ui.download_job_terminal', state=job.state)
                                undo_history.note({'finished':'download_file','failed':'download_failed','cancelled':'download_cancelled','interrupted':'download_failed'}[job.state],
                                                  f'{Path(job.filename).name} · {job.game} #{job.mod_id} · #{job.file_id}', failed=job.state in ('failed','interrupted'))
                            # A terminal event consumes the route. Any asynchronous
                            # delivery owns its own captured session until completion.
                            route = job_routes.pop(jobid,None) if settled_now else None
                            if settled_now and route and job.state in ('failed', 'cancelled'):
                                item, _target, session, _options = route
                                if session is workflow['current'] and not session.cancelled.is_set():
                                    if (job.state == 'failed' and job.fallback == 'browser'
                                            and (auto_free.requeue(job.game, job.mod_id, job.file_id,
                                                                   transfer='browser', task=job.task)
                                                 or auto_free.add([{'game': job.game, 'mod_id': job.mod_id,
                                                                    'file_id': job.file_id, 'task': job.task}]))):
                                        # The CDN or API refused outside the browser:
                                        # let the browser itself get the file instead.
                                        trace.emit('ui.direct_link_rejected', mod_id=job.mod_id, file_id=job.file_id)
                                        job.fallback = ''
                                        session.set_status(item, 'Повтор: скачивание средствами браузера')
                                    else:
                                        session.set_status(item, 'Ошибка загрузки' if job.state == 'failed' else 'Отменено', job.error[:180])
                                        if job.task:
                                            session.finish(job.task, False)
                                    refresh_workflow()
                            if settled_now and route and job.state == 'finished':
                                item, target, session, options = route
                                installing_jobs.add(jobid)
                                if session is workflow['current'] and not session.cancelled.is_set():
                                    session.set_status(item, 'Устанавливается' if target not in ('library','vortex') else 'Обработка архива')
                                def finish_archive(job=job, item=item, target=target, session=session, options=options):
                                    if session.cancelled.is_set():
                                        return ('delivered', job.id, item, 'Отменено', '', session)
                                    try:
                                        archive_path = Path(job.directory) / safe_name(job.filename)
                                        record_archive(archive_path, item['game'], item['mod_id'], job.file_id)
                                        stage, detail = verify_for_delivery(archive_path,{**item,'download_file_id':job.file_id},target,options,session)
                                        return ('delivered', job.id, item, stage, detail, session)
                                    except Exception as exc:
                                        return ('delivered', job.id, item, 'Ошибка установки', str(exc), session)
                                background(finish_archive)
                            if settled_now and not route and job.state == 'finished':
                                # Standalone NXM also receives a persisted verification result.
                                installing_jobs.add(jobid)
                                def finish_nxm(job=job):
                                    path=Path(job.directory)/safe_name(job.filename)
                                    try:
                                        record_archive(path,job.game,job.mod_id,job.file_id)
                                        check_saved_archive(path,job.game)
                                    except (OSError,ValueError,DownloadError):
                                        trace.emit('ui.action',step='archive_auto_verify',status='failed')
                                    return ('integrity_nxm',job.id)
                                background(finish_nxm)
                        elif typ == 'browser_archive':
                            game, mid, fid, source_path = args
                            trace.emit('ui.browser_archive_detected', mod_id=mid, file_id=fid)
                            session = workflow['current']
                            if not session or session.collection is None or session.cancelled.is_set():
                                continue
                            task_key = session.task_for(game, mid, fid)
                            if not free_queue.contains_file(game, mid, fid) and not task_key:
                                continue
                            matching = session_item(session, game, mid)
                            if matching is None:
                                continue
                            target = workflow.get('targets', {}).get((game, mid), 'library')
                            options = workflow.get('destination_options', delivery_options())
                            session.set_status(matching, 'Получен файл из браузера', Path(source_path).name)
                            free_queue.remove_file(game, mid, fid)
                            auto_free.acknowledge_external(game, mid, fid)
                            free_count.value = f'Ожидают подтверждения: {len(free_queue)}'
                            def import_browser_archive(source=source_path, item=matching, destination=target,
                                                       options=options, session=session, file_id=fid, task_key=task_key):
                                try:
                                    dst = session.collection.folder
                                    dst.mkdir(parents=True, exist_ok=True)
                                    saved = export_archive(source, dst,reuse_identical=False)
                                    record_archive(saved, item['game'], item['mod_id'], file_id)
                                    stage, detail = verify_for_delivery(saved,{**item,'download_file_id':file_id},destination,options,session)
                                    return ('task_delivered', task_key, item, stage, detail, session, True)
                                except Exception as exc:
                                    return ('task_delivered', task_key, item, 'Ошибка импорта', str(exc), session, False)
                            background(import_browser_archive)
                            if len(free_queue) and not auto_free_opt.value:
                                next_free()
                            refresh_workflow()
                        elif typ == 'workflow_refresh':
                            list_changed = True  # many of these may wait here: one redraw is enough
                        elif typ == 'error':
                            tell(args[0])
                            if workflow['running']:
                                workflow['running'] = False
                                workflow_summary.value = 'Ошибка выполнения: ' + str(args[0])[:160]
                                refresh_workflow()
                        elif typ == 'result':
                            result = args[0]
                            if result[0]=='storage_scanned':
                                show_storage_report(result[1])
                            elif result[0]=='rollback_preview':
                                show_rollback_preview(result[1],result[2])
                            elif result[0]=='install_audit':
                                finish_install_audit(*result[1:])
                            elif result[0]=='pending_install_preview':
                                finish_pending_install_preview(*result[1:])
                            elif result[0]=='pending_install_finished':
                                finish_pending_install(*result[1:])
                            elif result[0]=='library_polled':
                                finish_library_poll(*result[1:])
                            elif result[0]=='backup_catalog':
                                finish_backup_catalog(*result[1:])
                            elif result[0]=='fomod_requirements':
                                finish_fomod_requirements(*result[1:])
                            elif result[0]=='fomod_loaded':
                                finish_fomod_load(*result[1:])
                            elif result[0]=='fomod_prepared':
                                finish_fomod_prepare(*result[1:])
                            elif result[0]=='fomod_target':
                                finish_fomod_target(*result[1:])
                            elif result[0]=='recovery_scanned':
                                show_recovery_report(result[1])
                            elif result[0]=='cleanup_scanned':
                                show_cleanup_report(result[1])
                            elif result[0]=='duplicate_scanned':
                                show_duplicate_report(result[1])
                            elif result[0]=='duplicate_validated':
                                if finish_duplicate_cleanup(*result[1:]) is False:
                                    show_duplicate_report(None)
                            elif result[0]=='maintenance_scanned':
                                show_maintenance_report(result[1])
                            elif result[0]=='quarantine_scanned':
                                show_quarantine_report(result[1])
                            elif result[0]=='quarantine_action':
                                finish_temporary_action(*result[1:])
                            elif result[0]=='integrity_nxm':
                                installing_jobs.discard(result[1])
                                refresh_library()
                            elif result[0]=='app_update_preview':
                                finish_app_update_preview(*result[1:])
                            elif result[0]=='app_update_stage':
                                finish_app_update_stage(*result[1:])
                            elif result[0]=='integrity_batch':
                                finish_integrity_batch(*result[1:])
                            elif result[0]=='local_archive_import':
                                finish_local_import(*result[1:])
                            elif result[0]=='archive_verified':
                                archive_verification_result(*result[1:])
                            elif result[0]=='native_queue_manifest':
                                finish_group_manifest(result[1])
                            elif result[0] in ('task_delivered', 'task_failed', 'browser_delivered'):
                                if result[0] == 'browser_delivered':
                                    _, item, stage, detail, session = result
                                    task_key, ok = '', stage not in ('Ошибка импорта', 'Ошибка установки')
                                elif result[0] == 'task_failed':
                                    _, task_key, item, stage, detail, session = result
                                    ok = False
                                else:
                                    _, task_key, item, stage, detail, session, ok = result
                                if stage not in ('Готово','Отменено'):
                                    undo_history.note('delivery' if ok else 'delivery_failed', f'{clean_mod_title(item.get("title"),item["game"],item["mod_id"])} · {stage}', failed=not ok)
                                if session is workflow['current'] and not session.cancelled.is_set():
                                    session.set_status(item, stage, detail)
                                    if task_key:
                                        session.finish(task_key, ok)
                                    refresh_workflow()
                                    refresh_library()
                                    finish_if_done()
                            elif result[0] == 'browser_file_stored':
                                _, task_key, item, stored, target, options, session, fid = result
                                undo_history.note('download_file', Path(stored).name)
                                if session is workflow['current'] and not session.cancelled.is_set():
                                    deliver_task(item, task_key, stored, target, options, session, fid)
                            elif result[0] == 'prepared':
                                trace.emit('ui.file_catalog_received')
                                _, n, browser_specs, reused, misses, is_premium, session, planned_kb, revision = result
                                if session is workflow['current'] and not session.cancelled.is_set():
                                    workflow['prepared'] = session
                                    if revision==account_context()[1]:
                                        account_state['premium'] = is_premium
                                    for item, spec, existing in reused:
                                        trace.emit('ui.archive_reused', mod_id=spec['mod_id'], file_id=spec['file_id'])
                                        session.set_status(item, 'Уже скачан ранее', existing.name)
                                        deliver_task(item, spec['task'], existing,
                                                     workflow.get('targets', {}).get(identity(item), 'library'),
                                                     workflow.get('destination_options', delivery_options()),
                                                     session, spec['file_id'])
                                    # Manual-download fallback: recognise archives saved by the browser.
                                    browser_download_watcher.folders = browser_download_folders(browser_download_folder.value)
                                    for spec in browser_specs:
                                        if spec['file_id'] and spec['filename']:
                                            browser_download_watcher.register(spec['game'], spec['mod_id'], spec['file_id'],
                                                                              spec['filename'], spec['size_kb'])
                                    parts = []
                                    if n: parts.append(f'прямых загрузок: {n}')
                                    if browser_specs: parts.append(f'через браузер: {len(browser_specs)}')
                                    if reused: parts.append(f'уже скачано: {len(reused)}')
                                    if misses: parts.append(f'ошибок подготовки: {len(misses)}')
                                    workflow_summary.value = f"Файлы подготовлены — {', '.join(parts) or 'нечего скачивать'}."
                                    warn_about_disk(planned_kb * 1024, bool(browser_specs))
                                    if browser_specs:
                                        open_free(browser_specs)
                                    refresh_workflow()
                                    changed = True
                                    finish_if_done()
                            elif result[0] == 'mod_info':
                                _, infos, problem, wanted = result
                                mod_info.update(infos)
                                info_state['error'] = problem
                                if problem:
                                    info_state['asked'].difference_update(wanted)
                                for item in plan.items:
                                    info = mod_info.get(identity(item))
                                    if info and info.name:
                                        item['title'] = info.name[:160]
                                # Nexus told nothing about these: the older way, one by one with a key.
                                fill_titles([item for item in plan.items if identity(item) not in mod_info])
                                refresh_present()
                                refresh_workflow()
                            elif result[0] == 'present':
                                if result[3]!=profile_state['epoch']:continue
                                info_state['downloaded'], info_state['installed'] = result[1], result[2]
                                if requirements_mode.value == 'auto' and not workflow['running'] and len(plan.items) < SURE_LIMIT:
                                    missing = requirement_overview().required
                                    if missing:
                                        add_requirements(missing)
                                refresh_workflow()
                            elif result[0] == 'updates':
                                _, found, problem, quiet = result
                                updates_state['checking'] = False
                                if found is None:
                                    if not quiet:
                                        tell(f'Не удалось проверить новые версии: {problem}')
                                else:
                                    updates_state['found'] = found
                                    try:
                                        save_found(PATHS['updates'], found)
                                    except OSError:
                                        pass
                                    refresh_updates()
                                    if found:
                                        tell(f'Вышли новые версии: {len(found)}. Они на вкладке «Загрузки».')
                                    elif not quiet:
                                        tell('Новых версий нет: всё скачанное актуально.')
                                    redraw()
                            elif result[0] == 'vortex_checked':
                                info = result[1]
                                if info['running']:
                                    tell('Vortex сейчас открыт, поэтому подробности недоступны. Он на месте: файлы будут класться в его загрузки.')
                                else:
                                    if info['downloads'] and not vortex_folder.value:
                                        vortex_folder.value = info['downloads']
                                        persist_config(silent=True)
                                    tell(f"Vortex {info['version'] or ''} отвечает. Загрузки: {info['downloads'] or 'не удалось узнать'}.")
                            elif result[0] == 'file_catalog':
                                _, item, records, error = result
                                ident = identity(item)
                                file_loading.discard(ident)
                                if error:
                                    file_errors[ident] = 'Не удалось получить файлы: ' + str(error)[:160]
                                else:
                                    file_errors.pop(ident, None)
                                    file_catalogs[ident] = records
                                if ident in file_expanded:
                                    refresh_workflow()
                            elif result[0] == 'delivered':
                                trace.emit('ui.archive_delivery_result')
                                _, jobid, item, stage, detail, session = result
                                installing_jobs.discard(jobid)
                                if stage not in ('Готово','Отменено'):
                                    undo_history.note('delivery_failed' if stage=='Ошибка установки' else 'delivery',
                                                      f'{clean_mod_title(item.get("title"),item["game"],item["mod_id"])} · {stage}', failed=stage=='Ошибка установки')
                                if session is workflow['current'] and not session.cancelled.is_set():
                                    session.set_status(item, stage, detail)
                                    finished_job = jobs.items.get(jobid)
                                    if finished_job is not None and finished_job.task:
                                        session.finish(finished_job.task, stage not in ('Ошибка установки', 'Отменено'))
                                    refresh_workflow()
                                changed = library_changed = True
                            elif result[0] == 'extension_timeout':
                                trace.emit('ui.extension_scan_timeout')
                                _, waiting_session, revision, progress = result
                                if workflow['current'] is waiting_session and not waiting_session.cancelled.is_set():
                                    responses, expected = progress
                                    if responses:
                                        # Only show freshly renewed profiles, with a
                                        # warning about other unresponsive profiles.
                                        refreshed = snapshots.collect_refreshed(revision)
                                        begin_workflow_items(refreshed, waiting_session)
                                        workflow_summary.value = (
                                            f'Ответили профили: {responses} из {expected}. '
                                            f'Найдено {len(refreshed)} модов. '
                                            'Остальные профили не ответили; список может быть неполным.')
                                    else:
                                        workflow['running'] = False
                                        workflow['current'] = workflow.get('previous')
                                        workflow_summary.value = (
                                            'Расширение ранее подключалось, но не ответило на новый поиск. '
                                            'Проверьте Nexus Tab Collector в браузере. '
                                            'Старые результаты не заменены неполным Windows-списком.')
                                    refresh_workflow()
                            elif result[0] == 'extension_scanned':
                                trace.emit('ui.extension_scanned')
                                _, waiting_session, old_snapshot = result
                                if workflow['current'] is waiting_session and not waiting_session.cancelled.is_set():
                                    combined = normalize_entries(snapshots.collect(max_age=120) + old_snapshot)
                                    begin_workflow_items(combined, waiting_session)
                                    names = ', '.join(f'{name}: {n} модов, {snapshots.profile_counts(max_age=120).get(name, 1)} проф.' for name, n in snapshots.summary(max_age=120).items())
                                    browser_status.value = 'Все вкладки подключённых профилей: ' + (names or 'нет активных профилей')
                                    workflow_summary.value = (f'Получено {len(combined)} модов из подключённых браузеров. '
                                                              'Не требуется переключать вкладки. Неподключённые профили не проверены.')
                                    refresh_workflow()
                            elif result[0] == 'windows_scanned':
                                trace.emit('ui.windows_scanned')
                                _, scan, waiting_session, snapshot_mods = result
                                try:
                                    save_scan_diagnostics(scan, STATE_DIR / 'logs' / 'browser-scan-last.json')
                                except OSError:
                                    pass
                                if workflow['current'] is waiting_session and not waiting_session.cancelled.is_set():
                                    combined = normalize_entries(snapshots.collect(max_age=120) + snapshot_mods + scan.mods)
                                    if combined:
                                        browser_status.value = ('Проверено окон: ' + str(scan.windows_scanned)
                                                                + ' · Браузеры: ' + ', '.join(scan.browsers)
                                                                + f' · Вкладок проверено: {scan.examined}'
                                                                + f' · Модов: {len(combined)}'
                                                                + f' · Пропущено: {scan.skipped}'
                                                                + f' · Другие страницы Nexus: {scan.pages.get("nexus-other", 0)}')
                                        begin_workflow_items(combined, waiting_session)
                                        if scan.skipped and not snapshots.sources(max_age=120):
                                            workflow_summary.value += (f' Внимание: {scan.skipped} фоновых вкладок не прочитаны. '
                                                                       'Для полного охвата подключите расширение браузера.')
                                            refresh_workflow()
                                    else:
                                        begin_workflow_items([], waiting_session)
                                        workflow_summary.value = ('Не удалось получить ссылки модов. ' + ' '.join(scan.warnings)[:360])
                                        refresh_workflow()
                            elif result[0] == 'scan_waited':
                                _, items, waiting_session = result
                                if workflow['current'] is waiting_session and not waiting_session.cancelled.is_set():
                                    begin_workflow_items(items, waiting_session)
                            elif result[0] == 'latest_error':
                                trace.emit('ui.file_catalog_failed')
                                _, problem, session = result
                                if session is workflow['current'] and not session.cancelled.is_set():
                                    workflow['running'] = False
                                    workflow_summary.value = 'Не удалось получить файлы Nexus: ' + str(problem)[:180]
                                    if any(code in str(problem).lower() for code in ('401', 'unauthorized', 'invalid api', 'api key')):
                                        api_notice_title.value = 'Проверьте Nexus API-ключ: сервер отклонил авторизацию'
                                        api_notice.visible = True
                                    refresh_workflow()
                            elif result[0] == 'account':
                                _,revision,is_premium,problem=result
                                if revision!=account_context()[1]:
                                    continue
                                account_state['premium']=is_premium
                                if problem:
                                    tell(problem,severity='warning')
                                else:
                                    trace.emit('ui.nexus_account_verified')
                                    api_notice.visible = False
                                    persist_config(silent=True)
                                    tell(f'Nexus Mods: аккаунт {"Premium" if is_premium else "Free"} подключён.')
                # Only discard obsolete records once the batch and delivery
                # work are idle. Session mappings are captured before taking
                # the queue lock to preserve the session -> queue lock order.
                if (browser_poll_tick%20==0 and not workflow['running']
                        and not job_routes and not installing_jobs):
                    session=workflow['current']
                    protected=session.all_job_ids() if session else ()
                    retired=jobs.prune_history(settled_ids=settled_jobs,
                        protected_ids=protected,first_new_job=first_new_job)
                    if retired:
                        settled_jobs.difference_update(retired)
                        changed=list_changed=True
                progress_dirty=progress_dirty or changed
                now=time.monotonic()
                due=progress_dirty and now-last_redraw>=1.0
                if library_changed:
                    refresh_library()
                elif (due or list_changed and progress_dirty) and active['tab']=='downloads':
                    refresh_jobs(archives=[r.archive for r in library_state['rows']])
                if list_changed or library_changed or due:
                    refresh_workflow()
                    last_redraw=now
                    progress_dirty=False
                if changed:finish_if_done()
            except Exception as exc:
                if 'destroyed session' in str(exc):
                    return  # The window was closed: there is nothing left to draw.
                trace.emit_exception(exc, area='eventloop')
                # Keep the polling task alive after a recoverable exception.
                if active['tab'] == 'logs':
                    log_headline.value = 'Сбой обработки очереди записан в журнал.'
                    redraw()
            await asyncio.sleep(.3)
    page.run_task(process_queue)
    if updates_auto.value and time_now() - updates_state['checked_at'] > UPDATE_CHECK_SECONDS:
        check_updates(quiet=True)

def run():
    # The portable build keeps the window of the program in its own folder, not in the user profile.
    window = application_root() / 'runtime' / 'flet'
    if (window / 'flet.exe').is_file():
        os.environ.setdefault('FLET_VIEW_PATH', str(window))
    ft.run(main)
    for bridge in _live_bridges:
        try:
            bridge.cancel()
        except (OSError,ValueError):
            pass
    # Normal close only; a process crash leaves the recovery folder intact.
    for trash in _live_trash:
        try:
            trash.finalize()
        except OSError:
            # Keep the remaining recovery data for explicit recovery next start.
            TraceLog(STATE_DIR/'logs').emit('ui.user_warning')


def guarded_run():
    if (application_root()/'release.json').is_file() and not globals().get('_portable_lock_held'):
        helper=load_helper()
        with helper.app_lock(application_root()):
            if helper.pending_recovery(application_root()):
                raise RuntimeError('Interrupted update: run scripts/UPDATE.bat rollback first')
            run()
    else:
        run()


if __name__ == "__main__":
    guarded_run()
