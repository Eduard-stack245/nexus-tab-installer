"""Persistent local archive fingerprints. A failed check never removes a download.

The first verified SHA-256 is retained as a baseline. Metadata is only a cache
hint; before delivery we read the bytes again, and never silently trust a new
hash for the same library path. No authenticity or malware claims are made.
"""
from pathlib import Path
from dataclasses import dataclass
import hashlib
import json
import os
import re
import threading
import time

from nexus_tab_installer.core.recovery_center import safe_info, read_record
from nexus_tab_installer.core.session_undo import atomic_json
from nexus_tab_installer.core.file_kinds import is_archive_name
from nexus_tab_installer.downloads.archives import verify_archive, archive_identity, archive_failure_reason, ArchiveVerificationError
from nexus_tab_installer.core.archive_diagnostics import REASONS
from nexus_tab_installer.downloads.transfer import DownloadError

FORMATS={'.zip','.7z','.rar'}
MAX_HASH_BYTES=8*1024**3
MAX_RECORDS=20000
MAX_CACHE=16*1024**2
HEX=re.compile(r'[0-9a-f]{64}\Z')
STATES={'verified','failed','changed'}
_MISSING=object()
_LOCK=threading.RLock()
_CACHE_LOCK=threading.RLock()


@dataclass(frozen=True)
class Integrity:
    state: str
    sha256: str=''
    baseline: str=''
    identity: tuple=()
    checked: int=0
    reason: str=''


def is_supported(path):
    return Path(path).suffix.casefold() in FORMATS


def fingerprint(path):
    info=safe_info(path,'file')
    if info.st_size>MAX_HASH_BYTES:
        raise DownloadError('Архив превышает лимит проверки SHA-256 (8 ГиБ).')
    before=archive_identity(path)
    h=hashlib.sha256()
    remaining=MAX_HASH_BYTES
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):
            remaining-=len(chunk)
            if remaining<0:raise DownloadError('Архив превышает лимит проверки SHA-256 (8 ГиБ).')
            h.update(chunk)
    if archive_identity(path)!=before:
        raise DownloadError('Архив изменился во время проверки.')
    return h.hexdigest(),before


