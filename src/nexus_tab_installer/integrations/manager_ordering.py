"""Bounded ordering reports and a conservative one-step MO2 move plan."""
import re
import hashlib
import json
from collections import deque
from copy import deepcopy

MAX_MODS=2000
MAX_EDGES=2000
HASH=re.compile(r'[0-9a-f]{64}\Z')


def digest_ok(value):
    return isinstance(value,str) and HASH.fullmatch(value) is not None


def graph_cycle(nodes,edges):
    """Kahn's algorithm; remaining nodes include cycles and downstream nodes."""
    counts=dict.fromkeys(nodes,0)
    successors={n:set() for n in nodes}
    for a,b in edges:
        if a not in counts or b not in counts:raise ValueError('Unknown graph node')
        if b not in successors[a]:
            successors[a].add(b);counts[b]+=1
    queue=deque(n for n,v in counts.items() if not v)
    visited=0
    while queue:
        node=queue.popleft();visited+=1
        for other in successors[node]:
            counts[other]-=1
            if counts[other]==0:queue.append(other)
    return visited!=len(counts)


def validate_ordering(report,manager,mods,context=None):
    if not isinstance(report,dict) or report.get('kind')!=manager:
        raise ValueError('Invalid order report')
    if len(mods)>MAX_MODS:raise ValueError('Order inventory limit')
    known={m['id']:m for m in mods}
    if manager=='mo2':
        if (not {'kind','stamp','editable'}<=set(report) or set(report)-{'kind','stamp','editable','range_move'} or
                not digest_ok(report['stamp']) or type(report['editable']) is not bool or
                ('range_move' in report and type(report['range_move']) is not bool)):
            raise ValueError('Invalid MO2 order receipt')
        if report['editable'] and (any('priority' not in m for m in mods) or len({m['priority'] for m in mods})!=len(mods)):
            raise ValueError('Invalid mod priority receipt')
        return dict(report)
    if manager!='vortex' or not {'kind','edges','unresolved','partial'}<=set(report) or set(report)-{'kind','edges','unresolved','partial','editing','deployment_pending'} or type(report['partial']) is not bool or type(report['unresolved']) is not int or not 0<=report['unresolved']<=100000:
        raise ValueError('Invalid rule receipt')
    rows=report['edges']
    if not isinstance(rows,list) or len(rows)>MAX_EDGES:raise ValueError('Rule limit')
    seen=set()
    for row in rows:
        if not isinstance(row,list) or len(row)!=2 or any(not isinstance(n,str) or n not in known for n in row) or tuple(row) in seen:
            raise ValueError('Invalid rule edge')
        seen.add(tuple(row))
    if 'deployment_pending' in report and type(report['deployment_pending']) is not bool:
        raise ValueError('Invalid deployment status')
    if 'editing' in report:
        edit=report['editing']
        if (report['partial'] or report['unresolved'] or not isinstance(edit,dict) or
                set(edit)!={'stamp','rules','profiles','blocked','editable'} or not digest_ok(edit['stamp']) or type(edit['editable']) is not bool):
            raise ValueError('Invalid rule edit receipt')
        rules=edit['rules']
        if not isinstance(rules,list) or len(rules)>MAX_EDGES:raise ValueError('Rule limit')
        tuples=set()
        for row in rules:
            if (not isinstance(row,list) or len(row)!=3 or any(not isinstance(n,str) for n in row)
                    or row[0] not in known or row[2] not in known or row[1] not in ('before','after') or tuple(row) in tuples):
                raise ValueError('Invalid exact rule')
            tuples.add(tuple(row))
        if {rule_edge(row) for row in tuples}!=seen:raise ValueError('Inconsistent explicit graph')
        blocked=edit['blocked']
        if not isinstance(blocked,list) or len(blocked)>MAX_MODS or any(not isinstance(i,str) or i not in known for i in blocked) or len(set(blocked))!=len(blocked):
            raise ValueError('Invalid blocked rule owners')
        profiles=edit['profiles']
        if not isinstance(profiles,list) or not 1<=len(profiles)<=128:raise ValueError('Invalid rule scope')
        ids=set();total=0
        for profile in profiles:
            if (not isinstance(profile,dict) or set(profile)!={'id','name','enabled'} or
                    any(not isinstance(profile[k],str) or not 1<=len(profile[k])<=240 or any(ord(c)<32 for c in profile[k]) for k in ('id','name')) or
                    profile['id'] in ids or not isinstance(profile['enabled'],list) or
                    any(not isinstance(n,str) or n not in known for n in profile['enabled']) or len(set(profile['enabled']))!=len(profile['enabled'])):
                raise ValueError('Invalid profile scope')
            ids.add(profile['id']);total+=len(profile['enabled'])
        if total>10000 or len(json.dumps(edit,ensure_ascii=False).encode('utf-8'))>1024*1024:raise ValueError('Scope limit')
        if context:
            active=next((p for p in profiles if p['id']==context['profile']),None)
            if not active or active['name']!=context.get('profile_name') or set(active['enabled'])!={m['id'] for m in mods if m['enabled']}:
                raise ValueError('Active profile scope mismatch')
    return {**deepcopy(report),'cycle':graph_cycle(known,seen)}


