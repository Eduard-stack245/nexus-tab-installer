"""Nexus Tab Installer connector for MO2. Explicit invocation only."""
import json
import os
import time
import stat
import hashlib
import re
from contextlib import contextmanager
from pathlib import Path
import mobase
try:
    from PyQt6.QtCore import QTimer
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QMessageBox
except ImportError:
    from PyQt5.QtCore import QTimer
    from PyQt5.QtGui import QIcon
    from PyQt5.QtWidgets import QMessageBox

MESSAGES={
    'en': ('Connected for this session. Close the game before changing mods.','Disconnected for this session.','Request rejected. Refresh the list and check the profile.','Active profile','Close the game before proceeding.','Removal affects ALL MO2 profiles. Check dependencies and backups first.','Enable','Disable','Remove','Install','Deploy'),
    'ru': ('Подключено на текущую сессию. Закройте игру перед изменением модов.','Связь отключена.','Команда отклонена. Обновите список и проверьте профиль.','Активный профиль','Закройте игру перед продолжением.','Удаление затрагивает ВСЕ профили MO2. Проверьте зависимости и резервные копии.','Включить','Отключить','Удалить','Установить','Развернуть'),
    'uk': ('Підключено на поточну сесію. Закрийте гру перед зміною модів.','Зв’язок вимкнено.','Команду відхилено. Оновіть список і перевірте профіль.','Активний профіль','Закрийте гру перед продовженням.','Видалення стосується ВСІХ профілів MO2. Перевірте залежності та резервні копії.','Увімкнути','Вимкнути','Видалити','Установити','Розгорнути'),
}

def messages(config):
    return MESSAGES.get((config or {}).get('language'),MESSAGES['en'])

def flag_value(flag):
    return int(getattr(flag,'value',flag))

def inventory(organizer):
    mods=organizer.modList()
    context={'game':organizer.managedGame().gameNexusName(),
             'profile':organizer.profileName(),'instance':organizer.profilePath()}
    if not all(context.values()):
        raise ValueError('No active MO2 profile')
    rows=[]
    for name in mods.allModsByProfilePriority():
        mod=mods.getMod(name)
        if mod is None or any((mod.isForeign(),mod.isBackup(),mod.isOverwrite(),mod.isSeparator())):
            continue
        state=mods.state(name)
        if flag_value(state) & flag_value(mobase.ModState.ESSENTIAL):
            continue
        rows.append({'id':name,'name':mods.displayName(name),'enabled':bool(flag_value(state) & flag_value(mobase.ModState.ACTIVE)),
                     'version':mod.version().canonicalString()})
    if callable(getattr(mods,'priority',None)):
        for row in rows:
            priority=mods.priority(row['id'])
            if type(priority) is int and 0<=priority<=1000000:
                row['priority']=priority
    return context,rows

def order_snapshot(organizer):
    """Include excluded and protected rows in the receipt, never expose them."""
    context,rows=inventory(organizer)
    ml=organizer.modList()
    names=list(ml.allModsByProfilePriority())
    if len(names)>2000 or len(rows)>2000 or len(set(names))!=len(names):
        raise ValueError('Order inventory limit')
    visible={m['id']:m for m in rows}
    full=[]
    editable=callable(getattr(ml,'priority',None)) and callable(getattr(ml,'setPriority',None))
    for name in names:
        priority=ml.priority(name) if callable(getattr(ml,'priority',None)) else None
        if type(priority) is not int or priority<0 or priority>1000000:
            priority=None
        row=visible.get(name)
        full.append({'id':name,'priority':priority,'state':flag_value(ml.state(name)),
                     'managed':row is not None,'identity':{k:v for k,v in row.items() if k!='priority'} if row else None})
        if row and row.get('priority')!=priority:editable=False
    priorities=[r['priority'] for r in full if r['priority'] is not None]
    if len(set(priorities))!=len(priorities) or any(r['priority'] is None for r in full):
        editable=False
    full.sort(key=lambda r:r['id'])
    if inventory(organizer)!=(context,rows):raise ValueError('Mod state changed')
    return context,rows,full,{'kind':'mo2','stamp':order_digest(full),'editable':bool(editable)}


def order_digest(rows):
    return hashlib.sha256(json.dumps(rows,sort_keys=True,ensure_ascii=True,separators=(',',':')).encode('ascii')).hexdigest()


def digest_inventory(items):
    return order_digest(sorted([dict(m,name=m['name'][:240],version=m['version'][:60]) for m in items],key=lambda m:m['id']))


def check_install_inventory(rows,q):
    if len(rows)>15000 or digest_inventory(rows)!=q.get('before_inventory'):
        raise ValueError('Mod state changed')


def move_priority(organizer,q,approve):
    context,rows,full,report=order_snapshot(organizer)
    if context!=q.get('context') or not report['editable'] or report['stamp']!=q.get('stamp'):
        raise ValueError('Mod state changed')
    a,b=q.get('source_priority'),q.get('target_priority')
    if type(a) is not int or type(b) is not int or not 0<abs(a-b)<=1999:raise ValueError('Invalid priority move')
    if abs(a-b)>1 and (q.get('range_move') is not True or type(q.get('range_version')) is not int or q['range_version']!=1):raise ValueError('Invalid priority move')
    first=next((r for r in full if r['id']==q.get('mod')),None)
    second=next((r for r in full if r['id']==q.get('other')),None)
    if not first or not second or not first['managed'] or not second['managed'] or first['priority']!=a or second['priority']!=b:
        raise ValueError('Mod state changed')
    lo,hi=sorted((a,b))
    segment={r['priority']:r for r in full if r['priority'] is not None and lo<=r['priority']<=hi}
    if set(segment)!=set(range(lo,hi+1)) or any(not r['managed'] for r in segment.values()):
        raise ValueError('Protected priority')
    step=1 if b>a else -1
    if abs(a-b)>1 and q.get('reverse_other')!=segment[a+step]['id']:raise ValueError('Mod state changed')
    desired=[dict(r,priority=b if r['id']==first['id'] else r['priority']-step if r['priority'] in segment else r['priority']) for r in full]
    expected=order_digest(desired)
    changes={r['id']:r['priority'] for r in desired if r['managed']}
    after_rows=[dict(m,priority=changes[m['id']]) for m in rows]
    if digest_inventory(rows)!=q.get('before_inventory') or digest_inventory(after_rows)!=q.get('result_inventory'):
        raise ValueError('Mod state changed')
    if q['op']=='replay_order' and q.get('result_stamp')!=expected:raise ValueError('Mod state changed')
    label=f"{first['identity']['name']} ({a} → {b}); {second['identity']['name']} ({b} → {b-step})"
    if abs(a-b)>1:label+=f" | {abs(a-b)+1} mods / {lo}..{hi}"
    if not approve('order_move',label,context['profile']):raise ValueError('Cancelled by user')
    if time.time()>q['expires']:raise ValueError('Request expired')
    if order_snapshot(organizer)[3]!=report or inventory(organizer)!=(context,rows):
        raise ValueError('Mod state changed')
    # One native mutation. No automatic replay if it partially succeeds.
    if callable(getattr(organizer,'isGameRunning',None)) and organizer.isGameRunning():raise ValueError('A game or tool is running')
    if not organizer.modList().setPriority(first['id'],b):raise ValueError('Priority result not confirmed')
    fresh,new_rows,_,after=order_snapshot(organizer)
    if fresh!=context or after['stamp']!=expected:raise ValueError('Priority result not confirmed')
    return fresh,new_rows,after


def safe_archive(folder,q):
    root=Path(folder).parent.parent/'sessions'
    rel=Path(q.get('archive',''))
    archive=root/rel
    if (len(rel.parts)!=2 or rel.is_absolute() or '..' in rel.parts or archive.resolve()!=archive
            or root not in archive.parents or not archive.is_file() or archive.suffix.casefold() not in ('.zip','.7z','.rar')):
        raise ValueError('Unsafe archive')
    stat=archive.stat()
    if stat.st_size!=q.get('size') or abs(int(stat.st_mtime*1000)-q.get('modified_ms',-100))>2:
        raise ValueError('Archive changed')
    return archive

