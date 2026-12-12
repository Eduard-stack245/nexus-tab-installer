"""Local provenance and tree fingerprint for app-prepared MO2 staging.

Receipts are outside the extracted tree, so they cannot become mod files.
Missing/stale receipts for app staging fail closed. Arbitrary external folders
have no automatic attribution; the user must declare their game separately.
"""
import hashlib
import json
from pathlib import Path

from nexus_tab_installer.core.game_profiles import valid_game
from nexus_tab_installer.core.recovery_center import safe_info
from nexus_tab_installer.core.session_undo import atomic_json


def _receipt(root,ledger,stage):
    root,ledger,stage=(Path(p).expanduser().absolute() for p in (root,ledger,stage))
    safe_info(stage,'directory')
    if stage.parent!=root:
        raise ValueError('Not a direct app staging directory')
    safe_info(root,'directory')
    stamp=stage.stat()
    if not stamp.st_ino:raise ValueError('No directory identity')
    key=hashlib.sha256(stage.name.casefold().encode('utf-8')).hexdigest()
    return ledger,ledger/(key+'.json'),[stamp.st_dev,stamp.st_ino,stamp.st_ctime_ns]


def record(root,ledger,stage,game):
    if game is not None and not valid_game(game):raise ValueError('Invalid staging game')
    ledger,path,identity=_receipt(root,ledger,stage)
    ledger.mkdir(exist_ok=True)
    safe_info(ledger,'directory')
    if path.exists() or path.is_symlink():safe_info(path,'file')
    from nexus_tab_installer.integrations.mo2_install import stage_fingerprint
    digest=stage_fingerprint(stage)
    atomic_json(path,{'version':1,'identity':identity,'game':game,'digest':digest})
    return digest


def read(root,ledger,stage):
    root=Path(root).expanduser().absolute()
    stage=Path(stage).expanduser().absolute()
    safe_info(stage,'directory')
    if stage!=root and root not in stage.parents:return None,None
    ledger,path,identity=_receipt(root,ledger,stage)
    safe_info(ledger,'directory')
    info=safe_info(path,'file')
    if info.st_size>4096 or info.st_nlink!=1:raise ValueError('Invalid staging receipt')
    with path.open('rb') as stream:
        raw=stream.read(4097)
    if len(raw)>4096:raise ValueError('Invalid staging receipt')
    value=json.loads(raw)
    if (not isinstance(value,dict) or set(value)!={'version','identity','game','digest'}
            or type(value['version']) is not int or value['version']!=1
            or value['identity']!=identity
            or (value['game'] is not None and not valid_game(value['game']))):
        raise ValueError('Staging origin missing or changed')
    from nexus_tab_installer.integrations.mo2_install import stage_fingerprint
    digest=stage_fingerprint(stage)
    if value['digest']!=digest:raise ValueError('Staging content changed')
    return value['game'],digest
