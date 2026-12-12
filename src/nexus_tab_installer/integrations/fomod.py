"""Bounded, conservative XML FOMOD planner for verified ZIP, 7z and RAR archives.

No script execution, no game writes, no external dependency guesses.
Unsupported semantics raise FomodError instead of silently installing.
"""
from __future__ import annotations
from dataclasses import dataclass, replace
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile
import xml.etree.ElementTree as ET
import zipfile

from . import pending_install_recovery as r, recovery_archive as zsafe, game_version as gv, file_dependencies as fd
from nexus_tab_installer.core.settings_transfer import write_new

MAX_XML=1024*1024
MAX_NODES=12000
MAX_OPTIONS=300
MAX_STEPS=40
MAX_GROUPS=100
MAX_RULES=3000
MAX_FILES=10000
MAX_WORK=2000000
GROUPS=('SelectExactlyOne','SelectAtMostOne','SelectAtLeastOne','SelectAll','SelectAny')
TYPES=('Required','Recommended','Optional','NotUsable','CouldBeUsable')
SCHEMA='{http://www.w3.org/2001/XMLSchema-instance}noNamespaceSchemaLocation'
FORMAT='nexus-tab-fomod-selection-v1'
BOUND_FORMAT='nexus-tab-fomod-selection-v2'
BOUND_PREFIX='.nexus-fomod-stage-v2-'
EXTENDER_FORMAT='nexus-tab-fomod-selection-v3'
EXTENDER_PREFIX='.nexus-fomod-stage-v3-'
LOCAL_FORMAT='nexus-tab-fomod-selection-v4'
LOCAL_PREFIX='.nexus-fomod-stage-v4-'
FILE_FORMAT='nexus-tab-fomod-selection-v5'
FILE_PREFIX='.nexus-fomod-stage-v5-'
VERSION_FORMATS=(BOUND_FORMAT,EXTENDER_FORMAT,LOCAL_FORMAT)
BOUND_FORMATS=VERSION_FORMATS+(FILE_FORMAT,)
STAGE_FORMATS=((FILE_PREFIX,FILE_FORMAT),(LOCAL_PREFIX,LOCAL_FORMAT),(EXTENDER_PREFIX,EXTENDER_FORMAT),(BOUND_PREFIX,BOUND_FORMAT))

def receipt_format(bound,files=None):
    if files is not None:return FILE_FORMAT
    if bound is None:return FORMAT
    if 'layout' in bound:return LOCAL_FORMAT
    if 'extender' in bound:return EXTENDER_FORMAT
    return BOUND_FORMAT


class FomodError(ValueError):pass


def require(ok,msg):
    if not ok:raise FomodError(msg)


def shape(node,attrs=(),children=()):
    require(node is not None,'missing XML element')
    require(set(node.attrib)<=set(attrs),'unsupported XML attributes: '+node.tag)
    require(all(c.tag in children for c in node),'unsupported XML element: '+node.tag)
    require(not (node.text or '').strip() and all(not (c.tail or '').strip() for c in node),'unexpected XML text: '+node.tag)


def one(node,tag,required=False):
    items=node.findall(tag)
    require(len(items)<=1 and (not required or items),'missing or repeated '+tag)
    return items[0] if items else None


def text(node,limit=4000):
    require(not node.attrib and len(node)==0,'unsupported text element')
    value=(node.text or '').strip()
    require(len(value)<=limit and not any(ord(c)<32 and c not in '\r\n\t' for c in value),'invalid text')
    return value


def name(node,key='name'):
    value=node.get(key,'')
    require(0<len(value)<=200 and value.strip() and not any(ord(c)<32 for c in value),'invalid name')
    return value


def path_parts(value,*,empty=False,trailing=False):
    require(isinstance(value,str),'missing path')
    value=value.replace('\\','/')
    require(not value.startswith('/'),'absolute XML path')
    if trailing and value.endswith('/'):value=value[:-1]
    if not value and empty:return ()
    return r._relative(value).parts


def xml(raw):
    require(len(raw)<=MAX_XML,'XML size limit')
    try:
        # Decode before inspecting markup, so UTF-16 cannot hide a DTD.
        value=raw.decode('utf-16') if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else raw.decode('utf-8-sig')
        # ElementTree may autodetect UTF-16 even for a Unicode string with
        # embedded NULs. Reject those before scanning or parsing markup.
        require(chr(0) not in value,'embedded NUL in XML')
        require(not re.search(r'<!\s*(?:DOCTYPE|ENTITY)',value,re.I),'DTD/entity declarations refused')
        root=ET.fromstring(value)
    except (UnicodeError,ET.ParseError,RecursionError) as exc:raise FomodError('invalid XML') from exc
    stack=[(root,0)];n=0
    while stack:
        node,depth=stack.pop();n+=1
        require(n<=MAX_NODES and depth<=32,'XML structure limit')
        require(isinstance(node.tag,str) and not node.tag.startswith('{'),'XML namespaces not supported')
        stack.extend((c,depth+1) for c in node)
    require(root.tag=='config','expected config root')
    return root


def ordered(node,tag):
    shape(node,('order',),(tag,))
    order=node.get('order','Ascending')
    require(order in ('Ascending','Descending','Explicit'),'unsupported sort order')
    children=list(node)
    if order!='Explicit':children.sort(key=lambda c:name(c).casefold(),reverse=order=='Descending')
    return children


@dataclass(frozen=True)
class ExternalDependency:
    """Valid syntax, not a verified observation for an installation target."""
    kind:str
    subject:str
    expected:str


EXTERNAL_TAGS=('fileDependency','gameDependency','fommDependency','foseDependency','scriptExtenderDependency')


