"""Atomic per-game workspaces, separate from the shared archive library.

The legacy mixed-game workspace is opt-in to persistence only after the user
creates a profile. No manager, archive, credential, or queue files are copied.
"""
from pathlib import Path
import copy
import re
import uuid
import threading
import json
import os
import time

from .named_collections import _entry, _decode, LIMIT
from .install_plan import TARGETS
from .links import normalize_entries
from .recovery_center import safe_info, read_record
from .session_undo import atomic_json

FORMAT='nexus-tab-profiles-v1'
EXPORT_FORMAT='nexus-tab-profile-v1'
DEFAULT='workspace'
MAX_PROFILES=100
MAX_BYTES=16*1024**2
LEGACY_PATH_FIELDS=('folder','mo2_ini','mo2_profile','vortex_folder','vortex_exe','game_folder')
PATH_FIELDS=LEGACY_PATH_FIELDS+('vortex_profile',)
GAME=re.compile(r'[a-z0-9_-]{2,80}\Z')
ID=re.compile(r'[0-9a-f]{32}\Z')
_LOCK=threading.RLock()


def valid_id(value):
    return isinstance(value,str) and (value==DEFAULT or ID.fullmatch(value) is not None)


def valid_game(value):
    return isinstance(value,str) and GAME.fullmatch(value) is not None and value not in ('games','users')


def name_of(value):
    if not isinstance(value,str):raise ValueError('Invalid profile name')
    value=value.strip()
    if not value or len(value)>80 or any(ord(c)<32 for c in value):
        raise ValueError('Invalid profile name')
    return value


def valid_vortex_profile(value):
    return (isinstance(value,str) and 0<len(value)<=240 and value==value.strip()
            and all(c.isprintable() for c in value))


def local_settings(raw):
    if not isinstance(raw,dict) or set(raw) not in (
            set(LEGACY_PATH_FIELDS)|{'destination_mode'},set(PATH_FIELDS)|{'destination_mode'}):
        raise ValueError('Invalid profile paths')
    if any(not isinstance(raw[k],str) or len(raw[k])>4096 or '\x00' in raw[k] for k in raw if k!='destination_mode'):
        raise ValueError('Invalid profile path')
    binding=raw.get('vortex_profile','')
    if binding and not valid_vortex_profile(binding):raise ValueError('Invalid Vortex profile identity')
    if raw['destination_mode'] not in ('folder','mo2','vortex'):
        raise ValueError('Invalid destination mode')
    return dict(raw,vortex_profile=binding)


def empty_paths():
    return dict.fromkeys(PATH_FIELDS,'')|{'destination_mode':'folder'}


def workspace(game,items,choices,default='library',mode='replace',paths=None):
    if not isinstance(items,list) or len(items)>LIMIT:
        raise ValueError('Invalid profile size')
    mods=normalize_entries(items)
    if len(mods)!=len(items) or any(game and m['game']!=game for m in mods):
        raise ValueError('Profile game mismatch')
    if default not in TARGETS or mode not in ('replace','append'):
        raise ValueError('Invalid profile choices')
    record=_entry(mods,choices) if mods else {'mods':[],'choices':{}}
    return {**record,'default_target':default,'source_mode':mode,'paths':local_settings(paths if paths is not None else empty_paths())}


def decode_workspace(game,record):
    if not isinstance(record,dict) or set(record)!={'mods','choices','default_target','source_mode','paths'}:
        raise ValueError('Invalid profile workspace')
    if record['mods']==[] and record['choices']=={}:
        mods,choices=[],{}
    else:
        mods,choices=_decode(record)
    if any(game and m['game']!=game for m in mods):
        raise ValueError('Profile game mismatch')
    if record['default_target'] not in TARGETS or record['source_mode'] not in ('replace','append'):
        raise ValueError('Invalid profile choices')
    return mods,choices,record['default_target'],record['source_mode'],local_settings(record['paths'])


def empty_registry():
    return {'format':FORMAT,'active':DEFAULT,'profiles':{}}


def validate_registry(data):
    if not isinstance(data,dict) or set(data)!={'format','active','profiles'} or data['format']!=FORMAT:
        raise ValueError('Invalid profile storage')
    records=data['profiles']
    if not isinstance(records,dict) or len(records)>MAX_PROFILES+1 or not valid_id(data['active']):
        raise ValueError('Invalid profile storage')
    if (records and DEFAULT not in records) or (data['active']!=DEFAULT and data['active'] not in records):
        raise ValueError('Invalid active profile')
    seen=set()
    for ident,record in records.items():
        if not valid_id(ident) or not isinstance(record,dict) or set(record)!={'name','game','workspace'}:
            raise ValueError('Invalid profile record')
        name=name_of(record['name'])
        game=record['game']
        if name!=record['name'] or name.casefold() in seen or (game!='' if ident==DEFAULT else not valid_game(game)):
            raise ValueError('Invalid profile identity')
        seen.add(name.casefold())
        decode_workspace(game,record['workspace'])
    return data


