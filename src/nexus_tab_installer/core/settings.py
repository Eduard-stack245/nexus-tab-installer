"""Portable settings. Sensitive API credentials are stored only with explicit opt-in.

A portable directory cannot silently use OS-bound encryption across computers;
users must protect copies of data/config/config.json if they opt in.
"""
from __future__ import annotations
import json
import os
import tempfile
import threading
import time
from pathlib import Path

FIELDS = {"folder", "destination_mode", "mo2_ini", "pack_path", "remember_api_key", "api_key", "browser_token", "auto_free_enabled", "mo2_profile", "pace_gap", "pace_batch", "pace_rest", "pace_daily", "vortex_exe", "default_target", "vortex_folder", "game_folder", "browser_download_folder", "browser_paired", "download_pace", "download_slots", "language", "notify_enabled", "auto_scan", "requirements_mode", "updates_auto", "known_elsewhere", "merge_sources", "list_collapsed", "setup_hidden", "download_panel_hidden"}


SETTINGS_LOCK=threading.RLock()


def load_settings(path: Path) -> dict:
    try:
        with SETTINGS_LOCK:
            obj = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(obj, dict):
            return {}
        return {k: v for k, v in obj.items() if k in FIELDS and isinstance(v, (str, bool))}
    except (OSError, ValueError, UnicodeError):
        return {}


def write_config(path,settings):
    """Atomic replacement with a private unique temporary file."""
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=None
    with SETTINGS_LOCK:
        try:
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,
                                            prefix='.config-',suffix='.tmp',delete=False) as out:
                temporary=Path(out.name)
                json.dump(settings,out,ensure_ascii=False,indent=2)
                out.flush()
                os.fsync(out.fileno())
            # Windows scanners and other readers may briefly deny replacement.
            # Keep the original file and the write lock throughout the retry.
            for delay in (0.025, 0.05, 0.1, None):
                try:
                    os.replace(temporary,path)
                    break
                except PermissionError as exc:
                    if delay is None or getattr(exc, 'winerror', None) not in (5, 32, 33):
                        raise
                    time.sleep(delay)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def save_settings(path: Path, settings: dict) -> None:
    cleaned={k:v for k,v in settings.items() if k in FIELDS and isinstance(v,(str,bool))}
    if not cleaned.get("remember_api_key"):
        cleaned.pop("api_key",None)
    write_config(path,cleaned)
