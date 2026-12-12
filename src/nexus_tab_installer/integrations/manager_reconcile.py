"""Read-only reconciliation of interrupted native operations.

A matching current state is evidence, never attribution or a new Undo action.
Private case records are kept locally; exports contain only enumerated results.
"""
import math
import os
import time
from pathlib import Path
from copy import deepcopy
from . import bridge_recovery as recovery
from .manager_ordering import inventory_digest, removal_digest, enabled_ids_digest, rule_digest, scope_digest, value_digest, digest_ok
from nexus_tab_installer.core.settings_transfer import write_new
from nexus_tab_installer.core.session_undo import atomic_json

TOGGLES=('enable','disable','replay_enable','replay_disable')
ORDERS=('order_move','replay_order')
RULES=('rule_change','replay_rule')
MUTATIONS=TOGGLES+ORDERS+RULES+('enable_batch','disable_batch',*recovery.REMOVE_BATCH_OPS,'remove','install','install_checked','install_checked_v2','install_checked_v3','install_checked_v4','deploy')
STATES=('pending','uncertain','reported_failure')
RESULTS=('before','expected','different','unknown','wrong_context','read_failed')
FIELDS=('protocol','manager','id','op','expires','context','mod','mod_ids','name','version','expected',
        'other','range_move','range_version','reverse_other','source_priority','target_priority','stamp','result_stamp','before_inventory','result_inventory','before_enabled',
        'relation','rule_action','before_rules','result_rules','inventory','scope','blocked','profile_count','affected_count','acknowledge_index_warning')
MAX_CASES=200
LIMIT=32768


def clean_request(q,manager):
    if (not isinstance(q,dict) or q.get('protocol')!=1 or q.get('manager')!=manager or
            not isinstance(q.get('id'),str) or not recovery.ID.fullmatch(q['id']) or q.get('op') not in MUTATIONS or
            type(q.get('expires')) not in (int,float) or not math.isfinite(q['expires'])):
        raise ValueError('Invalid interrupted operation')
    context=q.get('context')
    if (not isinstance(context,dict) or not {'game','profile','instance'}<=set(context) or
        set(context)-{'game','profile','instance','profile_name'} or
        any(not isinstance(v,str) or len(v)>4096 or (k!='profile_name' and not v) for k,v in context.items())):
        raise ValueError('Invalid interrupted context')
    clean={k:deepcopy(q[k]) for k in FIELDS if k in q}
    for k in ('mod','name','version','other','reverse_other','relation','rule_action'):
        if k in clean and (not isinstance(clean[k],str) or len(clean[k])>4096):raise ValueError('Invalid interrupted identity')
    for k in ('stamp','result_stamp','before_inventory','result_inventory','before_enabled','before_rules','result_rules','inventory','scope','blocked'):
        if k in clean and not digest_ok(clean[k]):raise ValueError('Invalid interrupted digest')
    for k in ('source_priority','target_priority','profile_count','affected_count'):
        if k in clean and (type(clean[k]) is not int or not 0<=clean[k]<=1000000):raise ValueError('Invalid interrupted count')
    if 'range_version' in clean and (type(clean['range_version']) is not int or clean['range_version']!=1):raise ValueError('Invalid range version')
    if 'range_move' in clean and (clean['range_move'] is not True or not clean.get('reverse_other')):raise ValueError('Invalid range receipt')
    if clean['op']=='remove_batch_v2' and manager!='vortex':raise ValueError('Invalid removal revision')
    if clean['op'] in ('enable_batch','disable_batch',*recovery.REMOVE_BATCH_OPS):
        ids=clean.get('mod_ids')
        if (not isinstance(ids,list) or not 1<=len(ids)<=500 or any(not isinstance(i,str) or not i or len(i)>4096 for i in ids)
                or len(set(ids))!=len(ids) or not all(digest_ok(clean.get(k)) for k in ('before_inventory','result_inventory'))):
            raise ValueError('Invalid batch receipt')
    if 'acknowledge_index_warning' in clean and (clean['op']!='remove_batch' or manager!='mo2' or clean['acknowledge_index_warning'] is not True):
        raise ValueError('Invalid warning acknowledgement')
    if 'expected' in clean and type(clean['expected']) is not bool:raise ValueError('Invalid interrupted state')
    return clean