def known_dependents(organizer,mod_id):
    return group_dependents(organizer,{mod_id})


def group_dependents(organizer,selected):
    """Known active plugin dependencies crossing the proposed group boundary."""
    plugins=organizer.pluginList()
    names=list(plugins.pluginNames())
    origins={name:plugins.origin(name) for name in names}
    masters={name.casefold() for name in names if origins[name] in selected}
    return [name for name in names if origins[name] not in selected and plugins.state(name)==mobase.PluginState.ACTIVE
            and masters.intersection(s.casefold() for s in plugins.masters(name))]

def master_states(organizer,names):
    if not isinstance(names,list) or len(names)>100 or any(not isinstance(n,str) or not 5<=len(n)<=180 or not n.isascii() or any(ord(c)<32 or c in chr(92)+'/:'+chr(34)+'<>|?*' for c in n) or Path(n).suffix.lower() not in ('.esp','.esm','.esl') for n in names):
        raise ValueError('Invalid master names')
    if len({n.lower() for n in names})!=len(names):raise ValueError('Invalid master names')
    result={name:'unknown' for name in names}
    try:
        plugins=organizer.pluginList()
        lookup={n.lower():n for n in plugins.pluginNames()}
        for name in names:
            state=plugins.state(lookup.get(name.lower(),name))
            for key in ('ACTIVE','INACTIVE','MISSING'):
                value=getattr(mobase.PluginState,key,None)
                if value is not None and state==value:
                    result[name]=key.lower()
                    break
    except (AttributeError,RuntimeError,TypeError,ValueError):
        pass
    return result