@dataclass(frozen=True)
class Condition:
    operator:str
    items:tuple

    def evaluate(self,flags,version=None,files=None):
        # Unset flags are unknown; never treat unknown as false/true.
        values=[x.evaluate(flags,version,files) if isinstance(x,Condition) else
                external_value(x,version,files) if isinstance(x,ExternalDependency) else
                (flags[x[0]]==x[1] if x[0] in flags else None) for x in self.items]
        if self.operator=='And':
            return False if False in values else None if None in values else True
        return True if True in values else None if None in values else False


def external_value(predicate,version,files=None):
    if predicate.kind=='fileDependency':
        return files.value(predicate.subject,predicate.expected) if isinstance(files,fd.Observation) else None
    if not isinstance(version,gv.Observation):return None
    if predicate.kind=='gameDependency':
        minimum=gv.version_tuple(predicate.expected)
        return version.version>=minimum if minimum is not None else None
    if predicate.kind in gv.EXTENDER_TAGS and version.extender is not None:
        minimum=gv.extender_minimum(predicate.expected)
        return version.extender.version>=minimum if minimum is not None else None
    return None


def external_dependency(node):
    if node.tag=='fileDependency':
        shape(node,('file','state'))
        require(set(node.attrib)=={'file','state'},'invalid file dependency')
        try:parts=path_parts(node.get('file'))
        except (ValueError,r.RecoveryError) as exc:raise FomodError('invalid dependency path') from exc
        require(node.get('state') in ('Active','Inactive','Missing'),'invalid file dependency state')
        return ExternalDependency(node.tag,'/'.join(parts),node.get('state'))
    shape(node,('version',))
    require(set(node.attrib)=={'version'},'invalid version dependency')
    value=node.get('version')
    require(re.fullmatch(r'[0-9]{1,10}(?:\.[0-9]{1,10}){0,3}',value) is not None,'invalid dependency version')
    return ExternalDependency(node.tag,'',value)


def condition(node):
    shape(node,('operator',),('flagDependency','dependencies')+EXTERNAL_TAGS)
    op=node.get('operator','And');require(op in ('And','Or'),'unsupported condition operator')
    items=[]
    for child in node:
        if child.tag=='dependencies':items.append(condition(child))
        elif child.tag in EXTERNAL_TAGS:items.append(external_dependency(child))
        else:
            shape(child,('flag','value'))
            require('value' in child.attrib and len(child.get('value'))<=200,'invalid flag value')
            items.append((name(child,'flag'),child.get('value')))
    return Condition(op,tuple(items))


def has_external(cond):
    return any(isinstance(x,ExternalDependency) or isinstance(x,Condition) and has_external(x)
               for x in cond.items)


def validate_external_groups(cond):
    # Do not let an empty group mask external requirements.
    require(bool(cond.items),'empty group in external dependency expression')
    for item in cond.items:
        if isinstance(item,Condition):validate_external_groups(item)


def checked_condition(node):
    cond=condition(node)
    if has_external(cond):validate_external_groups(cond)
    return cond


def unknown_condition_reason(cond):
    return 'external_dependency' if has_external(cond) else 'unknown_flag'


def module_condition(node):
    cond=checked_condition(node)
    def check(group,under_or=False):
        require(bool(group.items) or (group.operator=='And' and not under_or),
                'empty module dependency disjunction unsupported')
        for child in group.items:
            if isinstance(child,Condition):check(child,under_or or group.operator=='Or')
    check(cond)
    return cond


@dataclass(frozen=True)
class Rule:
    kind:str
    source:tuple
    destination:tuple
    priority:int
    always:bool
    usable:bool


def boolean(value):
    require(value in ('true','false','1','0'),'invalid boolean')
    return value in ('true','1')


def rules(node):
    if node is None:return ()
    shape(node,(),('file','folder'))
    result=[]
    for child in node:
        shape(child,('source','destination','priority','alwaysInstall','installIfUsable'))
        require('source' in child.attrib,'explicit source required')
        folder=child.tag=='folder'
        src=path_parts(child.get('source'),trailing=folder)
        # XML 5.0, MO2 and Nexus installer preserve the source-relative
        # path when destination is absent. An explicit empty destination
        # is different: install at the payload root.
        if 'destination' not in child.attrib:
            dst=src
        else:
            raw=child.get('destination').replace('\\','/')
            dst=path_parts(raw,empty=True,trailing=True)
            if not folder and (not raw or raw.endswith('/')):dst=dst+(src[-1],)
        priority=child.get('priority','0')
        require(re.fullmatch(r'-?[0-9]{1,9}',priority) is not None,'invalid priority')
        result.append(Rule(child.tag,src,dst,int(priority),boolean(child.get('alwaysInstall','false')),
                           boolean(child.get('installIfUsable','false'))))
    return tuple(result)


@dataclass(frozen=True)
class Option:
    id:str
    name:str
    description:str
    kind:str
    flags:tuple
    rules:tuple
    type_patterns:tuple=()


@dataclass(frozen=True)
class Group:
    id:str
    name:str
    kind:str
    options:tuple


@dataclass(frozen=True)
class Step:
    name:str
    visible:Condition|None
    groups:tuple


@dataclass(frozen=True)
class Config:
    title:str
    required:tuple
    steps:tuple
    conditional:tuple
    module:Condition|None=None


def plugin_type(node):
    shape(node,('name',))
    kind=node.get('name')
    require(kind in TYPES,'unsupported plugin type')
    require(kind!='CouldBeUsable','dynamic usability unsupported')
    return kind


def type_descriptor(node):
    shape(node,(),('type','dependencyType'))
    static=one(node,'type')
    dynamic=one(node,'dependencyType')
    require((static is None)!=(dynamic is None),'exactly one type descriptor required')
    if static is not None:return plugin_type(static),()
    shape(dynamic,(),('defaultType','patterns'))
    default=plugin_type(one(dynamic,'defaultType',True))
    patterns=one(dynamic,'patterns',True)
    shape(patterns,(),('pattern',))
    require(bool(len(patterns)),'empty type patterns')
    result=[]
    for item in patterns:
        shape(item,(),('dependencies','type'))
        result.append((checked_condition(one(item,'dependencies',True)),plugin_type(one(item,'type',True))))
    return default,tuple(result)