def inventory_digest(mods):
    return hashlib.sha256(json.dumps(sorted(mods,key=lambda m:m['id']),sort_keys=True,ensure_ascii=True,separators=(',',':')).encode('ascii')).hexdigest()


def removal_digest(mods,manager):
    """MO2 may compact priorities, but surviving relative order must agree."""
    if manager!='mo2':return inventory_digest(mods)
    priorities=[m.get('priority') for m in mods]
    if any(type(p) is not int or p<0 for p in priorities) or len(set(priorities))!=len(priorities):
        raise ValueError('Removal order unavailable')
    return inventory_digest([dict(m,priority=i) for i,m in enumerate(sorted(mods,key=lambda m:m['priority']))])


def priority_changes(mods,source,target):
    """Rotate a contiguous range; never cross an excluded/gapped priority."""
    selected=next((m for m in mods if m['id']==source),None)
    if not selected or type(selected.get('priority')) is not int or type(target) is not int:
        raise ValueError('Unknown priority')
    start=selected['priority']
    if not 0<abs(target-start)<=1999:raise ValueError('Invalid priority range')
    lo,hi=sorted((start,target))
    segment={m['priority']:m for m in mods if lo<=m.get('priority',-1)<=hi}
    if set(segment)!=set(range(lo,hi+1)):raise ValueError('Protected or unavailable position')
    step=1 if target>start else -1
    return [(segment[n],target if n==start else n-step) for n in range(lo,hi+1)]


def move_plan(snapshot,report,source,direction):
    if (not snapshot or snapshot['manager']!='mo2' or not report or report['kind']!='mo2' or
        not report['editable'] or type(direction) is not int or not 0<abs(direction)<=1999):
        raise ValueError('Order unavailable')
    if abs(direction)>1 and report.get('range_move') is not True:raise ValueError('Range move unsupported')
    mods=snapshot['mods']
    selected=next((m for m in mods if m['id']==source),None)
    if selected is None or 'priority' not in selected:raise ValueError('Unknown priority')
    target=selected['priority']+direction
    changes=priority_changes(mods,source,target)
    neighbor=next(m for m,new in changes if m['priority']==target)
    changed={m['id']:new for m,new in changes}
    after=[dict(m,priority=changed[m['id']]) if m['id'] in changed else m for m in mods]
    result={'manager':'mo2','before_inventory':inventory_digest(mods),'result_inventory':inventory_digest(after),'context':deepcopy(snapshot['context']),'mod':source,'other':neighbor['id'],
            'name':selected['name'],'other_name':neighbor['name'],'source_priority':selected['priority'],
            'target_priority':target,'stamp':report['stamp']}
    if abs(direction)>1:
        result['range_move']=True
        result['reverse_other']=next(m['id'] for m,new in changes if new==selected['priority'])
    return result