class ProfileStore:
    def __init__(self,path):
        self.path=Path(path).absolute()

    def load(self):
        with _LOCK:
            try:data,_=read_record(self.path,MAX_BYTES)
            except FileNotFoundError:return empty_registry()
            return validate_registry(data)

    def commit(self,expected,replacement):
        """One atomic registry publication; reject external or stale edits."""
        with _LOCK:
            if self.load()!=expected:raise ValueError('Profile storage changed')
            validate_registry(replacement)
            if len(json.dumps(replacement,ensure_ascii=False,indent=2).encode('utf-8'))>MAX_BYTES:
                raise ValueError('Profile storage limit')
            self.path.parent.mkdir(parents=True,exist_ok=True)
            safe_info(self.path.parent,'directory')
            if self.path.exists() or self.path.is_symlink():safe_info(self.path,'file')
            if replacement!=expected:
                for attempt in range(6):
                    try:
                        atomic_json(self.path,replacement)
                        break
                    except PermissionError:
                        if attempt==5:raise
                        time.sleep(.04*(attempt+1))
                        if self.load()!=expected:raise ValueError('Profile storage changed')
            return copy.deepcopy(replacement)


def snapshot_active(registry,state):
    result=copy.deepcopy(registry)
    ident=result['active']
    if ident not in result['profiles']:
        if ident!=DEFAULT:raise ValueError('Missing active profile')
        result['profiles'][DEFAULT]={'name':'Workspace','game':'','workspace':state}
    else:
        result['profiles'][ident]['workspace']=state
    return result


def create_profile(registry,name,game,*,copy_from=None):
    name=name_of(name)
    if not valid_game(game):raise ValueError('Invalid game ID')
    result=copy.deepcopy(registry)
    rows=result['profiles']
    if DEFAULT not in rows or len(rows)>=MAX_PROFILES+1 or any(r['name'].casefold()==name.casefold() for r in rows.values()):
        raise ValueError('Profile name or limit conflict')
    if copy_from is not None:
        source=rows[copy_from]
        if source['game']!=game:raise ValueError('Profile game mismatch')
        state=copy.deepcopy(source['workspace'])
        # Preserve target kinds and exact versions, but never inherit absolute paths.
        state['paths']=empty_paths()
    else:
        state=workspace(game,[],{})
    ident=uuid.uuid4().hex
    rows[ident]={'name':name,'game':game,'workspace':state}
    return result,ident


def open_mo2_profile(registry, candidate):
    """Reuse a saved binding or create only a local workspace, never an MO2 profile."""
    from nexus_tab_installer.integrations.discovery import mo2_profiles
    current=mo2_profiles([candidate.ini])
    if not valid_game(candidate.game) or not any((r.ini,r.name,r.game)==(candidate.ini,candidate.name,candidate.game) for r in current):
        raise ValueError('MO2 profile no longer available or unknown game')
    def matches(record):
        paths=record['workspace']['paths']
        raw=paths['mo2_ini']
        if record['game']!=candidate.game or not raw or paths['mo2_profile']!=candidate.name:
            return False
        try:return Path(raw).expanduser().absolute().resolve()==candidate.ini
        except (OSError,ValueError,RuntimeError):return False
    found=[ident for ident,record in registry['profiles'].items() if ident!=DEFAULT and matches(record)]
    if found:
        ident=registry['active'] if registry['active'] in found else sorted(found)[0]
        updated=copy.deepcopy(registry)
    else:
        instance=candidate.ini.parent.name
        prefix='MO2' if instance.casefold()=='mo2' else 'MO2 · '+instance
        stem=(prefix+' · '+candidate.name).strip()[:80].rstrip()
        names={r['name'].casefold() for r in registry['profiles'].values()}
        name=stem
        for number in range(2,MAX_PROFILES+2):
            if name.casefold() not in names:break
            suffix=' ('+str(number)+')'
            name=stem[:80-len(suffix)].rstrip()+suffix
        updated,ident=create_profile(registry,name,candidate.game)
        state=updated['profiles'][ident]['workspace']
        state['paths'].update(mo2_ini=str(candidate.ini),mo2_profile=candidate.name,destination_mode='mo2')
        # Importing a profile must not silently enable automatic installation.
    updated['active']=ident
    return validate_registry(updated),ident


