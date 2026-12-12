"""Opt-in simple MO2 installer and hand-over. Never bypass complex FOMOD installer.

Only touches the chosen MO2 instance's downloads and mods folders and an explicitly selected
profile's modlist.txt. Installing needs MO2 closed; a file in Downloads does not. This is NOT
a replacement for MO2's installer plugins or load-order management.
"""
from __future__ import annotations
import configparser
import os
import re
import shutil
import tempfile
import threading
import uuid
import stat
import hashlib
from pathlib import Path
from .destinations import DestinationError, _expand, mo2_downloads
from nexus_tab_installer.downloads.export import _sha, put_file

class MO2InstallError(ValueError): pass


_install_lock = threading.RLock()


# What MO2 calls the game inside its notes about a download.
SHORT_GAME_NAMES = {'skyrimspecialedition': 'SkyrimSE', 'skyrim': 'Skyrim', 'fallout4': 'Fallout4', 'fallout3': 'Fallout3',
                    'newvegas': 'FalloutNV', 'oblivion': 'Oblivion', 'morrowind': 'Morrowind', 'starfield': 'Starfield',
                    'enderal': 'Enderal', 'enderalspecialedition': 'EnderalSE'}
# Which Nexus games an instance can take, for games where a wrong one can be told for certain.
INSTANCE_GAMES = {'skyrimspecialedition': {'skyrimspecialedition'}, 'skyrimvr': {'skyrimspecialedition'},
                  'skyrim': {'skyrim'}, 'fallout4': {'fallout4'}, 'fallout4vr': {'fallout4'}, 'fallout3': {'fallout3'},
                  'newvegas': {'newvegas'}, 'oblivion': {'oblivion'}, 'morrowind': {'morrowind'}, 'starfield': {'starfield'},
                  'enderal': {'enderal', 'skyrim'}, 'enderalspecialedition': {'enderalspecialedition', 'skyrimspecialedition'}}


def _safe_info(path,kind=None,*,missing=False):
    from .pending_install_recovery import _absolute, _info, RecoveryError
    try:
        path=_absolute(path)
        info=_info(path,missing=missing)
        if info is not None and (not info.st_ino or
                (kind=='file' and not stat.S_ISREG(info.st_mode)) or
                (kind=='directory' and not stat.S_ISDIR(info.st_mode)) or
                (stat.S_ISREG(info.st_mode) and info.st_nlink!=1)):
            raise ValueError('Unsafe file or directory')
        return info
    except (OSError,ValueError,RecoveryError) as exc:
        raise MO2InstallError('Unsafe MO2 path') from exc


def _safe_roots(*paths):
    from .pending_install_recovery import _overlaps
    for i,path in enumerate(paths):
        _safe_info(path,'directory')
        if any(_overlaps(path,other) for other in paths[:i]):
            raise MO2InstallError('Overlapping MO2 folders')


def _read_profile(path):
    info=_safe_info(path,'file')
    if info.st_size>8*1024**2:raise MO2InstallError('MO2 profile too large')
    from .pending_install_recovery import _stamp, _handle_matches
    with path.open('rb') as stream:
        opened=os.fstat(stream.fileno())
        if not _handle_matches(opened,info):raise MO2InstallError('MO2 profile changed')
        value=stream.read(8*1024**2+1)
        if _stamp(os.fstat(stream.fileno()))!=_stamp(opened):
            raise MO2InstallError('MO2 profile changed')
    if len(value)>8*1024**2 or _stamp(_safe_info(path,'file'))!=_stamp(info):
        raise MO2InstallError('MO2 profile changed')
    return value


def _read_ini(ini):
    cfg=configparser.ConfigParser(interpolation=None,strict=False)
    cfg.read(ini,encoding='utf-8-sig')
    return cfg


def _plain_value(value):
    """MO2 keeps some values as @ByteArray(...)."""
    value=str(value or '').strip()
    match=re.fullmatch(r'@ByteArray\((.*)\)',value)
    return match[1] if match else value


def instance_info(ini_file):
    """Game, version, chosen profile and program of an instance, for the settings screen."""
    ini=Path(ini_file).expanduser().resolve()
    if not ini.is_file() or ini.name.casefold()!='modorganizer.ini':
        raise MO2InstallError('Выберите ModOrganizer.ini выбранного экземпляра MO2')
    cfg=_read_ini(ini)
    general=cfg['General'] if cfg.has_section('General') else {}
    exe=ini.parent/'ModOrganizer.exe'
    return {'game':_plain_value(general.get('gamename','')),'version':_plain_value(general.get('version','')),
            'profile':_plain_value(general.get('selected_profile','')),'exe':exe if exe.is_file() else None}


