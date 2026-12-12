"""Durable checkpoint for the existing native install queue.

Restart never grants consent or submits a command. An in-flight install is
advanced only by the exact durable, independently validated bridge receipt.
"""
import json
from pathlib import Path,PurePosixPath
from copy import deepcopy

from nexus_tab_installer.core.game_profiles import valid_id
from nexus_tab_installer.core.recovery_center import safe_info,read_record
from nexus_tab_installer.core.session_undo import atomic_json
from .native_install_queue import NativeInstallQueue,Entry
from .manager_ordering import digest_ok
from .bridge_recovery import ID,INSTALL_OPS,receipt

LIMIT=8*1024**2
MAX_PATHS=10000
TERMINAL=('confirmed','skipped')
BLOCKED=('failed','unconfirmed','activation_changed','stale')


def _string(value,limit=4096):
    return isinstance(value,str) and 0<len(value)<=limit and all(c.isprintable() for c in value)


def _relative(value):
    if not _string(value) or any(c in value for c in '\\:'):raise ValueError('Unsafe queue path')
    path=PurePosixPath(value)
    if path.as_posix()!=value or len(path.parts)!=2 or path.is_absolute() or any(p in ('.','..') or p.startswith('.') for p in path.parts) or path.suffix.casefold() not in ('.zip','.7z','.rar'):
        raise ValueError('Unsafe queue archive')
    return path


def encode(task,root):
    if not task.items:raise ValueError('Empty queue')
    rows=[]
    for i,e in enumerate(task.items):
        relative=e.path.relative_to(root).as_posix()
        state=e.state if i<task.index or e.state in BLOCKED else 'waiting'
        if i==task.index:state='unconfirmed' if task.pending_install else e.state if e.state in BLOCKED else 'stopped'
        rows.append({'archive':relative,'identity':list(e.identity),'state':state,
                     'installed_id':e.installed_id if state=='confirmed' else None})
    # Excessive history becomes a manual-review requirement, never silently
    # drops overlap protection. Group tokens/hashes are never restored.
    complete=len(task.prior_paths)<=MAX_PATHS and sum(len(p.encode('utf-8')) for p in task.prior_paths)<=2*1024**2
    data={'version':1,'workspace':task.workspace,'manager':task.manager,'context':task.context,
          'inventory':task.inventory,'enabled':task.enabled,'index':task.index,'items':rows,
          'group':task.group,'prior_paths':sorted(task.prior_paths) if complete else [],
          'prior_incomplete':task.prior_incomplete or not complete,'pending_install':task.pending_install}
    return data


def decode(data,root):
    if set(data)!={'version','workspace','manager','context','inventory','enabled','index','items','group','prior_paths','prior_incomplete','pending_install'} or type(data['version']) is not int or data['version']!=1:
        raise ValueError('Invalid native queue version')
    if not valid_id(data['workspace']) or data['manager'] not in ('mo2','vortex') or not all(digest_ok(data[k]) for k in ('inventory','enabled')):
        raise ValueError('Invalid queue binding')
    ctx=data['context']
    if (not isinstance(ctx,dict) or not {'game','profile','instance'}<=set(ctx) or set(ctx)-{'game','profile','instance','profile_name'}
            or any(not _string(v) and not (k=='profile_name' and v=='') for k,v in ctx.items())):
        raise ValueError('Invalid queue context')
    rows=data['items'];index=data['index']
    if not isinstance(rows,list) or not 1<=len(rows)<=500 or type(index) is not int or not 0<=index<=len(rows):
        raise ValueError('Invalid queue progress')
    if type(data['group']) is not bool or type(data['prior_incomplete']) is not bool:
        raise ValueError('Invalid queue flags')
    prior=data['prior_paths']
    if not isinstance(prior,list) or len(prior)>MAX_PATHS or any(not _string(p) or p.casefold()!=p for p in prior) or len(set(prior))!=len(prior):
        raise ValueError('Invalid queue path history')
    pending=data['pending_install']
    if pending is not None and (not isinstance(pending,dict) or set(pending)!={'id','sha256','op'} or
            not isinstance(pending['id'],str) or not ID.fullmatch(pending['id']) or not digest_ok(pending['sha256']) or
            pending['op'] not in INSTALL_OPS[1:] or index==len(rows)):
        raise ValueError('Invalid pending installation')
    task=NativeInstallQueue()
    task.workspace=data['workspace'];task.manager=data['manager'];task.context=deepcopy(ctx)
    task.inventory=data['inventory'];task.enabled=data['enabled'];task.index=index
    task.group=data['group'];task.prior_paths=set(prior);task.prior_incomplete=data['prior_incomplete']
    task.pending_install=deepcopy(pending);task.restored=True
    seen=set()
    for i,row in enumerate(rows):
        if not isinstance(row,dict) or set(row)!={'archive','identity','state','installed_id'}:
            raise ValueError('Invalid queue member')
        p=root/Path(_relative(row['archive']).as_posix())
        if p in seen:raise ValueError('Duplicate queue path')
        seen.add(p)
        ident=row['identity'];state=row['state'];installed=row['installed_id']
        if not isinstance(ident,list) or len(ident)!=5 or any(type(n) is not int or abs(n)>=2**128 for n in ident) or ident[2]<=0:
            raise ValueError('Invalid archive identity')
        allowed=TERMINAL if i<index else ('stopped',*BLOCKED) if i==index else ('waiting',)
        if state not in allowed or (not _string(installed) if state=='confirmed' else installed is not None):
            raise ValueError('Invalid queue member state')
        if i==index and pending is not None and state!='unconfirmed':raise ValueError('Invalid pending member state')
        task.items.append(Entry(p,tuple(ident),state,installed))
    task.phase='done' if index==len(rows) else 'stopped'
    return task