def condition_flags(cond):
    for item in cond.items:
        if isinstance(item,Condition):yield from condition_flags(item)
        elif not isinstance(item,ExternalDependency):yield item[0]


def validate_type_flags(steps):
    # Engines differ on same-page dynamic types. Only previously completed
    # steps can supply a dynamic type flag in this conservative subset.
    later=set()
    for step in reversed(steps):
        options=[o for g in step.groups for o in g.options]
        later.update(key for o in options for key,_ in o.flags)
        for option in options:
            for cond,_ in option.type_patterns:
                require(not later.intersection(condition_flags(cond)),
                        'same or later step type dependency unsupported')


def resolve_type(option,flags,version=None,files=None):
    for cond,kind in option.type_patterns:
        value=cond.evaluate(flags,version,files)
        if value is None:return None,unknown_condition_reason(cond)
        if value:return kind,None
    return option.kind,None


def parse(raw):
    root=xml(raw)
    shape(root,(SCHEMA,),('moduleName','moduleImage','moduleDependencies','requiredInstallFiles','installSteps','conditionalFileInstalls'))
    title_node=one(root,'moduleName')
    title='FOMOD'
    if title_node is not None:
        require(set(title_node.attrib)<= {'position','colour'} and len(title_node)==0,'invalid module name')
        title=(title_node.text or '').strip()[:200] or title
    image=one(root,'moduleImage')
    if image is not None:shape(image,('path','showImage','showFade','height'))
    deps=one(root,'moduleDependencies')
    module=module_condition(deps) if deps is not None else None
    required=rules(one(root,'requiredInstallFiles'))
    steps_node=one(root,'installSteps');steps=[];option_count=group_count=0;rule_count=len(required)
    if steps_node is not None:
        for i,s in enumerate(ordered(steps_node,'installStep')):
            shape(s,('name',),('visible','optionalFileGroups'))
            visible=one(s,'visible')
            groups=[]
            for j,g in enumerate(ordered(one(s,'optionalFileGroups',True),'group')):
                shape(g,('name','type'),('plugins',))
                kind=g.get('type');require(kind in GROUPS,'unsupported selection group')
                options=[]
                for k,p in enumerate(ordered(one(g,'plugins',True),'plugin')):
                    shape(p,('name',),('description','image','files','conditionFlags','typeDescriptor'))
                    desc=one(p,'description');image=one(p,'image')
                    if image is not None:shape(image,('path',))
                    typ,type_patterns=type_descriptor(one(p,'typeDescriptor',True))
                    flags=[];fn=one(p,'conditionFlags')
                    if fn is not None:
                        shape(fn,(),('flag',))
                        for f in fn:
                            require(set(f.attrib)=={'name'} and not len(f),'invalid flag')
                            val=f.text or ''
                            require(len(val)<=200,'flag value limit')
                            flags.append((name(f),val))
                        require(len({x[0] for x in flags})==len(flags),'duplicate option flag')
                    rr=rules(one(p,'files'));rule_count+=len(rr)
                    option_count+=1
                    options.append(Option(f'{i}:{j}:{k}',name(p),text(desc) if desc is not None else '',typ,tuple(flags),rr,type_patterns))
                require(bool(options),'empty group')
                group_count+=1
                groups.append(Group(f'{i}:{j}',name(g),kind,tuple(options)))
            require(bool(groups),'empty step')
            steps.append(Step(name(s),checked_condition(visible) if visible is not None else None,tuple(groups)))
    validate_type_flags(steps)
    conditional=[]
    cond=one(root,'conditionalFileInstalls')
    if cond is not None:
        shape(cond,(),('patterns',));patterns=one(cond,'patterns',True)
        shape(patterns,(),('pattern',))
        for p in patterns:
            shape(p,(),('dependencies','files'))
            rr=rules(one(p,'files',True));rule_count+=len(rr)
            conditional.append((checked_condition(one(p,'dependencies',True)),rr))
    require(len(steps)<=MAX_STEPS and group_count<=MAX_GROUPS and option_count<=MAX_OPTIONS and rule_count<=MAX_RULES,'FOMOD complexity limit')
    require(bool(required or steps or conditional),'empty installer')
    return Config(title,required,tuple(steps),tuple(conditional),module)


@dataclass(frozen=True)
class Source:
    archive:Path
    sha256:str
    stamp:tuple
    config_path:str
    config_sha256:str
    config:Config
    members:tuple
    version:gv.Observation|None=None
    file_evidence:fd.Observation|None=None


@contextmanager
def _zip(path,expected,budget):
    require(isinstance(expected,str) and r.HASH.fullmatch(expected) is not None,'verified archive baseline required')
    initial=r._info(path)
    require(stat.S_ISREG(initial.st_mode) and initial.st_nlink==1 and initial.st_ino and
            0<initial.st_size<=zsafe.MAX_ARCHIVE and path.suffix.casefold()=='.zip','unsupported ZIP')
    stamp=r._stamp(initial)
    with path.open('rb') as f:
        opened=os.fstat(f.fileno())
        require(r._handle_matches(opened,initial),'archive changed')
        h=hashlib.sha256()
        while chunk:=f.read(1024*1024):budget.tick(len(chunk));h.update(chunk)
        require(h.hexdigest()==expected,'archive SHA-256 mismatch')
        count,offset=zsafe._central_directory(f,initial.st_size)
        with zipfile.ZipFile(f,'r') as z:
            index=zsafe._index(z,count,offset,budget)
            yield z,index,stamp
        require(r._stamp(os.fstat(f.fileno()))==r._stamp(opened) and r._stamp(r._info(path))==stamp,'archive changed')