def check_install_guard(organizer,q,archive):
    guard=q.get('master_guard')
    digest=q.get('archive_sha256')
    if (not isinstance(guard,dict) or len(guard)>100 or
            any(v not in ('active','unknown') for v in guard.values()) or
            not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest) or
            archive.stat().st_size>8*1024**3):
        raise ValueError('Unsafe archive')
    h=hashlib.sha256()
    before=archive.stat()
    total=0
    with archive.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):
            total+=len(chunk)
            if total>before.st_size or time.time()>q['expires']:raise ValueError('Request expired')
            h.update(chunk)
    after=archive.stat()
    if (total!=before.st_size or h.hexdigest()!=digest or
            (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=
            (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns)):
        raise ValueError('Archive changed')
    if guard and master_states(organizer,list(guard))!=guard:raise ValueError('Master state changed')


def analyze_mod(organizer,context,rows,q):
    """Read directory entries only; no file content or game modifications."""
    preflight=q['op']=='preflight'
    selected=next((m for m in rows if m['id']==q.get('mod')),None)
    if not preflight and (not selected or selected['enabled']!=q.get('expected') or selected['name'][:240]!=q.get('name') or selected['version'][:60]!=q.get('version')):
        raise ValueError('Mod state changed')
    deadline=min(q['expires'],time.time()+6)
    remaining=100000
    partial=False
    def paths(mod):
        nonlocal remaining,partial
        root=Path(organizer.modList().getMod(mod['id']).absolutePath())
        if not root.is_absolute() or root.resolve()!=root or not root.is_dir():
            partial=True
            return
        stack=[root]
        while stack:
            folder=stack.pop()
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if remaining<=0 or time.time()>deadline:
                            partial=True
                            return
                        remaining-=1
                        if entry.name.casefold().endswith('.mohidden') or (folder==root and entry.name.casefold()=='meta.ini'):
                            continue
                        info=entry.stat(follow_symlinks=False)
                        if entry.is_symlink() or getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:
                            partial=True
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            yield Path(entry.path).relative_to(root).as_posix()
            except OSError:
                partial=True
    selected_paths={p.lower():p for p in (q['candidates'] if preflight else paths(selected))}
    overlaps=[]
    archive_matches=set()
    owners={}
    roots={}
    for mod in rows:
        if (not preflight and mod['id']==selected['id']) or not mod['enabled']:
            continue
        if remaining<=0 or time.time()>deadline or len(overlaps)>=100:
            partial=True
            break
        count=0
        samples=[]
        matched=set()
        for p in paths(mod):
            if p.lower() in selected_paths and p.lower() not in matched:
                matched.add(p.lower())
                count+=1
                if len(samples)<5 and len(p)<=300:
                    samples.append(p)
        if count:
            if preflight:
                archive_matches.update(matched)
                for key in matched:
                    ids,limited=owners.setdefault(key,([],False))
                    if len(ids)<8 and len(mod['id'])<=240:ids.append(mod['id'])
                    else:owners[key]=(ids,True)
                try:
                    root=Path(organizer.modList().getMod(mod['id']).absolutePath())
                    if root.is_absolute() and root.resolve()==root and root.is_dir():
                        roots[mod['id']]=root
                except (OSError,ValueError,RuntimeError):pass
            overlaps.append({'id':mod['id'],'count':count,'samples':samples})
    if preflight:
        states=master_states(organizer,q.get('masters',[]))
        providers=[]
        for key in [p.lower() for p in q['candidates'] if p.lower() in archive_matches][:100]:
            ids,limited=owners[key]
            if not ids:continue
            winner=None
            if callable(getattr(organizer,'resolvePath',None)) and time.time()<deadline:
                try:
                    sample=selected_paths[key]
                    real=organizer.resolvePath(sample)
                    if real:
                        full=Path(real)
                        parts=Path(sample).parts
                        if (full.is_absolute() and full.resolve()==full and len(full.parts)>len(parts)
                                and tuple(p.casefold() for p in full.parts[-len(parts):])==tuple(p.casefold() for p in parts)):
                            base=full.parents[len(parts)-1]
                            info=full.lstat()
                            candidates=[ident for ident,root in roots.items() if os.path.normcase(str(root))==os.path.normcase(str(base))]
                            if (len(candidates)==1 and candidates[0] in ids and stat.S_ISREG(info.st_mode) and not getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT):
                                winner=candidates[0]
                except (OSError,ValueError,RuntimeError,TypeError):pass
            providers.append({'path':selected_paths[key],'ids':ids,'truncated':limited,'winner':winner})
        if inventory(organizer)!=(context,rows):
            raise ValueError('Mod state changed')
        return {'selected':q['archive'],'scanned':100000-remaining,'partial':partial,'overlaps':overlaps,'dependents':[],'matched_paths':[selected_paths[k] for k in sorted(archive_matches)],'master_states':states,'guard_version':1,'providers':providers}
    # Resolve only displayed samples through MO2's virtual Data API.
    # Absolute host paths stay inside the manager process.
    if callable(getattr(organizer,'resolvePath',None)):
        roots={}
        for mod in rows:
            if not mod['enabled']:
                continue
            if time.time()>deadline:
                partial=True
                break
            root=Path(organizer.modList().getMod(mod['id']).absolutePath())
            if root.is_absolute() and root.resolve()==root:
                key=os.path.normcase(str(root))
                roots[key]=mod['id'] if key not in roots else None
        for row in overlaps:
            row['resolved']=[]
            for sample in row['samples']:
                if time.time()>deadline:
                    partial=True
                    break
                ident=None
                real=organizer.resolvePath(sample)
                if real:
                    full=Path(real)
                    # Verify the exact relative suffix, not a prefix match.
                    parts=Path(sample).parts
                    if full.is_absolute() and len(full.parts)>len(parts) and tuple(p.casefold() for p in full.parts[-len(parts):])==tuple(p.casefold() for p in parts):
                        base=full.parents[len(parts)-1]
                        ident=roots.get(os.path.normcase(str(base)))
                row['resolved'].append({'path':sample,'id':ident})
    deps=known_dependents(organizer,selected['id'])
    if len(deps)>100:
        partial=True
    if inventory(organizer)!=(context,rows):
        raise ValueError('Mod state changed')
    report={'selected':selected['id'],'scanned':100000-remaining,'partial':partial,
            'overlaps':overlaps,'dependents':[str(d)[:240] for d in deps[:100]]}
    plugins=organizer.pluginList()
    if callable(getattr(plugins,'priority',None)):
        order=[]
        for name in plugins.pluginNames():
            if time.time()>deadline or len(order)>=500:
                report['partial']=True
                break
            if plugins.origin(name)==selected['id']:
                priority=plugins.priority(name)
                if type(priority) is int and -1<=priority<=1000000:
                    item={'name':str(name)[:240],'priority':priority,'active':plugins.state(name)==mobase.PluginState.ACTIVE}
                    if callable(getattr(plugins,'loadOrder',None)):
                        value=plugins.loadOrder(name)
                        if type(value) is int and -1<=value<=1000000:
                            item['load_order']=value
                    order.append(item)
        report['plugins']=sorted(order,key=lambda p:p['priority'])
    return report

def confirmed_inventory(organizer,context):
    try:
        fresh,rows=inventory(organizer)
    except Exception as exc:
        raise ValueError('Mutation result not confirmed') from exc
    if fresh!=context:
        raise ValueError('Mutation result not confirmed')
    return fresh,rows


def _refresh_for_removal(organizer,save_changes):
    """Wait for MO2's native asynchronous model refresh, with a bounded event loop."""
    refresh=getattr(organizer,'refresh',None)
    observe=getattr(organizer,'onNextRefresh',None)
    if not callable(refresh) or not callable(observe):
        raise ValueError('MO2 refresh unavailable')
    try:
        try:
            from PyQt6.QtCore import QEventLoop,QTimer
        except ImportError:
            from PyQt5.QtCore import QEventLoop,QTimer
        loop=QEventLoop()
        timer=QTimer()
        timer.setSingleShot(True)
        done=False
        active=True
        def completed():
            nonlocal done
            if active:
                done=True
                loop.quit()
        timer.timeout.connect(loop.quit)
        try:
            # Register for the next refresh, not an already-idle notification.
            if not observe(completed,False):
                raise ValueError('MO2 refresh unavailable')
            timer.start(10000)
            refresh(save_changes)
            if not done:
                flags=getattr(QEventLoop,'ProcessEventsFlag',QEventLoop)
                run=getattr(loop,'exec',None) or loop.exec_
                run(flags.ExcludeUserInputEvents)
            if not done:raise ValueError('MO2 refresh not completed')
        finally:
            active=False
            timer.stop()
    except Exception as exc:
        raise ValueError('MO2 refresh not completed') from exc


def _check_removal_profiles(context,mod_id,*,strict=False):
    # Other MO2 profiles share the mod directory; refuse removal if enabled elsewhere.
    selected={mod_id.casefold()} if isinstance(mod_id,str) else {i.casefold() for i in mod_id}
    active=Path(context['instance']).resolve()
    if not active.is_dir():raise ValueError('Cannot verify another profile')
    if strict and Path(context['instance'])!=active:raise ValueError('Cannot verify another profile')
    scope={};total=0
    for n,profile in enumerate(active.parent.iterdir()):
        if strict and n>=1000:raise ValueError('Cannot verify another profile')
        if profile==active or not profile.is_dir():
            continue
        listing=profile/'modlist.txt'
        if profile.resolve()!=profile or listing.is_symlink() or not listing.is_file():
            raise ValueError('Cannot verify another profile')
        if strict:
            info=listing.lstat()
            if (getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT or info.st_size>8*1024**2
                    or listing.resolve()!=listing):raise ValueError('Cannot verify another profile')
            with listing.open('rb') as stream:raw=stream.read(8*1024**2+1)
            after=listing.lstat()
            if len(raw)!=info.st_size or (info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
                raise ValueError('Cannot verify another profile')
            lines=raw.decode('utf-8-sig').splitlines()
            total+=len(lines)
            if total>100000:raise ValueError('Cannot verify another profile')
        else:lines=listing.read_text(encoding='utf-8-sig').splitlines()
        enabled={line[1:].strip().casefold() for line in lines if line.startswith('+')}
        if enabled&selected:raise ValueError('Mod enabled in another profile')
        if strict:scope[profile.name]=sorted(enabled)
    return scope


def known_index_warning(dialog,box):
    """Match only the observed native, non-choice error; no generic dismissal."""
    if not isinstance(dialog,box) or not dialog.isModal() or not dialog.isVisible():
        return None
    buttons=getattr(box,'StandardButton',box)
    icons=getattr(box,'Icon',box)
    if (dialog.standardButtons()!=buttons.Ok or dialog.icon() not in (icons.Warning,icons.Critical)
            or dialog.windowTitle() not in ('Error','Ошибка')):
        return None
    text=dialog.text()
    if not isinstance(text,str) or not re.fullmatch(
            r'(?:failed to write mod list: invalid mod index: |не удалось записать список модов: неверный индекс мода: )[0-9]{1,7}',
            text,re.IGNORECASE):
        return None
    button=dialog.button(buttons.Ok)
    return button if button and button.isEnabled() and button.isVisible() else None


def record_index_warning(folder,q):
    """Persist the observed diagnostic BEFORE clicking OK; never consume consent."""
    marker=folder/'executed'/(q['id']+'.json')
    before,raw=request_snapshot(marker)
    if len(raw)>4096:raise ValueError('Unsafe warning journal')
    def unique_keys(pairs):
        data={}
        for key,value in pairs:
            if key in data:raise ValueError('Duplicate warning journal key')
            data[key]=value
        return data
    try:
        data=json.loads(raw,object_pairs_hook=unique_keys)
    except (UnicodeError,RecursionError) as exc:
        raise ValueError('Unsafe warning journal') from exc
    if not isinstance(data,dict):raise ValueError('Unsafe warning journal')
    count=data.get('index_warning_count',0)
    if (set(data)-{'op','started','index_warning_count'} or data.get('op')!='remove_batch'
            or type(data.get('started')) not in (int,float) or not 0<data['started']<float('inf') or type(count) is not int
            or not 0<=count<len(q['mod_ids'])):
        raise ValueError('Unsafe warning journal')
    data['index_warning_count']=count+1
    temp=marker.with_name('warning-'+os.urandom(8).hex()+'.tmp')
    try:
        with temp.open('x',encoding='utf-8') as stream:
            json.dump(data,stream);stream.flush();os.fsync(stream.fileno())
        if request_snapshot(marker)!=(before,raw):raise ValueError('Warning journal changed')
        os.replace(temp,marker)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def index_warning_watch(folder,q):
    if q.get('acknowledge_index_warning') is not True:
        yield
        return
    try:
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            from PyQt5.QtWidgets import QApplication
        timer=QTimer()
        active=QApplication.activeModalWidget
        if active() is not None:
            timer=None
    except (ImportError,AttributeError,RuntimeError):
        # Unsupported binding leaves the native dialog for manual acknowledgement.
        yield
        return
    if timer is None:
        yield
        return
    acknowledged=False
    def check():
        nonlocal acknowledged
        if acknowledged or time.time()>q['expires']:return
        try:
            dialog=active()
            button=known_index_warning(dialog,QMessageBox)
            if button is None:return
            # Recheck the exact modal after persisting. Never click a different
            # modal, arbitrary control or a confirmation with Yes/No.
            record_index_warning(folder,q)
            acknowledged=True
            if time.time()<=q['expires'] and active() is dialog and known_index_warning(dialog,QMessageBox) is button:
                button.click()
        except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError):
            acknowledged=True
    timer.timeout.connect(check)
    timer.start(100)
    try:yield
    finally:
        acknowledged=True
        timer.stop()


def _remove_native(organizer,q,context,rows,mod,*,remaining=None,scope=None,folder=None):
    targets=remaining if remaining is not None else mod['id']
    def check_scope():
        actual=_check_removal_profiles(context,targets,strict=scope is not None)
        if scope is not None and actual!=scope:raise ValueError('Mod state changed')
    check_scope()
    # Persist the approved active profile BEFORE removing anything. A stale
    # native model must not be written back after an index-changing deletion.
    _refresh_for_removal(organizer,True)
    fresh,current=inventory(organizer)
    if fresh!=context or current!=rows:
        raise ValueError('Mod state changed')
    if time.time()>q['expires']:raise ValueError('Request expired')
    if callable(getattr(organizer,'isGameRunning',None)) and organizer.isGameRunning():
        raise ValueError('A game or tool is running')
    if known_dependents(organizer,mod['id']):
        raise ValueError('An enabled plugin depends on this mod')
    if remaining is not None:check_group_dependents(organizer,remaining)
    check_scope()
    native=organizer.modList()
    selected=native.getMod(mod['id'])
    if selected is None:raise ValueError('Mod state changed')
    # One native mutation. On exception or a false result, the manager may
    # already have changed files; rebuild once but never repeat deletion.
    removed=False
    with index_warning_watch(folder,q):
        try:
            removed=bool(native.removeMod(selected))
        except Exception:
            pass
        try:
            _refresh_for_removal(organizer,False)
            fresh,after=confirmed_inventory(organizer,context)
        except Exception as exc:
            raise ValueError('Mutation result not confirmed') from exc
    # Numeric priorities are compacted by MO2. Relative order, identity and
    # activation of every surviving managed mod must remain unchanged.
    expected=[{k:v for k,v in m.items() if k!='priority'} for m in rows if m['id']!=mod['id']]
    observed=[{k:v for k,v in m.items() if k!='priority'} for m in after]
    if not removed or expected!=observed:
        raise ValueError('Mutation result not confirmed')
    return fresh,after,''


def check_group_dependents(organizer,selected):
    try:
        dependents=group_dependents(organizer,selected)
    except Exception as exc:
        raise ValueError('Dependency check unavailable') from exc
    if dependents:
        raise ValueError('An enabled plugin depends on this mod')


def removal_digest(rows):
    priorities=[m.get('priority') for m in rows]
    if any(type(p) is not int or p<0 for p in priorities) or len(set(priorities))!=len(priorities):
        raise ValueError('Mod state changed')
    return digest_inventory([dict(m,priority=i) for i,m in enumerate(sorted(rows,key=lambda m:m['priority']))])


def remove_batch(organizer,q,approve,context,rows,folder):
    if 'acknowledge_index_warning' in q and (q['acknowledge_index_warning'] is not True or folder is None):
        raise ValueError('Invalid warning acknowledgement')
    ids=q.get('mod_ids')
    if (not isinstance(ids,list) or not 1<=len(ids)<=500 or
            any(not isinstance(i,str) or not i or len(i)>4096 for i in ids) or len(set(ids))!=len(ids)):
        raise ValueError('Mod state changed')
    selected=set(ids)
    if (len(rows)>15000 or not selected<={m['id'] for m in rows if not m['enabled']}
            or digest_inventory(rows)!=q.get('before_inventory')):
        raise ValueError('Mod state changed')
    removal_digest(rows)
    if removal_digest([m for m in rows if m['id'] not in selected])!=q.get('result_inventory'):
        raise ValueError('Mod state changed')
    def guard(targets):
        if time.time()>q['expires']:raise ValueError('Request expired')
        if callable(getattr(organizer,'isGameRunning',None)) and organizer.isGameRunning():
            raise ValueError('A game or tool is running')
        check_group_dependents(organizer,targets)
        return _check_removal_profiles(context,targets,strict=True)
    scope=guard(selected)
    names=[m['name'] for m in rows if m['id'] in selected]
    summary=str(len(ids))+'\n'+'\n'.join(names[:8])+(f'\n... (+{len(ids)-8})' if len(ids)>8 else '')
    if not approve('remove_ack' if q.get('acknowledge_index_warning') else 'remove',summary,context['profile']):raise ValueError('Cancelled by user')
    current=rows
    completed=0
    try:
        for ident in ids:
            if inventory(organizer)!=(context,current):raise ValueError('Mod state changed')
            remaining=selected-set(ids[:completed])
            if guard(remaining)!=scope:raise ValueError('Mod state changed')
            mod=next(m for m in current if m['id']==ident and not m['enabled'])
            # Reuse the native single-removal handshake. Never remove by path,
            # retry a mutation or continue after a non-confirmed result.
            _,current,_=_remove_native(organizer,q,context,current,mod,remaining=remaining,scope=scope,folder=folder)
            completed+=1
            if _check_removal_profiles(context,selected,strict=True)!=scope:raise ValueError('Mutation result not confirmed')
        if removal_digest(current)!=q['result_inventory']:raise ValueError('Mutation result not confirmed')
    except Exception as exc:
        if completed:raise ValueError('Mutation result not confirmed') from exc
        raise
    return context,current,''


def toggle_batch(organizer,q,approve,context,rows):
    desired=q['op']=='enable_batch'
    ids=q.get('mod_ids')
    if (not isinstance(ids,list) or not 1<=len(ids)<=500
            or any(not isinstance(i,str) or not i or len(i)>4096 for i in ids)
            or len(set(ids))!=len(ids)):
        raise ValueError('Mod state changed')
    selected=set(ids)
    def validate(current):
        if (len(current)>15000 or not selected<={m['id'] for m in current if m['enabled']!=desired}
                or digest_inventory(current)!=q.get('before_inventory')
                or digest_inventory([dict(m,enabled=desired) if m['id'] in selected else m for m in current])!=q.get('result_inventory')):
            raise ValueError('Mod state changed')
    validate(rows)
    if not desired:check_group_dependents(organizer,selected)
    names=[m['name'] for m in rows if m['id'] in selected]
    summary=str(len(ids))+'\n'+'\n'.join(names[:8])+(f'\n... (+{len(ids)-8})' if len(ids)>8 else '')
    if not approve('enable' if desired else 'disable', summary, context['profile']):
        raise ValueError('Cancelled by user')
    if time.time()>q['expires']:raise ValueError('Request expired')
    fresh,current=inventory(organizer)
    if fresh!=context or current!=rows:raise ValueError('Mod state changed')
    validate(current)
    if not desired:check_group_dependents(organizer,selected)
    if callable(getattr(organizer,'isGameRunning',None)) and organizer.isGameRunning():
        raise ValueError('A game or tool is running')
    if not callable(getattr(organizer.modList(),'setActive',None)):
        raise ValueError('Unsupported MO2 API version')
    try:
        # MO2's list overload is one native batch, not N single commands.
        count=organizer.modList().setActive(ids,desired)
        fresh,after=confirmed_inventory(organizer,context)
        if type(count) is not int or count!=len(ids) or digest_inventory(after)!=q['result_inventory']:
            raise ValueError('Mutation result not confirmed')
    except Exception as exc:
        raise ValueError('Mutation result not confirmed') from exc
    return fresh,after,''


# A native queue consent lives only in the connected plugin's memory.
GROUP_TTL=1800
GROUP_HIGH=frozenset(('.esp','.esm','.esl','.dll','.exe','.pex','.psc','.bat','.cmd','.ps1','.com','.msi','.scr'))


def group_enabled(rows):
    return order_digest(sorted(m['id'] for m in rows if m['enabled']))


def group_rows(folder,q):
    manifest=q.get('manifest')
    if not isinstance(manifest,list) or not 1<=len(manifest)<=500:raise ValueError('Group consent unavailable')
    seen=set()
    for row in manifest:
        if (not isinstance(row,list) or len(row)!=4 or not isinstance(row[0],str)
                or any(ord(c)<32 for c in row[0]) or not isinstance(row[1],str)
                or not re.fullmatch('[0-9a-f]{64}',row[1]) or type(row[2]) is not int
                or not 0<=row[2]<=8*1024**3 or type(row[3]) is not int or row[0].casefold() in seen):
            raise ValueError('Group consent unavailable')
        safe_archive(folder,dict(archive=row[0],size=row[2],modified_ms=row[3]))
        seen.add(row[0].casefold())
    return manifest


def authorize_group(organizer,folder,q,approve,session):
    if session is None:raise ValueError('Group consent unavailable')
    session.clear()
    context,rows=inventory(organizer)
    if context!=q.get('context'):raise ValueError('Active MO2 profile changed')
    check_install_inventory(rows,q)
    if group_enabled(rows)!=q.get('before_enabled'):raise ValueError('Mod state changed')
    manifest=group_rows(folder,q)
    names=[row[0].split('/')[-1] for row in manifest]
    summary=str(len(names))+'\n'+'\n'.join(names[:8])+(f'\n... (+{len(names)-8})' if len(names)>8 else '')
    if not approve('install_group',summary,context['profile']):raise ValueError('Cancelled by user')
    if time.time()>q['expires']:raise ValueError('Request expired')
    if inventory(organizer)!=(context,rows):raise ValueError('Mod state changed')
    group_rows(folder,q)
    if callable(getattr(organizer,'isGameRunning',None)) and organizer.isGameRunning():
        raise ValueError('A game or tool is running')
    session.update(id=q['id'],context=context,inventory=q['before_inventory'],
                   enabled=q['before_enabled'],manifest=[r[:] for r in manifest],paths=set(),deadline=time.monotonic()+GROUP_TTL)
    return context,rows


def group_preflight(session,q,context,rows,report):
    if not session:return
    session.pop('preflight',None)
    if (time.monotonic()>session['deadline'] or context!=session['context']
            or digest_inventory(rows)!=session['inventory']):
        session.clear()
        return
    if not any(r[0]==q.get('archive') and r[2:]==[q.get('size'),q.get('modified_ms')] for r in session['manifest']):
        session.clear()
        return
    if plain_group_report(q,report) and not session['paths'].intersection(p.casefold() for p in q['candidates']):
        session['preflight']=dict(q)


def plain_group_report(q,report):
    return (report.get('partial') is False and report.get('matched_paths')==[] and report.get('overlaps')==[]
            and report.get('guard_version')==1 and not q.get('masters')
            and not any(Path(p).suffix.casefold() in GROUP_HIGH or 'fomod' in p.casefold().split('/') for p in q['candidates']))


def group_member(session,q):
    if (not session or session['id']!=q.get('queue_id') or time.monotonic()>session['deadline']
            or session['context']!=q.get('context') or session['inventory']!=q.get('before_inventory')
            or session['enabled']!=q.get('before_enabled') or q.get('master_guard')!={}):
        raise ValueError('Group consent unavailable')
    preflight=session.pop('preflight',None)
    if not preflight or any(preflight.get(k)!=q.get(k) for k in ('archive','size','modified_ms','context','game')):
        raise ValueError('Group consent unavailable')
    member=[q.get(k) for k in ('archive','archive_sha256','size','modified_ms')]
    try:return session['manifest'].index(member),preflight
    except ValueError as exc:raise ValueError('Group consent unavailable') from exc


def execute(organizer,q,approve,folder=None,*,group_preflight_request=None):
    context,rows=inventory(organizer)
    if q['op']=='list':
        return context,rows,''
    if q.get('context')!=context:
        raise ValueError('Active MO2 profile changed')
    if q['op'] in ('enable_batch','disable_batch'):
        return toggle_batch(organizer,q,approve,context,rows)
    if q['op']=='remove_batch':return remove_batch(organizer,q,approve,context,rows,folder)
    if q['op'] in ('install','install_checked','install_checked_v2','install_checked_v4'):
        if str(q.get('game','')).casefold()!=context['game'].casefold():
            raise ValueError('Archive game mismatch')
        archive=safe_archive(folder,q)
        if q['op'] in ('install_checked','install_checked_v2','install_checked_v4'):check_install_inventory(rows,q)
        if q['op']=='install_checked_v4':
            if not group_preflight_request or group_enabled(rows)!=q.get('before_enabled'):raise ValueError('Group consent unavailable')
            if callable(getattr(organizer,'isGameRunning',None)) and organizer.isGameRunning():raise ValueError('A game or tool is running')
        elif not approve('install',archive.name,context['profile']):
            raise ValueError('Cancelled by user')
        if time.time()>q['expires']:
            raise ValueError('Request expired')
        fresh,fresh_rows=inventory(organizer)
        if fresh!=context or safe_archive(folder,q)!=archive:
            raise ValueError('Profile or archive changed')
        if q['op'] in ('install_checked','install_checked_v2','install_checked_v4'):
            check_install_inventory(fresh_rows,q)
            check_install_guard(organizer,q,archive)
            fresh,fresh_rows=inventory(organizer)
            if fresh!=context or safe_archive(folder,q)!=archive or time.time()>q['expires']:
                raise ValueError('Profile or archive changed')
            check_install_inventory(fresh_rows,q)
        if q['op']=='install_checked_v4' and (group_enabled(fresh_rows)!=q['before_enabled'] or (callable(getattr(organizer,'isGameRunning',None)) and organizer.isGameRunning())):
            raise ValueError('Mod state changed')
        if q['op']=='install_checked_v4':
            checked=dict(group_preflight_request,expires=q['expires'])
            if not plain_group_report(checked,analyze_mod(organizer,context,fresh_rows,checked)):
                raise ValueError('Group consent unavailable')
            if inventory(organizer)!=(context,fresh_rows) or time.time()>q['expires'] or safe_archive(folder,q)!=archive:
                raise ValueError('Mod state changed')
        installed=organizer.installMod(str(archive))
        if installed is None:
            raise ValueError('Mutation result not confirmed')
        fresh,mods=confirmed_inventory(organizer,context)
        installed_id=installed.name()
        if not isinstance(installed_id,str) or not installed_id or not any(m['id']==installed_id for m in mods):
            raise ValueError('Mutation result not confirmed')
        if q['op']=='install_checked_v4' and group_enabled(mods)!=q['before_enabled']:
            raise ValueError('Mutation result not confirmed')
        return fresh,mods,installed_id
    mod=next((m for m in rows if m['id']==q.get('mod')),None)
    if not mod or type(q.get('expected')) is not bool or mod['enabled']!=q['expected']:
        raise ValueError('Mod state changed')
    op=q['op']
    if op in ('replay_enable','replay_disable'):
        if q.get('name')!=mod['name'][:240] or q.get('version')!=mod['version'][:60]:
            raise ValueError('Mod state changed')
        op=op.removeprefix('replay_')
    elif 'version' in q and (q.get('name')!=mod['name'][:240] or q['version']!=mod['version'][:60]):
        raise ValueError('Mod state changed')
    if op=='remove' and mod['enabled']:
        raise ValueError('Disable the mod first')
    if not approve(op,mod['name'],context['profile']):
        raise ValueError('Cancelled by user')
    if time.time()>q['expires']:
        raise ValueError('Request expired')
    fresh,fresh_rows=inventory(organizer)
    if fresh!=context or next((m for m in fresh_rows if m['id']==mod['id']),None)!=mod:
        raise ValueError('Profile or mod changed during confirmation')
    if op in ('disable','remove') and known_dependents(organizer,mod['id']):
        raise ValueError('An enabled plugin depends on this mod')
    if op=='remove':
        return _remove_native(organizer,q,context,fresh_rows,mod)
    mods=organizer.modList()
    if op in ('enable','disable'):
        if not mods.setActive(mod['id'],op=='enable'):
            raise ValueError('MO2 did not change the mod')
    else:
        raise ValueError('Unknown command')
    fresh,mods=confirmed_inventory(organizer,context)
    observed=next((m for m in mods if m['id']==mod['id']),None)
    if (observed is None or observed['enabled']!=(op=='enable')
            or observed['name']!=mod['name'] or observed['version']!=mod['version']):
        raise ValueError('Mutation result not confirmed')
    return fresh,mods,''

def presence(config,connected):
    folder=Path(config['folder'])
    if folder.resolve()!=folder or not folder.is_dir():
        raise ValueError('Bridge folder unavailable')
    record={'protocol':1,'manager':'mo2','token':config['token'],'connected':connected,'timestamp':time.time(),'recovery':1}
    temp=folder/('pulse-'+os.urandom(8).hex()+'.tmp')
    try:
        temp.write_text(json.dumps(record),encoding='utf-8')
        os.replace(temp,folder/'presence.json')
    finally:
        temp.unlink(missing_ok=True)

def isolated_toggle(q,before,after):
    if q['op'] not in ('enable','disable','replay_enable','replay_disable'):
        return False
    old_context,old_rows=before
    new_context,new_rows=after
    old={m['id']:m for m in old_rows}
    new={m['id']:m for m in new_rows}
    mod=q.get('mod')
    if old_context!=new_context or mod not in old or mod not in new or old[mod]['enabled']!=q.get('expected'):
        return False
    desired=q['op'] in ('enable','replay_enable')
    if desired==old[mod]['enabled']:
        return False
    old[mod]=dict(old[mod],enabled=desired)
    return old==new

def error_reason(exc):
    # Only known, non-personal reason codes cross the bridge.
    message=str(exc)
    if message=='Duplicate command': return 'manager_duplicate'
    if message=='Cancelled by user': return 'manager_cancelled'
    if message in ('Active MO2 profile changed','Mod state changed','Profile or mod changed during confirmation','Profile or archive changed'): return 'manager_profile_changed'
    if message in ('Priority result not confirmed','Mutation result not confirmed'):return 'manager_partial'
    if message=='Master state changed':return 'manager_master_changed'
    if message=='An enabled plugin depends on this mod': return 'manager_dependency'
    if message=='Dependency check unavailable':return 'manager_dependency_unknown'
    if message=='Group consent unavailable':return 'manager_queue_consent'
    if message in ('Cannot verify another profile','Mod enabled in another profile'): return 'manager_other_profile'
    if message in ('Unsafe archive','Archive changed','Archive game mismatch'): return 'manager_archive_changed'
    if message in ('Request expired','Invalid or expired request'): return 'manager_expired'
    if message=='A game or tool is running': return 'manager_game_running'
    return 'manager_error'

def file_audit(organizer,context,rows,q):
    """Bounded observation of one mod and the current MO2 resolver.
    Never hash an external provider or write into the instance.
    """
    selected=next((m for m in rows if m['id']==q.get('mod')),None)
    if not selected or (selected['enabled'],selected['name'][:240],selected['version'][:60])!=(q.get('expected'),q.get('name'),q.get('version')):
        raise ValueError('Mod state changed')
    deadline=min(q['expires'],time.time()+6)
    remaining=256*1024**2
    scanned=0
    partial=False
    def safe(path,kind=None):
        if not path.is_absolute():raise OSError('Unsafe path')
        for component in (*reversed(path.parents),path):
            info=component.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:
                raise OSError('Unsafe path')
            if component!=path and not stat.S_ISDIR(info.st_mode):raise OSError('Unsafe path')
        if kind=='directory' and not stat.S_ISDIR(info.st_mode) or kind=='file' and not stat.S_ISREG(info.st_mode):
            raise OSError('Unsafe type')
        return info
    def root_for(ident):
        root=Path(organizer.modList().getMod(ident).absolutePath())
        safe(root,'directory')
        if root.resolve()!=root:raise OSError('Unsafe root')
        return root
    def key(path):return os.path.normcase(str(path))
    def path_ok(value):
        return 0<len(value)<=300 and all(p not in ('','.','..') and p.rstrip(' .')==p and
            not re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])',p.split('.')[0],re.I)
            for p in value.split('/')) and not any(ord(c)<32 or c in chr(92)+':<>"|?*' for c in value)
    def stamp(info):
        return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns,info.st_mode,info.st_nlink)
    def digest(path):
        nonlocal remaining
        if time.time()>deadline:raise TimeoutError()
        info=safe(path,'file')
        if not info.st_ino or info.st_size>remaining:raise TimeoutError()
        # Hardlinks are normal for a read-only check.
        h=hashlib.sha256()
        with path.open('rb') as f:
            opened=os.fstat(f.fileno())
            a,b=stamp(opened),stamp(info)
            if (a[:4]+a[5:]!=b[:4]+b[5:]) if os.name=='nt' else a!=b:raise OSError('File changed')
            while True:
                # Read only the original declared size and check for growth
                # using metadata, without reading past the byte budget.
                count=min(1024*1024,info.st_size-f.tell(),remaining)
                if count<=0:break
                chunk=f.read(count)
                if not chunk:raise OSError('File truncated')
                remaining-=len(chunk)
                if remaining<0 or time.time()>deadline:raise TimeoutError()
                h.update(chunk)
            if f.tell()!=info.st_size or stamp(os.fstat(f.fileno()))!=stamp(opened):raise OSError('File changed')
        if stamp(safe(path,'file'))!=stamp(info):raise OSError('File changed')
        return h.hexdigest(),stamp(info)
    root=root_for(selected['id'])
    roots={}
    for m in rows:
        if not m['enabled']:continue
        if len(roots)>=256 or time.time()>deadline:
            partial=True;break
        try:
            base=root_for(m['id'])
            roots.setdefault(key(base),[]).append(m['id'])
        except (OSError,ValueError,TypeError,RuntimeError):partial=True
    report=[];stack=[root];seen=set()
    resolver=getattr(organizer,'resolvePath',None)
    while stack and len(report)<200 and scanned<20000 and time.time()<deadline:
        folder=stack.pop()
        try:
            safe(folder,'directory')
            with os.scandir(folder) as entries:
                for entry in entries:
                    if scanned>=20000 or len(report)>=200 or time.time()>deadline:
                        partial=True;break
                    scanned+=1
                    if entry.name.casefold().endswith('.mohidden') or (folder==root and entry.name.casefold()=='meta.ini'):continue
                    p=Path(entry.path)
                    rel=p.relative_to(root).as_posix()
                    if not path_ok(rel):
                        partial=True;continue
                    try:info=safe(p)
                    except OSError:
                        partial=True;continue
                    if stat.S_ISDIR(info.st_mode):stack.append(p);continue
                    if not stat.S_ISREG(info.st_mode) or rel.casefold() in seen:
                        partial=True;continue
                    seen.add(rel.casefold())
                    row={'path':rel,'size':info.st_size,'status':'unknown','provider':None,'link':False,'matches':[]}
                    try:
                        expected,source_stamp=digest(p)
                        if source_stamp!=stamp(info):raise OSError('Source changed')
                        real=resolver(rel) if callable(resolver) else None
                        if real:
                            full=Path(real);parts=Path(rel).parts
                            if full.is_absolute() and len(full.parts)>len(parts) and tuple(x.casefold() for x in full.parts[-len(parts):])==tuple(x.casefold() for x in parts):
                                owners=roots.get(key(full.parents[len(parts)-1]),[])
                                if len(owners)==1:
                                    owner=owners[0]
                                    actual,actual_stamp=digest(full)
                                    if stamp(safe(p,'file'))!=source_stamp or stamp(safe(full,'file'))!=actual_stamp or resolver(rel)!=real:
                                        raise OSError('Observation changed')
                                    row.update(status='same' if expected==actual else 'different',provider=owner,
                                               link=expected==actual and source_stamp[0:2]==actual_stamp[0:2])
                                else:row['status']='external'
                    except TimeoutError:
                        partial=True;report.append(row);break
                    except (OSError,ValueError,TypeError,RuntimeError):
                        row.update(status='unknown',provider=None,link=False)
                        partial=True
                    report.append(row)
        except (OSError,ValueError,RuntimeError):
            partial=True
        if remaining<=0:partial=True;break
    if stack or scanned>=20000 or len(report)>=200 or time.time()>=deadline:partial=True
    if inventory(organizer)!=(context,rows):raise ValueError('Mod state changed')
    return {'version':1,'scope':'mo2_resolver','selected':selected['id'],'partial':partial,
            'scanned':scanned,'bytes_read':256*1024**2-max(0,remaining),'deployment_pending':None,'target_known':callable(resolver),'files':report}


