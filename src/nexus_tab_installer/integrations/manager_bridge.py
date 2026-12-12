"""One-command local manager bridge. No remote listener or arbitrary commands.

Generated plugin bundles are bound to this portable copy. A user must install
them in the manager and explicitly activate its tool for the current manager session.
"""
import json
import os
import secrets
import time
from pathlib import Path
from nexus_tab_installer.core.session_undo import atomic_json, Action
from copy import deepcopy
from nexus_tab_installer.integrations.manager_ordering import validate_ordering,move_plan,inventory_digest,removal_digest,enabled_ids_digest,digest_ok,rule_plan,validate_rule_result
from nexus_tab_installer.integrations import bridge_recovery as recovery
from nexus_tab_installer.integrations import manager_reconcile as reconciliation, native_file_audit, plugin_order, dependency_graph

MANAGERS = ('mo2','vortex')
OPS = recovery.OPS
REMOVE_BATCH_OPS = recovery.REMOVE_BATCH_OPS
TOGGLE_OPS = ('enable','disable','replay_enable','replay_disable')
TTL = 120
MAX_REPLY = 4*1024*1024
FAILURE_REASONS = frozenset(('manager_cancelled','manager_profile_changed','manager_dependency','manager_dependency_unknown','manager_queue_consent','manager_other_profile','manager_game_running','manager_activity_busy','manager_archive_changed','manager_expired','manager_error','manager_partial','manager_duplicate','manager_master_changed','manager_rule_cycle','manager_rule_changed'))
TEMPLATE_ROOT = Path(__file__).resolve().parents[3] / "manager_plugins"

def validate_profile_catalog(report,context):
    from nexus_tab_installer.core.game_profiles import valid_game,valid_vortex_profile
    if (not isinstance(report,dict) or set(report)!={'version','profiles'}
            or type(report['version']) is not int or report['version']!=1
            or context.get('instance')!='Vortex'):
        raise ValueError('Invalid Vortex profile catalog')
    rows=report['profiles']
    if not isinstance(rows,list) or not 1<=len(rows)<=1000:
        raise ValueError('Invalid Vortex profile count')
    seen=set();clean=[]
    for row in rows:
        if (not isinstance(row,dict) or set(row)!={'id','game','name'} or
                not valid_vortex_profile(row['id']) or not valid_game(row['game']) or
                not valid_vortex_profile(row['name']) or row['id'] in seen):
            raise ValueError('Invalid Vortex profile row')
        seen.add(row['id']);clean.append(dict(row))
    current=next((row for row in clean if row['id']==context.get('profile')),None)
    if current is None or current['game']!=context.get('game') or current['name']!=context.get('profile_name'):
        raise ValueError('Active Vortex profile does not match catalog')
    return sorted(clean,key=lambda row:(row['game'],row['name'].casefold(),row['id']))


def validate_analysis(report,q,mods):
    if not isinstance(report,dict) or report.get('selected')!=q['mod'] or type(report.get('partial')) is not bool or type(report.get('scanned')) is not int or not 0<=report['scanned']<=100000:
        raise ValueError('Invalid conflict report')
    known={m['id']:m for m in mods}
    selected=known.get(q['mod'])
    if not selected or selected['enabled']!=q['expected'] or selected['name']!=q['name'] or selected['version']!=q['version']:
        raise ValueError('Selected mod changed')
    overlaps=report.get('overlaps')
    deps=report.get('dependents')
    if not isinstance(overlaps,list) or len(overlaps)>100 or not isinstance(deps,list) or len(deps)>100 or any(not isinstance(d,str) or len(d)>240 for d in deps):
        raise ValueError('Invalid conflict report')
    seen=set()
    clean=[]
    for row in overlaps:
        if not isinstance(row,dict) or not isinstance(row.get('id'),str):
            raise ValueError('Invalid overlap')
        ident=row['id']; count=row.get('count'); samples=row.get('samples')
        if ident not in known or ident==q['mod'] or ident in seen or not known[ident]['enabled'] or type(count) is not int or not 1<=count<=report['scanned'] or not isinstance(samples,list) or len(samples)>min(5,count):
            raise ValueError('Invalid overlap')
        if any(not isinstance(p,str) or len(p)>300 or not p or ':' in p or chr(92) in p or any(c in ('','..','.') for c in p.split('/')) or any(ord(c)<32 for c in p) for p in samples):
            raise ValueError('Invalid relative file name')
        seen.add(ident)
        item={'name':known[ident]['name'],'count':count,'samples':samples}
        if 'relation' in row:
            if q['manager']!='vortex' or row['relation'] not in ('selected_before','selected_after','contradictory','unknown'):
                raise ValueError('Invalid ordering relation')
            item['relation']=row['relation']
        if 'file_overrides' in row:
            if q['manager']!='vortex' or type(row['file_overrides']) is not bool:
                raise ValueError('Invalid file override flag')
            item['file_overrides']=row['file_overrides']
        if 'resolved' in row:
            resolved=row['resolved']
            if q['manager']!='mo2' or not isinstance(resolved,list) or len(resolved)>len(samples):
                raise ValueError('Invalid file resolution')
            result=[]
            used=set()
            for entry in resolved:
                if not isinstance(entry,dict) or not isinstance(entry.get('path'),str) or entry['path'] not in samples or entry['path'] in used or 'id' not in entry:
                    raise ValueError('Invalid resolved sample')
                winner=entry['id']
                if winner is not None and (not isinstance(winner,str) or winner not in known or not known[winner]['enabled']):
                    raise ValueError('Invalid resolved provider')
                used.add(entry['path'])
                result.append({'path':entry['path'],'provider':known[winner]['name'] if winner is not None else None})
            item['resolved']=result
        clean.append(item)
    result={'manager':q['manager'],'context':q['context'],'selected':selected['name'],'id':q['mod'],'partial':report['partial'],'scanned':report['scanned'],'overlaps':clean,'dependents':deps}
    if 'deployment_pending' in report:
        if q['manager']!='vortex' or type(report['deployment_pending']) is not bool:
            raise ValueError('Invalid deployment status')
        result['deployment_pending']=report['deployment_pending']
    if 'plugins' in report:
        plugins=report['plugins']
        if q['manager']!='mo2' or not isinstance(plugins,list) or len(plugins)>500 or any(not isinstance(p,dict) or not isinstance(p.get('name'),str) or not 0<len(p['name'])<=240 or type(p.get('priority')) is not int or not -1<=p['priority']<=1000000 or type(p.get('active')) is not bool for p in plugins):
            raise ValueError('Invalid plugin order')
        result['plugins']=[{'name':p['name'],'priority':p['priority'],'active':p['active']} for p in plugins]
        for original,clean_plugin in zip(plugins,result['plugins']):
            if 'load_order' in original:
                value=original['load_order']
                if type(value) is not int or not -1<=value<=1000000:
                    raise ValueError('Invalid plugin load order')
                clean_plugin['load_order']=value
    return result