@dataclass(frozen=True)
class _ExpandedEntry:
    filename:str
    file_size:int
    path:Path
    stamp:tuple


class _ExpandedReader:
    @contextmanager
    def open(self,entry):
        info=r._info(entry.path)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and
                r._stamp(info)==entry.stamp,'expanded member changed')
        with entry.path.open('rb') as stream:
            opened=os.fstat(stream.fileno())
            require(r._handle_matches(opened,info),'expanded member changed before read')
            yield stream
            require(r._stamp(os.fstat(stream.fileno()))==r._stamp(opened) and
                    r._stamp(r._info(entry.path))==entry.stamp,'expanded member changed during read')


@contextmanager
def _open_source(path,expected,budget,parent=None):
    if path.suffix.casefold()=='.zip':
        with _zip(path,expected,budget) as opened:
            yield opened
        return
    require(path.suffix.casefold() in ('.7z','.rar'),'unsupported FOMOD archive format')
    require(isinstance(expected,str) and r.HASH.fullmatch(expected) is not None,'verified archive baseline required')
    require(parent is not None,'isolated staging parent required for compressed FOMOD source')
    parent=r._absolute(parent);r._directory(parent)
    require(not r._overlaps(parent,path),'archive overlaps staging parent')
    initial=r._info(path)
    require(stat.S_ISREG(initial.st_mode) and initial.st_nlink==1 and initial.st_ino and
            0<initial.st_size<=zsafe.MAX_ARCHIVE,'unsafe or excessive compressed FOMOD archive')
    stamp=r._stamp(initial)
    from nexus_tab_installer.downloads import archives
    from nexus_tab_installer.downloads.transfer import DownloadError
    with tempfile.TemporaryDirectory(prefix='.nexus-fomod-expand-',dir=parent) as tmp:
        try:
            expanded,details=archives.stage_archive(path,Path(tmp),expected_identity=stamp[:5],
                expected_sha256=expected,max_unpacked=zsafe.MAX_EXPANDED,charge=budget.tick)
        except DownloadError as exc:
            raise FomodError('FOMOD archive verification or extraction failed') from exc
        # The shared extractor has already validated names, links, sizes and
        # expansion. Keep only a local index, never an expanded path in Source.
        index={};total=0
        stack=[expanded];entries=0
        while stack:
            folder=stack.pop();r._directory(folder)
            with os.scandir(folder) as listing:
                for child in listing:
                    budget.tick();entries+=1
                    require(entries<=100000,'expanded tree limit')
                    member=Path(child.path);info=r._info(member)
                    if stat.S_ISDIR(info.st_mode):
                        stack.append(member);continue
                    require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_ino,'unsafe expanded file')
                    filename=member.relative_to(expanded).as_posix()
                    key=tuple(p.casefold() for p in r._relative(filename).parts)
                    require(key not in index,'duplicate expanded file')
                    index[key]=_ExpandedEntry(filename,info.st_size,member,r._stamp(info))
                    total+=info.st_size
                    require(len(index)<=zsafe.MAX_ENTRIES and total<=zsafe.MAX_EXPANDED,'expanded data limit')
        require(len(index)==details['files'] and total==details['bytes'],'expanded inventory changed')
        require(r._stamp(r._info(path))==stamp,'archive changed during expansion')
        yield _ExpandedReader(),index,stamp
        require(r._stamp(r._info(path))==stamp,'archive changed during preparation')


def _load_open(path,expected,z,index,stamp,budget):
    configs=[i for k,i in index.items() if k[-2:]==('fomod','moduleconfig.xml')]
    require(len(configs)==1,'exactly one ModuleConfig.xml required')
    info=configs[0]
    require(info.file_size<=MAX_XML,'XML size limit')
    with z.open(info) as f:raw=f.read(MAX_XML+1)
    budget.tick(len(raw))
    require(len(raw)==info.file_size,'XML member size mismatch')
    config=parse(raw)
    prefix=tuple(info.filename.split('/')[:-2])
    members=[]
    for key,i in index.items():
        parts=tuple(i.filename.split('/'))
        if parts[:len(prefix)]==prefix:
            rel=parts[len(prefix):]
            if rel and rel[0].casefold()!='fomod':members.append(('/'.join(rel),i.filename,i.file_size))
    return Source(path,expected,stamp,info.filename,hashlib.sha256(raw).hexdigest(),config,tuple(sorted(members)))


def load(path,expected,*,staging_parent=None,max_bytes=r.MAX_BYTES,max_seconds=r.MAX_SECONDS):
    path=r._absolute(path);budget=r.Budget(max_bytes,max_seconds)
    with _open_source(path,expected,budget,staging_parent) as (z,index,stamp):
        return _load_open(path,expected,z,index,stamp,budget)


def conditions_of(config):
    if config.module is not None:yield config.module
    for cond,_ in config.conditional:yield cond
    for step in config.steps:
        if step.visible is not None:yield step.visible
        for group in step.groups:
            for option in group.options:
                for cond,_ in option.type_patterns:yield cond


def file_paths(config):
    # Only predicates for which this physical-only provider has semantics.
    def walk(cond):
        for item in cond.items:
            if isinstance(item,Condition):yield from walk(item)
            elif (isinstance(item,ExternalDependency) and item.kind=='fileDependency'
                  and item.expected=='Missing' and fd.physical_predicate(item.subject)):
                yield item.subject
    return tuple(sorted({path for cond in conditions_of(config) for path in walk(cond)}))