def _directory(folder,create=False):
    path=folder/'reconciliation'
    if create:path.mkdir(exist_ok=True)
    recovery.safe_info(path,'directory')
    return path


def _validate(case,manager):
    if (set(case)!={'version','request','state','artifacts','marker','captured','observation'} or
        type(case['version']) is not int or case['version']!=1 or case['state'] not in STATES or
        not isinstance(case['artifacts'],list) or any(a not in recovery.ARTIFACTS for a in case['artifacts']) or
        len(set(case['artifacts']))!=len(case['artifacts']) or case['marker'] not in ('present','absent','unknown') or
        type(case['captured']) not in (int,float) or not math.isfinite(case['captured']) or not 0<=case['captured']<=253402300799):
        raise ValueError('Invalid reconciliation case')
    if clean_request(case['request'],manager)!=case['request']:raise ValueError('Invalid private receipt')
    result=case['observation']
    if result is not None:
        if (not isinstance(result,dict) or set(result)!={'status','detail','coverage','observed'} or
            result['status'] not in RESULTS or result['detail'] not in DETAILS or
            result['coverage'] not in ('inventory','selected','rules','none') or
            type(result['observed']) not in (int,float) or not math.isfinite(result['observed']) or not 0<=result['observed']<=253402300799):
            raise ValueError('Invalid reconciliation observation')
    return case


def load(folder):
    try:pointer,_=recovery.read_record(folder/'reconciliation.json',4096)
    except FileNotFoundError:return None
    if set(pointer)!={'version','id'} or pointer['version']!=1 or not isinstance(pointer['id'],str) or not recovery.ID.fullmatch(pointer['id']):
        raise ValueError('Invalid reconciliation pointer')
    case,_=recovery.read_record(_directory(folder)/(pointer['id']+'.json'),LIMIT)
    if _validate(case,folder.name)['request']['id']!=pointer['id']:raise ValueError('Wrong reconciliation case')
    return case


def marker_status(folder,q):
    try:
        recovery.safe_info(folder/'executed','directory')
        data,_=recovery.read_record(folder/'executed'/(q['id']+'.json'),4096)
        return 'present' if data.get('op')==q['op'] and type(data.get('started')) in (int,float) and math.isfinite(data['started']) else 'unknown'
    except FileNotFoundError:return 'absent'
    except (OSError,ValueError,TypeError,RuntimeError):return 'unknown'


def capture(folder,saved,artifacts):
    """Called under the closed-manager claim lock before deleting protocol artifacts."""
    if not saved or saved['state'] not in STATES or saved['request'].get('op') not in MUTATIONS:return None
    q=clean_request(saved['request'],folder.name)
    prior=load(folder)
    if prior and prior['request']['id']==q['id']:
        if prior['request']!=q:raise ValueError('Reconciliation identity changed')
        return prior
    directory=_directory(folder,True)
    path=directory/(q['id']+'.json')
    try:
        case,_=recovery.read_record(path,LIMIT)
        _validate(case,folder.name)
        if case['request']!=q:raise ValueError('Reconciliation identity changed')
    except FileNotFoundError:
        with os.scandir(directory) as entries:
            if sum(1 for _,entry in zip(range(MAX_CASES),entries))>=MAX_CASES:
                raise ValueError('Reconciliation retention limit')
        case={'version':1,'request':q,'state':saved['state'],'artifacts':list(artifacts),
              'marker':marker_status(folder,q),'captured':time.time(),'observation':None}
        write_new(path,_validate(case,folder.name),LIMIT)
    pointer=folder/'reconciliation.json'
    if os.path.lexists(pointer):recovery.safe_info(pointer,'file')
    atomic_json(pointer,{'version':1,'id':q['id']})
    return case


DETAILS=('exact_before','exact_expected','selected_before','selected_expected','selected_missing',
         'selected_changed','inventory_changed','rule_before','rule_expected','rule_changed',
         'removal_absent','removal_present','unsupported','missing_receipt','profile_changed','read_failed','unchanged_request','install_inventory_same','install_inventory_changed','install_activation_changed',
         'deploy_pending','deploy_clear','deploy_flag_unknown','deploy_inventory_changed')