class IntegrityStore:
    def __init__(self,sessions):
        self.sessions=Path(sessions).absolute()
        self.path=self.sessions.parent/'history'/'archive-integrity.json'

    def key(self,path):
        path=Path(path).expanduser().absolute()
        rel=path.relative_to(self.sessions)
        if len(rel.parts)!=2 or any(p.startswith('.') or ':' in p or p in ('..','.') for p in rel.parts):
            raise ValueError('Unsafe archive path')
        safe_info(self.sessions,'directory')
        safe_info(path.parent,'directory')
        safe_info(path,'file')
        return rel.as_posix().casefold()

    def _read(self):
        try:
            data,_=read_record(self.path,MAX_CACHE)
        except FileNotFoundError:
            return {}
        rows=data.get('records')
        if data.get('version')!=1 or not isinstance(rows,dict) or len(rows)>MAX_RECORDS:
            raise ValueError('Invalid archive integrity index')
        for k,r in rows.items():
            if (not isinstance(k,str) or not isinstance(r,dict) or
                r.get('state') not in STATES or type(r.get('checked')) is not int or
                not isinstance(r.get('identity'),list) or len(r['identity'])!=5 or
                any(type(n) is not int for n in r['identity']) or
                any(not isinstance(r.get(f),str) or (r[f] and not HEX.fullmatch(r[f])) for f in ('sha256','baseline')) or
                (r['state']=='verified' and (not r['sha256'] or r['sha256']!=r['baseline'])) or
                not isinstance(r.get('reason',''),str) or (r.get('reason','') not in REASONS and r.get('reason','')!='')):
                raise ValueError('Invalid archive integrity record')
        return rows

    def snapshot(self):
        try:
            with _CACHE_LOCK:return self._read()
        except (OSError,ValueError,TypeError,RuntimeError):
            return None

    def status(self,path,records=_MISSING):
        path=Path(path).absolute()
        if not is_archive_name(path.name):return Integrity('plain')
        if not is_supported(path):return Integrity('unsupported')
        try:
            key=self.key(path)
            if records is _MISSING:
                records=self.snapshot()
            if records is None:return Integrity('unavailable')
            row=records.get(key)
            if not row:return Integrity('unchecked')
            ident=archive_identity(path)
            state=row['state'] if tuple(row['identity'])==ident else 'changed'
            reason='archive_changed' if state=='changed' else row.get('reason','') if state=='failed' else ''
            return Integrity(state,row['sha256'],row['baseline'],tuple(row['identity']),row['checked'],reason)
        except (OSError,ValueError,TypeError,RuntimeError):
            return Integrity('unavailable')

    def check(self,path,*,game=None,preview=False,force=False,expected_identity=None):
        """Return (status, optional full preview); use a content hash even on cache hit."""
        path=Path(path).expanduser().absolute()
        if not is_archive_name(path.name):return Integrity('plain'),None
        if not is_supported(path):return Integrity('unsupported'),None
        with _LOCK:
            key=self.key(path)
            rows=self._read()
            old=rows.get(key,{})
            from nexus_tab_installer.core.session_library import local_archive_baseline
            declared=local_archive_baseline(path)
            baseline=old.get('baseline','')
            if declared and baseline and declared!=baseline:raise ValueError('Local import baseline changed')
            baseline=declared or baseline
            if expected_identity is not None and archive_identity(path)!=expected_identity:
                raise DownloadError('Архив изменился во время проверки.')
            sha,ident=fingerprint(path)
            if expected_identity is not None and ident!=expected_identity:
                raise DownloadError('Архив изменился во время проверки.')
            details=None
            reason=''
            if baseline and sha!=baseline:
                state='changed'
                reason='archive_changed'
            elif not force and not preview and old.get('state')=='verified' and sha==baseline:
                state='verified'
            else:
                try:
                    details=verify_archive(path,game=game)
                    if details['sha256']!=sha or details['identity']!=ident or archive_identity(path)!=ident:
                        raise DownloadError('Архив изменился во время проверки.')
                    state='verified'
                    baseline=baseline or sha
                except DownloadError as exc:
                    # A decoder limitation is not evidence of corruption.
                    state='failed'
                    reason=archive_failure_reason(exc)
                    details=None
            if archive_identity(path)!=ident:
                raise DownloadError('Архив изменился во время проверки.')
            if key not in rows and len(rows)>=MAX_RECORDS:
                raise DownloadError('Достигнут лимит журнала проверки архивов.')
            result=Integrity(state,sha,baseline,ident,time.time_ns(),reason)
            rows[key]={'state':state,'sha256':sha,'baseline':baseline,'identity':list(ident),'checked':result.checked,'reason':reason}
            data={'version':1,'records':rows}
            if len(json.dumps(data,ensure_ascii=False,indent=2).encode('utf-8'))>MAX_CACHE:
                raise DownloadError('Достигнут лимит журнала проверки архивов.')
            self.path.parent.mkdir(parents=True,exist_ok=True)
            safe_info(self.path.parent,'directory')
            if os.path.lexists(self.path):safe_info(self.path,'file')
            # Windows cannot replace a file while another handle has it open.
            # Serialize only short index reads/writes; the UI never waits for hashing.
            with _CACHE_LOCK:
                for attempt in range(10):
                    try:
                        atomic_json(self.path,data)
                        break
                    except PermissionError:
                        if attempt==9:raise
                        time.sleep(.05)
            return result,details

    def require(self,path,*,game=None):
        result,_=self.check(path,game=game)
        if result.state not in ('verified','plain'):
            raise ArchiveVerificationError(result.reason or 'archive_unknown')
        return result


def require_verified(path,*,store=None,game=None):
    """External files are checked without writing an application cache."""
    path=Path(path).expanduser().absolute()
    if not is_archive_name(path.name):return None
    if not is_supported(path):
        raise DownloadError('Формат архива не поддерживается проверкой целостности.')
    if store is not None:
        return store.require(path,game=game).identity
    before=archive_identity(path)
    if before[2]>MAX_HASH_BYTES:raise DownloadError('Архив превышает лимит проверки SHA-256 (8 ГиБ).')
    return verify_archive(path,game=game)['identity']
