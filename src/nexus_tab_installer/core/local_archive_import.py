"""Copy explicitly selected local archives into the existing session library.

No source deletion, extraction, network requests or manager operations.
A failed member never grants an installation identity; successful members
remain available if a subsequent member fails.
"""
from pathlib import Path
from dataclasses import dataclass
import shutil

from nexus_tab_installer.core.game_profiles import valid_game
from nexus_tab_installer.core.recovery_center import safe_info
from nexus_tab_installer.core.session_library import ModCollection,record_local_archive
from nexus_tab_installer.downloads.archives import archive_identity,verify_archive,archive_failure_reason
from nexus_tab_installer.downloads.integrity import is_supported,MAX_HASH_BYTES,IntegrityStore
from nexus_tab_installer.downloads.export import export_archive
from nexus_tab_installer.downloads.transfer import DownloadError

MAX_IMPORT=500


@dataclass(frozen=True)
class LocalSelection:
    path: Path
    identity: tuple


@dataclass(frozen=True)
class ImportResult:
    source: Path
    destination: Path | None
    reason: str


def select_local_archives(root,paths):
    root=Path(root)
    safe_info(root,'directory')
    if not 1<=len(paths)<=MAX_IMPORT:raise ValueError('Invalid local archive count')
    result=[];seen=set();identities=set()
    for path in paths:
        path=Path(path)
        if (not path.is_absolute() or path.resolve()!=path or path.is_relative_to(root)
                or not is_supported(path) or path.name.startswith('.') or any(ord(c)<32 for c in path.name)):
            raise ValueError('Unsafe local archive path')
        ident=archive_identity(path)
        key=ident[:2]
        if path in seen or (key[1] and key in identities) or not 0<ident[2]<=MAX_HASH_BYTES:
            raise ValueError('Duplicate or unsupported local archive')
        seen.add(path);identities.add(key)
        result.append(LocalSelection(path,ident))
    return tuple(result)


def import_local_archives(root,selection,game,*,stop=lambda:False):
    root=Path(root)
    if not valid_game(game):raise ValueError('Invalid declared game')
    # Revalidate selection before allocating a session. No source path is resolved
    # into a different file or silently rebound to the current game.
    if not selection or select_local_archives(root,[s.path for s in selection])!=tuple(selection):
        raise ValueError('Local selection changed')
    if shutil.disk_usage(root).free<sum(s.identity[2] for s in selection):
        raise OSError('Insufficient space for local copies')
    results=[];session=None;digests=set()
    store=IntegrityStore(root)
    try:
        for selected in selection:
            path=selected.path
            if stop():
                results.append(ImportResult(path,None,'stopped'))
                continue
            target=None;target_identity=None
            try:
                if archive_identity(path)!=selected.identity:
                    raise ValueError('Local selection changed')
                details=verify_archive(path,game=game)
                if details['identity']!=selected.identity:
                    raise ValueError('Local selection changed')
                digest=details['sha256']
                if digest in digests:
                    results.append(ImportResult(path,None,'duplicate'))
                    continue
                if stop():
                    results.append(ImportResult(path,None,'stopped'))
                    continue
                if session is None:session=ModCollection.create(root,[])
                safe_info(session.folder,'directory')
                # Never hardlink to the user's source and never overwrite an
                # existing library file, including identically named archives.
                target=export_archive(path,session.folder,link=False,reuse_identical=False)
                target_identity=archive_identity(target)
                if archive_identity(path)!=selected.identity:
                    raise ValueError('Local selection changed')
                status,_=store.check(target,game=game,force=True,expected_identity=target_identity)
                if status.state!='verified' or status.sha256!=digest:
                    raise ValueError('Local copy differs')
                if archive_identity(target)!=target_identity or archive_identity(path)!=selected.identity:
                    raise ValueError('Local selection changed')
                record_local_archive(target,game,digest)
                digests.add(digest)
                results.append(ImportResult(path,target,''))
            except (OSError,ValueError,DownloadError,RuntimeError) as exc:
                reason=archive_failure_reason(exc)
                if reason=='archive_unknown':reason='archive_unavailable'
                # Remove only the copy created by this call, if still identical
                # to its observed file identity. Never remove the original.
                if target is not None and target_identity is not None:
                    try:
                        if archive_identity(target)==target_identity:target.unlink()
                    except (OSError,DownloadError):pass
                results.append(ImportResult(path,None,reason))
    finally:
        if session is not None:session.discard_if_empty()
    return tuple(results)