def plugin_order(organizer,context,rows,q):
    pl=organizer.pluginList()
    deadline=min(q['expires'],time.time()+6)
    known={m['id'] for m in rows}
    enabled={m['id'] for m in rows if m['enabled']}
    supported=context['game'].casefold() in ('skyrim','skyrimspecialedition','skyrimvr','fallout4','fallout4vr')
    def valid(n):
        return isinstance(n,str) and 5<=len(n)<=180 and n.isascii() and n==n.rstrip(' .') and not any(ord(c)<32 or c in chr(92)+'/:'+chr(34)+'<>|?*' for c in n) and n.lower().endswith(('.esp','.esm','.esl'))
    def collect():
        names=pl.pluginNames();out=[];seen=set();partial=False;edges=0
        for n in names:
            if len(seen)>=2000 or time.time()>deadline:partial=True;break
            if not valid(n) or n.lower() in seen:partial=True;continue
            seen.add(n.lower())
            active=order=masters=provider=None
            protected=True
            try:
                state=pl.state(n)
                if state==mobase.PluginState.ACTIVE:active=True
                elif state==mobase.PluginState.INACTIVE:active=False
                v=pl.loadOrder(n)
                if type(v) is int and 0<=v<=1000000:order=v
                origin=pl.origin(n)
                if origin in known:provider=origin
                deps=pl.masters(n)
                if isinstance(deps,(list,tuple)) and len(deps)<=200 and all(valid(x) for x in deps) and len({x.lower() for x in deps})==len(deps) and edges+len(deps)<=20000:
                    masters=list(deps);edges+=len(deps)
                # Without an explicit native master/primary flag, do not propose
                # moving a plugin. Extensions alone cannot identify flagged ESPs.
                is_master=getattr(pl,'isMasterFlagged',None)
                is_light=getattr(pl,'isLightFlagged',None)
                game=organizer.managedGame()
                primary=getattr(game,'primaryPlugins',None)
                forced=getattr(game,'enabledPlugins',None)
                if supported and active is True and provider in enabled and n.lower().endswith('.esp') and all(callable(f) for f in (is_master,is_light,primary,forced)):
                    pp,ep=primary(),forced()
                    if all(isinstance(v,(list,tuple)) and len(v)<=2000 and all(valid(x) for x in v) for v in (pp,ep)):
                        protected=not (is_master(n) is False and is_light(n) is False and n.lower() not in {x.lower() for x in (*pp,*ep)})
            except (AttributeError,RuntimeError,ValueError,TypeError):partial=True
            if active is None or active and (order is None or masters is None):partial=True
            out.append({'name':n,'active':active,'order':order,'masters':masters,'protected':protected,'provider':provider})
        return {'version':1,'scope':'mo2','partial':partial,'plugins':out}
    report=collect()
    if inventory(organizer)!=(context,rows) or collect()!=report or inventory(organizer)!=(context,rows):raise ValueError('Mod state changed')
    return report