def draft_rule(snapshot,report,source,target,relation):
    if not snapshot or snapshot['manager']!='vortex' or not report or report['kind']!='vortex':
        raise ValueError('Rule report unavailable')
    nodes={m['id'] for m in snapshot['mods']}
    if source==target or source not in nodes or target not in nodes or relation not in ('before','after'):
        raise ValueError('Invalid proposed rule')
    edge=(source,target) if relation=='before' else (target,source)
    edges={tuple(r) for r in report['edges']}
    return {'cycle':graph_cycle(nodes,edges|{edge}),'existing_cycle':bool(report['cycle']),'existing':edge in edges,
            'complete':not report['partial'] and not report['unresolved'],'edge':edge}

def rule_edge(row):
    a,relation,b=row
    return (a,b) if relation=='before' else (b,a)


def value_digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=True,separators=(',',':')).encode('ascii')).hexdigest()


def enabled_ids_digest(mods):
    """Stable receipt of active managed IDs, independent of order and version."""
    return value_digest(sorted(m['id'] for m in mods if m['enabled']))


def rule_digest(rules):
    return value_digest(sorted(rules))


def scope_digest(edit):
    return value_digest(sorted([dict(p,enabled=sorted(p['enabled'])) for p in edit['profiles']],key=lambda p:p['id']))


def rule_plan(snapshot,report,source,target,relation,operation):
    if not snapshot or snapshot['manager']!='vortex' or not report or report['kind']!='vortex':
        raise ValueError('Rule report unavailable')
    edit=report.get('editing')
    if not edit or not edit['editable'] or report['cycle'] or report['partial'] or report['unresolved']:
        raise ValueError('Rule editing unavailable')
    mods={m['id']:m for m in snapshot['mods']}
    if source==target or source not in mods or target not in mods or relation not in ('before','after') or operation not in ('add','remove') or source in edit['blocked']:
        raise ValueError('Invalid exact rule')
    row=[source,relation,target];rules=edit['rules']
    if (row in rules)==(operation=='add'):
        raise ValueError('Rule state changed')
    if any(r!=row and {r[0],r[2]}=={source,target} for r in rules):
        raise ValueError('Ambiguous pair')
    after=rules+[row] if operation=='add' else [r for r in rules if r!=row]
    if len(after)>MAX_EDGES or graph_cycle(mods,[rule_edge(r) for r in after]):
        raise ValueError('Rule cycle')
    affected=[p for p in edit['profiles'] if source in p['enabled'] and target in p['enabled']]
    return {'manager':'vortex','context':deepcopy(snapshot['context']),'mod':source,'other':target,
            'name':mods[source]['name'],'other_name':mods[target]['name'],'relation':relation,'rule_action':operation,
            'stamp':edit['stamp'],'before_rules':rule_digest(rules),'result_rules':rule_digest(after),
            'inventory':inventory_digest(snapshot['mods']),'scope':scope_digest(edit),'blocked':value_digest(sorted(edit['blocked'])),
            'profile_count':len(edit['profiles']),'affected_count':len(affected)}


def validate_rule_result(q,report,mods):
    edit=report.get('editing')
    if (not edit or report['cycle'] or report['partial'] or report['unresolved'] or report.get('deployment_pending') is not True
            or edit['stamp']==q['stamp'] or rule_digest(edit['rules'])!=q['result_rules']
            or inventory_digest(mods)!=q['inventory'] or scope_digest(edit)!=q['scope'] or value_digest(sorted(edit['blocked']))!=q['blocked']
            or len(edit['profiles'])!=q['profile_count']
            or sum(q['mod'] in p['enabled'] and q['other'] in p['enabled'] for p in edit['profiles'])!=q['affected_count']
            or (q['op']=='replay_rule' and edit['stamp']!=q['result_stamp'])):
        raise ValueError('Rule change not confirmed')