def check_game(ini_file, domain):
    """Known compatibility rules, or an exact normalized name for other games."""
    from nexus_tab_installer.core.game_profiles import valid_game
    game=instance_info(ini_file)['game']
    key=re.sub(r'[^a-z0-9]','',game.casefold())
    key={'falloutnewvegas':'newvegas','falloutnv':'newvegas',
         'skyrimse':'skyrimspecialedition','enderalse':'enderalspecialedition'}.get(key,key)
    allowed=INSTANCE_GAMES.get(key)
    if not valid_game(domain) or not key or (allowed is None and key!=domain):
        raise MO2InstallError('Не удалось подтвердить совместимость игры архива с экземпляром MO2.')
    if allowed is not None and domain not in allowed:
        raise MO2InstallError(f'Этот экземпляр MO2 настроен на игру «{game}», а мод от игры {domain}. Выберите другой экземпляр или назначение.')


def _qt_text(value):
    """A text value for an ini file Qt reads back: a bare comma would turn it into a list."""
    return '"'+str(value).replace('\\','\\\\').replace('"','\\"')+'"'


def _write_download_note(note, details):
    content=['[General]',f"gameName={SHORT_GAME_NAMES.get(details['game'],details['game'])}",
             f"modID={details['mod_id']}",f"fileID={details['file_id']}",f"name={_qt_text(details['file_name'])}",
             f"modName={_qt_text(details['title'])}",'repository=Nexus','installed=false','uninstalled=false',
             'paused=false','removed=false','']
    # All at once: MO2 acts on what it sees in the folder at any moment.
    temporary=note.with_name(f'.nexus-note-{uuid.uuid4().hex}')
    temporary.write_text('\n'.join(content),encoding='utf-8')
    temporary.replace(note)


def _download_note_matches(note, details):
    cfg = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cfg.read(note, encoding='utf-8-sig')
        general = cfg['General']
        return (general.get('gameName', '').casefold() == SHORT_GAME_NAMES.get(details['game'], details['game']).casefold()
                and general.get('modID') == str(details['mod_id'])
                and general.get('fileID') == str(details['file_id']))
    except (OSError, ValueError, KeyError, configparser.Error):
        return False


def hand_over(source, ini_file, details):
    """Put a file into MO2's Downloads with its Nexus details; MO2 notices it even while running.

    The note goes second: a running MO2 deletes a note whose file is not there yet, and the note
    appearing makes it read the list again. On the same disk the file is a hard link, so the
    session folder and MO2 share one copy.
    """
    source=Path(source).resolve()
    try:
        downloads=mo2_downloads(ini_file)
    except DestinationError as exc:
        raise MO2InstallError(str(exc)) from exc
    downloads.mkdir(parents=True,exist_ok=True)
    with _install_lock:
        # The same bytes do not necessarily mean the same Nexus file. Preserve
        # another mod's metadata, and reuse numbered copies on repeated imports.
        digest = None
        for number in range(10000):
            target = downloads / (source.name if not number else f'{source.stem} ({number}){source.suffix}')
            note = downloads / (target.name + '.meta')
            if target.is_symlink() or note.is_symlink():
                continue
            if note.exists() and not _download_note_matches(note, details):
                continue
            if target.exists():
                if not target.is_file() or target.stat().st_size != source.stat().st_size:
                    continue
                if digest is None:
                    digest = _sha(source)
                if digest != _sha(target):
                    continue
            else:
                try:
                    put_file(source, target, link=True)
                except FileExistsError:
                    continue
            if not note.is_file():
                _write_download_note(note,{**details,'file_name':target.name})
            return target
        raise MO2InstallError('Слишком много одноимённых файлов.')


def mark_installed(archive):
    """MO2 shows a tick in Downloads for what is installed."""
    note=Path(str(archive)+'.meta')
    if note.is_file():
        note.write_text(note.read_text(encoding='utf-8').replace('installed=false','installed=true',1),encoding='utf-8')


def paths_from_ini(ini_file):
    ini=Path(ini_file).expanduser().absolute()
    if not ini.is_file() or ini.name.casefold()!='modorganizer.ini':
        raise MO2InstallError('Выберите ModOrganizer.ini выбранного экземпляра MO2')
    _safe_info(ini,'file')
    cfg=_read_ini(ini)
    settings=cfg['Settings'] if cfg.has_section('Settings') else {}
    base=_expand(settings.get('base_directory','%BASE_DIR%'),ini.parent,ini.parent,resolve=False)
    def resolve(key,default):
        return _expand(settings.get(key,default),base,ini.parent,resolve=False)
    return resolve('mod_directory','%BASE_DIR%/mods'),resolve('profiles_directory','%BASE_DIR%/profiles')