def reserve_command(folder,q):
    # Read-only queries may be repeated; mutations consume the ID before any action.
    if q['op'] in ('list','analyze','preflight','order_list','file_audit','plugin_order'):
        return
    root=folder/'executed'
    root.mkdir(exist_ok=True)
    st=root.lstat()
    if (root.resolve()!=root or not stat.S_ISDIR(st.st_mode) or
            getattr(st,'st_file_attributes',0)&0x400):
        raise ValueError('Unsafe command journal')
    with os.scandir(root) as entries:
        for i,_ in enumerate(entries):
            if i>=9999:
                raise ValueError('Command journal limit')
    marker=root/(q['id']+'.json')
    try:
        with marker.open('x',encoding='utf-8') as stream:
            json.dump({'op':q['op'],'started':time.time()},stream)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        raise ValueError('Duplicate command')


def request_snapshot(path):
    def info():
        st=path.lstat()
        if (path.resolve()!=path or not stat.S_ISREG(st.st_mode)
                or getattr(st,'st_file_attributes',0)&0x400
                or st.st_nlink!=1 or not st.st_ino or not 0<st.st_size<=16384):
            raise ValueError('Unsafe request file')
        return st
    def stamp(st):
        return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_mode,st.st_nlink)
    before=info()
    with path.open('rb') as stream:
        opened=os.fstat(stream.fileno())
        if stamp(opened)!=stamp(before):raise ValueError('Request file changed')
        raw=stream.read(16385)
        if stamp(os.fstat(stream.fileno()))!=stamp(opened):raise ValueError('Request file changed')
    if len(raw)!=before.st_size or stamp(info())!=stamp(before):
        raise ValueError('Request file changed')
    return stamp(before),raw


