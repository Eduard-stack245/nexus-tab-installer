"""Declarative local game layouts; no code or path is loaded from a mod XML.

Built-ins are conveniences, not a game allowlist. Other games can explicitly
identify a local installation root and a version-bearing Windows executable.
"""
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from . import pending_install_recovery as r
from nexus_tab_installer.core.game_profiles import valid_game


@dataclass(frozen=True)
class Adapter:
    target:str
    executable:str
    extender:str|None=None


BUILTINS=MappingProxyType({
    'skyrim':Adapter('Data','TESV.exe'),
    'skyrimspecialedition':Adapter('Data','SkyrimSE.exe','skse64'),
    'fallout4':Adapter('Data','Fallout4.exe','f4se'),
    'fallout3':Adapter('Data','Fallout3.exe'),
    'newvegas':Adapter('Data','FalloutNV.exe'),
    'oblivion':Adapter('Data','Oblivion.exe'),
})
EXECUTABLES=MappingProxyType({game:a.executable for game,a in BUILTINS.items()})
EXTENDERS=MappingProxyType({game:a.extender for game,a in BUILTINS.items() if a.extender})


def _absolute_local(value):
    path=Path(value)
    if not path.is_absolute():raise ValueError('Absolute game path required')
    path=r._absolute(path)
    # Apply the same portable relative component rules to the local path,
    # except the already parsed Windows drive/UNC anchor.
    r._relative('/'.join(path.parts[1:]))
    return path


@dataclass(frozen=True)
class LocalLayout:
    game:str
    root:Path
    executable:str


def explicit(game,root,executable):
    """User-authored layout only. Built-in semantics cannot be overridden."""
    if not valid_game(game) or game in BUILTINS:raise ValueError('Custom layout requires another registered game')
    if not isinstance(executable,str):raise ValueError('Relative executable required')
    rel=r._relative(executable.replace('\\','/'))
    if rel.suffix.casefold()!='.exe':raise ValueError('Windows executable required')
    return LocalLayout(game,_absolute_local(root),rel.as_posix())


@dataclass(frozen=True)
class Resolved:
    root:Path
    target:Path
    executable:Path
    custom:LocalLayout|None=None


def resolve(game,target,custom=None):
    if not valid_game(game):return None
    target=_absolute_local(target)
    if custom is not None:
        if not isinstance(custom,LocalLayout) or custom.game!=game:return None
        if explicit(custom.game,custom.root,custom.executable)!=custom:return None
        if not r._inside(target,custom.root):return None
        exe=custom.root/r._relative(custom.executable)
        # A mod target cannot be the executable itself or below it.
        if r._inside(target,exe):return None
        return Resolved(custom.root,target,exe,custom)
    adapter=BUILTINS.get(game)
    if adapter is None or target.name.casefold()!=adapter.target.casefold():return None
    root=_absolute_local(target.parent)
    return Resolved(root,target,root/r._relative(adapter.executable))


def saved_layout(game,value):
    if not isinstance(value,dict) or set(value)!={'root','executable'}:
        raise ValueError('Invalid local layout')
    if not isinstance(value['root'],str) or not isinstance(value['executable'],str) or len(value['root'])>4096:
        raise ValueError('Invalid local layout')
    layout=explicit(game,value['root'],value['executable'])
    if str(layout.root)!=value['root'] or layout.executable!=value['executable']:
        raise ValueError('Noncanonical local layout')
    return layout
