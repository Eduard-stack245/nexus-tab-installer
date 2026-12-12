"""Versioned portable backup bundles. One reviewed section per restore.

No machine-specific paths, credentials, active profile ID, queue or history.
Checksums detect damage, not authorship. Local records are never overwritten
by profile/collection imports. No cross-store transaction is claimed.
"""
from pathlib import Path
from dataclasses import dataclass
from copy import deepcopy
import hashlib
import json
import os
import re
import time
import uuid

from . import settings_transfer as t, game_profiles as p, named_collections as c, hotkeys as h
from .recovery_center import safe_info

FORMAT='nexus-tab-backup-v1'
LIMIT=32*1024**2
SECTIONS=(*t.CATEGORIES,'hotkeys','profiles','collections')
HASH=re.compile(r'[0-9a-f]{64}\Z')
BUNDLE_NAME=re.compile(r'portable-(?:backup|before)-[0-9a-f]{32}\.json\Z')
LEGACY_NAME=re.compile(r'settings-backup-[0-9a-f]{32}\.json\Z')


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')).hexdigest()


def profile_payload(record):
    name=p.name_of(record['name'])
    game=record['game']
    if not p.valid_game(game):raise ValueError('Invalid portable profile')
    mods,choices,default,mode,_=p.decode_workspace(game,record['workspace'])
    state=p.workspace(game,mods,choices,default,mode)
    state.pop('paths')
    return {'name':name,'game':game,'workspace':state}


def check_profile(row):
    if (not isinstance(row,dict) or set(row)!={'name','game','workspace'} or
        not isinstance(row['workspace'],dict) or set(row['workspace'])!={'mods','choices','default_target','source_mode'}):
        raise ValueError('Invalid portable profile')
    full={**row,'workspace':{**row['workspace'],'paths':p.empty_paths()}}
    if profile_payload(full)!=row:raise ValueError('Noncanonical portable profile')
    return full


def collection_payload(record):
    mods,choices=c._decode(record)
    return c._entry(mods,choices)


def check_collection(row):
    if not isinstance(row,dict) or set(row)!={'name','record'} or not isinstance(row['name'],str) or c._name(row['name'])!=row['name']:
        raise ValueError('Invalid portable collection')
    if collection_payload(row['record'])!=row['record']:raise ValueError('Noncanonical portable collection')
    return row


def check_section(section,value):
    if section in t.CATEGORIES:
        t.validate_payload({'format':t.FORMAT,'categories':{section:value}})
    elif section=='hotkeys':
        if h.validate(value)!=value:raise ValueError('Noncanonical shortcuts')
    elif section in ('profiles','collections'):
        limit=p.MAX_PROFILES if section=='profiles' else c.MAX_LISTS
        if not isinstance(value,list) or len(value)>limit:raise ValueError('Too many records')
        names=set();count=0
        for row in value:
            if section=='profiles':
                check_profile(row);count+=len(row['workspace']['mods'])
            else:
                check_collection(row);count+=len(row['record']['mods'])
            name=row['name'].casefold()
            if name in names:raise ValueError('Duplicate name')
            names.add(name)
            if count>50000:raise ValueError('Too many mods')
    else:raise ValueError('Unsupported section')
    return value


def document(sections,*,created=None):
    if not isinstance(sections,dict) or not sections or set(sections)-set(SECTIONS):
        raise ValueError('Invalid backup sections')
    for section,value in sections.items():check_section(section,value)
    data={'format':FORMAT,'created':int(time.time()) if created is None else created,'sections':deepcopy(sections)}
    if type(data['created']) is not int or not 0<=data['created']<=4102444800:raise ValueError('Invalid backup date')
    return {**data,'sha256':digest(data)}


def read(path):
    data,stamp=t.read_json(path,LIMIT)
    if set(data)!={'format','created','sections','sha256'} or data['format']!=FORMAT or not isinstance(data['sha256'],str) or not HASH.fullmatch(data['sha256']):
        raise ValueError('Unsupported backup format')
    if document(data['sections'],created=data['created'])!=data:raise ValueError('Backup checksum mismatch')
    return data,stamp


def capture(sections,values,bindings,registry,collections):
    selected=tuple(sections)
    if not selected or len(set(selected))!=len(selected) or set(selected)-set(SECTIONS):
        raise ValueError('Invalid backup selection')
    result={}
    for section in selected:
        if section in t.CATEGORIES:result[section]=t.payload(values,(section,))['categories'][section]
        elif section=='hotkeys':result[section]=h.validate(bindings)
        elif section=='profiles':
            p.validate_registry(registry)
            result[section]=[profile_payload(r) for k,r in sorted(registry['profiles'].items(),key=lambda x:x[1]['name'].casefold()) if k!=p.DEFAULT]
        else:
            result[section]=[{'name':name,'record':collection_payload(record)} for name,record in sorted(collections.items(),key=lambda x:x[0].casefold())]
    return document(result)