def process(organizer,folder,token,approve,*,before_reply=None,queue_session=None):
    folder=Path(folder)
    if folder.resolve()!=folder or not folder.is_dir():
        raise ValueError('Bridge folder unavailable')
    pending=folder/'request.json'
    claimed=folder/'claimed.json'
    lock=folder/'claim.lock'
    lock.mkdir()
    try:
        if os.path.lexists(claimed) or os.path.lexists(folder/'response.json') or not os.path.lexists(pending):
            raise ValueError('No available request, or another command is running')
        reviewed=request_snapshot(pending)
        pending.rename(claimed)
        if request_snapshot(claimed)!=reviewed:
            raise ValueError('Request changed during claim')
    finally:
        lock.rmdir()
    q=None
    try:
        q=json.loads(reviewed[1])
        if (not isinstance(q,dict) or type(q.get('protocol')) is not int or q.get('protocol')!=1 or q.get('manager')!='mo2' or q.get('token')!=token
                or q.get('op') not in ('list','enable_batch','disable_batch','remove_batch','enable','disable','remove','install','install_checked','install_checked_v2','install_checked_v4','authorize_install_queue','replay_enable','replay_disable','analyze','preflight','order_list','order_move','replay_order','file_audit','plugin_order')
                or type(q.get('expires')) not in (int,float) or not time.time()<=q['expires']<=time.time()+125
                or not isinstance(q.get('id'),str) or len(q['id'])!=32 or any(c not in '0123456789abcdef' for c in q['id'])):
            raise ValueError('Invalid or expired request')
        if 'acknowledge_index_warning' in q and (q['op']!='remove_batch' or q['acknowledge_index_warning'] is not True):
            raise ValueError('Invalid warning acknowledgement')
        reserve_command(folder,q)
        if queue_session is not None and q['op'] not in ('authorize_install_queue','preflight','install_checked_v4'):queue_session.clear()
        if q['op']=='authorize_install_queue':
            context,mods=authorize_group(organizer,folder,q,approve,queue_session)
            reply={'id':q['id'],'token':token,'ok':True,'context':context,'mods':mods,'queue_id':q['id']}
        elif q['op']=='order_list':
            context,mods,_,ordering=order_snapshot(organizer)
            if context!=q.get('context'):raise ValueError('Active MO2 profile changed')
            if type(q.get('range_version')) is int and q['range_version']==1:ordering=dict(ordering,range_move=True)
            reply={'id':q['id'],'token':token,'ok':True,'context':context,'mods':mods,'ordering':ordering}
        elif q['op'] in ('order_move','replay_order'):
            context,mods,ordering=move_priority(organizer,q,approve)
            if type(q.get('range_version')) is int and q['range_version']==1:ordering=dict(ordering,range_move=True)
            reply={'id':q['id'],'token':token,'ok':True,'context':context,'mods':mods,'ordering':ordering}
        elif q['op']=='plugin_order':
            context,mods=inventory(organizer)
            if context!=q.get('context'):raise ValueError('Active MO2 profile changed')
            reply={'id':q['id'],'token':token,'ok':True,'context':context,'mods':mods,'plugin_order':plugin_order(organizer,context,mods,q)}
        elif q['op']=='file_audit':
            context,mods=inventory(organizer)
            if context!=q.get('context'):raise ValueError('Active MO2 profile changed')
            reply={'id':q['id'],'token':token,'ok':True,'context':context,'mods':mods,'file_audit':file_audit(organizer,context,mods,q)}
        elif q['op'] in ('analyze','preflight'):
            context,mods=inventory(organizer)
            if context!=q.get('context'):
                raise ValueError('Active MO2 profile changed')
            if q['op']=='preflight':
                safe_archive(folder,q)
                candidates=q.get('candidates')
                if str(q.get('game','')).casefold()!=context['game'].casefold() or not isinstance(candidates,list) or not 1<=len(candidates)<=500 or any(not isinstance(p,str) or not 0<len(p)<=300 or ':' in p or chr(92) in p or any(ord(c)<32 for c in p) or any(c in ('','..','.') for c in p.split('/')) for p in candidates):
                    raise ValueError('Unsafe archive')
            report=analyze_mod(organizer,context,mods,q)
            if q['op']=='preflight':
                safe_archive(folder,q)
                group_preflight(queue_session,q,context,mods,report)
            reply={'id':q['id'],'token':token,'ok':True,'context':context,'mods':mods,'analysis':report}
        else:
            before=inventory(organizer) if q['op'] in ('enable','disable','replay_enable','replay_disable') else None
            member,preflight=group_member(queue_session,q) if q['op']=='install_checked_v4' else (None,None)
            context,mods,installed_id=execute(organizer,q,approve,folder,group_preflight_request=preflight)
            if member is not None:
                queue_session['manifest']=queue_session['manifest'][member+1:]
                queue_session['inventory']=digest_inventory(mods)
                queue_session['paths'].update(p.casefold() for p in preflight['candidates'])
                if not queue_session['manifest']:queue_session.clear()
            reply={'id':q['id'],'token':token,'ok':True,'context':context,'mods':mods,'installed_id':installed_id,
                   'single_toggle':bool(before and isolated_toggle(q,before,(context,mods)))}
    except Exception as exc:
        if queue_session is not None:queue_session.clear()
        reply={'id':q.get('id','') if isinstance(q,dict) else '', 'token':token,'ok':False,'reason':error_reason(exc)}
    if request_snapshot(claimed)!=reviewed:raise ValueError('Claim changed during execution')
    temp=folder/('reply-'+os.urandom(8).hex()+'.tmp')
    try:
        with temp.open('x',encoding='utf-8') as stream:
            json.dump(reply,stream,ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        if os.path.lexists(folder/'response.json'):
            raise ValueError('Unconsumed response')
        # A modal Qt confirmation can suspend timer callbacks. Refresh the
        # live session before making the result visible to desktop undo/redo.
        if before_reply is not None:before_reply()
        os.rename(temp,folder/'response.json')
    finally:
        temp.unlink(missing_ok=True)
    # Retain the claim if publishing the result fails or the evidence changed.
    if request_snapshot(claimed)!=reviewed:raise ValueError('Claim changed during execution')
    claimed.unlink()
    return reply['ok']

class NexusTabBridge(mobase.IPluginTool):
    def __init__(self):
        super().__init__()
        self.queue_session={}
    def init(self,organizer):
        self.organizer=organizer
        self.timer=QTimer()
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        self.busy=False
        self.config=None
        self.queue_session.clear()
        self.running=False
        self.last_pulse=0
        organizer.onAboutToRun(self.about_to_run)
        organizer.onFinishedRun(self.finished_run)
        return True
    def about_to_run(self,*args):
        if self.busy:
            return False
        self.queue_session.clear()
        self.running=True
        return True
    def finished_run(self,*args):
        self.running=False
    def name(self): return 'Nexus Tab Bridge'
    def author(self): return 'Nexus Tab Installer'
    def description(self): return 'Explicit local manager requests from Nexus Tab Installer.'
    def version(self): return mobase.VersionInfo(0,1,17,mobase.ReleaseType.BETA)
    def settings(self): return []
    def isActive(self): return True
    def displayName(self): return 'Nexus Tab Installer'
    def tooltip(self): return 'Connect or disconnect Nexus Tab Installer for this MO2 session'
    def icon(self): return QIcon()
    def display(self):
        self.queue_session={}
        if self.timer.isActive():
            self.timer.stop()
            if self.config:
                try:
                    presence(self.config,False)
                except OSError:
                    pass
            msg=messages(self.config)
            self.config=None
            QMessageBox.information(self._parentWidget(),'Nexus Tab Installer',msg[1])
            return
        try:
            self.config=json.loads(Path(__file__).with_name('connection.json').read_text(encoding='utf-8'))
            if not Path(self.config['folder']).is_dir():
                raise ValueError('Bridge folder unavailable; prepare the plugin again')
            QMessageBox.information(self._parentWidget(),'Nexus Tab Installer',messages(self.config)[0])
            presence(self.config,True)
            self.last_pulse=time.monotonic()
            self.timer.start()
            self.tick()
        except Exception as exc:
            self.timer.stop()
            self.config=None
            QMessageBox.warning(self._parentWidget(),'Nexus Tab Installer',str(exc))

    def tick(self):
        if not self.config:
            return
        config=self.config
        if self.running:self.queue_session.clear()
        try:
            if time.monotonic()-self.last_pulse>=2:
                presence(config,True)
                self.last_pulse=time.monotonic()
        except (OSError,ValueError):
            self.timer.stop()
            self.config=None
            return
        if self.busy:
            return
        if not (Path(config['folder'])/'request.json').is_file():
            return
        self.busy=True
        try:
            declined=False
            def approve(op,name,profile):
                nonlocal declined
                if self.running:
                    raise ValueError('A game or tool is running')
                buttons=getattr(QMessageBox,'StandardButton',QMessageBox)
                msg=messages(config)
                extra='\n'+msg[5] if op in ('remove','remove_ack') else ''
                if op=='remove_ack':
                    extra+='\n'+{'ru':'Разрешено подтверждать только известное сообщение о неверном индексе; оно записывается в журнал.','uk':'Дозволено підтверджувати лише відоме повідомлення про неправильний індекс; воно записується в журнал.','en':'Only the known invalid-index message may be acknowledged automatically; it is recorded in the journal.'}.get(config.get('language'),'Only the known invalid-index message may be acknowledged automatically; it is recorded in the journal.')
                    op='remove'
                if op=='install_group':
                    operation,extra={'ru':('Установить группу архивов','\nТолько выбранный список в NTI. Сложные архивы потребуют отдельного подтверждения. Без автоматической активации.'),'uk':('Встановити групу архівів','\nЛише вибраний список у NTI. Складні архіви потребують окремого підтвердження. Без автоматичної активації.'),'en':('Install archive group','\nOnly the selected list in NTI. Complex archives require separate confirmation. No automatic activation.')} .get(config.get('language'),('Install archive group','\nOnly the selected list in NTI. Complex archives require separate confirmation. No automatic activation.'))
                else:
                    operation=({'ru':'Изменить приоритет','uk':'Змінити пріоритет','en':'Change priority'}.get(config.get('language'),'Change priority') if op=='order_move' else msg[6+('enable','disable','remove','install','deploy').index(op)])
                confirmed=QMessageBox.question(self._parentWidget(),'Nexus Tab Installer',
                    f'{operation}: {name}\n{msg[3]}: {profile}\n{msg[4]}{extra}',
                    buttons.Yes|buttons.No,buttons.No)==buttons.Yes
                declined=not confirmed
                return confirmed and not self.running
            def refresh_presence():
                if self.config is not config or not self.timer.isActive():return
                try:
                    presence(config,True)
                    self.last_pulse=time.monotonic()
                except (OSError,ValueError):
                    # Do not lose a real operation result just because the
                    # connection pulse failed. Stop this session; reconnect.
                    self.timer.stop()
                    self.config=None
            ok=process(self.organizer,config['folder'],config['token'],approve,before_reply=refresh_presence,queue_session=self.queue_session)
            if not ok and not declined:
                QMessageBox.warning(self._parentWidget(),'Nexus Tab Installer',messages(config)[2])
        except Exception as exc:
            self.queue_session.clear()
            self.timer.stop()
            QMessageBox.warning(self._parentWidget(),'Nexus Tab Installer',str(exc))
        finally:
            self.busy=False

def createPlugin():
    return NexusTabBridge()