def valid_candidate(p):
    return isinstance(p,str) and 0<len(p)<=300 and ':' not in p and chr(92) not in p and not any(ord(c)<32 for c in p) and all(c not in ('','..','.') for c in p.split('/'))


def validate_preflight(report,q,mods):
    if not isinstance(report,dict) or report.get('selected')!=q['archive'] or report.get('dependents')!=[]:
        raise ValueError('Invalid preflight report')
    if type(report.get('partial')) is not bool or type(report.get('scanned')) is not int or not 0<=report['scanned']<=100000:
        raise ValueError('Invalid preflight bounds')
    known={m['id']:m for m in mods if m['enabled']}
    candidates={p.lower() for p in q['candidates']}
    matched=report.get('matched_paths')
    if not isinstance(matched,list) or len(matched)>len(candidates) or any(not valid_candidate(p) or p.lower() not in candidates for p in matched):
        raise ValueError('Invalid matched paths')
    matched_keys={p.lower() for p in matched}
    if len(matched_keys)!=len(matched):
        raise ValueError('Duplicate matched paths')
    rows=report.get('overlaps')
    if not isinstance(rows,list) or len(rows)>100:
        raise ValueError('Invalid preflight rows')
    seen=set(); overlaps=[]
    for row in rows:
        if not isinstance(row,dict) or not isinstance(row.get('id'),str) or row['id'] not in known or row['id'] in seen:
            raise ValueError('Invalid preflight mod')
        count=row.get('count'); samples=row.get('samples')
        if type(count) is not int or not 1<=count<=min(len(matched_keys),report['scanned']) or not isinstance(samples,list) or len(samples)>min(count,5) or any(not valid_candidate(p) or p.lower() not in matched_keys for p in samples):
            raise ValueError('Invalid preflight match')
        seen.add(row['id'])
        overlaps.append({'name':known[row['id']]['name'],'count':count,'samples':samples})
    if len(matched_keys)>sum(r['count'] for r in overlaps):
        raise ValueError('Inconsistent matched paths')
    # Optional v0.1.3 evidence. Do not infer a provider from overlap counts.
    provider_rows=report.get('providers',[])
    if not isinstance(provider_rows,list) or len(provider_rows)>100:
        raise ValueError('Invalid provider report')
    counts={row['id']:row['count'] for row in rows}
    samples_by_id={row['id']:{p.lower() for p in row['samples']} for row in rows}
    usage={};provider_keys=set();providers=[]
    for row in provider_rows:
        if not isinstance(row,dict) or not valid_candidate(row.get('path')):
            raise ValueError('Invalid provider path')
        key=row['path'].lower()
        ids=row.get('ids');truncated=row.get('truncated');winner=row.get('winner')
        allowed={'path','ids','truncated','winner'} if q['manager']=='mo2' else {'path','ids','truncated'}
        if (set(row)-allowed or key not in matched_keys or key in provider_keys or type(truncated) is not bool
                or not isinstance(ids,list) or not 1<=len(ids)<=8
                or any(not isinstance(ident,str) or len(ident)>240 or ident not in counts for ident in ids)
                or len(set(ids))!=len(ids) or (winner is not None and (not isinstance(winner,str) or winner not in ids))):
            raise ValueError('Invalid provider row')
        if not truncated and any(key in samples and ident not in ids for ident,samples in samples_by_id.items()):
            raise ValueError('Inconsistent provider evidence')
        for ident in ids:
            usage[ident]=usage.get(ident,0)+1
            if usage[ident]>counts[ident]:raise ValueError('Invalid provider count')
        provider_keys.add(key)
        providers.append({'path':next(p for p in q['candidates'] if p.lower()==key),
                          'sources':[known[ident]['name'] for ident in ids],
                          'truncated':truncated,'current':known[winner]['name'] if winner is not None else None})
    deployment=report.get('deployment_pending')
    if 'deployment_pending' in report and (q['manager']!='vortex' or type(deployment) is not bool):
        raise ValueError('Invalid deployment status')
    states=report.get('master_states',{})
    requested=set(q.get('masters',[]))
    if not isinstance(states,dict) or not set(states)<=requested or any(v not in ('active','inactive','missing','unknown') for v in states.values()) or (q['manager']=='vortex' and any(v=='missing' for v in states.values())):
        raise ValueError('Invalid master states')
    guard=report.get('guard_version',0)
    if type(guard) is not int or guard not in (0,1):raise ValueError('Invalid guard version')
    if guard==1 and set(states)!=requested:raise ValueError('Incomplete master guard report')
    return {'scanned':report['scanned'],'partial':report['partial'],'overlaps':overlaps,'checked':len(candidates),
            'matched':len(matched_keys),'matched_paths':[p for p in q['candidates'] if p.lower() in matched_keys],
            'master_states':{n:states.get(n,'unknown') for n in requested},'reported_masters':sorted(states),
            'guard_version':guard,'archive':q['archive'],'size':q['size'],'modified_ms':q['modified_ms'],
            'providers':providers,'deployment_pending':deployment,'provider_report':'providers' in report}

