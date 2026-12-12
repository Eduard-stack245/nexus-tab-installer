"""Read-only physical file evidence for an explicitly selected direct target.

The filesystem does not know whether a plugin is active. Only Missing checks
on ordinary paths are resolved in an explicitly physical-only context.
Manager/VFS states must come from their own provider, never this snapshot.
"""
from dataclasses import dataclass
from pathlib import Path
import stat

from . import pending_install_recovery as r
from .game_adapters import _absolute_local
from nexus_tab_installer.core.game_profiles import valid_game

LIMIT=128
PLUGIN_SUFFIXES=frozenset(('.esp','.esm','.esl','.ghost'))


def canonical(path):
    if not isinstance(path,str):raise ValueError('Invalid dependency path')
    return r._relative(path.replace('\\','/')).as_posix()


def physical_predicate(path):
    # No assumption that the absence of a conventional plugin filename is
    # equivalent to Missing in a game or manager's plugin namespace.
    return Path(path).suffix.casefold() not in PLUGIN_SUFFIXES


@dataclass(frozen=True)
class File:
    path:str
    state:str
    stamp:tuple|None=None


@dataclass(frozen=True)
class Observation:
    game:str
    target:Path
    identity:tuple
    files:tuple

    def value(self,path,expected):
        if expected!='Missing' or not physical_predicate(path):return None
        row=next((x for x in self.files if x.path==path),None)
        if row is None or row.state=='unknown':return None
        return row.state=='missing'


def _identity(path):
    info=r._info(path)
    if not stat.S_ISDIR(info.st_mode) or not info.st_ino:raise ValueError('Invalid target')
    return (info.st_dev,info.st_ino)


def _observe_one(target,relative):
    try:
        # lstat with a checked ancestor chain; errors, links, directories
        # and special files are not proof of absence. Windows lookup uses
        # the filesystem's own case and alias semantics.
        info=r._info(target/r._relative(relative),missing=True)
        if info is None:return File(relative,'missing')
        if not stat.S_ISREG(info.st_mode) or not info.st_ino:return File(relative,'unknown')
        return File(relative,'present',r._stamp(info))
    except (OSError,ValueError,TypeError,RuntimeError):
        return File(relative,'unknown')


def observe(game,target,paths):
    try:
        if not valid_game(game):return None
        target=_absolute_local(target)
        if not isinstance(paths,(tuple,list,set,frozenset)) or len(paths)>LIMIT:return None
        paths=tuple(sorted(set(canonical(path) for path in paths)))
        if not paths:return None
        identity=_identity(target)
        budget=r.Budget(0,5)
        rows=[]
        for path in paths:
            budget.tick()
            rows.append(_observe_one(target,path))
        budget.tick()
        if _identity(target)!=identity:return None
        return Observation(game,target,identity,tuple(rows))
    except (OSError,ValueError,TypeError,RuntimeError):return None


def binding(observation):
    return {'game':observation.game,'target':str(observation.target),
            'identity':list(observation.identity),'files':[
                {'path':row.path,'state':row.state,'stamp':list(row.stamp) if row.stamp is not None else None}
                for row in observation.files]}


def validate_binding(value):
    if not isinstance(value,dict) or set(value)!={'game','target','identity','files'} or not valid_game(value['game']):
        raise ValueError('Invalid file binding')
    if not isinstance(value['target'],str) or len(value['target'])>4096 or str(_absolute_local(value['target']))!=value['target']:
        raise ValueError('Invalid file target')
    identity=value['identity']
    if (not isinstance(identity,list) or len(identity)!=2 or
        any(type(n) is not int or n<0 for n in identity) or not identity[1]):
        raise ValueError('Invalid target identity')
    rows=value['files']
    if not isinstance(rows,list) or not 1<=len(rows)<=LIMIT:raise ValueError('Invalid file observations')
    seen=[]
    for row in rows:
        if not isinstance(row,dict) or set(row)!={'path','state','stamp'}:raise ValueError('Invalid file observation')
        path=row['path'];state=row['state'];stamp=row['stamp']
        if canonical(path)!=path or state not in ('present','missing','unknown'):
            raise ValueError('Invalid file state')
        if state=='present':
            if (not isinstance(stamp,list) or len(stamp)!=7 or any(type(n) is not int or n<0 for n in stamp)
                    or not stamp[1] or not stat.S_ISREG(stamp[-1])):
                raise ValueError('Invalid file identity')
        elif stamp is not None:raise ValueError('Unexpected file identity')
        seen.append(path)
    if seen!=sorted(set(seen)):raise ValueError('Duplicate or unordered dependency')
    return value


def verify_binding(value,target,*,full=True):
    try:
        validate_binding(value)
        target=_absolute_local(target)
        if str(target)!=value['target']:return False
        observed=observe(value['game'],target,[row['path'] for row in value['files']])
        return observed is not None and binding(observed)==value
    except (OSError,ValueError,TypeError,RuntimeError):return False


def overlaps_destinations(observation,paths):
    # Do not let a plan invalidate its own dependency evidence as it writes.
    # This includes a dependency on an ancestor/descendant of a file output.
    dependencies={tuple(p.casefold() for p in row.path.split('/')) for row in observation.files}
    for path in paths:
        parts=tuple(p.casefold() for p in canonical(path).split('/'))
        if any(parts[:len(dep)]==dep or dep[:len(parts)]==parts for dep in dependencies):return True
    return False