def uses_game_version(config,kinds=('gameDependency',)):
    def contains(cond):
        return cond is not None and any(
            contains(item) if isinstance(item,Condition) else
            isinstance(item,ExternalDependency) and item.kind in kinds
            for item in cond.items)
    return (contains(config.module) or any(contains(c) for c,_ in config.conditional) or
            any(contains(step.visible) or any(contains(c) for g in step.groups
                for o in g.options for c,_ in o.type_patterns) for step in config.steps))


def registered_game(path):
    # Read only this session's metadata, without scanning unrelated libraries.
    from nexus_tab_installer.core.session_library import MANIFEST,local_record_digest
    from nexus_tab_installer.core.game_profiles import valid_game
    try:
        record,_=r._record(path.parent/MANIFEST,r.Budget(8*1024**2,r.MAX_SECONDS))
        rows=record.get('files')
        if not isinstance(rows,list):return None
        matches=[row for row in rows if isinstance(row,dict) and
                 isinstance(row.get('name'),str) and row['name'].casefold()==path.name.casefold()]
        if len(matches)!=1:return None
        row=matches[0]
        if (row['name']!=path.name or row.get('bytes')!=path.stat().st_size or
            not valid_game(row.get('game'))):return None
        if row.get('origin')=='local':
            if not local_record_digest(row):return None
        elif any(type(row.get(k)) is not int or row[k]<=0 for k in ('mod_id','file_id')):return None
        return row['game']
    except (OSError,ValueError,TypeError,RuntimeError):return None


def load_registered(path,store,*,staging_parent=None,game_data=None,expected_game=None,layout=None,direct_files=False):
    path=Path(path).expanduser().absolute()
    evidence=store.status(path)
    require(evidence.state=='verified' and evidence.sha256==evidence.baseline and bool(evidence.baseline),'verified archive baseline required')
    source=load(path,evidence.baseline,staging_parent=staging_parent)
    needs_extender=uses_game_version(source.config,gv.EXTENDER_TAGS)
    if game_data and (needs_extender or uses_game_version(source.config)):
        game=registered_game(path)
        if game and (not expected_game or game==expected_game):
            version=gv.observe(game,game_data,include_extender=needs_extender,layout=layout)
            if version is not None and registered_game(path)==game:
                source=replace(source,version=version)
    if direct_files is True and game_data:
        paths=file_paths(source.config)
        game=registered_game(path) if paths else None
        if game and (not expected_game or game==expected_game) and (layout is None or
                (layout.game==game and gv.resolve(game,game_data,layout) is not None)):
            observation=fd.observe(game,game_data,paths)
            if observation is not None and registered_game(path)==game:
                source=replace(source,file_evidence=observation)
    return source


@dataclass(frozen=True)
class Evaluation:
    groups:tuple
    selected:tuple
    errors:tuple
    rules:tuple


def evaluate(config,selected,version=None,files=None):
    known={o.id for s in config.steps for g in s.groups for o in g.options}
    require(isinstance(selected,(list,tuple,set,frozenset)) and len(selected)<=MAX_OPTIONS and
            all(isinstance(x,str) and x in known for x in selected) and len(set(selected))==len(selected),'invalid selections')
    # Module requirements precede every choice and even required files.
    if config.module is not None and config.module.evaluate({},version,files) is not True:
        return Evaluation((),(),('module_dependency',),())
    chosen=set(selected);used=set();flags={};active=[];errors=[];rr=list(config.required)
    for step in config.steps:
        visible=step.visible.evaluate(flags,version,files) if step.visible is not None else True
        if visible is None:
            errors.append(unknown_condition_reason(step.visible));continue
        if not visible:continue
        step_flags={}
        for group in step.groups:
            options=[]
            for option in group.options:
                kind,reason=resolve_type(option,flags,version,files)
                if kind is None:
                    errors.append(reason)
                    kind='NotUsable'
                options.append(replace(option,kind=kind,type_patterns=()))
            g=replace(group,options=tuple(options))
            active.append((step.name,g))
            available={o.id for o in g.options if o.kind!='NotUsable'}
            required={o.id for o in g.options if o.kind=='Required'}
            if g.kind=='SelectAll':required|=available
            ids={o.id for o in g.options}
            picks=(chosen&ids)|required
            if picks-available:errors.append('unusable_selection')
            picks &= available
            used.update(picks)
            n=len(picks)
            if (g.kind=='SelectExactlyOne' and n!=1 or g.kind=='SelectAtMostOne' and n>1 or
                g.kind=='SelectAtLeastOne' and n<1 or g.kind=='SelectAll' and available!=ids):
                errors.append('group_selection')
            for o in g.options:
                for rule in o.rules:
                    if o.id in picks or rule.always or rule.usable and o.kind!='NotUsable':rr.append(rule)
                if o.id in picks:
                    for key,val in o.flags:
                        if key in step_flags and step_flags[key]!=val or key in flags and flags[key]!=val:
                            errors.append('conflicting_flags')
                        step_flags[key]=val
        flags.update(step_flags)
    for cond,entries in config.conditional:
        value=cond.evaluate(flags,version,files)
        if value is None:errors.append(unknown_condition_reason(cond))
        elif value:rr.extend(entries)
    if chosen-used:errors.append('hidden_selection')
    return Evaluation(tuple(active),tuple(sorted(used)),tuple(sorted(set(errors))),tuple(rr))


@dataclass(frozen=True)
class Placement:
    source:str
    destination:str
    size:int
    priority:int
    alternatives:int


@dataclass(frozen=True)
class Plan:
    source:Source
    selected:tuple
    rows:tuple
    errors:tuple

    @property
    def ready(self):return bool(self.rows) and not self.errors
    @property
    def bytes(self):return sum(r.size for r in self.rows)