class ManagerBridge:
    def __init__(self,data,templates=TEMPLATE_ROOT):
        self.root=Path(data).resolve()/'manager-bridge'
        self.library=Path(data).resolve()/'sessions'
        self.templates=Path(templates)
        self.pending=None
        self.comparison=None
        self.snapshot=None
        self.last_reason=None
        self.last_install=None
        self.last_index_warnings=0
        self.last_toggle_id=None
        self.analysis=None
        self.file_audit=None
        self.plugin_order=None
        self.dependencies=None
        self.ordering=None
        self.last_order=None
        # The owning workspace may restrict writes to its bound profile.
        # Apply this also to deferred history actions, which bypass UI handlers.
        self.context_guard=None

    def folder(self,manager):
        if manager not in MANAGERS:
            raise ValueError('Unknown manager')
        folder=self.root/manager
        if folder.resolve()!=folder:
            raise ValueError('Unsafe bridge directory')
        return folder

    def connection_status(self,manager):
        """An authenticated, fresh heartbeat from a session explicitly connected by the user."""
        try:
            return recovery.connected_pulse(self.folder(manager)) is not None
        except (OSError,ValueError,TypeError,OverflowError,RuntimeError):
            return False

    def removal_supported(self,manager):
        """Require a fresh, bound capability for Vortex guarded removal."""
        try:
            pulse=recovery.connected_pulse(self.folder(manager))
            return bool(pulse and (manager=='mo2' or
                        (type(pulse.get('remove_batch_revision')) is int and pulse['remove_batch_revision']==2)))
        except (OSError,ValueError,TypeError,OverflowError,RuntimeError):
            return False

    def busy(self):
        try:
            return self.pending is not None or any(self._outstanding(m) for m in MANAGERS)
        except (OSError,ValueError,TypeError,RuntimeError):
            return True

    def _outstanding(self,manager):
        return recovery.outstanding(self.folder(manager))

    def recovery_diagnostic(self,manager):
        try:
            result=recovery.diagnostic(self.folder(manager))
            try:pulse=recovery.connected_pulse(self.folder(manager))
            except (OSError,ValueError,TypeError,OverflowError,RuntimeError):pulse=None
            result['connected']=pulse is not None
            result['protected']=bool(pulse and type(pulse.get('recovery')) is int and pulse['recovery']==1)
            return result
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):
            return {'state':'invalid','op':None,'id':None,'profile':None,'game':None,'artifacts':(),
                    'can_recover':False,'connected':False,'protected':False}

    def reconciliation_case(self,manager):
        return reconciliation.load(self.folder(manager))

    def begin_comparison(self,manager):
        if self.busy() or not self.connection_status(manager):
            raise ValueError('Connect manager and settle pending requests')
        folder=self.folder(manager)
        saved=recovery.receipt(folder)
        if saved and saved['state']=='reported_failure' and saved['request'].get('op') in reconciliation.MUTATIONS:
            lock=folder/'claim.lock'
            lock.mkdir()
            try:
                if recovery.outstanding(folder,ignore_lock=True) or recovery.receipt(folder)!=saved:raise ValueError('Operation changed')
                reconciliation.capture(folder,saved,())
            finally:lock.rmdir()
        case=self.reconciliation_case(manager)
        if not case:raise ValueError('No saved case')
        q=self.request(manager,'list')
        self.comparison={'case':case,'id':q['id'],'stage':'list'}
        return q

    def advance_comparison(self,q,ok):
        pending=self.comparison
        if not pending or q['id']!=pending['id']:return None
        self.comparison=None
        case=pending['case'];original=case['request'];manager=original['manager']
        if q['manager']!=manager or self.reconciliation_case(manager)!=case:
            raise ValueError('Reconciliation case changed')
        if not ok:
            observation=reconciliation.result('read_failed','read_failed')
        elif (pending['stage']=='list' and self.snapshot and self.snapshot['context']==original['context']
              and (original['op'] in reconciliation.ORDERS+reconciliation.RULES or
                   original['op']=='deploy' and manager=='vortex')):
            next_q=self.request(manager,'order_list')
            self.comparison={'case':case,'id':next_q['id'],'stage':'ordering'}
            return 'waiting'
        else:
            observation=reconciliation.compare(case,self.snapshot,self.ordering if pending['stage']=='ordering' else None)
        folder=self.folder(manager)
        lock=folder/'claim.lock'
        lock.mkdir()
        try:
            # Do not publish an observation over a newly captured case.
            reconciliation.save_observation(folder,case,observation)
        finally:lock.rmdir()
        return 'done'

    def export_comparison(self,manager,path):
        case=self.reconciliation_case(manager)
        if not case:raise ValueError('No saved case')
        return reconciliation.export_report(path,case)

    def _settle(self,q,state,*,install_result=None):
        folder=self.folder(q['manager'])
        saved=recovery.receipt(folder)
        if (not saved or saved['request']!={k:v for k,v in q.items() if k!='token'} or
                saved['state'] not in ('pending','uncertain')):
            raise ValueError('Operation journal changed')
        recovery.write_receipt(folder,q,state,install_result=install_result)

    def recover_response(self,manager):
        """Explicitly validate a saved reply, never reissue its command or create Undo."""
        if self.pending is not None:
            raise ValueError('A current operation is pending')
        folder=self.folder(manager)
        lock=folder/'claim.lock'
        lock.mkdir()
        try:
            q=recovery.recoverable_request(folder,ignore_lock=True)
            claimed=folder/'claimed.json'
            has_claim=os.path.lexists(claimed)
            if has_claim:
                self._require_closed(manager)
            self.pending=q
            result=self.poll()
            if result is None:raise ValueError('Saved response not confirmed')
            if has_claim:
                recovery.safe_info(claimed,'file')
                claimed.unlink()
            return result[1]
        except Exception:
            if self.pending is not None:
                try:self._settle(self.pending,'uncertain')
                except (OSError,ValueError,TypeError,KeyError):pass
            self.pending=None
            raise
        finally:
            lock.rmdir()
            self.snapshot=None
            self.analysis=None
            self.file_audit=None
            self.plugin_order=None
            self.dependencies=None
            self.ordering=None
            self.last_order=None
            self.last_toggle_id=None

    def prepare(self,manager,language='en'):
        if self.busy():
            raise ValueError('A request is pending')
        folder=self.folder(manager)
        from nexus_tab_installer.integrations.manager_plugin_install import plugin_bytes, _regular
        import tempfile
        binding=folder/'binding.json'
        if not _regular(folder):
            raise ValueError('Unsafe bridge directory')
        folder.mkdir(parents=True,exist_ok=True)
        if os.path.lexists(binding):
            token=recovery.binding_token(folder)
        else:
            token=secrets.token_hex(32)
        package=folder/'plugin'/'NexusTabBridge'
        if not _regular(package):
            raise ValueError('Unsafe plugin directory')
        names=('__init__.py',) if manager=='mo2' else ('index.js','info.json')
        contents={name:plugin_bytes(self.templates/manager/name) for name in names}
        # Reject unsafe destinations before replacing any existing file.
        for name in (*names,'connection.json'):
            target=package/name
            if os.path.lexists(target):plugin_bytes(target)
        package.mkdir(parents=True,exist_ok=True)
        if not os.path.lexists(binding):
            atomic_json(binding,{'token':token})
        for name,content in contents.items():
            temporary=None
            try:
                with tempfile.NamedTemporaryFile(dir=package,prefix='.plugin-',delete=False) as stream:
                    temporary=Path(stream.name)
                    stream.write(content);stream.flush();os.fsync(stream.fileno())
                os.replace(temporary,package/name)
            finally:
                if temporary is not None:temporary.unlink(missing_ok=True)
        atomic_json(package/'connection.json',{'folder':str(folder),'token':token,'manager':manager,'language':language if language in ('ru','uk','en') else 'en'})
        return package

    def toggle_action(self,q):
        """A confirmed toggle becomes a session command, not a local state edit."""
        if q['op'] not in ('enable','disable') or self.last_toggle_id!=q['id'] or q['expected']==(q['op']=='enable'):
            return None
        record=deepcopy({k:q[k] for k in ('manager','context','mod','name','version','expected')})
        old=record['expected']
        def submit(desired):
            return self.request(record['manager'],'replay_enable' if desired else 'replay_disable',recorded=record)
        return Action('manager_'+q['op'],lambda:submit(old),lambda:submit(not old),q['name'],deferred=True)

    def order_action(self,q):
        if q['op']!='order_move' or not self.last_order or self.last_order['id']!=q['id']:
            return None
        record=deepcopy(self.last_order['record'])
        def submit(redo):
            plan=deepcopy(record)
            if not redo:
                for a,b in (('source_priority','target_priority'),('stamp','result_stamp'),('before_inventory','result_inventory')):
                    plan[a],plan[b]=plan[b],plan[a]
            if not redo and plan.get('range_move'):
                plan['other'],plan['reverse_other']=plan['reverse_other'],plan['other']
            return self.request('mo2','replay_order',recorded=plan)
        return Action('manager_order_move',lambda:submit(False),lambda:submit(True),record['name'],deferred=True)

    def rule_action(self,q):
        if q['op']!='rule_change' or not self.last_order or self.last_order['id']!=q['id']:
            return None
        record=deepcopy(self.last_order['record'])
        def submit(redo):
            plan=deepcopy(record)
            if not redo:
                plan['rule_action']='remove' if plan['rule_action']=='add' else 'add'
                for a,b in (('stamp','result_stamp'),('before_rules','result_rules')):
                    plan[a],plan[b]=plan[b],plan[a]
            return self.request('vortex','replay_rule',recorded=plan)
        return Action('manager_rule_change',lambda:submit(False),lambda:submit(True),
                      record['name']+' '+record['relation'].upper()+' '+record['other_name'],deferred=True)

    def _queue_authorization(self,q,snap,manifest):
        """Fit an exact ordered prefix of the verified selection into one request."""
        from nexus_tab_installer.core.session_library import ArchiveIndex
        from nexus_tab_installer.integrations.vortex import game_id
        from nexus_tab_installer.downloads.archives import archive_identity
        if not isinstance(manifest,list) or not 1<=len(manifest)<=500:
            raise ValueError('Invalid group manifest')
        entries={a.path:a for a in ArchiveIndex(self.library).archives if a.install_identity}
        seen=set();identities=set();rows=[]
        for row in manifest:
            if not isinstance(row,(list,tuple)) or len(row)!=3:
                raise ValueError('Invalid group archive')
            source,ident,digest=row
            source=Path(source)
            if (source in seen or source not in entries or source.resolve()!=source or self.library not in source.parents
                    or source.suffix.casefold() not in ('.zip','.7z','.rar') or not digest_ok(digest)
                    or archive_identity(source)!=ident or ident[2]>8*1024**3):
                raise ValueError('Changed group archive')
            entry=entries[source]
            if entry.install_identity in identities:raise ValueError('Duplicate group archive')
            if entry.origin=='local' and digest!=entry.local_sha256:raise ValueError('Changed local archive')
            identities.add(entry.install_identity)
            game=game_id(entry.game) if q['manager']=='vortex' else entry.game
            if game.casefold()!=snap['context']['game'].casefold():
                raise ValueError('Archive game mismatch')
            relative=source.relative_to(self.library).as_posix()
            if len(relative.split('/'))!=2:raise ValueError('Unsafe archive')
            seen.add(source)
            modified=int(source.stat().st_mtime*1000)
            if archive_identity(source)!=ident:raise ValueError('Changed group archive')
            rows.append([relative,digest,ident[2],modified])
        q.update(name='0',before_inventory=inventory_digest(snap['mods']),before_enabled=enabled_ids_digest(snap['mods']),manifest=[])
        for row in rows:
            q['manifest'].append(row)
            q['name']=str(len(q['manifest']))
            if len(json.dumps(q,ensure_ascii=False).encode('utf-8'))>16384:
                q['manifest'].pop()
                break
        q['name']=str(len(q['manifest']))
        if not q['manifest']:raise ValueError('Group manifest exceeds request limit')

    def request(self,manager,op,mod_id=None,archive=None,*,recorded=None,verified_identity=None,candidates=None,masters=None,master_guard=None,archive_sha256=None,order=None,mod_ids=None,manifest=None,queue_id=None,before_publish=None,acknowledge_index_warning=False):
        if self.busy() or op not in OPS or (op=='install_checked_v3' and manager!='vortex'):
            raise ValueError('Invalid or overlapping request')
        if type(acknowledge_index_warning) is not bool or (acknowledge_index_warning and (manager!='mo2' or op!='remove_batch')):
            raise ValueError('Invalid warning acknowledgement')
        if op=='remove_batch_v2' and manager!='vortex':raise ValueError('Invalid removal revision')
        if manager=='vortex' and op in REMOVE_BATCH_OPS:op='remove_batch_v2'
        folder=self.folder(manager)
        token=recovery.binding_token(folder)
        q={'protocol':1,'manager':manager,'id':secrets.token_hex(16),'token':token,
           'op':op,'expires':time.time()+TTL}
        if acknowledge_index_warning:q['acknowledge_index_warning']=True
        if op=='replay_rule':
            if manager!='vortex' or not recorded or recorded.get('manager')!=manager or not self.connection_status(manager):
                raise ValueError('Connect the original manager before undo or redo')
            if not all(digest_ok(recorded.get(k)) for k in ('stamp','result_stamp','before_rules','result_rules','inventory','scope','blocked')):
                raise ValueError('Invalid rule receipt')
            q.update({k:deepcopy(recorded[k]) for k in ('context','mod','other','name','other_name','relation',
                'rule_action','stamp','result_stamp','before_rules','result_rules','inventory','scope','blocked','profile_count','affected_count')})
        elif op=='replay_order':
            if manager!='mo2' or not recorded or recorded.get('manager')!=manager or not self.connection_status(manager):
                raise ValueError('Connect the original manager before undo or redo')
            if not all(digest_ok(recorded.get(k)) for k in ('stamp','result_stamp','before_inventory','result_inventory')):
                raise ValueError('Invalid order receipt')
            q.update({k:deepcopy(recorded[k]) for k in ('context','mod','other','name','other_name','source_priority','target_priority','stamp','result_stamp','before_inventory','result_inventory')})
            if recorded.get('range_move') is True:
                q.update(range_move=True,reverse_other=recorded['reverse_other'])
        elif op in ('replay_enable','replay_disable'):
            if not recorded or recorded.get('manager')!=manager:
                raise ValueError('Missing recorded manager identity')
            if not self.connection_status(manager):
                raise ValueError('Connect the original manager before undo or redo')
            q.update(context=deepcopy(recorded['context']),mod=recorded['mod'],name=recorded['name'],
                     version=recorded['version'],expected=op=='replay_disable')
        elif op!='list':
            snap=self.snapshot
            if not snap or snap['manager']!=manager:
                raise ValueError('Refresh the active manager profile first')
            q['context']=snap['context']
            if op=='authorize_install_queue':
                self._queue_authorization(q,snap,manifest)
            elif op in ('install','install_checked','install_checked_v2','install_checked_v3','install_checked_v4','preflight'):
                from nexus_tab_installer.core.file_kinds import is_archive_name
                from nexus_tab_installer.core.session_library import ArchiveIndex
                from nexus_tab_installer.integrations.vortex import game_id
                source=Path(archive)
                if source.resolve()!=source or self.library not in source.parents or not source.is_file() or not is_archive_name(source.name) or source.suffix.casefold() not in ('.zip','.7z','.rar'):
                    raise ValueError('Only an existing library archive is allowed')
                matches=[a for a in ArchiveIndex(self.library).archives if a.path==source and a.install_identity]
                if len(matches)!=1:
                    raise ValueError('Unknown library archive identity')
                entry=matches[0]
                if entry.origin=='local' and (op=='install' or (op!='preflight' and archive_sha256!=entry.local_sha256)):
                    raise ValueError('Local archive requires exact checked install')
                expected_game=game_id(entry.game) if manager=='vortex' else entry.game
                if expected_game.casefold()!=snap['context']['game'].casefold():
                    raise ValueError('Archive belongs to a different game')
                info=source.stat()
                if verified_identity is not None and (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)!=verified_identity:
                    raise ValueError('Archive changed after verification')
                q.update(archive=source.relative_to(self.library).as_posix(),size=info.st_size,modified_ms=int(info.st_mtime*1000),game=expected_game,name=source.name)
                if op in ('install','install_checked','install_checked_v2','install_checked_v3','install_checked_v4'):q['before_inventory']=inventory_digest(snap['mods'])
                if op in ('install_checked_v3','install_checked_v4'):q['before_enabled']=enabled_ids_digest(snap['mods'])
                if op in ('install_checked','install_checked_v2','install_checked_v3','install_checked_v4'):
                    import re
                    from nexus_tab_installer.downloads.plugin_masters import valid_plugin_name
                    report=self.analysis
                    if (verified_identity is None or not isinstance(master_guard,dict) or len(master_guard)>100
                            or any(not valid_plugin_name(n) or v not in ('active','unknown') for n,v in master_guard.items())
                            or not isinstance(archive_sha256,str) or not re.fullmatch('[0-9a-f]{64}',archive_sha256)
                            or (master_guard and (not report or report.get('guard_version')!=1
                            or (report.get('archive'),report.get('size'),report.get('modified_ms'))!=(q['archive'],q['size'],q['modified_ms'])
                            or any(n not in report.get('reported_masters',[]) or report['master_states'].get(n)!=v for n,v in master_guard.items())))):
                        raise ValueError('Missing or changed preflight guard')
                    q.update(master_guard=dict(master_guard),archive_sha256=archive_sha256)
                    if op=='install_checked_v4':
                        if not isinstance(queue_id,str) or not recovery.ID.fullmatch(queue_id) or master_guard:
                            raise ValueError('Missing group consent')
                        q['queue_id']=queue_id
                if op=='preflight':
                    if verified_identity is None or not isinstance(candidates,list) or not 1<=len(candidates)<=500 or any(not valid_candidate(p) for p in candidates) or len({p.lower() for p in candidates})!=len(candidates):
                        raise ValueError('Invalid archive candidates')
                    q['candidates']=candidates[:]
                    if masters:
                        from nexus_tab_installer.downloads.plugin_masters import valid_plugin_name
                        if not isinstance(masters,list) or len(masters)>100 or any(not valid_plugin_name(n) for n in masters) or len({n.lower() for n in masters})!=len(masters):
                            raise ValueError('Invalid master names')
                        q['masters']=masters[:]
            elif op in ('plugin_order','dependency_graph'):
                if op=='dependency_graph' and manager!='vortex':raise ValueError('Unsupported dependency source')
                q['name']=snap['context'].get('profile_name',snap['context']['profile'])
                q['before_inventory']=inventory_digest(snap['mods'])
            elif op=='order_list':
                q['name']=snap['context'].get('profile_name',snap['context']['profile'])
            elif op=='order_move':
                if manager!='mo2' or not isinstance(order,dict):
                    raise ValueError('Order plan unavailable')
                fresh=move_plan(snap,self.ordering,mod_id,order.get('target_priority',0)-order.get('source_priority',0))
                if fresh!=order:raise ValueError('Order plan changed')
                q.update(deepcopy(fresh))
            elif op=='rule_change':
                if manager!='vortex' or not isinstance(order,dict):
                    raise ValueError('Rule plan unavailable')
                fresh=rule_plan(snap,self.ordering,mod_id,order.get('other'),order.get('relation'),order.get('rule_action'))
                if fresh!=order:raise ValueError('Rule plan changed')
                q.update(deepcopy(fresh))
            elif op in ('enable_batch','disable_batch',*REMOVE_BATCH_OPS):
                if (not isinstance(mod_ids,list) or not 1<=len(mod_ids)<=500
                        or any(not isinstance(i,str) or not i or len(i)>4096 for i in mod_ids)
                        or len(set(mod_ids))!=len(mod_ids)):
                    raise ValueError('Invalid batch selection')
                selected=set(mod_ids)
                desired=op=='enable_batch'
                known={m['id'] for m in snap['mods'] if (not m['enabled'] if op in REMOVE_BATCH_OPS else m['enabled']!=desired)}
                if not selected<=known:raise ValueError('Batch selection changed')
                if op in REMOVE_BATCH_OPS:
                    if not self.removal_supported(manager):raise ValueError('Connect supported manager before removal')
                    removal_digest(snap['mods'],manager)
                    result_digest=removal_digest([m for m in snap['mods'] if m['id'] not in selected],manager)
                else:result_digest=inventory_digest([dict(m,enabled=desired) if m['id'] in selected else m for m in snap['mods']])
                q.update(mod_ids=sorted(selected),name=str(len(selected)),before_inventory=inventory_digest(snap['mods']),result_inventory=result_digest)
            elif op=='deploy':
                if manager!='vortex':
                    raise ValueError('Deployment is only supported by Vortex')
                q['name']=snap['context'].get('profile_name',snap['context']['profile'])
                q['before_inventory']=inventory_digest(snap['mods'])
            else:
                matches=[m for m in snap['mods'] if m['id']==mod_id]
                if len(matches)!=1:
                    raise ValueError('Unknown mod')
                mod=matches[0]
                if op=='remove' and mod['enabled']:
                    raise ValueError('Disable the mod before removal')
                q.update(mod=mod['id'],expected=mod['enabled'],name=mod['name'],version=mod['version'])
                if op=='file_audit':q['before_inventory']=inventory_digest(snap['mods'])
                if op in ('enable','disable'):
                    q['before_inventory']=inventory_digest(snap['mods'])
                    q['result_inventory']=inventory_digest([dict(m,enabled=op=='enable') if m['id']==mod_id else m for m in snap['mods']])
        else:
            self.snapshot=None
        if op in (*reconciliation.MUTATIONS,'authorize_install_queue') and self.context_guard is not None:
            if not self.context_guard(manager,q.get('context')):
                raise ValueError('Active workspace does not match the manager profile')
        if manager=='mo2' and op in ('order_list','order_move','replay_order'):q['range_version']=1
        # Serialize publication against both plugin claimers and another publisher.
        # A crash between journal and request publication is intentionally uncertain.
        if len(json.dumps(q,ensure_ascii=False).encode('utf-8'))>16384:
            raise ValueError('Request exceeds bridge limit')
        lock=folder/'claim.lock'
        lock.mkdir()
        try:
            if recovery.outstanding(folder,ignore_lock=True):
                raise ValueError('An earlier operation requires recovery')
            if recovery.binding_token(folder)!=token:
                raise ValueError('Bridge binding changed')
            # Preserve a failed mutation even if the user next refreshes the list.
            old=recovery.receipt(folder)
            from .native_queue_store import protect_install_receipt
            protect_install_receipt(self.root.parent/'queue'/'native-install.json',self.library,manager,old)
            if old and old['state']=='reported_failure':
                reconciliation.capture(folder,old,())
            if before_publish is not None:before_publish(q)
            if op in REMOVE_BATCH_OPS and not self.removal_supported(manager):raise ValueError('Removal capability changed')
            recovery.write_receipt(folder,q,'pending')
            atomic_json(folder/'request.json',q)
        finally:
            lock.rmdir()
        self.pending=q
        self.analysis=None
        self.file_audit=None
        self.plugin_order=None
        self.dependencies=None
        self.ordering=None
        self.last_order=None
        self.last_reason=None
        self.last_install=None
        self.last_index_warnings=0
        self.last_toggle_id=None
        return q

    def poll(self):
        q=self.pending
        if not q:
            return None
        folder=self.folder(q['manager'])
        reply=folder/'response.json'
        if os.path.lexists(reply):
            r,_=recovery.read_record(reply,MAX_REPLY)
            if r.get('id')==q['id'] and recovery.matching_token(r.get('token'),q['token']):
                if type(r.get('ok')) is not bool or os.path.lexists(folder/'request.json'):
                    raise ValueError('Invalid or ambiguous bridge response')
                if not recovery.matching_token(recovery.binding_token(folder),q['token']):
                    raise ValueError('Bridge binding changed')
                claimed=folder/'claimed.json'
                try:claim,_=recovery.read_record(claimed,recovery.LIMIT)
                except FileNotFoundError:pass
                else:
                    if claim!=q:raise ValueError('Claim does not match pending command')
                saved=recovery.receipt(folder)
                if (not saved or saved['state'] not in ('pending','uncertain')
                        or saved['request']!={k:v for k,v in q.items() if k!='token'}):
                    raise ValueError('Operation journal changed')
                self.last_index_warnings=recovery.index_warning_count(folder,q)
                if r.get('ok') is True:
                    context=r.get('context')
                    mods=r.get('mods')
                    if (not isinstance(context,dict) or not all(isinstance(context.get(k),str) and 0<len(context[k])<=4096 for k in ('game','profile','instance'))
                            or not set(context)<= {'game','profile','instance','profile_name'}
                            or ('profile_name' in context and (not isinstance(context['profile_name'],str) or len(context['profile_name'])>240))
                            or not isinstance(mods,list) or len(mods)>15000):
                        raise ValueError('Invalid bridge inventory')
                    clean=[]
                    seen=set()
                    for mod in mods:
                        if (not isinstance(mod,dict) or not isinstance(mod.get('id'),str) or not mod['id']
                                or mod['id'] in seen or not isinstance(mod.get('name'),str) or type(mod.get('enabled')) is not bool):
                            raise ValueError('Invalid bridge mod')
                        seen.add(mod['id'])
                        clean.append({'id':mod['id'],'name':mod['name'][:240],'enabled':mod['enabled'],
                                      'version':str(mod.get('version',''))[:60]})
                        if 'priority' in mod:
                            if q['manager']!='mo2' or type(mod['priority']) is not int or not 0<=mod['priority']<=1000000:
                                raise ValueError('Invalid mod priority')
                            clean[-1]['priority']=mod['priority']
                    if q['op']!='list' and context!=q['context']:
                        raise ValueError('Manager context changed')
                    if q['op'] in ('enable_batch','disable_batch',*REMOVE_BATCH_OPS):
                        try:actual_digest=removal_digest(clean,q['manager']) if q['op'] in REMOVE_BATCH_OPS else inventory_digest(clean)
                        except ValueError:actual_digest=None
                    else:actual_digest=None
                    if q['op'] in ('enable_batch','disable_batch',*REMOVE_BATCH_OPS) and (not digest_ok(q.get('result_inventory')) or actual_digest!=q['result_inventory']):
                        self.snapshot=None
                        self.last_reason='manager_partial'
                        self._settle(q,'reported_failure')
                        reply.unlink(missing_ok=True)
                        self.pending=None
                        return q,False
                    if q['op'] in (*TOGGLE_OPS,'remove'):
                        found=next((m for m in clean if m['id']==q['mod']),None)
                        if (q['op']=='remove' and found is not None) or (q['op']!='remove' and (not found or found['enabled']!=(q['op'] in ('enable','replay_enable')))):
                            raise ValueError('Manager did not confirm the requested state')
                    if q['op'] in TOGGLE_OPS and (found['name']!=q['name'] or found['version']!=q['version']):
                        raise ValueError('Manager mod identity changed')
                    if q['op'] in ('order_list','order_move','replay_order','rule_change','replay_rule'):
                        order_report=validate_ordering(r.get('ordering'),q['manager'],clean,context)
                        if q['op'] in ('rule_change','replay_rule'):
                            validate_rule_result(q,order_report,clean)
                            if q['op']=='rule_change':
                                record={k:deepcopy(q[k]) for k in ('manager','context','mod','other','name','other_name','relation',
                                    'rule_action','stamp','before_rules','result_rules','inventory','scope','blocked','profile_count','affected_count')}
                                record['result_stamp']=order_report['editing']['stamp']
                                self.last_order={'id':q['id'],'record':record}
                        elif q['op']!='order_list':
                            if (not order_report['editable'] or order_report['stamp']==q['stamp']
                                    or inventory_digest(clean)!=q['result_inventory']
                                    or (q['op']=='replay_order' and order_report['stamp']!=q['result_stamp'])):
                                raise ValueError('Order change not confirmed')
                            if q['op']=='order_move':
                                record={k:deepcopy(q[k]) for k in ('manager','context','mod','other','name','other_name',
                                    'source_priority','target_priority','stamp','before_inventory','result_inventory')}
                                if q.get('range_move') is True:record.update(range_move=True,reverse_other=q['reverse_other'])
                                record['result_stamp']=order_report['stamp']
                                self.last_order={'id':q['id'],'record':record}
                        self.ordering=order_report
                    if q['op']=='plugin_order':
                        self.plugin_order=plugin_order.validate(r.get('plugin_order'),q,clean)
                        self.dependencies=dependency_graph.from_plugins(self.plugin_order)
                    if q['op']=='dependency_graph':
                        self.dependencies=dependency_graph.vortex_report(r.get('dependency_graph'),q,clean)
                    if q['op']=='file_audit':
                        self.file_audit=native_file_audit.validate(r.get('file_audit'),q,clean)
                    if q['op']=='analyze':
                        self.analysis=validate_analysis(r.get('analysis'),q,clean)
                    if q['op']=='preflight':
                        self.analysis=validate_preflight(r.get('analysis'),q,clean)
                    if q['op'] in ('install','install_checked','install_checked_v2','install_checked_v3','install_checked_v4') and not any(m['id']==r.get('installed_id') for m in clean):
                        raise ValueError('Installed mod not confirmed')
                    if q['op']=='authorize_install_queue' and (r.get('queue_id')!=q['id'] or inventory_digest(clean)!=q['before_inventory']):
                        raise ValueError('Group consent not confirmed')
                    if q['op'] in ('install_checked_v3','install_checked_v4'):
                        if not digest_ok(q.get('before_enabled')):
                            raise ValueError('Missing activation receipt')
                        if enabled_ids_digest(clean)!=q['before_enabled']:
                            # Do not accept a success reply that violates install-only consent.
                            # This also runs when a saved reply is recovered after restart.
                            self.snapshot=None
                            self.last_reason='manager_partial'
                            self._settle(q,'reported_failure')
                            reply.unlink(missing_ok=True)
                            self.pending=None
                            return q,False
                    if q['op'] in ('replay_enable','replay_disable') and r.get('single_toggle') is not True:
                        # The manager may already have changed files or states. Keep the
                        # actual inventory but do not claim a successful history replay.
                        self.snapshot={'manager':q['manager'],'context':context,'mods':clean}
                        self.last_reason='manager_partial'
                        self._settle(q,'reported_failure')
                        reply.unlink(missing_ok=True)
                        self.pending=None
                        return q,False
                    if q['op'] in ('enable','disable') and r.get('single_toggle') is True:
                        self.last_toggle_id=q['id']
                    snapshot={'manager':q['manager'],'context':context,'mods':clean}
                    if q['op']=='list' and q['manager']=='vortex' and 'profile_catalog' in r:
                        snapshot['profile_catalog']=validate_profile_catalog(r['profile_catalog'],context)
                    self.snapshot=snapshot
                else:
                    self.snapshot=None
                    reason=r.get('reason')
                    self.last_reason=reason if isinstance(reason,str) and reason in FAILURE_REASONS else 'manager_error'
                install_result=None
                if r.get('ok') is True and q['op'] in recovery.INSTALL_OPS:
                    install_result={'installed_id':r['installed_id'],'inventory':inventory_digest(clean),'enabled':enabled_ids_digest(clean)}
                    if len(install_result['installed_id'])>4096:raise ValueError('Installation identity exceeds receipt limit')
                self._settle(q,'confirmed' if r.get('ok') is True else 'reported_failure',install_result=install_result)
                reply.unlink(missing_ok=True)
                self.pending=None
                self.last_install=({'id':q['id'],'installed_id':r['installed_id']} if r.get('ok') is True and q['op'] in ('install','install_checked','install_checked_v2','install_checked_v3','install_checked_v4') else None)
                return q,r.get('ok') is True
        if time.time()>q['expires'] and not (folder/'claimed.json').exists() and not (folder/'claim.lock').exists():
            self.cancel(expired=True)
            self.snapshot=None
            try:
                uncertain=self._outstanding(q['manager'])
            except (OSError,ValueError,TypeError):
                uncertain=True
            self.last_reason='manager_uncertain' if uncertain else 'manager_expired'
            return q,False
        return None

    def _require_closed(self,manager):
        import psutil
        expected={'mo2':'modorganizer.exe','vortex':'vortex.exe'}[manager]
        for process in psutil.process_iter(['name']):
            if str(process.info.get('name') or '').casefold()==expected:
                raise ValueError('Close manager before reset')
        if self.connection_status(manager):
            raise ValueError('Manager heartbeat is still fresh')

    def reset_closed_manager(self,manager):
        """Clear only protocol files after the selected manager has stopped.

        An interrupted command's real effects must be inspected in the manager.
        This does not undo an operation or remove manager data.
        """
        self._require_closed(manager)
        folder=self.folder(manager)
        for name in ('request.json','response.json','claimed.json','presence.json'):
            path=folder/name
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise ValueError('Unsafe bridge file')
        lock=folder/'claim.lock'
        if os.path.lexists(lock):
            stamp=recovery.safe_info(lock,'directory')
            if any(lock.iterdir()) or time.time()-stamp.st_mtime<120:
                raise ValueError('Unsafe or recent bridge lock')
        if folder.is_dir():
            if lock.exists():
                # Never remove a fresh publisher's lock, even if the manager is closed.
                stamp=recovery.safe_info(lock,'directory')
                if any(lock.iterdir()) or time.time()-stamp.st_mtime<120:
                    raise ValueError('Unsafe or recent bridge lock')
                lock.rmdir()
            lock.mkdir()
            try:
                # The claim lock prevents an updated connector from claiming during reset.
                self._require_closed(manager)
                # A damaged or newer-version receipt is evidence, not an empty journal.
                # Never discard it through a generic reset.
                old=recovery.receipt(folder)
                from .native_queue_store import protect_install_receipt
                protect_install_receipt(self.root.parent/'queue'/'native-install.json',self.library,manager,old)
                reconciliation.capture(folder,old,recovery.artifacts(folder,ignore_lock=True))
                recovery.write_receipt(folder,old['request'] if old else {},'reset')
                for name in ('request.json','response.json','claimed.json','presence.json'):
                    path=folder/name
                    if os.path.lexists(path):
                        recovery.safe_info(path,'file')
                        path.unlink()
            finally:
                lock.rmdir()
        if self.pending and self.pending['manager']==manager:
            self.pending=None
        if self.comparison and self.comparison['case']['request']['manager']==manager:self.comparison=None
        self.snapshot=None
        self.analysis=None
        self.file_audit=None
        self.plugin_order=None
        self.dependencies=None
        self.ordering=None
        self.last_order=None
        self.last_toggle_id=None

    def cancel(self,*,expired=False):
        q=self.pending
        if not q:return
        folder=self.folder(q['manager'])
        lock=folder/'claim.lock'
        removed=False
        state='uncertain'
        try:
            lock.mkdir()
        except OSError:
            # Claim or publisher may be active. Keep the durable pending receipt.
            self.pending=None
            self.snapshot=None
            self.last_toggle_id=None
            return
        try:
            found=recovery.artifacts(folder,ignore_lock=True)
            saved=recovery.receipt(folder)
            if not saved or saved['request']!={k:v for k,v in q.items() if k!='token'}:
                return
            if saved['state'] not in ('pending','uncertain'):
                return
            if found==('request.json',):
                request=folder/'request.json'
                data,_=recovery.read_record(request,16384)
                if data==q:
                    request.unlink()
                    removed=True
            if removed or (not found and q['op'] in recovery.READ_ONLY):
                state='expired' if expired else 'cancelled'
            self._settle(q,state)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):
            # Leave the journal and protocol evidence for explicit recovery.
            pass
        finally:
            try:lock.rmdir()
            except OSError:pass
            self.pending=None
            if state=='uncertain':
                self.snapshot=None
                self.last_toggle_id=None