def available_profiles(ini_file):
    _,profiles=paths_from_ini(ini_file)
    if not profiles.is_dir(): return []
    _safe_info(profiles,'directory')
    found=[]
    for p in profiles.iterdir():
        try:
            _safe_info(p,'directory')
            _safe_info(p/'modlist.txt','file')
        except MO2InstallError:continue
        found.append(p.name)
    return sorted(found,key=str.casefold)


def _safe_name(name):
    name=re.sub(r'[\\/:*?"<>|\x00-\x1f]','_',str(name)).strip(' .')
    if not name or name.casefold() in ('overwrite','data','.','..'): raise MO2InstallError('Недопустимое имя мода')
    name=name[:110].rstrip(' .')
    from .rollback_preview import relative
    try:relative(name)
    except ValueError as exc:raise MO2InstallError('Unsafe MO2 mod name') from exc
    return name


def mo2_is_running():
    if os.name != 'nt': return False
    import subprocess
    try:
        result=subprocess.run(['tasklist','/FI','IMAGENAME eq ModOrganizer.exe'],capture_output=True,timeout=5,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError,subprocess.SubprocessError):
        return True
    if getattr(result,'returncode',0)!=0:return True
    # Bytes: the rest of the answer is in the console code page, the name of the program is not.
    return b'modorganizer.exe' in result.stdout.lower()


def _ensure_closed():
    if mo2_is_running():
        raise MO2InstallError('Закройте MO2 перед установкой: профиль нельзя менять при запущенном менеджере')


def _read_mod_note(folder):
    _safe_info(folder,'directory')
    _safe_info(folder/'meta.ini','file',missing=True)
    cfg=configparser.ConfigParser(interpolation=None,strict=False)
    cfg.optionxform=str
    try:
        cfg.read(folder/'meta.ini',encoding='utf-8-sig')
    except (OSError,configparser.Error):
        pass
    return cfg


def _installed_file_ids(folder):
    cfg=_read_mod_note(folder)
    if not cfg.has_section('installedFiles'): return set()
    return {value for key,value in cfg['installedFiles'].items() if key.endswith('\\fileid')}


def _same_mod(folder, nexus):
    cfg = _read_mod_note(folder)
    general = cfg['General'] if cfg.has_section('General') else {}
    # ConfigParser preserves case for installedFiles keys; normalize General.
    general = {key.casefold(): value for key, value in general.items()}
    return (general.get('modid') == str(nexus['mod_id'])
            and general.get('gamename', '').casefold() == SHORT_GAME_NAMES.get(nexus['game'], nexus['game']).casefold())


def _same_file(folder, nexus):
    return (int(nexus['file_id']) > 0 and _same_mod(folder, nexus)
            and str(nexus['file_id']) in _installed_file_ids(folder))