def plan(source,selected):
    ev=evaluate(source.config,selected,source.version,source.file_evidence)
    errors=set(ev.errors);members={tuple(x.casefold() for x in rel.split('/')):(rel,full,size) for rel,full,size in source.members}
    destinations={};ambiguous=set();work=0
    for rule in ev.rules:
        key=tuple(x.casefold() for x in rule.source)
        if rule.kind=='file':
            entries=[(key,members[key])] if key in members else []
        else:
            work+=len(members);require(work<=MAX_WORK,'mapping work limit')
            entries=[(k,v) for k,v in members.items() if len(k)>len(key) and k[:len(key)]==key]
        if not entries:errors.add('missing_source');continue
        for k,(rel,full,size) in entries:
            work+=1;require(work<=MAX_WORK,'mapping work limit')
            dst=rule.destination+(tuple(rel.split('/')[len(key):]) if rule.kind=='folder' else ())
            dest='/'.join(dst);r._relative(dest)
            if dst[0].casefold() in ('fomod','data') or Path(dest).suffix.casefold() in ('.exe','.bat','.cmd','.ps1','.msi','.scr','.com'):
                errors.add('unsupported_destination')
            dkey=tuple(x.casefold() for x in dst)
            prev=destinations.get(dkey)
            if prev:
                if prev.destination!=dest:errors.add('case_collision')
                # Only competing sources at the highest priority can make
                # the final mapping ambiguous. A later higher rule supersedes
                # both the previous winner and its ambiguity. Keep bounded
                # state per destination, not a list of all candidate rules.
                if rule.priority>prev.priority:
                    ambiguous.discard(dkey)
                    destinations[dkey]=Placement(full,dest,size,rule.priority,prev.alternatives+1)
                elif rule.priority==prev.priority:
                    if prev.source!=full:ambiguous.add(dkey)
                    # Stable diagnostic preview even if this plan is blocked.
                    if (full,dest)<(prev.source,prev.destination):
                        destinations[dkey]=Placement(full,dest,size,rule.priority,prev.alternatives+1)
                    else:
                        destinations[dkey]=replace(prev,alternatives=prev.alternatives+1)
                else:
                    destinations[dkey]=replace(prev,alternatives=prev.alternatives+1)
            else:destinations[dkey]=Placement(full,dest,size,rule.priority,0)
            require(len(destinations)<=MAX_FILES,'placement limit')
    if ambiguous:errors.add('equal_priority_collision')
    prefixes={}
    for key,row in destinations.items():
        if any(key[:i] in destinations for i in range(1,len(key))):errors.add('path_collision')
        parts=tuple(row.destination.split('/'))
        for i in range(1,len(key)):
            if prefixes.setdefault(key[:i],parts[:i])!=parts[:i]:errors.add('case_collision')
    rows=tuple(sorted(destinations.values(),key=lambda x:x.destination.casefold()))
    if source.file_evidence is not None and fd.overlaps_destinations(source.file_evidence,[row.destination for row in rows]):
        errors.add('dependency_overlap')
    if not rows:errors.add('empty_plan')
    if sum(x.size for x in rows)>zsafe.MAX_EXPANDED:errors.add('size_limit')
    return Plan(source,ev.selected,rows,tuple(sorted(errors)))


@dataclass(frozen=True)
class Prepared:
    stage:Path
    receipt:Path
    files:int
    size:int


def prepare(approved,parent,*,confirmed=False,max_bytes=r.MAX_BYTES,max_seconds=r.MAX_SECONDS):
    require(confirmed is True and isinstance(approved,Plan) and approved.ready,'explicit valid confirmation required')
    source=approved.source;parent=r._absolute(parent)
    r._directory(parent)
    budget=r.Budget(max_bytes,max_seconds)
    bound=gv.binding(source.version) if source.version is not None else None
    files=fd.binding(source.file_evidence) if source.file_evidence is not None else None
    if files is not None:
        require(not r._overlaps(parent,source.file_evidence.target),'staging overlaps bound target')
        require(registered_game(source.archive)==files['game'] and
                fd.verify_binding(files,source.file_evidence.target),'file dependency or archive registration changed')
        require(tuple(row['path'] for row in files['files'])==file_paths(source.config),'file dependency set changed')
        require(bound is None or (bound['game']==files['game'] and bound['data']==files['target']),'inconsistent dependency targets')
    if bound is not None:
        require(not r._overlaps(parent,source.version.game_root),'staging overlaps bound game')
        require(registered_game(source.archive)==source.version.game and
                gv.verify_binding(bound,source.version.data),'game version or archive registration changed')
    # Rebuild from the same verified bytes, not a mutable XML/UI plan.
    with _open_source(source.archive,source.sha256,budget,parent) as (z,index,stamp):
        fresh=_load_open(source.archive,source.sha256,z,index,stamp,budget)
        fresh=replace(fresh,version=source.version,file_evidence=source.file_evidence)
        require(fresh==source and plan(fresh,approved.selected)==approved,'stale FOMOD plan')
        require(approved.bytes<=budget.remaining,'verification byte limit')
        prefix=next((prefix for prefix,kind in STAGE_FORMATS if kind==receipt_format(bound,files)),'.nexus-fomod-stage-')
        stage=Path(tempfile.mkdtemp(prefix=prefix,dir=parent))
        hashes=[]
        for row in approved.rows:
            budget.tick()
            dest=stage/r._relative(row.destination)
            dest.parent.mkdir(parents=True,exist_ok=True);r._directory(dest.parent)
            info=index[tuple(p.casefold() for p in row.source.split('/'))]
            h=hashlib.sha256();size=0
            with z.open(info) as src,dest.open('xb') as out:
                while chunk:=src.read(1024*1024):
                    budget.tick(len(chunk));size+=len(chunk)
                    require(size<=row.size,'member exceeds declared size')
                    h.update(chunk);out.write(chunk)
                out.flush();os.fsync(out.fileno())
            require(size==row.size,'member size mismatch')
            hashes.append({'source':row.source,'path':row.destination,'sha256':h.hexdigest(),'size':size})
    # Outside the payload tree, never copied to the game. A failed operation
    # retains its isolated folder for manual inspection, never auto-deletes.
    final=r.Budget(max_bytes,max_seconds)
    for row in hashes:
        require(final.digest(stage/r._relative(row['path']))[0]==row['sha256'],'staging changed before publication')
    receipt=stage.with_name(stage.name+'.json')
    record={'format':receipt_format(bound,files),
            'archive_sha256':source.sha256,'config_sha256':source.config_sha256,
            'config_path':source.config_path,'selected':list(approved.selected),'files':hashes}
    if bound is not None:
        require(registered_game(source.archive)==source.version.game and
                gv.verify_binding(bound,source.version.data),'game version or archive registration changed')
        record['game_binding']=bound
    if files is not None:
        require(registered_game(source.archive)==files['game'] and
                fd.verify_binding(files,source.file_evidence.target),'file dependency or archive registration changed')
        record['file_binding']=files
    write_new(receipt,record,8*1024**2)
    return Prepared(stage,receipt,len(hashes),approved.bytes)



