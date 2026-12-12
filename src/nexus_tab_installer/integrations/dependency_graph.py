"""Bounded read-only dependency graph and hypothetical resolution.
Edges point from dependent to requirement. No deployment or mutation.
"""
from collections import defaultdict,deque
from .manager_ordering import inventory_digest

MAX_NODES=2000
MAX_EDGES=20000


def ident(value):
    return isinstance(value,str) and 0<len(value)<=240 and all(ord(c)>=32 and c not in '\\/:' for c in value)


def vortex_report(raw,q,mods):
    if (q['manager']!='vortex' or inventory_digest(mods)!=q.get('before_inventory') or
        not isinstance(raw,dict) or set(raw)!={'version','partial','unresolved','edges'} or
        type(raw['version']) is not int or raw['version']!=1 or type(raw['partial']) is not bool or
        type(raw['unresolved']) is not int or not 0<=raw['unresolved']<=100000 or
        not isinstance(raw['edges'],list) or len(raw['edges'])>2000 or len(mods)>MAX_NODES):
        raise ValueError('Invalid dependency report')
    known={m['id']:m for m in mods}
    seen=set()
    for edge in raw['edges']:
        if (not isinstance(edge,list) or len(edge)!=2 or not all(ident(v) for v in edge)
            or edge[0] not in known or tuple(edge) in seen):
            raise ValueError('Invalid required edge')
        seen.add(tuple(edge))
    return {'scope':'vortex_requires','partial':raw['partial'] or bool(raw['unresolved']),
            'unresolved':raw['unresolved'],'nodes':{m['id']:{'name':m['name'],'active':m['enabled'],'protected':False} for m in mods},
            'edges':sorted(seen)}


def from_plugins(report):
    """Master graph; omitted names are unlisted, never confirmed missing."""
    rows=report['plugins']
    return {'scope':'plugin_masters','partial':report['partial'] or any(r['masters'] is None or r['active'] is None for r in rows),
            'unresolved':sum(r['masters'] is None for r in rows),
            'nodes':{r['name'].lower():{'name':r['name'],'active':r['active'],'protected':r['protected']} for r in rows},
            'edges':sorted((r['name'].lower(),m.lower()) for r in rows for m in r['masters'] or []),
            'provider_links':provider_links(report)}


def provider_links(report):
    """Observed cross-provider master edges, not requirements on mod IDs."""
    if report['scope']!='mo2':return []
    lookup={r['name'].lower():r for r in report['plugins']}
    result=[]
    for source in report['plugins']:
        if source['active'] is not True or not source.get('provider_id'):continue
        for master in source['masters'] or []:
            target=lookup.get(master.lower())
            if (target and target['active'] is True and target.get('provider_id') and
                    target['provider_id']!=source['provider_id']):
                result.append((source['name'],source['provider'],target['name'],target['provider']))
    return sorted(result)


def graph_index(graph):
    nodes=graph['nodes'];forward={n:set() for n in nodes};reverse=defaultdict(set)
    for a,b in graph['edges']:
        forward[a].add(b);reverse[b].add(a)
    return forward,reverse


def cycles(graph):
    """Iterative Kosaraju: actual strongly connected components, not downstream nodes."""
    forward,reverse=graph_index(graph);nodes=graph['nodes'];seen=set();finish=[]
    for root in sorted(nodes):
        if root in seen:continue
        seen.add(root);stack=[(root,iter(sorted(forward[root]&nodes.keys())))]
        while stack:
            n,it=stack[-1]
            child=next(it,None)
            if child is None:finish.append(n);stack.pop()
            elif child not in seen:
                seen.add(child);stack.append((child,iter(sorted(forward[child]&nodes.keys()))))
    seen.clear();components=[]
    for root in reversed(finish):
        if root in seen:continue
        seen.add(root);stack=[root];component=[]
        while stack:
            n=stack.pop();component.append(n)
            for child in reverse[n]:
                if child not in seen:seen.add(child);stack.append(child)
        if len(component)>1 or root in forward[root]:components.append(tuple(sorted(component)))
    return sorted(components)


def status(graph,node):
    row=graph['nodes'].get(node)
    if row is None:return 'not_installed' if graph['scope']=='vortex_requires' else 'unlisted'
    return 'active' if row['active'] is True else 'inactive' if row['active'] is False else 'unknown'


def summarize(graph):
    issues=[(a,b,status(graph,b)) for a,b in graph['edges']
            if graph['nodes'][a]['active'] is True and status(graph,b)!='active']
    return {'issues':issues,'cycles':cycles(graph),'partial':graph['partial']}


def closure(start,adj):
    """One bounded traversal, shortest witness paths via predecessor pointers."""
    parent={start:None};queue=deque([start])
    while queue:
        node=queue.popleft()
        for other in sorted(adj.get(node,())):
            if other not in parent:
                parent[other]=node;queue.append(other)
    return parent


def witness(parent,node):
    path=[]
    while node is not None and len(path)<32:
        path.append(node);node=parent[node]
    return (None,)*int(node is not None)+tuple(reversed(path))


def preview(graph,selected):
    if selected not in graph['nodes']:raise ValueError('Unknown dependency node')
    forward,reverse=graph_index(graph);parents=closure(selected,forward)
    required=[(n,status(graph,n),witness(parents,n)) for n in parents if n!=selected]
    dependents=[n for n in closure(selected,reverse) if n!=selected and status(graph,n)=='active']
    affected_cycles=[c for c in cycles(graph) if any(n in parents for n in c)]
    blockers=[n for n,s,p in required if s in ('not_installed','unlisted','unknown')]
    inactive=[n for n,s,p in required if s=='inactive']
    # Postorder via Kahn on the reachable subgraph, requirements first.
    remaining={n:len(forward.get(n,set())&parents.keys()) for n in parents}
    ready=deque(sorted(n for n,v in remaining.items() if not v));order=[]
    while ready:
        node=ready.popleft();order.append(node)
        for owner in sorted(reverse.get(node,set())&parents.keys()):
            remaining[owner]-=1
            if remaining[owner]==0:ready.append(owner)
    inactive_set=set(inactive)
    protected_inactive=[n for n in inactive if graph['nodes'][n]['protected']]
    suggestions=[n for n in order if n in inactive_set]
    # Only a review suggestion, not an executable plan: other rule types, file
    # conflicts, other profiles and plugin/game constraints are not modeled.
    return {'required':required,'active_dependents':dependents,'cycles':affected_cycles,'blockers':blockers,
            'review_enable':suggestions if not graph['partial'] and not blockers and not affected_cycles and not protected_inactive else [],
            'protected_inactive':protected_inactive,
            'partial':graph['partial'],'automatic':False}


def label(graph,node):
    return graph['nodes'].get(node,{}).get('name',node)