def publish(directory,doc,*,before=False):
    directory=Path(directory).absolute()
    safe_info(directory.parent,'directory')
    directory.mkdir(exist_ok=True)
    safe_info(directory,'directory')
    if document(doc['sections'],created=doc['created'])!=doc:raise ValueError('Invalid backup')
    path=directory/('portable-'+('before' if before else 'backup')+'-'+uuid.uuid4().hex+'.json')
    return t.write_new(path,doc,LIMIT)


@dataclass(frozen=True)
class CatalogRow:
    path:Path
    kind:str
    size:int
    modified:int
    state:str
    sections:tuple
    stamp:str|None


def catalog(directory,legacy,*,legacy_packs=None,max_entries=1000,max_rows=100,max_bytes=64*1024**2,max_seconds=3):
    """Bounded inventory; uninspected/damaged files are not offered for restore."""
    deadline=time.monotonic()+max_seconds;entries=0;rows=[];partial=False
    folders=[(directory,BUNDLE_NAME,'bundle'),(legacy,LEGACY_NAME,'legacy')]
    if legacy_packs is not None:folders.append((legacy_packs,LEGACY_NAME,'legacy'))
    seen=set()
    for folder,pattern,kind in folders:
        folder=Path(folder).absolute()
        if folder in seen:continue
        seen.add(folder)
        try:
            safe_info(folder,'directory')
            with os.scandir(folder) as listing:
                for entry in listing:
                    entries+=1
                    if entries>max_entries or time.monotonic()>=deadline:
                        partial=True;break
                    if not pattern.fullmatch(entry.name):continue
                    try:
                        path=Path(entry.path)
                        info=safe_info(path,'file')
                    except OSError:
                        partial=True;continue
                    rows.append(CatalogRow(path,kind,info.st_size,int(info.st_mtime),'unchecked',(),None))
        except FileNotFoundError:pass
        except OSError:partial=True
        if entries>max_entries or time.monotonic()>=deadline:break
    rows.sort(key=lambda r:(r.modified,r.path.name),reverse=True)
    if len(rows)>max_rows:partial=True
    result=[]
    for row in rows[:max_rows]:
        if row.size>max_bytes or time.monotonic()>=deadline:
            result.append(row);partial=True;continue
        max_bytes-=row.size
        try:
            if row.kind=='bundle':
                data,stamp=read(row.path);sections=tuple(data['sections']);state='verified'
            else:
                data,stamp=t.read_json(row.path);sections=tuple(t.validate_payload(data)['categories']);state='legacy'
            result.append(CatalogRow(row.path,row.kind,row.size,row.modified,state,sections,stamp))
        except (OSError,ValueError,TypeError,KeyError,RecursionError,RuntimeError,OverflowError):
            result.append(CatalogRow(row.path,row.kind,row.size,row.modified,'invalid',(),None))
    return tuple(result),partial


@dataclass(frozen=True)
class Plan:
    path:Path
    stamp:str
    section:str
    local_digest:str
    changes:tuple
    additions:tuple
    skipped:tuple

    @property
    def actionable(self):return bool(self.changes or self.additions)


def inspect(path,section,current):
    """current is the actual full local store receipt, not just exported fields."""
    path=Path(path).absolute()
    data,stamp=read(path)
    if section not in data['sections']:raise ValueError('Section absent')
    value=data['sections'][section]
    changes=[];additions=[];skipped=[]
    if section in t.CATEGORIES or section=='hotkeys':
        before=current['values']
        for k,v in value.items():
            if before[k]!=v:changes.append((k,before[k],v))
    else:
        if section=='profiles':
            registry=current['registry']
            existing={r['name'].casefold():profile_payload(r) if k!=p.DEFAULT else None for k,r in registry['profiles'].items()}
            content={digest({k:v for k,v in r.items() if k!='name'}) for r in existing.values() if r is not None}
            capacity=p.MAX_PROFILES-sum(k!=p.DEFAULT for k in registry['profiles'])
        else:
            records=current['records']
            existing={name.casefold():{'name':name,'record':collection_payload(r)} for name,r in records.items()}
            content={digest(r['record']) for r in existing.values()}
            capacity=c.MAX_LISTS-len(records)
        for row in value:
            name=row['name'];key=name.casefold()
            signature=digest({k:v for k,v in row.items() if k!='name'} if section=='profiles' else row['record'])
            if key in existing:
                local=existing[key]
                reason='duplicate' if local is not None and (digest({k:v for k,v in local.items() if k!='name'}) if section=='profiles' else digest(local['record']))==signature else 'name_conflict'
                skipped.append((name,reason))
            elif signature in content:skipped.append((name,'duplicate_content'))
            elif len(additions)>=capacity:skipped.append((name,'limit'))
            else:additions.append(name);content.add(signature)
        # Reject oversized merged stores during preview, not after approval.
        if additions:
            chosen=set(additions)
            if section=='profiles':
                projected=deepcopy(registry)
                for i,row in enumerate(value):
                    if row['name'] not in chosen:continue
                    ident=f'{i:032x}'
                    while ident in projected['profiles']:ident=f'{int(ident,16)+len(value)+1:032x}'
                    projected['profiles'][ident]=check_profile(row)
                limit=p.MAX_BYTES
            else:
                projected={'format':'nexus-tab-collections-v1','collections':{**records,**{r['name']:r['record'] for r in value if r['name'] in chosen}}}
                limit=c.MAX_BYTES
            if len(json.dumps(projected,ensure_ascii=False,indent=2).encode('utf-8'))>limit:raise ValueError('Merged store too large')
    return Plan(path,stamp,section,digest(current),tuple(changes),tuple(additions),tuple(skipped))