def validate_recipe(record):
    fields={'format','archive_sha256','config_sha256','config_path','selected','files'}
    require(isinstance(record,dict) and (
            record.get('format')==FORMAT and set(record)==fields or
            record.get('format') in VERSION_FORMATS and set(record)==fields|{'game_binding'} or
            record.get('format')==FILE_FORMAT and set(record) in (fields|{'file_binding'},fields|{'file_binding','game_binding'})),
            'invalid selection receipt')
    if record['format'] in BOUND_FORMATS:
        try:
            bound=gv.validate_binding(record['game_binding']) if 'game_binding' in record else None
            files=fd.validate_binding(record['file_binding']) if 'file_binding' in record else None
            require(receipt_format(bound,files)==record['format'],'invalid bound receipt format')
            if files is not None:
                require(all(fd.physical_predicate(row['path']) for row in files['files']),'unsupported physical dependency')
                require(bound is None or (bound['game']==files['game'] and bound['data']==files['target']),
                        'inconsistent dependency targets')
        except (ValueError,TypeError,RuntimeError) as exc:raise FomodError('invalid dependency binding') from exc
    for key in ('archive_sha256','config_sha256'):
        require(isinstance(record[key],str) and r.HASH.fullmatch(record[key]),'invalid receipt hash')
    cp=r._relative(record['config_path'])
    require(tuple(p.casefold() for p in cp.parts[-2:])==('fomod','moduleconfig.xml'),'invalid config path')
    ids=record['selected']
    require(isinstance(ids,list) and len(ids)<=MAX_OPTIONS and all(isinstance(x,str) and re.fullmatch(r'[0-9]{1,3}:[0-9]{1,3}:[0-9]{1,3}',x) for x in ids)
            and ids==sorted(set(ids)),'invalid saved selections')
    rows=record['files']
    require(isinstance(rows,list) and 0<len(rows)<=MAX_FILES,'invalid receipt files')
    seen=set();total=0
    for row in rows:
        require(isinstance(row,dict) and set(row)=={'source','path','sha256','size'},'invalid receipt row')
        r._relative(row['source']);rel=r._relative(row['path'])
        key=tuple(x.casefold() for x in rel.parts)
        require(key not in seen,'duplicate receipt path');seen.add(key)
        require(isinstance(row['sha256'],str) and r.HASH.fullmatch(row['sha256']) and
                type(row['size']) is int and row['size']>=0,'invalid file evidence')
        total+=row['size']
    require(total<=zsafe.MAX_EXPANDED and not any(k[:i] in seen for k in seen for i in range(1,len(k))),'invalid receipt tree')
    if 'file_binding' in record:
        deps=record['file_binding']['files']
        evidence=fd.Observation(record['file_binding']['game'],Path(record['file_binding']['target']),(),
                                tuple(fd.File(row['path'],row['state']) for row in deps))
        require(not fd.overlaps_destinations(evidence,[row['path'] for row in rows]),'dependency overlaps output')
    return record


def read_recipe(path):
    data,_=r._record(r._absolute(path),r.Budget(8*1024**2,r.MAX_SECONDS))
    return validate_recipe(data)


def from_recipe(source,record):
    record=validate_recipe(record)
    require((source.sha256,source.config_sha256,source.config_path)==
            (record['archive_sha256'],record['config_sha256'],record['config_path']),'recipe archive mismatch')
    require(record.get('game_binding')==(gv.binding(source.version) if source.version is not None else None),
            'recipe game version or target changed')
    require(record.get('file_binding')==(fd.binding(source.file_evidence) if source.file_evidence is not None else None),
            'recipe file dependency or target changed')
    approved=plan(source,record['selected'])
    require(approved.ready and list(approved.selected)==record['selected'] and
            [(x.source,x.destination,x.size) for x in approved.rows]==
            [(x['source'],x['path'],x['size']) for x in record['files']],'recipe mapping changed')
    return approved


def validate_stage_recipe(stage,recipe):
    name=stage.name.casefold()
    expected=next((kind for prefix,kind in STAGE_FORMATS if name.startswith(prefix)),FORMAT)
    require(expected==recipe['format'],'FOMOD staging format mismatch')


def check_recipe_target(recipe,target,*,full=True):
    bound=recipe.get('game_binding') if recipe is not None else None
    if bound is not None:
        require(gv.verify_binding(bound,target,full=full),'FOMOD game version or target changed')
    files=recipe.get('file_binding') if recipe is not None else None
    if files is not None:
        require(fd.verify_binding(files,target,full=full),'FOMOD file dependencies or target changed')


