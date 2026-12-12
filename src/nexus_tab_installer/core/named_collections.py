"""User-named, portable collections, independent of the current download queue."""
import json
import os
import tempfile
import time
import threading
from functools import wraps
from pathlib import Path

from .file_catalog import FileChoice
from .install_plan import TARGETS, mod_key
from .links import normalize_entries

LIMIT = 10000
MAX_LISTS = 200
MAX_BYTES = 16 * 1024 * 1024
_STORAGE_LOCK = threading.RLock()


def serialized(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        with _STORAGE_LOCK:
            return fn(*args, **kwargs)
    return call


def _name(value):
    name = str(value).strip()
    if not name or len(name) > 80 or any(ord(c) < 32 for c in name):
        raise ValueError('Invalid collection name')
    return name


def _entry(items, choices):
    mods = normalize_entries(items)
    if not mods or len(mods) > LIMIT:
        raise ValueError('Invalid collection size')
    saved = {}
    for item in mods:
        key = mod_key(item)
        selected, target, pref = choices[key]
        if type(selected) is not bool or target not in TARGETS or not isinstance(pref, FileChoice):
            raise ValueError('Invalid collection choice')
        raw = pref.as_dict()
        if (raw['mode'] not in ('auto', 'manual') or
                any(type(x) is not int or not 0 < x < 2**31 for x in raw['file_ids']) or
                (raw['mode'] == 'auto' and raw['file_ids'])):
            raise ValueError('Invalid file choice')
        saved[f'{key[0]}:{key[1]}'] = {'selected': selected, 'target': target, 'files': raw}
    return {'mods': mods, 'choices': saved}


def _decode(record):
    if not isinstance(record, dict) or not isinstance(record.get('mods'), list):
        raise ValueError('Invalid collection')
    mods = normalize_entries(record['mods'])
    if len(mods) != len(record['mods']) or not mods or len(mods) > LIMIT:
        raise ValueError('Invalid collection mods')
    raw = record.get('choices')
    if not isinstance(raw, dict) or len(raw) != len(mods):
        raise ValueError('Invalid collection choices')
    choices = {}
    for item in mods:
        key = mod_key(item)
        data = raw.get(f'{key[0]}:{key[1]}')
        if not isinstance(data, dict) or type(data.get('selected')) is not bool or data.get('target') not in TARGETS:
            raise ValueError('Invalid collection choice')
        pref = data.get('files')
        if (not isinstance(pref, dict) or pref.get('mode') not in ('auto', 'manual')
                or not isinstance(pref.get('file_ids'), list)
                or any(type(x) is not int or not 0 < x < 2**31 for x in pref['file_ids'])
                or (pref['mode'] == 'auto' and pref['file_ids'])):
            raise ValueError('Invalid collection files')
        choices[key] = (data['selected'], data['target'], FileChoice.from_dict(pref))
    return mods, choices


class NamedCollections:
    def __init__(self, path):
        self.path = Path(path)

    @serialized
    def _read(self):
        try:
            if self.path.stat().st_size > MAX_BYTES:
                raise ValueError('Collection storage is too large')
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict) or data.get('format') != 'nexus-tab-collections-v1':
            raise ValueError('Invalid collection storage')
        records = data.get('collections')
        if not isinstance(records, dict) or len(records) > MAX_LISTS:
            raise ValueError('Invalid collection storage')
        seen = set()
        for name, record in records.items():
            if _name(name) != name or name.casefold() in seen:
                raise ValueError('Invalid collection name')
            seen.add(name.casefold())
            _decode(record)
        return records

    def names(self):
        return sorted(self._read(), key=str.casefold)

    def summaries(self,*,game=''):
        records=self._read()
        return [(name,len(records[name]['mods'])) for name in sorted(records,key=str.casefold)
                if not game or all(item['game']==game for item in normalize_entries(records[name]['mods']))]

    def load(self, name):
        return _decode(self._read()[name])

    @serialized
    def save(self, name, items, choices, *, update=False):
        name = _name(name)
        records = self._read()
        existing = next((n for n in records if n.casefold() == name.casefold()), None)
        if (update and existing is None) or (not update and existing is not None):
            raise FileExistsError('Collection name conflict')
        if not update and len(records) >= MAX_LISTS:
            raise ValueError('Too many collections')
        name = existing or name
        records[name] = _entry(items, choices)
        self._write(records)
        return name

    def _write(self, records):
        payload = json.dumps({'format': 'nexus-tab-collections-v1', 'collections': records},
                             ensure_ascii=False, indent=2).encode('utf-8')
        if len(payload) > MAX_BYTES:
            raise ValueError('Collection storage is too large')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix='collections-', suffix='.tmp', delete=False) as out:
                temporary = Path(out.name)
                out.write(payload)
                out.flush()
                os.fsync(out.fileno())
            for attempt in range(6):
                try:
                    temporary.replace(self.path)
                    break
                except PermissionError as exc:
                    if os.name!='nt' or getattr(exc,'winerror',None) not in (5,32,33) or attempt==5:
                        raise
                    time.sleep(0.02*(2**attempt))
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    @serialized
    def portable_snapshot(self):
        """Strict receipt for a bulk portable import, without changing legacy reads."""
        from .settings_transfer import read_json
        try:data,stamp=read_json(self.path,MAX_BYTES)
        except FileNotFoundError:return {'records':{},'stamp':None}
        if set(data)!={'format','collections'} or data['format']!='nexus-tab-collections-v1':
            raise ValueError('Invalid collection storage')
        records=data['collections']
        if not isinstance(records,dict) or len(records)>MAX_LISTS:raise ValueError('Invalid collection storage')
        seen=set()
        for name,record in records.items():
            if _name(name)!=name or name.casefold() in seen:raise ValueError('Invalid collection name')
            seen.add(name.casefold())
            _decode(record)
        return {'records':records,'stamp':stamp}

    @serialized
    def merge_portable(self,expected,replacement):
        """Single atomic append-only commit, preserving all existing records."""
        from .recovery_center import safe_info
        if self.portable_snapshot()!=expected:raise ValueError('Collection storage changed')
        before=expected['records']
        if (not isinstance(replacement,dict) or len(replacement)>MAX_LISTS or
                any(name not in replacement or replacement[name]!=record for name,record in before.items())):
            raise ValueError('Existing collection changed')
        seen=set()
        for name,record in replacement.items():
            if _name(name)!=name or name.casefold() in seen:raise ValueError('Invalid collection name')
            seen.add(name.casefold())
            mods,choices=_decode(record)
            if name not in before and _entry(mods,choices)!=record:raise ValueError('Noncanonical collection')
        path=self.path.absolute()
        safe_info(path.parent,'directory')
        if self.portable_snapshot()!=expected:raise ValueError('Collection storage changed')
        if replacement!=before:self._write(replacement)

    def record(self, name):
        return self._read().get(name)

    @serialized
    def restore_record(self, name, expected, replacement):
        name = _name(name)
        records = self._read()
        if records.get(name) != expected or any(n != name and n.casefold()==name.casefold() for n in records):
            raise ValueError('Collection changed outside this action')
        if replacement is None:
            records.pop(name, None)
        else:
            _decode(replacement)
            if name not in records and len(records) >= MAX_LISTS:
                raise ValueError('Too many collections')
            records[name] = replacement
        self._write(records)