def approved_value(plan,current):
    if inspect(plan.path,plan.section,current)!=plan or not plan.actionable:raise ValueError('Stale or empty backup preview')
    doc,stamp=read(plan.path)
    if stamp!=plan.stamp:raise ValueError('Backup changed')
    return deepcopy(doc['sections'][plan.section])


def merge_profiles(plan,current):
    value=approved_value(plan,current)
    result=deepcopy(current['registry'])
    for row in value:
        if row['name'] in plan.additions:result,_=p.import_profile(result,check_profile(row),row['name'])
    return result


def merge_collections(plan,current):
    value=approved_value(plan,current)
    result=deepcopy(current['records'])
    for row in value:
        if row['name'] in plan.additions:result[row['name']]=deepcopy(row['record'])
    return result


def settings_current(config,values,section):
    return {'values':t.payload(values,(section,))['categories'][section],
            'stamp':t.config_snapshot(config)[1]}


def shortcuts_current(store,bindings,stamp):
    saved=store.load()
    if saved!=(bindings,stamp):raise ValueError('Shortcut settings changed')
    return {'values':h.validate(bindings),'stamp':stamp}


def restore_settings(plan,config,values,directory):
    if plan.section not in t.CATEGORIES:raise ValueError('Invalid settings section')
    with t.SETTINGS_LOCK:
        current=settings_current(config,values,plan.section)
        proposed=approved_value(plan,current)
        existing,stamp=t.config_snapshot(config)
        if stamp!=current['stamp']:raise ValueError('Settings changed')
        backup=publish(directory,document({plan.section:current['values']}),before=True)
        if settings_current(config,values,plan.section)!=current:raise ValueError('Settings changed')
        safe_info(Path(config).absolute().parent,'directory')
        t.write_config(config,{**existing,**proposed})
        return backup,proposed


def restore_shortcuts(plan,store,bindings,stamp,directory):
    if plan.section!='hotkeys':raise ValueError('Invalid shortcuts section')
    with h._LOCK:
        current=shortcuts_current(store,bindings,stamp)
        proposed=approved_value(plan,current)
        backup=publish(directory,document({'hotkeys':current['values']}),before=True)
        result=store.save(proposed,stamp)
        return backup,result


def profile_current(store,expected,current):
    try:
        stored,stamp=t.read_json(store.path,p.MAX_BYTES)
        p.validate_registry(stored)
    except FileNotFoundError:
        stored,stamp=p.empty_registry(),None
    if stored!=expected or store.load()!=expected:raise ValueError('Profile storage changed')
    p.validate_registry(current)
    active=expected['active']
    if (current['active']!=active or
        p.snapshot_active(expected,current['profiles'][active]['workspace'])!=current):
        raise ValueError('Unexpected profile changes')
    return {'registry':current,'stamp':stamp}


def restore_profiles(plan,store,expected,current,directory):
    if plan.section!='profiles':raise ValueError('Invalid profile section')
    with p._LOCK:
        if profile_current(store,expected,current['registry'])!=current:raise ValueError('Profile storage changed')
        result=merge_profiles(plan,current)
        p.validate_registry(result)
        if len(json.dumps(result,ensure_ascii=False,indent=2).encode('utf-8'))>p.MAX_BYTES:raise ValueError('Profile storage limit')
        backup=publish(directory,capture(('profiles',),{}, {},current['registry'],{}),before=True)
        if profile_current(store,expected,current['registry'])!=current:raise ValueError('Profile storage changed')
        return backup,store.commit(expected,result)


def restore_collections(plan,store,current,directory):
    if plan.section!='collections':raise ValueError('Invalid collection section')
    with c._STORAGE_LOCK:
        if store.portable_snapshot()!=current:raise ValueError('Collection storage changed')
        result=merge_collections(plan,current)
        if len(json.dumps({'format':'nexus-tab-collections-v1','collections':result},ensure_ascii=False,indent=2).encode('utf-8'))>c.MAX_BYTES:
            raise ValueError('Collection storage limit')
        backup=publish(directory,capture(('collections',),{},{},{},current['records']),before=True)
        store.merge_portable(current,result)
        return backup