def open_vortex_profile(registry,candidate,game):
    """Create/reuse only a local workspace. The manager remains unchanged."""
    from nexus_tab_installer.integrations.vortex import game_id
    if (not isinstance(candidate,dict) or set(candidate)!={'id','game','name'} or
            not valid_game(game) or game_id(game)!=candidate['game'] or
            not valid_vortex_profile(candidate['id']) or not valid_vortex_profile(candidate['name'])):
        raise ValueError('Invalid Vortex profile binding')
    found=[ident for ident,row in registry['profiles'].items() if ident!=DEFAULT
        and row['game']==game and row['workspace']['paths'].get('vortex_profile')==candidate['id']]
    if found:
        ident=registry['active'] if registry['active'] in found else sorted(found)[0]
        updated=copy.deepcopy(registry)
    else:
        stem=('Vortex · '+candidate['name']+' · '+game)[:80].rstrip()
        names={r['name'].casefold() for r in registry['profiles'].values()}
        name=stem
        for number in range(2,MAX_PROFILES+2):
            if name.casefold() not in names:break
            suffix=' ('+str(number)+')'
            name=stem[:80-len(suffix)].rstrip()+suffix
        updated,ident=create_profile(registry,name,game)
        # Keep the new profile's default target library; no automatic deployment.
        updated['profiles'][ident]['workspace']['paths']['vortex_profile']=candidate['id']
    updated['active']=ident
    return validate_registry(updated),ident


def rename_profile(registry,ident,name):
    name=name_of(name)
    result=copy.deepcopy(registry)
    if ident==DEFAULT or ident not in result['profiles'] or any(k!=ident and r['name'].casefold()==name.casefold() for k,r in result['profiles'].items()):
        raise ValueError('Profile name conflict')
    result['profiles'][ident]['name']=name
    return result


def remove_profile(registry,ident,expected):
    """Remove only a reviewed, inactive named workspace; leave all files alone."""
    validate_registry(registry)
    if (ident in (DEFAULT,registry['active']) or ident not in registry['profiles'] or
            registry['profiles'][ident]!=expected):
        raise ValueError('Profile cannot be removed or has changed')
    result=copy.deepcopy(registry)
    del result['profiles'][ident]
    return validate_registry(result)


def export_profile(record,path):
    """Portable profile only; exclusive creation, no machine-specific paths."""
    if not valid_game(record['game']):raise ValueError('Only named profiles can be exported')
    decode_workspace(record['game'],record['workspace'])
    state=copy.deepcopy(record['workspace'])
    state.pop('paths')
    payload={'format':EXPORT_FORMAT,'name':name_of(record['name']),'game':record['game'],'workspace':state}
    raw=json.dumps(payload,ensure_ascii=False,indent=2).encode('utf-8')
    if len(raw)>MAX_BYTES:raise ValueError('Profile export limit')
    path=Path(path).absolute()
    safe_info(path.parent,'directory')
    stream=path.open('xb')
    try:
        with stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path

def inspect_export(path):
    """Reject extra fields, noncanonical mod data and mixed-game workspaces."""
    from .settings_transfer import read_json
    data,stamp=read_json(path,MAX_BYTES)
    if set(data)!={'format','name','game','workspace'} or data['format']!=EXPORT_FORMAT:
        raise ValueError('Invalid profile export')
    name=name_of(data['name'])
    game=data['game']
    state=data['workspace']
    if not valid_game(game) or not isinstance(state,dict) or set(state)!={'mods','choices','default_target','source_mode'}:
        raise ValueError('Invalid profile export')
    full={**state,'paths':empty_paths()}
    mods,choices,default,mode,paths=decode_workspace(game,full)
    clean=workspace(game,mods,choices,default,mode,paths)
    if clean!=full:raise ValueError('Noncanonical profile export')
    return {'name':name,'game':game,'workspace':clean},stamp


def import_profile(registry,record,name):
    """Create only, never overwrite or activate an imported profile."""
    result,ident=create_profile(registry,name,record['game'])
    decode_workspace(record['game'],record['workspace'])
    if record['workspace']['paths']!=empty_paths():
        raise ValueError('Imported profile contains paths')
    result['profiles'][ident]['workspace']=copy.deepcopy(record['workspace'])
    return result,ident
