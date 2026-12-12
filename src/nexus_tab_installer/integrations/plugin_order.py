"""Read-only plugin order and conservative hypothetical moves.
No mutation of plugin lists; no inference of engine-specific ordering rules.
"""
from copy import deepcopy
from .manager_ordering import inventory_digest,graph_cycle

LIMIT=2000
EDGES=20000


def valid_name(n):
    return (isinstance(n,str) and 5<=len(n)<=180 and n.isascii() and
            not any(ord(c)<32 or c in '\\/:<>\"|?*' for c in n) and
            n==n.rstrip(' .') and n.lower().endswith(('.esp','.esm','.esl')))


def validate(report,q,mods):
    if (not isinstance(report,dict) or set(report)!={'version','scope','partial','plugins'} or
        type(report['version']) is not int or report['version']!=1 or
        report['scope']!=('mo2' if q['manager']=='mo2' else 'vortex') or type(report['partial']) is not bool or
        not isinstance(report['plugins'],list) or len(report['plugins'])>LIMIT or
        inventory_digest(mods)!=q.get('before_inventory')):
        raise ValueError('Invalid plugin order report')
    rows=[];names=set();edges=0
    known={m['id']:m for m in mods}
    for r in report['plugins']:
        if (not isinstance(r,dict) or set(r)!={'name','active','order','masters','protected','provider'} or
            not valid_name(r['name']) or r['name'].lower() in names or
            (r['active'] is not None and type(r['active']) is not bool) or
            (r['order'] is not None and (type(r['order']) is not int or not 0<=r['order']<=1000000)) or
            type(r['protected']) is not bool or
            (r['masters'] is not None and (not isinstance(r['masters'],list) or len(r['masters'])>200 or
                any(not valid_name(n) for n in r['masters']) or len({n.lower() for n in r['masters']})!=len(r['masters']))) or
            (r['provider'] is not None and (not isinstance(r['provider'],str) or r['provider'] not in known))):
            raise ValueError('Invalid plugin row')
        if not r['protected'] and (report['scope']!='mo2' or r['name'].lower().endswith(('.esm','.esl')) or
                r['active'] is not True or r['provider'] is None or not known[r['provider']]['enabled']):
            raise ValueError('Unprotected mandatory or unknown plugin')
        names.add(r['name'].lower());edges+=len(r['masters'] or [])
        if edges>EDGES:raise ValueError('Plugin dependency limit')
        rows.append(dict(r,provider_id=r['provider'],provider=known[r['provider']]['name'] if r['provider'] is not None else None))
    return dict(report,plugins=rows)


def assess(report):
    rows=report['plugins'];lookup={r['name'].lower():r for r in rows}
    active=[r for r in rows if r['active'] is True]
    orders=[r['order'] for r in active]
    complete=(not report['partial'] and all(r['active'] is not None for r in rows) and
              all(n is not None for n in orders) and len(set(orders))==len(orders) and
              all(r['masters'] is not None for r in active))
    issues=[];edges=[]
    for r in active:
        for name in r['masters'] or []:
            m=lookup.get(name.lower())
            if not m:issues.append((r['name'],name,'unlisted'))
            elif m['active'] is False:issues.append((r['name'],name,'inactive'))
            elif m['active'] is not True:issues.append((r['name'],name,'unknown'))
            else:
                edges.append((m['name'].lower(),r['name'].lower()))
                if m['order'] is None or r['order'] is None:issues.append((r['name'],name,'unknown'))
                elif m['order']>=r['order']:issues.append((r['name'],name,'after'))
    cycle=graph_cycle([r['name'].lower() for r in active],edges)
    return {'complete':complete,'issues':issues,'cycle':cycle,'active':len(active)}


def preview(report,source,target):
    """Hypothetical rotation within known active ordinary ESP positions only."""
    baseline=assess(report)
    if report['scope']!='mo2' or not baseline['complete'] or baseline['issues'] or baseline['cycle']:
        raise ValueError('Incomplete or inconsistent plugin order')
    active=sorted((r for r in report['plugins'] if r['active'] is True),key=lambda r:r['order'])
    positions={r['name']:i for i,r in enumerate(active)}
    if source not in positions or target not in positions or source==target:raise ValueError('Invalid plugin move')
    a,b=positions[source],positions[target]
    lo,hi=sorted((a,b));segment=active[lo:hi+1]
    if any(r['protected'] for r in segment):raise ValueError('Protected plugin')
    if any(y['order']!=x['order']+1 for x,y in zip(segment,segment[1:])):raise ValueError('Unknown position')
    moved=list(active);moved.insert(b,moved.pop(a))
    changes={r['name']:active[i]['order'] for i,r in enumerate(moved) if r['order']!=active[i]['order']}
    after=deepcopy(report)
    for r in after['plugins']:
        if r['name'] in changes:r['order']=changes[r['name']]
    result=assess(after)
    return {'changes':[(r['name'],r['order'],changes[r['name']]) for r in active if r['name'] in changes],
            'issues':result['issues'],'allowed':result['complete'] and not result['issues'] and not result['cycle']}
