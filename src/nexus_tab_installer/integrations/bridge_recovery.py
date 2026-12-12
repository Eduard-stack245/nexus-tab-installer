"""Durable bridge receipt and read-only recovery diagnostics.

No credentials in the persisted request receipt or returned diagnostic.
Protocol artifacts may contain the binding token and must stay local.
"""
import math
import os
import re
import secrets
import time

from nexus_tab_installer.core.recovery_center import safe_info, read_record
from nexus_tab_installer.core.session_undo import atomic_json

ID=re.compile(r'[0-9a-f]{32}\Z')
TOKEN=re.compile(r'[0-9a-f]{64}\Z')
INSTALL_OPS=('install','install_checked','install_checked_v2','install_checked_v3','install_checked_v4')
REMOVE_BATCH_OPS=('remove_batch','remove_batch_v2')
OPS=('list','enable_batch','disable_batch',*REMOVE_BATCH_OPS,'enable','disable','remove','install','install_checked','install_checked_v2','install_checked_v3','install_checked_v4','authorize_install_queue','deploy','replay_enable','replay_disable','analyze','preflight','order_list','order_move','replay_order','rule_change','replay_rule','file_audit','plugin_order','dependency_graph')
READ_ONLY=('list','authorize_install_queue','analyze','preflight','order_list','file_audit','plugin_order','dependency_graph')
STATES=('pending','uncertain','confirmed','reported_failure','cancelled','expired','reset')
ARTIFACTS=('request.json','claimed.json','response.json','claim.lock')
LIMIT=16384


def receipt(folder):
    try:
        data,_=read_record(folder/'operation.json',32768)
    except FileNotFoundError:
        return None
    if data.get('version')!=1 or data.get('state') not in STATES:
        raise ValueError('Invalid operation journal')
    q=data.get('request')
    if not isinstance(q,dict) or 'token' in q:
        raise ValueError('Invalid operation journal')
    if q:
        if (q.get('protocol')!=1 or q.get('manager')!=folder.name or
            not isinstance(q.get('id'),str) or not ID.fullmatch(q['id']) or q.get('op') not in OPS or
            type(q.get('expires')) not in (int,float) or not math.isfinite(q['expires'])):
            raise ValueError('Invalid operation journal')
        if q['op']=='remove_batch_v2' and folder.name!='vortex':raise ValueError('Invalid removal revision')
        if q['op']!='list' and not isinstance(q.get('context'),dict):
            raise ValueError('Invalid operation context')
    elif data['state']!='reset':
        raise ValueError('Missing operation')
    if 'install_result' in data:
        from .manager_ordering import digest_ok
        result=data['install_result']
        if (data['state']!='confirmed' or q.get('op') not in INSTALL_OPS or not isinstance(result,dict)
                or set(result)!={'installed_id','inventory','enabled'} or not isinstance(result['installed_id'],str)
                or not 1<=len(result['installed_id'])<=4096 or not all(digest_ok(result[k]) for k in ('inventory','enabled'))):
            raise ValueError('Invalid installation receipt')
    return data


def write_receipt(folder,q,state,*,install_result=None):
    if state not in STATES:raise ValueError('Invalid operation state')
    saved={k:v for k,v in q.items() if k!='token'}
    path=folder/'operation.json'
    if os.path.lexists(path):safe_info(path,'file')
    data={'version':1,'state':state,'request':saved,'updated':time.time()}
    if install_result is not None:
        if state!='confirmed' or q['op'] not in INSTALL_OPS:raise ValueError('Invalid installation result')
        data['install_result']=install_result
    atomic_json(path,data)


def artifacts(folder,*,ignore_lock=False):
    found=[]
    for name in ARTIFACTS:
        if ignore_lock and name=='claim.lock':continue
        path=folder/name
        try:safe_info(path,'directory' if name=='claim.lock' else 'file')
        except FileNotFoundError:continue
        found.append(name)
    return tuple(found)