class QueueReceiptRequired(ValueError):
    """The last exact install result must survive until its queue checkpoint settles."""


def protect_install_receipt(path,root,manager,saved):
    if not saved or saved.get('state')!='confirmed' or 'install_result' not in saved:return
    try:data,_=read_record(path,LIMIT)
    except FileNotFoundError:return
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError) as exc:
        raise QueueReceiptRequired('Saved queue cannot be checked') from exc
    try:task=decode(data,root)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError) as exc:
        raise QueueReceiptRequired('Saved queue cannot be checked') from exc
    if task.manager==manager and task.pending_install and task.pending_install['id']==saved['request']['id']:
        raise QueueReceiptRequired('Install receipt still required by saved queue')


class QueueStore:
    def __init__(self,path,root):
        self.path=Path(path);self.root=Path(root)
        self.stamp=None
        self.loaded=False

    def load(self):
        try:data,stamp=read_record(self.path,LIMIT)
        except FileNotFoundError:
            self.loaded=True;self.stamp=None
            return NativeInstallQueue()
        task=decode(data,self.root)
        self.stamp=stamp;self.loaded=True
        return task

    def _check(self):
        if not self.loaded:raise ValueError('Queue journal unavailable')
        safe_info(self.path.parent,'directory')
        try:_,stamp=read_record(self.path,LIMIT)
        except FileNotFoundError:stamp=None
        if stamp!=self.stamp:raise ValueError('Queue journal changed')

    def save(self,task):
        self._check()
        data=encode(task,self.root)
        decode(data,self.root)
        if len(json.dumps(data,ensure_ascii=False).encode('utf-8'))>LIMIT:raise ValueError('Queue journal limit')
        atomic_json(self.path,data)
        _,self.stamp=read_record(self.path,LIMIT)

    def clear(self):
        self._check()
        if self.stamp is not None:self.path.unlink()
        self.stamp=None

    def reconcile(self,task,folder):
        """Use only the exact saved confirmed install; never infer from a name."""
        if not task.pending_install or not task.current:return False
        saved=receipt(folder)
        if not saved or saved['state']!='confirmed' or 'install_result' not in saved:return False
        q=saved['request'];result=saved['install_result'];pending=task.pending_install
        if (q.get('id')!=pending['id'] or q.get('op')!=pending['op'] or q.get('manager')!=task.manager or
            q.get('context')!=task.context or q.get('archive')!=task.current.path.relative_to(self.root).as_posix() or
            q.get('size')!=task.current.identity[2] or q.get('archive_sha256')!=pending['sha256'] or
            q.get('before_inventory')!=task.inventory or result['enabled']!=task.enabled or
            ('before_enabled' in q and q['before_enabled']!=task.enabled)):
            return False
        next_task=deepcopy(task)
        next_task.current.state='confirmed'
        next_task.current.installed_id=result['installed_id']
        next_task.index+=1
        next_task.pending_install=None
        next_task.inventory=result['inventory']
        next_task.phase='done' if not next_task.current else 'stopped'
        if next_task.current:next_task.current.state='waiting'
        next_task.request_id=None
        next_task.revoke_consent()
        self.save(next_task)
        task.__dict__.update(next_task.__dict__)
        return True
