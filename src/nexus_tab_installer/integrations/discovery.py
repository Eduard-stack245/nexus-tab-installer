"""Conservative manager discovery. Never guesses a customized Vortex download path."""
from __future__ import annotations
import os
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class ManagerCandidate:
    manager: str
    label: str
    config: Path
    downloads: Path | None
    verified: bool


def discover_vortex(env: dict | None = None) -> list[ManagerCandidate]:
    env = os.environ if env is None else env
    locations = [Path(env[k]) / 'Vortex' for k in ('APPDATA','PROGRAMDATA') if env.get(k)]
    result = []
    for directory in locations:
        if not directory.is_dir():
            continue
        # Vortex allows custom downloads folders. We cannot infer them from the default.
        default_downloads = directory / 'downloads'
        result.append(ManagerCandidate('vortex', f'Vortex ({directory})', directory,
                                       default_downloads if default_downloads.is_dir() else None,
                                       False))
    return result


def discover_mo2(env: dict | None = None, roots=None) -> list[ManagerCandidate]:
    from .destinations import mo2_downloads, DestinationError, find_mo2_instances
    if roots is None and env is not None:
        from .destinations import _windows_install_roots
        roots = _windows_install_roots(env)
    paths = find_mo2_instances(roots)
    result = []
    for ini in paths:
        try:
            dest = mo2_downloads(ini)
            result.append(ManagerCandidate('mo2', f'MO2 ({ini.parent.name})', ini,
                                           dest, dest.is_dir()))
        except (DestinationError, OSError):
            continue
    return result


@dataclass(frozen=True)
class MO2ProfileCandidate:
    ini: Path
    name: str
    game: str
    selected: bool


def mo2_profiles(instances):
    """Read existing profiles from explicitly supplied instance paths."""
    import re
    import configparser
    from .mo2_install import instance_info, available_profiles, INSTANCE_GAMES, _safe_info
    result=[]
    seen=set()
    for raw in instances:
        try:
            ini=Path(raw).expanduser().absolute()
            _safe_info(ini,'file')
            ini=ini.resolve()
            if ini in seen:continue
            seen.add(ini)
            info=instance_info(ini)
            key=re.sub(r'[^a-z0-9]','',info['game'].casefold())
            key={'falloutnewvegas':'newvegas'}.get(key,key)
            games=INSTANCE_GAMES.get(key,set())
            game=key if key in games else next(iter(games)) if len(games)==1 else ''
            for name in available_profiles(ini):
                result.append(MO2ProfileCandidate(ini,name,game,name==info['profile']))
        except (OSError,ValueError,RuntimeError,UnicodeError,configparser.Error):
            continue
    return sorted(result,key=lambda r:(str(r.ini).casefold(),r.name.casefold()))
