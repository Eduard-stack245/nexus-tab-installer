"""Conservative archive preflight classification (not a deploy plan).

Only root/Data plugin headers outside an identified FOMOD are treated as
direct candidates. A bundled master, optional layout or unknown manager
state is never proof of a missing mandatory dependency.
"""
from pathlib import PurePosixPath

HIGH_SUFFIXES=frozenset(('.esp','.esm','.esl','.dll','.exe','.pex','.psc','.bat','.cmd','.ps1','.com','.msi','.scr'))


def direct_plugin(path):
    parts=PurePosixPath(path).parts
    return len(parts)==1 or (len(parts)==2 and parts[0].casefold()=='data')


def required_external(dependencies,fomod):
    if not dependencies or fomod:return []
    return [row['name'] for row in dependencies['masters'] if not row['bundled']
            and any(direct_plugin(p) for p in row['required_by'])]


def assess(details,report=None):
    dependencies=details['dependencies']
    candidates=details['candidates']
    required=required_external(dependencies,details['fomod'])
    states=(report or {}).get('master_states',{})
    critical=[n for n in required if states.get(n) in ('missing','inactive')]
    unknown=[n for n in required if states.get(n,'unknown')=='unknown']
    optional=[row['name'] for row in (dependencies or {}).get('masters',[])
              if row['name'] not in required and states.get(row['name'],'unknown')!='active']
    matched={p.casefold() for p in (report or {}).get('matched_paths',[])}
    paths=[{'path':p,'kind':('high_overlap' if PurePosixPath(p).suffix.casefold() in HIGH_SUFFIXES else 'overlap')
             if p.casefold() in matched else ('not_matched' if report and not report['partial'] else 'unknown')}
           for p in candidates]
    partial=report is None or report['partial'] or len(candidates)<details['files'] or bool(dependencies and dependencies['partial'])
    guard_ready=bool(report and report.get('guard_version')==1 and all(n in states for n in required))
    # A state defaulted to unknown by a legacy response is not a guard receipt.
    if report and not set(required)<=set(report.get('reported_masters',())):guard_ready=False
    return {'critical':critical,'unknown':unknown,'optional':optional,'required':required,
            'guard_ready':guard_ready,'partial':partial,'paths':paths,'omitted':max(0,details['files']-len(candidates)),
            'high':sum(p['kind']=='high_overlap' for p in paths),
            'overlaps':sum(p['kind']=='overlap' for p in paths),
            'unmatched':sum(p['kind']=='not_matched' for p in paths),
            'unresolved':sum(p['kind']=='unknown' for p in paths),
            'guard':{n:states[n] for n in required} if guard_ready and not critical else None}