def result(status,detail,coverage='none'):
    return {'status':status,'detail':detail,'coverage':coverage,'observed':time.time()}


def removal_observation(case,snapshot):
    """A current same-context list, not proof of execution or filesystem state."""
    q=case['request']
    if (q['op'] not in recovery.REMOVE_BATCH_OPS or not snapshot or snapshot['manager']!=q['manager']
            or snapshot['context']!=q['context']):return None
    present={m['id'] for m in snapshot['mods']}
    return tuple((ident,ident in present) for ident in q['mod_ids'])


def compare(case,snapshot,ordering=None):
    q=case['request'];op=q['op']
    if not snapshot or snapshot['manager']!=q['manager'] or snapshot['context']!=q['context']:
        return result('wrong_context','profile_changed')
    mods=snapshot['mods']
    if op in recovery.REMOVE_BATCH_OPS:
        if not all(digest_ok(q.get(k)) for k in ('before_inventory','result_inventory')):
            return result('unknown','missing_receipt')
        if inventory_digest(mods)==q['before_inventory']:return result('before','exact_before','inventory')
        try:actual=removal_digest(mods,q['manager'])
        except ValueError:return result('unknown','missing_receipt')
        if actual==q['result_inventory']:return result('expected','exact_expected','inventory')
        return result('different','inventory_changed','inventory')
    if op in ('enable_batch','disable_batch'):
        if not all(digest_ok(q.get(k)) for k in ('before_inventory','result_inventory')):
            return result('unknown','missing_receipt')
        actual=inventory_digest(mods)
        if actual==q['before_inventory']:return result('before','exact_before','inventory')
        if actual==q['result_inventory']:return result('expected','exact_expected','inventory')
        return result('different','inventory_changed','inventory')
    if op in TOGGLES:
        if not q.get('mod') or not isinstance(q.get('name'),str) or not isinstance(q.get('version'),str):
            return result('unknown','missing_receipt')
        selected=next((m for m in mods if m['id']==q.get('mod')),None)
        if not selected:return result('different','selected_missing','selected')
        if selected['name']!=q.get('name') or selected['version']!=q.get('version'):
            return result('different','selected_changed','selected')
        if type(q.get('expected')) is not bool:return result('unknown','missing_receipt')
        desired=op in ('enable','replay_enable')
        if q['expected']==desired:return result('unknown','unchanged_request','selected')
        if all(digest_ok(q.get(k)) for k in ('before_inventory','result_inventory')):
            actual=inventory_digest(mods)
            if actual==q['before_inventory']:return result('before','exact_before','inventory')
            if actual==q['result_inventory']:return result('expected','exact_expected','inventory')
            return result('different','inventory_changed','inventory')
        return result('expected' if selected['enabled']==desired else 'before',
                      'selected_expected' if selected['enabled']==desired else 'selected_before','selected')
    if op=='remove':
        if not q.get('mod') or not isinstance(q.get('name'),str) or not isinstance(q.get('version'),str) or type(q.get('expected')) is not bool:
            return result('unknown','missing_receipt')
        selected=next((m for m in mods if m['id']==q.get('mod')),None)
        if selected is None:return result('expected','removal_absent','selected')
        if selected['name']==q.get('name') and selected['version']==q.get('version') and selected['enabled']==q.get('expected'):
            return result('before','removal_present','selected')
        return result('different','selected_changed','selected')
    if op in ORDERS:
        if not ordering or ordering.get('kind')!='mo2' or not all(digest_ok(q.get(k)) for k in ('stamp','before_inventory','result_inventory')):
            return result('unknown','missing_receipt')
        actual=inventory_digest(mods)
        if actual==q.get('before_inventory') and ordering['stamp']==q['stamp']:
            return result('before','exact_before','inventory')
        if actual==q.get('result_inventory') and ordering['stamp']!=q['stamp']:
            if op=='replay_order' and ordering['stamp']!=q.get('result_stamp'):
                return result('different','inventory_changed','inventory')
            return result('expected','exact_expected' if op=='replay_order' else 'selected_expected','inventory')
        return result('different','inventory_changed','inventory')
    if op in RULES:
        edit=(ordering or {}).get('editing')
        if not edit or not all(digest_ok(q.get(k)) for k in ('stamp','before_rules','result_rules','inventory','scope','blocked')):
            return result('unknown','missing_receipt')
        if (inventory_digest(mods)!=q.get('inventory') or scope_digest(edit)!=q.get('scope') or
                value_digest(sorted(edit['blocked']))!=q.get('blocked')):
            return result('different','rule_changed','rules')
        actual=rule_digest(edit['rules'])
        if actual==q.get('before_rules') and edit['stamp']==q.get('stamp'):
            return result('before','rule_before','rules')
        if (actual==q.get('result_rules') and edit['stamp']!=q.get('stamp') and
                (op!='replay_rule' or edit['stamp']==q.get('result_stamp'))):
            # Deployment may have happened later; a matching rule is not proof of deployment.
            return result('expected','rule_expected','rules')
        return result('different','rule_changed','rules')
    if op in ('install','install_checked','install_checked_v2','install_checked_v3','install_checked_v4'):
        if op in ('install_checked_v3','install_checked_v4') and digest_ok(q.get('before_enabled')) and enabled_ids_digest(mods)!=q['before_enabled']:
            return result('unknown','install_activation_changed','inventory')
        if not digest_ok(q.get('before_inventory')):return result('unknown','missing_receipt')
        same=inventory_digest(mods)==q['before_inventory']
        return result('unknown','install_inventory_same' if same else 'install_inventory_changed','inventory')
    if op=='deploy' and q['manager']=='vortex':
        if digest_ok(q.get('before_inventory')) and inventory_digest(mods)!=q['before_inventory']:
            return result('unknown','deploy_inventory_changed','inventory')
        flag=(ordering or {}).get('deployment_pending')
        if type(flag) is not bool:return result('unknown','deploy_flag_unknown')
        return result('unknown','deploy_pending' if flag else 'deploy_clear','rules')
    return result('unknown','unsupported')