def outstanding(folder,*,ignore_lock=False):
    data=receipt(folder)
    return bool(artifacts(folder,ignore_lock=ignore_lock) or
                data and data['state'] in ('pending','uncertain'))


def binding_token(folder):
    data,_=read_record(folder/'binding.json',4096)
    token=data.get('token')
    if not isinstance(token,str) or not TOKEN.fullmatch(token):raise ValueError('Invalid binding')
    return token


def matching_token(value, expected):
    return isinstance(value,str) and TOKEN.fullmatch(value) is not None and secrets.compare_digest(value,expected)


def connected_pulse(folder):
    """One validated heartbeat snapshot, also used for recovery capability."""
    token=binding_token(folder)
    pulse,_=read_record(folder/'presence.json',4096)
    if (type(pulse.get('protocol')) is not int or pulse['protocol']!=1
            or pulse.get('manager')!=folder.name or pulse.get('connected') is not True
            or type(pulse.get('timestamp')) not in (int,float)
            or not -2<=time.time()-pulse['timestamp']<=8
            or not matching_token(pulse.get('token'),token)):
        return None
    return pulse


def recoverable_request(folder,*,ignore_lock=False):
    data=receipt(folder)
    found=artifacts(folder,ignore_lock=ignore_lock)
    if not data or data['state'] not in ('pending','uncertain') or found not in (('response.json',),('claimed.json','response.json')):
        raise ValueError('No isolated response to recover')
    q=dict(data['request'],token=binding_token(folder))
    if 'claimed.json' in found:
        claimed,_=read_record(folder/'claimed.json',LIMIT)
        if claimed!=q:raise ValueError('Claim does not match the saved command')
    response,_=read_record(folder/'response.json',4*1024**2)
    if (response.get('id')!=q['id'] or not matching_token(response.get('token'),q['token'])
            or type(response.get('ok')) is not bool):
        raise ValueError('Unconfirmed response identity')
    return q


def index_warning_count(folder,q):
    if q.get('manager')!='mo2' or q.get('op')!='remove_batch' or q.get('acknowledge_index_warning') is not True:return 0
    ids=q.get('mod_ids')
    if not isinstance(ids,list) or not 1<=len(ids)<=500 or not ID.fullmatch(q.get('id','')):
        raise ValueError('Invalid warning journal binding')
    try:
        safe_info(folder/'executed','directory')
        marker,_=read_record(folder/'executed'/(q['id']+'.json'),4096)
    except FileNotFoundError:return 0
    count=marker.get('index_warning_count',0)
    if (set(marker)-{'op','started','index_warning_count'} or marker.get('op')!=q['op']
            or type(marker.get('started')) not in (int,float) or not 0<marker['started']<float('inf')
            or type(count) is not int or not 0<=count<=len(ids)):raise ValueError('Invalid warning journal')
    return count


def diagnostic(folder):
    """Only whitelisted fields. Never include a token, raw payload or inventory."""
    result={'state':'idle','op':None,'id':None,'profile':None,'game':None,'artifacts':(), 'can_recover':False}
    try:
        data=receipt(folder)
        found=artifacts(folder)
        result['artifacts']=found
        if data:
            q=data['request']
            context=q.get('context') or {}
            result.update(state=data['state'],op=q.get('op'),id=q.get('id'),
                          profile=str(context.get('profile_name',context.get('profile','')))[:120],
                          game=str(context.get('game',''))[:100])
            result['index_warning_count']=index_warning_count(folder,q)
        if found:
            if 'claim.lock' in found or 'claimed.json' in found:result['state']='claimed'
            elif 'request.json' in found:result['state']='queued'
            elif 'response.json' in found:
                result['state']='response'
            if 'response.json' in found:
                try:
                    recoverable_request(folder)
                    result['can_recover']=True
                except (OSError,ValueError,TypeError,KeyError,RuntimeError):pass
        return result
    except (OSError,ValueError,TypeError,KeyError,RuntimeError):
        return {**result,'state':'invalid','can_recover':False}
