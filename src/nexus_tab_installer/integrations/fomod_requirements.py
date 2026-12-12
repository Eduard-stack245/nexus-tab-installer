"""Read-only diagnostic of external requirements in verified XML FOMOD ZIP/7z/RAR archives.

This module deliberately does not relax the installer or recovery guards.
Plugin states and target-bound executable versions are observations, not permission.
"""
from pathlib import Path
from dataclasses import dataclass, replace
from . import fomod, plugin_order, game_version, file_dependencies

MAX_REQUIREMENTS=1000
MAX_NESTING=32


@dataclass(frozen=True)
class Requirement:
    kind:str
    name:str
    expected:str
    result:str
    scope:str
    condition:int|None=None
    physical:str|None=None


@dataclass(frozen=True)
class ConditionObservation:
    kind:str
    ordinal:int
    result:str
    operator:str
    name:str


@dataclass(frozen=True)
class Report:
    module_result:str
    rows:tuple
    profile_scope:str
    conditions:tuple=()
    archive_sha256:str=""
    archive_identity:tuple=()
    game_version:game_version.Observation|None=None
    physical_files:file_dependencies.Observation|None=None


def _states(plugins):
    if plugins is None:return {}
    fomod.require(isinstance(plugins,dict) and plugins.get('scope') in ('mo2','vortex')
                  and type(plugins.get('version')) is int and plugins['version']==1
                  and type(plugins.get('partial')) is bool
                  and isinstance(plugins.get('plugins'),list)
                  and len(plugins['plugins'])<=plugin_order.LIMIT,'invalid plugin snapshot')
    states={}
    for p in plugins['plugins']:
        fomod.require(isinstance(p,dict) and plugin_order.valid_name(p.get('name'))
                      and 'active' in p and (p['active'] is None or type(p['active']) is bool),
                      'invalid plugin observation')
        key=p['name'].lower()
        fomod.require(key not in states,'duplicate plugin observation')
        states[key]='Active' if p['active'] is True else 'Inactive' if p['active'] is False else None
    return states


def _display(value):
    return ''.join(c for c in value[:200] if c.isprintable())