def _enable_existing(modlist, name, expected=None):
    """Enable only the chosen profile; do not reorder its existing entries."""
    _ensure_closed()
    original = _read_profile(modlist)
    if expected is not None and original != expected:
        raise MO2InstallError('Профиль изменился во время установки. Повторите операцию.')
    text = original.decode('utf-8-sig')
    lines = text.splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if line.startswith(('+', '-'))
               and line[1:].strip().casefold() == name.casefold()]
    if len(matches) > 1:
        raise MO2InstallError('Мод уже указан в профиле несколько раз')
    if matches:
        i = matches[0]
        if lines[i].startswith('+'):
            return
        lines[i] = '+' + lines[i][1:]
    else:
        newline = '\r\n' if b'\r\n' in original else '\n'
        position = 0
        while position < len(lines) and lines[position].startswith('#'):
            position += 1
        if position and not lines[position-1].endswith(('\r', '\n')):
            lines[position-1] += newline
        lines.insert(position, '+' + name + newline)
    content = ('\ufeff' if original.startswith(b'\xef\xbb\xbf') else '') + ''.join(lines)
    fd, filename = tempfile.mkstemp(dir=modlist.parent, prefix='.nxi-profile-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(content.encode('utf-8'))
            out.flush()
            os.fsync(out.fileno())
        _ensure_closed()
        if _read_profile(modlist) != original:
            raise MO2InstallError('Профиль изменился во время установки. Повторите операцию.')
        Path(filename).replace(modlist)
    finally:
        Path(filename).unlink(missing_ok=True)


def _write_mod_note(folder, nexus, file_ids=None):
    """What MO2 reads to link a mod folder with Nexus: the mod, its files, the file installed from."""
    ids=sorted({*(file_ids or ()),str(nexus['file_id'])})
    content=['[General]',f"gameName={SHORT_GAME_NAMES.get(nexus['game'],nexus['game'])}",f"modid={nexus['mod_id']}",
             f"installationFile={_qt_text(nexus['file_name'])}",'repository=Nexus','','[installedFiles]']
    for number,file_id in enumerate(ids,1):
        content+=[f"{number}\\modid={nexus['mod_id']}",f"{number}\\fileid={file_id}"]
    content+=[f'size={len(ids)}','']
    (folder/'meta.ini').write_text('\n'.join(content),encoding='utf-8')


MERGE_INTENT='.nxi-mo2-merge.json'
MERGE_LOCK='nxi-mo2-merge.lock'


class MO2MergeRecoveryError(MO2InstallError):
    """The merge state must be reconciled before another installation."""


def merge_pending(ini_file):
    """Conservative read-only check for the hand-off guidance."""
    try:
        mods,_=paths_from_ini(ini_file)
        _safe_info(mods.parent,'directory')
        return os.path.lexists(mods.parent/MERGE_INTENT)
    except (OSError,ValueError,RuntimeError):
        return True


def _merged_note(raw,nexus):
    """Update only the installedFiles array, retaining unrelated INI bytes."""
    try:
        text=raw.decode('utf-8-sig')
        cfg=configparser.ConfigParser(interpolation=None,strict=True)
        cfg.optionxform=str
        cfg.read_string(text)
        general={k.casefold():v for k,v in cfg['General'].items()}
        if (cfg.defaults() or general.get('modid')!=str(nexus['mod_id']) or
                general.get('gamename','').casefold()!=SHORT_GAME_NAMES.get(nexus['game'],nexus['game']).casefold()):
            raise ValueError('MO2 metadata owner changed')
        arr=cfg['installedFiles']
        size=int(arr['size'])
        mod_id=str(nexus['mod_id']);file_id=str(nexus['file_id'])
        if (not 0<=size<10000 or not re.fullmatch(r'[1-9][0-9]{0,18}',mod_id)
                or not re.fullmatch(r'[1-9][0-9]{0,18}',file_id)):
            raise ValueError('Invalid installedFiles array')
        ids=set()
        for i in range(1,size+1):
            ident=arr[f'{i}\\fileid']
            if arr[f'{i}\\modid']!=mod_id or not re.fullmatch(r'[1-9][0-9]{0,18}',ident) or ident in ids:
                raise ValueError('Unexpected installedFiles entry')
            ids.add(ident)
        if file_id in ids:raise ValueError('File already recorded')
        for key in arr:
            if key=='size':continue
            match=re.fullmatch(r'([1-9][0-9]*)\\[^\\=]+',key)
            if not match or int(match[1])>size:raise ValueError('Invalid installedFiles key')
        lines=text.splitlines(keepends=True)
        section=None;indexes=[]
        for i,line in enumerate(lines):
            stripped=line.strip()
            if stripped.startswith('['):section=stripped
            if section=='[installedFiles]' and re.fullmatch(r'size\s*=\s*[0-9]+',stripped):
                indexes.append(i)
        if len(indexes)!=1:raise ValueError('Ambiguous installedFiles size')
        i=indexes[0]
        newline='\r\n' if '\r\n' in text else '\n'
        lines[i]=f'{size+1}\\modid={mod_id}'+newline+f'{size+1}\\fileid={file_id}'+newline+f'size={size+1}'+(newline if lines[i].endswith(('\r','\n')) else '')
        return (b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b'')+''.join(lines).encode('utf-8')
    except (ValueError,KeyError,UnicodeError,configparser.Error) as exc:
        raise MO2InstallError('MO2 metadata requires manual merge') from exc


def _merge_fingerprint(folder):
    from .manager_plugin_install import _fingerprint
    return _fingerprint(_owned_tree(folder)) if os.path.lexists(folder) else None


def _recover_merge(mods,name):
    """Recover only a recorded exact rename state; never replay a merge."""
    from nexus_tab_installer.core.recovery_center import read_record
    from .manager_plugin_install import _fingerprint
    path=mods.parent/MERGE_INTENT
    if not os.path.lexists(path):return
    try:
        _ensure_closed()
        _safe_info(path,'file')
        record,stamp=read_record(path,8192)
        root=_safe_info(mods,'directory')
        if (set(record)!={'version','id','root','name','old','new'}
                or type(record['version']) is not int or record['version']!=1
                or record['root']!=[root.st_dev,root.st_ino]
                or record['name']!=name or _safe_name(name)!=name
                or not isinstance(record['id'],str) or not re.fullmatch(r'[0-9a-f]{32}',record['id'])
                or any(not isinstance(record[k],str) or not re.fullmatch(r'[0-9a-f]{64}',record[k]) for k in ('old','new'))
                or record['old']==record['new']):
            raise MO2InstallError('Unknown MO2 merge journal')
        target=mods/name
        stage=mods.parent/('.nxi-mo2-stage-'+record['id'])
        backup=mods.parent/('.nxi-mo2-backup-'+record['id'])
        def unchanged():
            _ensure_closed()
            info=_safe_info(mods,'directory')
            if [info.st_dev,info.st_ino]!=record['root'] or read_record(path,8192)!=(record,stamp):
                raise MO2InstallError('MO2 merge journal changed')
        def remove_exact(folder,wanted):
            unchanged()
            snapshot=_owned_tree(folder)
            if _fingerprint(snapshot)!=wanted:raise MO2InstallError('MO2 merge content changed')
            _discard_owned(folder,snapshot)
            if os.path.lexists(folder):raise MO2InstallError('MO2 merge cleanup incomplete')
        old,new=record['old'],record['new']
        t,s,b=map(_merge_fingerprint,(target,stage,backup))
        unchanged()
        if t==new and s is None and b in (old,None):
            if b is not None:remove_exact(backup,old)
        elif t==old and b is None and s in (new,None):
            if s is not None:remove_exact(stage,new)
        elif t is None and b==old and s in (new,None):
            unchanged()
            if os.path.lexists(target) or _merge_fingerprint(backup)!=old:
                raise MO2InstallError('MO2 merge backup changed')
            backup.rename(target)
            if _merge_fingerprint(target)!=old:raise MO2InstallError('MO2 merge restore changed')
            if s is not None:remove_exact(stage,new)
        else:raise MO2InstallError('Ambiguous MO2 merge state')
        unchanged()
        path.unlink()
    except (OSError,ValueError,RuntimeError,TypeError,KeyError) as exc:
        raise MO2MergeRecoveryError('Interrupted MO2 merge requires review; preserved journal and folders') from exc


def _add_to_mod(stage,target,nexus,modlist):
    """Prepare a complete replacement and publish via a durable rename intent."""
    from .managed_install import _stage_files
    from .pending_install_recovery import Budget, MAX_BYTES, MAX_SECONDS
    from .manager_plugin_install import _fingerprint, _write_intent
    budget=Budget(MAX_BYTES,MAX_SECONDS)
    mods=target.parent
    original=_owned_tree(target)
    root=_safe_info(mods,'directory')
    profile=_read_profile(modlist)
    raw=_read_profile(target/'meta.ini')
    note=_merged_note(raw,nexus)
    expected={name:value for name,_,_,value in original[2]}
    if expected.get('meta.ini')!=hashlib.sha256(raw).hexdigest():
        raise MO2InstallError('MO2 metadata changed')
    required=sum(_safe_info(target/name,'file').st_size for name,value in expected.items() if value is not None)
    plan=[]
    for path,rel in _stage_files(stage,budget):
        name=rel.as_posix()
        if name.casefold()=='meta.ini':raise MO2InstallError('Manager metadata cannot be merged from staging')
        existing=target/rel
        _safe_info(existing,'file',missing=True)
        for parent in existing.parents:
            if parent==target:break
            _safe_info(parent,'directory',missing=True)
        value,_=budget.digest(path)
        old,_=budget.digest(existing)
        if old is not None and old!=value:
            raise MO2InstallError(f'В моде уже есть другой файл с именем {path.name}')
        if old is None:
            required+=_safe_info(path,'file').st_size
            expected[name]=value
            for parent in rel.parents:
                if parent==Path('.'):break
                expected[parent.as_posix()]=None
        plan.append((path,rel,value,old))
    required+=max(0,len(note)-len(raw))
    if required>MAX_BYTES or shutil.disk_usage(mods.parent).free<required+1024**2:
        raise MO2InstallError('Insufficient space for safe MO2 merge')
    ident=uuid.uuid4().hex
    candidate=mods.parent/('.nxi-mo2-stage-'+ident)
    backup=mods.parent/('.nxi-mo2-backup-'+ident)
    journal=mods.parent/MERGE_INTENT
    prepared=None
    intent=False
    try:
        _ensure_closed()
        if os.path.lexists(journal) or os.path.lexists(backup):raise MO2InstallError('Pending MO2 merge')
        shutil.copytree(target,candidate,symlinks=True)
        copied=_owned_tree(candidate)
        if ({name:value for name,_,_,value in copied[2]}!=
                {name:value for name,_,_,value in original[2]} or _owned_tree(target)!=original):
            raise MO2InstallError('Copied MO2 mod changed')
        # Preserve partial candidates until the complete expected tree is verified.
        for path,rel,value,old in plan:
            if budget.digest(path)[0]!=value:raise MO2InstallError('MO2 merge source changed')
            if old is None:
                dest=candidate/rel
                dest.parent.mkdir(parents=True,exist_ok=True)
                _safe_info(dest.parent,'directory')
                put_file(path,dest,link=False)
        _safe_info(candidate/'meta.ini','file')
        with (candidate/'meta.ini').open('wb') as stream:
            stream.write(note);stream.flush();os.fsync(stream.fileno())
        expected['meta.ini']=hashlib.sha256(note).hexdigest()
        prepared=_owned_tree(candidate)
        if {name:value for name,_,_,value in prepared[2]}!=expected:
            prepared=None
            raise MO2InstallError('Prepared MO2 merge changed')
        _ensure_closed()
        if _owned_tree(target)!=original or _read_profile(modlist)!=profile:
            raise MO2InstallError('MO2 mod or profile changed')
        current=_safe_info(mods,'directory')
        if (current.st_dev,current.st_ino)!=(root.st_dev,root.st_ino):
            raise MO2InstallError('MO2 mods folder changed')
        _write_intent(journal,{'version':1,'id':ident,'root':[root.st_dev,root.st_ino],
                              'name':target.name,'old':_fingerprint(original),'new':_fingerprint(prepared)})
        intent=True
        _ensure_closed()
        if (_owned_tree(target)!=original or _owned_tree(candidate)!=prepared or os.path.lexists(backup)
                or _read_profile(modlist)!=profile):
            raise MO2InstallError('MO2 merge changed before publication')
        target.rename(backup)
        _ensure_closed()
        if (os.path.lexists(target) or _owned_tree(backup)!=original or _owned_tree(candidate)!=prepared
                or _read_profile(modlist)!=profile):
            raise MO2InstallError('MO2 merge changed during publication')
        candidate.rename(target)
        _recover_merge(mods,target.name)
        return profile
    except Exception:
        if intent:_recover_merge(mods,target.name)
        elif prepared is not None:_discard_owned(candidate,prepared)
        raise


def _owned_tree(root):
    from .pending_install_recovery import Budget, MAX_BYTES, MAX_SECONDS
    budget=Budget(MAX_BYTES,MAX_SECONDS)
    root_info=_safe_info(root,'directory')
    rows=[];stack=[root];count=0
    while stack:
        folder=stack.pop()
        _safe_info(folder,'directory')
        with os.scandir(folder) as children:
            for child in children:
                budget.tick();count+=1
                if count>20000:raise MO2InstallError('MO2 staging tree limit')
                path=Path(child.path)
                info=_safe_info(path)
                name=path.relative_to(root).as_posix()
                if stat.S_ISDIR(info.st_mode):
                    rows.append((name,info.st_dev,info.st_ino,None));stack.append(path)
                else:
                    value,_=budget.digest(path)
                    rows.append((name,info.st_dev,info.st_ino,value))
    return (root_info.st_dev,root_info.st_ino,tuple(sorted(rows)))


def stage_fingerprint(stage, *, receipt=None):
    """Digest the exact safe source tree (file identities and contents)."""
    import json
    if receipt is None:receipt=_owned_tree(Path(stage).expanduser().absolute())
    return hashlib.sha256(json.dumps(receipt,ensure_ascii=True,separators=(',',':')).encode('ascii')).hexdigest()


def _discard_owned(root,receipt):
    """Only compensate a completely unchanged, newly created tree."""
    if receipt is None:return
    try:
        if _owned_tree(root)!=receipt:return
        from .pending_install_recovery import Budget, MAX_BYTES, MAX_SECONDS
        budget=Budget(MAX_BYTES,MAX_SECONDS)
        for name,dev,ino,value in receipt[2]:
            if value is None:continue
            path=root/name
            info=_safe_info(path,'file')
            if (info.st_dev,info.st_ino)!=(dev,ino) or budget.digest(path)[0]!=value:return
            path.unlink()
        for name,dev,ino,value in sorted(receipt[2],key=lambda row:row[0].count('/'),reverse=True):
            if value is not None:continue
            path=root/name
            info=_safe_info(path,'directory')
            if (info.st_dev,info.st_ino)!=(dev,ino):return
            path.rmdir()
        info=_safe_info(root,'directory')
        if (info.st_dev,info.st_ino)==receipt[:2]:root.rmdir()
    except (OSError,ValueError,RuntimeError):
        # Preserve unexpected or partially cleaned contents for manual review.
        return


def install_simple(stage_path, ini_file, profile, mod_name, nexus=None, *, expected_stage_digest=None):
    """One at a time: files finish in parallel, and the profile and a mod folder are shared."""
    from .manager_plugin_install import _install_lock as directory_lock
    with _install_lock:
        mods,profiles=paths_from_ini(ini_file)
        _safe_roots(Path(stage_path).absolute(),mods,profiles)
        try:
            with directory_lock(mods.parent,lock_name=MERGE_LOCK):
                return _install_simple(stage_path,ini_file,profile,mod_name,nexus,roots=(mods,profiles),expected_stage_digest=expected_stage_digest)
        except (OSError,RuntimeError) as exc:
            raise MO2MergeRecoveryError('MO2 installation stopped; review pending files') from exc


def _install_simple(stage_path, ini_file, profile, mod_name, nexus, *, roots, expected_stage_digest=None):
    """Install a simple staged mod and enable its left-pane entry in one profile.

    Fails closed for complex installers and existing mod folders. On errors,
    rolls back its own mod folder and profile text. The profile must already exist.
    With `nexus` details the mod folder remembers its Nexus file: the same file is not
    installed twice, and an existing mod folder is added to or kept apart, not refused.
    """
    _ensure_closed()
    from .managed_install import _stage_files, InstallError
    from .pending_install_recovery import Budget, MAX_BYTES, MAX_SECONDS, RecoveryError
    stage=Path(stage_path).absolute()
    mods,profiles=roots
    if paths_from_ini(ini_file)!=roots:raise MO2InstallError('MO2 paths changed')
    _safe_roots(stage,mods,profiles)
    if not isinstance(profile,str) or not profile or Path(profile).name!=profile or profile in ('.','..'):
        raise MO2InstallError('Unsafe MO2 profile name')
    name=_safe_name(mod_name)
    if profile not in available_profiles(ini_file):
        raise MO2InstallError('MO2 profile not found')
    modlist=profiles/profile/'modlist.txt'
    _read_profile(modlist)
    try:files=_stage_files(stage,Budget(MAX_BYTES,MAX_SECONDS))
    except (OSError,ValueError,InstallError,RecoveryError) as exc:
        raise MO2InstallError('Unsafe or complex MO2 staging: '+str(exc)) from exc
    if any(rel.suffix.casefold() in ('.exe','.bat','.cmd','.ps1') or
            rel.parts[0].casefold()=='data' and len(rel.parts)>1 for _,rel in files):
        raise MO2InstallError('FOMOD/Data/executable installer requires MO2')
    _recover_merge(mods,name)
    target=mods/name
    _safe_info(target,'directory',missing=True)
    if nexus is not None and mods.is_dir():
        if target.is_dir() and _same_file(target, nexus):
            _enable_existing(modlist, name)
            return {'mod':name,'profile':profile,'folder':str(target),'enabled':True,'already':True}
        if target.is_dir() and nexus.get('merge') and _same_mod(target, nexus):
            original_profile=_add_to_mod(stage,target,nexus,modlist)
            _enable_existing(modlist,name,expected=original_profile)
            return {'mod':name,'profile':profile,'folder':str(target),'enabled':True}
        if target.exists():
            name=_safe_name(f"{mod_name} ({nexus['file_id']})")
            target=mods/name
            _safe_info(target,'directory',missing=True)
            if target.is_dir() and _same_file(target, nexus):
                _enable_existing(modlist, name)
                return {'mod':name,'profile':profile,'folder':str(target),'enabled':True,'already':True}
    if not mods.is_dir() or target.exists(): raise MO2InstallError('Папка mods отсутствует или мод с таким именем уже существует')
    original=_read_profile(modlist)
    text=original.decode('utf-8-sig')
    if any(s.lstrip('+-').strip().casefold()==name.casefold() for s in text.splitlines()):
        raise MO2InstallError('Мод уже указан в профиле')
    tmp=mods/('.nxi-'+uuid.uuid4().hex)
    committed=False
    prepared=None
    try:
        source_receipt=_owned_tree(stage)
        if expected_stage_digest is not None and stage_fingerprint(stage,receipt=source_receipt)!=expected_stage_digest:
            raise MO2InstallError('Prepared MO2 stage changed')
        shutil.copytree(stage,tmp,symlinks=True)
        copied=_owned_tree(tmp)
        if (_owned_tree(stage)!=source_receipt or
                tuple((name,value) for name,_,_,value in copied[2])!=
                tuple((name,value) for name,_,_,value in source_receipt[2])):
            raise MO2InstallError('Source or prepared MO2 mod changed')
        prepared=copied
        if nexus is not None and not os.path.lexists(tmp/'meta.ini'):
            _write_mod_note(tmp,nexus)
            updated=_owned_tree(tmp)
            if (updated[:2]!=copied[:2] or
                    tuple(row for row in updated[2] if row[0]!='meta.ini')!=copied[2]):
                prepared=None
                raise MO2InstallError('Prepared MO2 mod changed')
            prepared=updated
        # Avoid clobbering an existing managed mod; MO2 may be started externally.
        _ensure_closed()
        if target.exists() or target.is_symlink(): raise MO2InstallError('Мод уже появился в MO2')
        if _read_profile(modlist) != original:
            raise MO2InstallError('Профиль изменился во время установки. Повторите операцию.')
        if _owned_tree(tmp)!=prepared:raise MO2InstallError('Prepared MO2 mod changed')
        tmp.rename(target)
        committed=True
        if _owned_tree(target)!=prepared:raise MO2InstallError('Published MO2 mod changed')
        # Use the same exclusive, atomic profile update for new and existing mods.
        _enable_existing(modlist, name, expected=original)
        return {'mod':name,'profile':profile,'folder':str(target),'enabled':True}
    except Exception:
        # Do not delete the published mod if another writer changed it or
        # the selected profile now references it.
        if committed:
            try:unchanged=_read_profile(modlist)==original
            except (OSError,ValueError):unchanged=False
            if unchanged:_discard_owned(target,prepared)
        else:_discard_owned(tmp,prepared)
        raise


def matches_profile_context(ini_file,profile,game,context):
    """Match the connector's profilePath, not merely its game or name.

    Read-only: never select or change a profile inside MO2.
    """
    from .pending_install_recovery import _absolute,_relative
    try:
        if not isinstance(context,dict) or not isinstance(profile,str) or not profile:
            return False
        if context.get('profile')!=profile or context.get('game','').casefold()!=game.casefold():
            return False
        rel=_relative(profile)
        if len(rel.parts)!=1:return False
        ini=Path(ini_file).expanduser()
        reported=Path(context.get('instance',''))
        if not ini.is_absolute() or not reported.is_absolute():return False
        ini=_absolute(ini);reported=_absolute(reported)
        _safe_info(ini,'file')
        check_game(ini,game)
        _,profiles=paths_from_ini(ini)
        expected=_absolute(profiles/rel)
        _safe_info(expected,'directory')
        _safe_info(expected/'modlist.txt','file')
        _safe_info(reported,'directory')
        return reported==expected
    except (OSError,ValueError,TypeError,AttributeError,RuntimeError):return False


def profile_mods(ini_file, profile):
    """Read the actual selected MO2 profile. Exclude separators and unsafe paths."""
    mods, profiles = paths_from_ini(ini_file)
    if profile not in available_profiles(ini_file):
        raise MO2InstallError('Профиль не найден в выбранном экземпляре MO2')
    modlist = profiles / profile / 'modlist.txt'
    if modlist.is_symlink() or modlist.resolve().parent != profiles.resolve() / profile:
        raise MO2InstallError('Недопустимый путь профиля MO2')
    rows = []
    for line in modlist.read_text(encoding='utf-8-sig').splitlines():
        if not line.startswith(('+', '-')):
            continue
        name = line[1:].strip()
        if not name or Path(name).name != name or name.endswith('_separator') or name.casefold()=='overwrite':
            continue
        folder = mods / name
        if folder.is_dir() and not folder.is_symlink() and folder.resolve().parent == mods.resolve():
            rows.append((name, line[0]=='+'))
    return rows


def set_profile_mod_enabled(ini_file, profile, name, enabled):
    """Only one exact profile entry; never delete manager files or change plugins."""
    if type(enabled) is not bool:
        raise MO2InstallError('Недопустимое состояние мода')
    with _install_lock:
        _ensure_closed()
        matches = [(n, state) for n, state in profile_mods(ini_file, profile) if n==name]
        if len(matches)!=1:
            raise MO2InstallError('Мод не найден однозначно в профиле')
        _, profiles = paths_from_ini(ini_file)
        modlist = profiles/profile/'modlist.txt'
        original = _read_profile(modlist)
        lines = original.decode('utf-8-sig').splitlines(keepends=True)
        indexes = [i for i,line in enumerate(lines) if line.startswith(('+','-')) and line[1:].strip()==name]
        if len(indexes)!=1:
            raise MO2InstallError('Мод не найден однозначно в профиле')
        i = indexes[0]
        lines[i] = ('+' if enabled else '-') + lines[i][1:]
        content = ('\ufeff' if original.startswith(b'\xef\xbb\xbf') else '') + ''.join(lines)
        fd, filename = tempfile.mkstemp(dir=modlist.parent, prefix='.nxi-toggle-', suffix='.tmp')
        try:
            with os.fdopen(fd,'wb') as out:
                out.write(content.encode('utf-8'))
                out.flush()
                os.fsync(out.fileno())
            _ensure_closed()
            if _read_profile(modlist)!=original:
                raise MO2InstallError('Профиль изменился во время установки. Повторите операцию.')
            Path(filename).replace(modlist)
        finally:
            Path(filename).unlink(missing_ok=True)