def for_install(stage,records):
    """Use only the exact prepared files in a direct-install journal."""
    stage=r._absolute(stage)
    marker=stage.name.casefold().startswith('.nexus-fomod-stage-')
    receipt=stage.with_name(stage.name+'.json')
    if not marker:return None
    recipe=read_recipe(receipt)
    validate_stage_recipe(stage,recipe)
    expected={row['path']:row['sha256'] for row in recipe['files']}
    for row in recipe['files']:
        info=r._info(stage/r._relative(row['path']))
        require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_size==row['size'],'prepared size changed')
    observed={row['path']:row['new_hash'] for row in records}
    require(expected==observed,'prepared FOMOD files changed')
    return recipe


def rebuild_pending(journal,mid,archive,store,parent,record,*,prefix=''):
    """Recreate the same FOMOD choices; use the existing recovery executor."""
    with r.managed_install._lock:
        require(not prefix,'FOMOD recovery uses the saved mapping, not a prefix')
        root,parent=r._absolute(journal),r._absolute(parent)
        budget=r.Budget(r.MAX_BYTES,r.MAX_SECONDS)
        work,current,receipt,target,rows=r._read_plan(root,mid,budget)
        require(current==record,'installation plan changed')
        r._directory(parent)
        require(not r._overlaps(parent,target) and not r._overlaps(parent,root),
                'staging overlaps protected location')
        other=r._other_journals(root,mid,target,current['installed_at_ns'],budget)
        recipe=validate_recipe(current['fomod'])
        check_recipe_target(recipe,target)
        bound=recipe.get('game_binding')
        files=recipe.get('file_binding')
        layout=gv.saved_layout(bound['game'],bound['layout']) if bound and 'layout' in bound else None
        evidence=bound or files
        approved=from_recipe(load_registered(archive,store,staging_parent=parent,
            game_data=target if evidence else None,expected_game=evidence['game'] if evidence else None,
            layout=layout,direct_files=files is not None),recipe)
        expected={row['path']:row['new_hash'] for row in rows}
        require(expected=={row['path']:row['sha256'] for row in recipe['files']},'intent and recipe differ')
        # Check again before creating any files, not just at final inspection.
        fresh=r._read_plan(root,mid,budget)
        require(fresh[2]==receipt and fresh[3]==target,'installation plan changed')
        require(r._other_journals(root,mid,target,current['installed_at_ns'],budget)==other,
                'other installation journal changed')
        prepared=prepare(approved,parent,confirmed=True)
        require(read_recipe(prepared.receipt)==recipe,'recreated FOMOD hashes differ')
        recovered=r.inspect(root,mid,'complete',stage=prepared.stage)
        require(recovered.ready and recovered.intent_stamp==receipt and recovered.other_receipts==other,
                'recovery plan blocked or changed')
        return zsafe.PreparedArchive(prepared.stage,approved.source.sha256,prepared.files,prepared.size,recovered)



@dataclass(frozen=True)
class TargetFile:
    path:str
    expected:str
    current:str|None
    stamp:tuple|None
    action:str


@dataclass(frozen=True)
class TargetPreview:
    stage:Path
    target:Path
    receipt:tuple
    rows:tuple

    @property
    def ready(self):return bool(self.rows)


def inspect_target(stage,target,*,max_bytes=r.MAX_BYTES,max_seconds=r.MAX_SECONDS):
    """Compare exact prepared layout with a separate, existing target. Read-only."""
    with r.managed_install._lock:
        stage,target=r._absolute(stage),r._absolute(target)
        require(stage.name.casefold().startswith('.nexus-fomod-stage-'),'FOMOD staging required')
        r._directory(stage);r._directory(target)
        require(not r._overlaps(stage,target),'overlapping staging and target')
        budget=r.Budget(max_bytes,max_seconds)
        receipt_path=stage.with_name(stage.name+'.json')
        record,receipt=r._record(receipt_path,budget)
        recipe=validate_recipe(record)
        validate_stage_recipe(stage,recipe)
        check_recipe_target(recipe,target)
        expected={row['path']:(row['sha256'],row['size']) for row in recipe['files']}
        actual=set();stack=[stage];entries=0
        while stack:
            folder=stack.pop();r._directory(folder)
            with os.scandir(folder) as children:
                for child in children:
                    budget.tick();entries+=1
                    require(entries<=30000,'staging tree limit')
                    path=Path(child.path);info=r._info(path)
                    if stat.S_ISDIR(info.st_mode):
                        stack.append(path);continue
                    rel=path.relative_to(stage).as_posix()
                    require(rel in expected and rel not in actual,'unexpected staging file')
                    require(info.st_size==expected[rel][1] and budget.digest(path)[0]==expected[rel][0],'prepared bytes changed')
                    actual.add(rel)
        require(actual==set(expected),'prepared files missing')
        rows=[]
        for path,(sha,_) in sorted(expected.items()):
            value,stamp=budget.digest(target/r._relative(path))
            rows.append(TargetFile(path,sha,value,stamp,'add' if value is None else 'same' if value==sha else 'replace'))
        require(r._record(receipt_path,budget)[1]==receipt,'recipe changed')
        check_recipe_target(recipe,target,full=False)
        return TargetPreview(stage,target,receipt,tuple(rows))


def validate_target_records(preview,stage,target,records):
    """Check the target snapshot against the installer's own immediately read hashes."""
    require(isinstance(preview,TargetPreview) and preview.ready and
            preview.stage==stage and preview.target==target,'wrong FOMOD target preview')
    require({x.path:(x.expected,x.current) for x in preview.rows}==
            {x['path']:(x['new_hash'],x['old_hash']) for x in records},'target changed since preview')
    receipt=stage.with_name(stage.name+'.json')
    record,stamp=r._record(receipt,r.Budget(8*1024**2,r.MAX_SECONDS))
    require(stamp==preview.receipt,'selection receipt changed')
    recipe=validate_recipe(record)
    validate_stage_recipe(stage,recipe)
    check_recipe_target(recipe,target)