def analyze(raw,plugins,*,version=None,physical=None):
    root=fomod.xml(raw)
    states=_states(plugins)
    rows=[];conditions=[];covered=set()
    def leaf(n,scope,ordinal=None,recognized=True):
        fomod.require(len(rows)<MAX_REQUIREMENTS,'requirement count limit')
        kind=n.tag;name='';expected='';result='unknown';physical_state=None
        valid=not len(n) and not (n.text or '').strip()
        if kind=='fileDependency':
            name=n.get('file','');expected=n.get('state','')
            valid=valid and set(n.attrib)=={'file','state'} and expected in ('Active','Inactive','Missing')
            try:canonical=file_dependencies.canonical(name)
            except (ValueError,TypeError,RuntimeError):canonical=None
            valid=valid and canonical is not None
            if valid:
                if plugin_order.valid_name(name):
                    observed=states.get(name.lower())
                    if observed is not None:result='match' if observed==expected else 'mismatch'
                if physical is not None:
                    row=next((x for x in physical.files if x.path==canonical),None)
                    if row is not None:physical_state=row.state
                    if plugins is None:
                        value=physical.value(canonical,expected)
                        if value is not None:result='match' if value else 'mismatch'
            if canonical is None:name=''
        elif kind in ('gameDependency','fommDependency','foseDependency','scriptExtenderDependency'):
            expected=n.get('version','')
            minimum=game_version.version_tuple(expected)
            valid=valid and set(n.attrib)=={'version'} and minimum is not None
            if valid and kind in ('gameDependency',)+game_version.EXTENDER_TAGS:
                value=fomod.external_value(fomod.ExternalDependency(kind,'',expected),version)
                if value is not None:result='match' if value else 'mismatch'
        elif kind=='flagDependency':
            name=n.get('flag','');expected=n.get('value','')
            valid=valid and set(n.attrib)=={'flag','value'} and 0<len(name)<=200 and bool(name.strip()) and len(expected)<=200
        else:
            kind='unsupported';valid=False
        if not recognized:result='unknown'
        rows.append(Requirement(kind,_display(name),_display(expected),result,scope,ordinal,physical_state if recognized else None))
        return result,valid and recognized
    def expression(n,scope,depth=0,ordinal=None):
        fomod.require(depth<=MAX_NESTING,'dependency nesting limit')
        op=n.get('operator','And')
        valid=not (set(n.attrib)-{'operator'} or op not in ('And','Or') or (n.text or '').strip()
                   or any((c.tail or '').strip() for c in n))
        if not valid:
            leaf(n,scope,ordinal)
            return 'unknown',False
        values=[expression(c,scope,depth+1,ordinal) if c.tag=='dependencies' else leaf(c,scope,ordinal) for c in n]
        # Unknown well-formed predicates still participate in three-valued
        # logic. Malformed/unsupported syntax is not a valid boolean operand.
        if not all(ok for _,ok in values):return 'unknown',False
        results=[value for value,_ in values]
        if op=='And':
            return ('mismatch' if 'mismatch' in results else 'unknown' if 'unknown' in results else 'match'),True
        return ('match' if 'match' in results else 'unknown' if 'unknown' in results else 'mismatch'),True
    module=fomod.one(root,'moduleDependencies')
    result=expression(module,'module')[0] if module is not None else 'none'
    def observe(node,kind,label=''):
        fomod.require(len(conditions)<MAX_REQUIREMENTS,'condition count limit')
        # Report observations, never evaluated selection branches.
        ordinal=len(conditions)+1
        value,_=expression(node,'conditional',ordinal=ordinal)
        conditions.append(ConditionObservation(kind,ordinal,value,
            node.get('operator','And') if node.get('operator','And') in ('And','Or') else '?',_display(label)))
        covered.add(node)
    for step in root.findall('installSteps/installStep'):
        for node in step.findall('visible'):
            observe(node,'visibility',step.get('name',''))
        for option in step.findall('optionalFileGroups/group/plugins/plugin'):
            for node in option.findall('typeDescriptor/dependencyType/patterns/pattern/dependencies'):
                observe(node,'type',option.get('name',''))
    for node in root.findall('conditionalFileInstalls/patterns/pattern/dependencies'):
        observe(node,'files')
    # Other placements remain individual, unknown diagnostic predicates.
    stack=list(reversed([n for n in root if n is not module]))
    while stack:
        node=stack.pop()
        if node in covered:continue
        if node.tag.endswith('Dependency'):
            leaf(node,'conditional',recognized=False)
        else:stack.extend(reversed(list(node)))
    return Report(result,tuple(rows),plugins['scope'] if plugins is not None else 'unknown',tuple(conditions),game_version=version,physical_files=physical)


def inspect_registered(path,store,plugins=None,*,staging_parent=None,game=None,game_data=None,layout=None,direct_files=False):
    path=fomod.r._absolute(Path(path).expanduser())
    evidence=store.status(path)
    fomod.require(evidence.state=='verified' and evidence.sha256==evidence.baseline and bool(evidence.baseline),'verified archive baseline required')
    budget=fomod.r.Budget(fomod.r.MAX_BYTES,fomod.r.MAX_SECONDS)
    with fomod._open_source(path,evidence.baseline,budget,staging_parent) as (z,index,stamp):
        configs=[i for k,i in index.items() if k[-2:]==('fomod','moduleconfig.xml')]
        fomod.require(len(configs)==1,'exactly one ModuleConfig.xml required')
        info=configs[0]
        fomod.require(info.file_size<=fomod.MAX_XML,'XML size limit')
        with z.open(info) as stream:raw=stream.read(fomod.MAX_XML+1)
        budget.tick(len(raw))
        fomod.require(len(raw)==info.file_size,'XML member size mismatch')
        # XML controls neither the directory nor the executable name.
        version=None
        tags={n.tag for n in fomod.xml(raw).iter()}
        needs_extender=bool(tags.intersection(game_version.EXTENDER_TAGS))
        if game and game_data and (needs_extender or 'gameDependency' in tags):
            if layout is None or fomod.registered_game(path)==game:
                version=game_version.observe(game,game_data,include_extender=needs_extender,layout=layout)
        physical=None
        if direct_files is True and plugins is None and game and game_data and fomod.registered_game(path)==game:
            paths=set()
            for node in fomod.xml(raw).iter('fileDependency'):
                try:paths.add(fomod.external_dependency(node).subject)
                except (ValueError,RuntimeError):continue
            if layout is None or (layout.game==game and game_version.resolve(game,game_data,layout) is not None):
                physical=file_dependencies.observe(game,game_data,paths)
        report=analyze(raw,plugins,version=version,physical=physical)
    return replace(report,archive_sha256=evidence.baseline,archive_identity=stamp[:5])
