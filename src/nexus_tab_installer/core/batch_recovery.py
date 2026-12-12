"""Atomic recovery of the explicit selection of an interrupted download run.

The normal v1 pack format remains readable by older versions. The extra recovery
metadata contains only per-mod file choices and destination kinds, not credentials,
signed URLs or machine-specific destination paths.
"""
import json
import os
import tempfile
from pathlib import Path

from .file_catalog import FileChoice
from .install_plan import TARGETS, mod_key
from .links import normalize_entries
from .recovery_center import read_record, safe_info, identity

MAX_BYTES = 8*1024**2


def save_recovery(path, items, targets, file_choices, *, profile_id=None):
    path = Path(path).absolute()
    mods = normalize_entries(items)
    choices = {}
    for item in mods:
        key = mod_key(item)
        target = targets[key]
        if target not in TARGETS:
            raise ValueError('Invalid recovery target')
        pref = file_choices[key]
        choices[f'{key[0]}:{key[1]}'] = {'target': target, 'files': pref.as_dict()}
    payload = {'format': 'nexus-tab-pack-v1', 'mods': mods, 'resume': choices}
    if profile_id is not None:
        from .game_profiles import valid_id
        if not valid_id(profile_id):raise ValueError('Invalid recovery profile')
        payload['profile_id']=profile_id
    parse_recovery(payload)
    raw=json.dumps(payload,ensure_ascii=False,indent=2).encode('utf-8')
    if len(raw)>MAX_BYTES:raise ValueError('Recovery storage limit')
    path.parent.mkdir(parents=True,exist_ok=True)
    safe_info(path.parent,'directory')
    def stamp():
        try:info=safe_info(path,'file')
        except FileNotFoundError:return None
        if info.st_nlink!=1 or not info.st_ino:raise ValueError('Unsafe recovery file')
        return identity(info)
    previous=stamp()
    if previous is not None:
        from .game_profiles import DEFAULT
        old,reviewed=read_record(path,MAX_BYTES)
        parse_recovery(old)
        if reviewed!=previous or old.get('profile_id',DEFAULT)!=payload.get('profile_id',DEFAULT):
            raise ValueError('Recovery owner or file changed')
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='wb', dir=path.parent,
                                         prefix=path.name + '.', suffix='.tmp', delete=False) as out:
            temporary = Path(out.name)
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        if stamp()!=previous:raise ValueError('Recovery file changed before publication')
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read_recovery(path):
    from .game_profiles import DEFAULT, valid_id
    data,_=read_record(Path(path).absolute(),MAX_BYTES)
    ident=data.get('profile_id',DEFAULT)
    if not valid_id(ident):raise ValueError('Invalid recovery profile')
    mods,choices=parse_recovery(data)
    return ident,mods,choices


def recovery_profile(path):
    return _read_recovery(path)[0]


def load_recovery(path, *, expected_profile=None, expected_game=None):
    """Check ownership and contents from the same bounded record snapshot."""
    ident,mods,choices=_read_recovery(path)
    if expected_profile is not None and ident!=expected_profile:
        raise ValueError('Recovery owner mismatch')
    if expected_game and any(item['game']!=expected_game for item in mods):
        raise ValueError('Recovery game mismatch')
    return mods,choices


def parse_recovery(data):
    if not isinstance(data, dict) or data.get('format') != 'nexus-tab-pack-v1' or not isinstance(data.get('mods'), list):
        raise ValueError('Invalid recovery format')
    if 'profile_id' in data:
        from .game_profiles import valid_id
        if not valid_id(data['profile_id']):raise ValueError('Invalid recovery profile')
    for item in data['mods']:
        if not isinstance(item,dict) or not isinstance(item.get('url'),str):
            raise ValueError('Invalid recovery mod')
        ids=item.get('file_ids',[])
        if (not isinstance(ids,list) or any(type(fid) is not int or not 0<fid<2**31 for fid in ids)
                or len(ids)!=len(set(ids))):
            raise ValueError('Invalid recovery file IDs')
    mods = normalize_entries(data['mods'])
    if len(mods) != len(data['mods']) or any(not 0<m['mod_id']<2**31 for m in mods):
        raise ValueError('Invalid recovery mods')
    if 'resume' not in data:
        return mods, {}  # Earlier versions did not pin choices.
    resume = data['resume']
    if not isinstance(resume, dict):
        raise ValueError('Invalid recovery metadata')
    choices = {}
    for item in mods:
        key = mod_key(item)
        saved = resume.get(f'{key[0]}:{key[1]}')
        if not isinstance(saved, dict) or saved.get('target') not in TARGETS:
            raise ValueError('Invalid recovery target')
        files = saved.get('files')
        if not isinstance(files, dict) or files.get('mode') not in ('manual', 'auto'):
            raise ValueError('Invalid recovery file choice')
        ids = files.get('file_ids')
        if (not isinstance(ids, list) or any(type(fid) is not int or not 0 < fid < 2**31 for fid in ids)
                or len(ids)!=len(set(ids)) or (files['mode'] == 'auto' and ids)):
            raise ValueError('Invalid recovery file IDs')
        choices[key] = (saved['target'], FileChoice.from_dict(files))
    if len(choices) != len(resume):
        raise ValueError('Unexpected recovery entries')
    return mods, choices