def save_observation(folder,case,observation):
    current=load(folder)
    if current!=case:raise ValueError('Reconciliation case changed')
    updated={**case,'observation':observation}
    _validate(updated,folder.name)
    path=_directory(folder)/(case['request']['id']+'.json')
    recovery.safe_info(path,'file')
    atomic_json(path,updated)
    return updated


def public_report(case):
    """No paths, names, IDs, hashes, tokens or arbitrary manager strings."""
    q=case['request']
    _validate(case,q['manager'])
    if q['manager'] not in ('mo2','vortex'):raise ValueError('Invalid manager')
    observed=case['observation']
    return {'format':'nexus-tab-manager-diagnostic-v1','manager':q['manager'],'operation':q['op'],
            'journal_state':case['state'],'protocol_artifacts':case['artifacts'],'execution_marker':case['marker'],
            'comparison':None if observed is None else {k:observed[k] for k in ('status','detail','coverage')},
            'execution_proven':False,'automatic_replay':False,'history_reconstructed':False}


def export_report(path,case):
    return write_new(Path(path).absolute(),public_report(case),8192)


def archive_cases(folder):
    """Bounded read-only view. Invalid files are counted, not opened by the UI."""
    rows=[];partial=False
    try:
        directory=_directory(folder)
        with os.scandir(directory) as entries:
            for index,entry in enumerate(entries):
                if index>=MAX_CASES:
                    partial=True;break
                name=entry.name
                if not name.endswith('.json') or not recovery.ID.fullmatch(name[:-5]):
                    partial=True;continue
                try:
                    case=load_case(folder,name[:-5])
                    rows.append(case)
                except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
                    partial=True
    except FileNotFoundError:pass
    except (OSError,ValueError):partial=True
    rows.sort(key=lambda c:(-c['captured'],c['request']['id']))
    return tuple(rows),partial


def load_case(folder,ident):
    if not isinstance(ident,str) or not recovery.ID.fullmatch(ident):raise ValueError('Invalid case ID')
    case,_=recovery.read_record(_directory(folder)/(ident+'.json'),LIMIT)
    if _validate(case,folder.name)['request']['id']!=ident:raise ValueError('Wrong reconciliation case')
    return case
