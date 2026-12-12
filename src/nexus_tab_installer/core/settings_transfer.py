"""Portable, allowlisted settings transfers with a reviewed, stale-checked plan.

Only non-secret global settings are transferable. Local config is not exported,
and backups contain just the affected categories, never a copy of config.json.
"""
from dataclasses import dataclass
from pathlib import Path
import hashlib
import json
import os
import tempfile
import uuid

from .recovery_center import safe_info, identity
from .settings import SETTINGS_LOCK, write_config
from nexus_tab_installer.browser.pacing import PRESETS, CUSTOM, CUSTOM_DEFAULTS
from nexus_tab_installer.downloads.queue import parse_slots, DEFAULT_DOWNLOAD_SLOTS

FORMAT='nexus-tab-settings-v1'
LIMIT=64*1024
CONFIG_LIMIT=1024*1024
CATEGORIES={
    'general':('language','notify_enabled','auto_scan','updates_auto','requirements_mode'),
    'pace':('download_pace','pace_gap','pace_batch','pace_rest','pace_daily','download_slots'),
    'layout':('list_collapsed','setup_hidden','download_panel_hidden'),
}
BOOL_FIELDS=frozenset(('notify_enabled','auto_scan','updates_auto','list_collapsed','setup_hidden','download_panel_hidden'))
ENUMS={'language':('ru','en','uk'),'requirements_mode':('ask','auto','off'),'download_pace':(*PRESETS,CUSTOM)}
BOUNDS={'pace_gap':86400,'pace_batch':100000,'pace_rest':1440,'pace_daily':1000000}
DEFAULTS={'language':'ru','notify_enabled':True,'auto_scan':True,'updates_auto':True,'requirements_mode':'ask',
          'download_pace':'careful','download_slots':str(DEFAULT_DOWNLOAD_SLOTS),'pace_gap':str(CUSTOM_DEFAULTS['gap']),'pace_batch':str(CUSTOM_DEFAULTS['batch']),
          'pace_rest':str(CUSTOM_DEFAULTS['rest_minutes']),'pace_daily':str(CUSTOM_DEFAULTS['daily']),
          'list_collapsed':False,'setup_hidden':False,'download_panel_hidden':False}


def _pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('Duplicate JSON key')
        result[key]=value
    return result


def read_json(path,limit=LIMIT):
    path=Path(path).absolute()
    info=safe_info(path,'file')
    if info.st_size>limit:raise ValueError('JSON limit exceeded')
    with path.open('rb') as stream:raw=stream.read(limit+1)
    if len(raw)>limit or identity(safe_info(path,'file'))!=identity(info):
        raise ValueError('JSON file changed')
    obj=json.loads(raw,object_pairs_hook=_pairs)
    if not isinstance(obj,dict):raise ValueError('Invalid JSON object')
    return obj,hashlib.sha256(raw).hexdigest()


def value_of(key,value):
    if key in BOOL_FIELDS:
        if type(value) is not bool:raise ValueError('Invalid boolean')
    elif key in ENUMS:
        if not isinstance(value,str) or value not in ENUMS[key]:raise ValueError('Invalid option')
    elif key=='download_slots':
        parse_slots(value)
    elif key in BOUNDS:
        if not isinstance(value,str) or len(value)>7 or (value and (not value.isascii() or not value.isdecimal() or int(value)>BOUNDS[key])):
            raise ValueError('Invalid pacing value')
    else:raise ValueError('Unknown setting')
    return value


def selected_categories(names):
    names=tuple(names)
    if not names or len(set(names))!=len(names) or any(n not in CATEGORIES for n in names):
        raise ValueError('Invalid categories')
    return tuple(n for n in CATEGORIES if n in names)


def payload(values,names):
    return {'format':FORMAT,'categories':{n:{k:value_of(k,values[k]) for k in CATEGORIES[n]} for n in selected_categories(names)}}


def validate_payload(data):
    if set(data)!={'format','categories'} or data['format']!=FORMAT or not isinstance(data['categories'],dict):
        raise ValueError('Invalid settings transfer')
    groups=data['categories']
    for name in selected_categories(groups):
        fields=set(CATEGORIES[name])
        # V1 pacing documents predate download_slots. Preserve the local limit
        # when reading them; never invent a value in the imported document.
        allowed=(fields,fields-{'download_slots'}) if name=='pace' else (fields,)
        if not isinstance(groups[name],dict) or set(groups[name]) not in allowed:
            raise ValueError('Invalid settings fields')
        for k,v in groups[name].items():value_of(k,v)
    return data


def write_new(path,data,limit=LIMIT):
    """Exclusive publication; never overwrite existing exports or backups."""
    path=Path(path).absolute()
    raw=json.dumps(data,ensure_ascii=False,indent=2).encode('utf-8')
    if len(raw)>limit:raise ValueError('JSON limit exceeded')
    safe_info(path.parent,'directory')
    with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.settings-',suffix='.tmp',delete=False) as f:
        tmp=Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        # Windows rename is no-replace. Hard link publishes exclusively on POSIX.
        if os.name=='nt':tmp.rename(path)
        else:os.link(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def export_settings(path,values,names):
    return write_new(path,payload(values,names))


def config_snapshot(path):
    try:return read_json(path,CONFIG_LIMIT)
    except FileNotFoundError:return {},None


@dataclass(frozen=True)
class TransferPlan:
    path: Path
    source_hash: str
    config_hash: str|None
    categories: tuple
    before: tuple
    after: tuple
    @property
    def changes(self):
        return tuple((k,v,dict(self.after)[k]) for k,v in self.before if v!=dict(self.after)[k])


def inspect_import(path,config,current,names):
    path=Path(path).absolute()
    data,stamp=read_json(path)
    groups=validate_payload(data)['categories']
    names=selected_categories(names)
    if any(n not in groups for n in names):raise ValueError('Category absent from transfer')
    before=payload(current,names)['categories']
    _,config_hash=config_snapshot(config)
    return TransferPlan(path,stamp,config_hash,names,
                        tuple((k,before[n][k]) for n in names for k in CATEGORIES[n]),
                        tuple((k,groups[n].get(k,before[n][k])) for n in names for k in CATEGORIES[n]))


def apply_import(plan,config,current,backup_directory):
    """Validate exact plan again, publish secret-free backup, then commit config."""
    with SETTINGS_LOCK:
        if inspect_import(plan.path,config,current,plan.categories)!=plan:
            raise ValueError('Stale transfer preview')
        if not plan.changes:return None
        existing,stamp=config_snapshot(config)
        if stamp!=plan.config_hash:raise ValueError('Settings changed')
        config=Path(config).absolute()
        safe_info(config.parent,'directory')
        backup_directory=Path(backup_directory).absolute()
        backup_directory.mkdir(parents=True,exist_ok=True)
        safe_info(backup_directory,'directory')
        backup=backup_directory/('settings-backup-'+uuid.uuid4().hex+'.json')
        write_new(backup,payload(dict(plan.before),plan.categories))
        # Preserve every unselected local setting, including credentials, in place.
        if config_snapshot(config)[1]!=stamp:raise ValueError('Settings changed')
        write_config(config,{**existing,**dict(plan.after)})
        return backup
