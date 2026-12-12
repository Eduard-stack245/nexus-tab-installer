"""Downloaded archives live in sessions: one folder per download run, named by its date and time.

    data/sessions/2026-11-06 19-07-12/Some Mod-123-1-0.zip
                                      Other Mod-456-2-1.7z
                                      collection.json   (hidden: which Nexus file each archive is)

An archive lies in the session that downloaded it and is never copied. The folder on disk is the
truth: an archive that was deleted or moved away simply stops being listed. Manifests only add
details to files that are really there, so they can never point outside their own folder.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import shutil
import stat
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from threading import RLock

from nexus_tab_installer.core.display import clean_mod_title
from nexus_tab_installer.core.metadata_values import metadata_int
from nexus_tab_installer.core.storage_usage import _link

MANIFEST = 'collection.json'
NAME_FORMAT = '%Y-%m-%d %H-%M-%S'
_FOLDER_TIME = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}-\d{2}-\d{2})')
_UNFINISHED = ('.part', '.tmp')
_lock = RLock()


@dataclass
class Archive:
    path: Path
    size: int
    title: str = ''
    game: str = ''
    mod_id: int = 0
    file_id: int = 0
    origin: str = ''
    local_sha256: str = ''

    @property
    def install_identity(self):
        from nexus_tab_installer.core.game_profiles import valid_game
        if not valid_game(self.game):return None
        if self.origin=='local':
            if self.mod_id==self.file_id==0 and re.fullmatch('[0-9a-f]{64}',self.local_sha256):
                return ('local',self.game,self.local_sha256)
            return None
        if self.mod_id>0 and self.file_id>0:return ('nexus',self.game,self.mod_id,self.file_id)
        return None


@dataclass
class Session:
    folder: Path
    when: datetime
    archives: list[Archive] = field(default_factory=list)

    @property
    def size(self):
        return sum(archive.size for archive in self.archives)


def _hide(path):
    """The person opens a session folder to see archives, not our notes about them."""
    if os.name == 'nt':
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(str(path), 2)


def _write_manifest(folder, data):
    manifest = Path(folder) / MANIFEST
    temporary = manifest.with_name(MANIFEST + '.tmp')
    with _lock:
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        # Windows refuses to replace a file while anyone reads it, and that includes an antivirus.
        for attempt in range(40):
            try:
                temporary.replace(manifest)
                break
            except PermissionError:
                if attempt == 39:
                    raise
                time.sleep(0.05)
        _hide(manifest)


def _read_manifest(folder):
    try:
        with _lock:  # never during a write of this program: see above
            text = (Path(folder) / MANIFEST).read_text(encoding='utf-8')
        data = json.loads(text)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _records(data, key):
    entries = data.get(key)
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def same_content(first, second):
    first, second = Path(first), Path(second)
    if first.stat().st_size != second.stat().st_size:
        return False
    return file_hash(first) == file_hash(second)


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def place_archive(source, folder, *, reuse_identical=True):
    """Move a file; distinct download identities must not share one manifest path."""
    source, folder = Path(source), Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if not reuse_identical:
        from nexus_tab_installer.downloads.export import export_archive
        if source.parent.resolve()==folder.resolve():
            return source
        target=export_archive(source,folder,link=True,reuse_identical=False)
        source.unlink()
        return target
    with _lock:
        target = folder / source.name
        if target.exists() and target.samefile(source):
            return target
        for number in itertools.count(2):
            if not target.exists():
                break
            if same_content(source, target):
                source.unlink()
                return target
            target = folder / f'{source.stem} ({number}){source.suffix}'
        shutil.move(str(source), str(target))
        return target


def local_record_digest(row):
    from nexus_tab_installer.core.game_profiles import valid_game
    digest=row.get('sha256')
    return (digest if row.get('origin')=='local' and valid_game(row.get('game'))
            and type(row.get('mod_id')) is int and row['mod_id']==0
            and type(row.get('file_id')) is int and row['file_id']==0
            and isinstance(digest,str) and re.fullmatch('[0-9a-f]{64}',digest) else '')


def local_archive_baseline(path):
    """The local import fingerprint survives deletion of the integrity cache."""
    path=Path(path)
    manifest=path.parent/MANIFEST
    if not _owned_stat(manifest,stat.S_ISREG):return ''
    matches=[r for r in _records(_read_manifest(path.parent),'files') if r.get('name')==path.name]
    if not any(r.get('origin')=='local' for r in matches):return ''
    if len(matches)!=1 or not local_record_digest(matches[0]):raise ValueError('Invalid local archive identity')
    return local_record_digest(matches[0])


def record_local_archive(path,game,digest):
    """Explicit game declaration for a verified local copy; no Nexus identity."""
    from nexus_tab_installer.core.game_profiles import valid_game
    from nexus_tab_installer.core.recovery_center import safe_info
    path=Path(path)
    if not valid_game(game) or not re.fullmatch('[0-9a-f]{64}',digest):raise ValueError('Invalid local archive identity')
    safe_info(path.parent,'directory')
    size=safe_info(path,'file').st_size
    with _lock:
        from nexus_tab_installer.core.recovery_center import read_record
        data,_=read_record(path.parent/MANIFEST,8*1024**2)
        if data.get('id')!=path.parent.name:raise ValueError('Invalid local import session')
        files=_records(data,'files')
        if any(e.get('name')==path.name for e in files):raise ValueError('Archive already registered')
        files.append({'name':path.name,'bytes':size,'game':game,'mod_id':0,'file_id':0,'origin':'local','sha256':digest})
        data['files']=files
        _write_manifest(path.parent,data)
    return path


def record_archive(path, game, mod_id, file_id):
    """Note in the session next to the archive which Nexus file it is."""
    path = Path(path)
    with _lock:
        data = _read_manifest(path.parent)
        files = [entry for entry in _records(data, 'files') if entry.get('name') != path.name]
        files.append({'game': str(game), 'mod_id': int(mod_id), 'file_id': int(file_id),
                      'name': path.name, 'bytes': path.stat().st_size})
        data['files'] = files
        _write_manifest(path.parent, data)
    return path


class ModCollection:
    """One download run. Its folder is removed again if nothing ends up in it."""

    def __init__(self, folder):
        self.folder = Path(folder)

    @classmethod
    def create(cls, root, mods, *, clock=None):
        moment = (clock or datetime.now)()
        name = moment.strftime(NAME_FORMAT)
        for attempt in itertools.count(1):
            folder = Path(root) / (name if attempt == 1 else f'{name} ({attempt})')
            try:
                folder.mkdir(parents=True)
                break
            except FileExistsError:
                continue
        _write_manifest(folder, {'id': folder.name, 'created_at': name,
                                 'mods': [{'game': m['game'], 'mod_id': int(m['mod_id']),
                                           'title': str(m.get('title') or ''), 'url': m.get('url', '')}
                                          for m in mods],
                                 'files': []})
        return cls(folder)

    def set_selection(self, chosen):
        with _lock:
            data = _read_manifest(self.folder)
            data['selection'] = [{'game': item['game'], 'mod_id': item['mod_id'], 'destination': target}
                                 for item, target in chosen]
            _write_manifest(self.folder, data)

    def discard_if_empty(self):
        _remove_if_empty(self.folder)


def _remove_if_empty(folder):
    """Only a folder holding nothing but its manifest goes away."""
    with _lock:
        try:
            if all(entry.name == MANIFEST for entry in folder.iterdir()):
                (folder / MANIFEST).unlink(missing_ok=True)
                folder.rmdir()
        except OSError:
            pass


def remove_archive(path, discard):
    """One file out of its session; `discard` decides where it goes. An emptied session goes too."""
    path = Path(path)
    with _lock:
        discard(path)
        data = _read_manifest(path.parent)
        if data:
            data['files'] = [entry for entry in _records(data, 'files') if entry.get('name') != path.name]
            _write_manifest(path.parent, data)
        _remove_if_empty(path.parent)


def remove_session(folder, discard):
    """A whole session with its notes, so that restoring it from the Recycle Bin restores all of it."""
    with _lock:
        discard(Path(folder))


def _owned_stat(path,kind):
    """Do not list or descend into symbolic links or Windows reparse points."""
    try:
        info=path.lstat()
        return info if not _link(info) and kind(info.st_mode) else None
    except OSError:
        return None


def remove_empty_sessions(root):
    """A run that was interrupted may have left its empty folder behind."""
    root = Path(root)
    if _owned_stat(root,stat.S_ISDIR):
        for folder in root.iterdir():
            if _owned_stat(folder,stat.S_ISDIR):
                _remove_if_empty(folder)


def archives_in(folder):
    folder=Path(folder)
    if not _owned_stat(folder,stat.S_ISDIR):return []
    try:
        return sorted((path for path in folder.iterdir()
                       if path.name != MANIFEST and not path.name.startswith('.')
                       and not path.name.endswith(_UNFINISHED) and _owned_stat(path,stat.S_ISREG)),
                      key=lambda path:path.name.lower())
    except OSError:
        return []


def _folder_time(folder):
    match = _FOLDER_TIME.match(folder.name)
    if match:
        try:
            return datetime.strptime(match[1], NAME_FORMAT)
        except ValueError:
            pass
    return datetime.fromtimestamp(folder.stat().st_mtime)


def list_sessions(root):
    """Sessions with archives, the newest first."""
    root = Path(root)
    if not _owned_stat(root,stat.S_ISDIR):
        return []
    sessions = []
    for folder in root.iterdir():
        if not _owned_stat(folder,stat.S_ISDIR):
            continue
        files = archives_in(folder)
        if not files:
            continue
        data = _read_manifest(folder) if _owned_stat(folder/MANIFEST,stat.S_ISREG) else {}
        recorded = {entry['name']:entry for entry in _records(data,'files') if isinstance(entry.get('name'),str)}
        titles = {(str(mod.get('game')), metadata_int(mod.get('mod_id'))): str(mod.get('title') or '')
                  for mod in _records(data, 'mods')}
        archives = []
        for path in files:
            entry = recorded.get(path.name, {})
            game, mod_id = str(entry.get('game') or ''), metadata_int(entry.get('mod_id'))
            origin=entry.get('origin')
            local_sha=''
            if origin=='local':
                local_sha=local_record_digest(entry)
                if not local_sha:game=''
                mod_id=0
            title = clean_mod_title(titles.get((game, mod_id), ''), game, mod_id)
            info=_owned_stat(path,stat.S_ISREG)
            if info is not None:
                archives.append(Archive(path, info.st_size, '' if title == f'Мод #{mod_id}' else title,
                                        game, mod_id, 0 if origin=='local' else metadata_int(entry.get('file_id')),
                                        'local' if origin=='local' else '',local_sha))
        if archives:
            try:sessions.append(Session(folder, _folder_time(folder), archives))
            except OSError:continue
    return sorted(sessions, key=lambda session: (session.when, session.folder.name), reverse=True)


class ArchiveIndex:
    """What has already been downloaded, so that the site is not asked for it again."""

    def __init__(self, root):
        self.archives = [archive for session in list_sessions(root) for archive in session.archives]

    def find(self, game, mod_id, file_id):
        """The archive of this exact Nexus file."""
        if not file_id:
            return None
        wanted = (str(game), int(mod_id), int(file_id))
        return next((archive for archive in self.archives
                     if archive.size > 0 and (archive.game, archive.mod_id, archive.file_id) == wanted), None)

    def recent(self, game, mod_id, max_age, now=None):
        """The newest fresh archive of a mod whose main file is not known yet (no API key)."""
        now = time.time() if now is None else now
        fresh = [(archive.path.stat().st_mtime, archive) for archive in self.archives
                 if archive.size > 0 and archive.game == str(game) and archive.mod_id == int(mod_id)]
        fresh = [entry for entry in fresh if now - entry[0] <= max_age]
        return max(fresh, key=lambda entry: entry[0])[1] if fresh else None
