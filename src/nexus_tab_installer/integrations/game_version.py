"""Read-only, target-bound Windows executable version observations.

No game process is started. Only a declared executable inside the selected local game root can be examined. File version
metadata is not publisher authentication or permission to install.
"""
from dataclasses import dataclass, replace
from pathlib import Path
import ctypes
import hashlib
import os
import re
import stat
from . import pending_install_recovery as r, extender_core

from .game_adapters import EXECUTABLES, EXTENDERS, LocalLayout, resolve, saved_layout

EXTENDER_TAGS=('foseDependency','scriptExtenderDependency')
# Older official releases lack the core-version data export. Accept only
# the exact paired files independently read from these upstream archives.
# https://github.com/ianpatt/skse64/releases/tag/v2.2.6
# https://github.com/ianpatt/f4se/releases/tag/v0.6.23
# This is pinned local evidence, not Authenticode verification.
LEGACY_EXTENDER_PAIRS={
    ('skyrimspecialedition',(1,6,1170,0),(0,2,2,6)):(
        '730c2743f6871fbaeb8606c1d3b7a55feca045c3d74858a41b0c6d03cd989fbc',
        'c9a2c8a80df6bf2372c5f49468bb2e5ab67786157265b6f29ece9f4eac075d54'),
    ('fallout4',(1,10,163,0),(0,0,6,23)):(
        'f41d4065a1da80d4490be0baeee91985d2b10b3746ec708b91dc82a64ec1e2a6',
        'cd3a371db1542fe5d25ed1d6751f88396800110fd90669b4b2a5ca8fef45bcfd'),
}
MAX_EXE=512*1024**2
MAX_RESOURCE=1024**2
VERSION=re.compile(r'[0-9]{1,10}(?:\.[0-9]{1,10}){0,3}\Z')


def version_tuple(text):
    if not isinstance(text,str) or not VERSION.fullmatch(text):return None
    parts=tuple(map(int,text.split('.')))
    if any(n>65535 for n in parts):return None
    return parts+(0,)*(4-len(parts))


def _fixed_version(path):
    if os.name!='nt':return None
    from ctypes import wintypes as w
    api=ctypes.WinDLL('version.dll',use_last_error=True,winmode=0x800)
    size=api.GetFileVersionInfoSizeExW
    size.argtypes=[w.DWORD,w.LPCWSTR,ctypes.POINTER(w.DWORD)];size.restype=w.DWORD
    read=api.GetFileVersionInfoExW
    read.argtypes=[w.DWORD,w.LPCWSTR,w.DWORD,w.DWORD,w.LPVOID];read.restype=w.BOOL
    query=api.VerQueryValueW
    query.argtypes=[w.LPCVOID,w.LPCWSTR,ctypes.POINTER(w.LPVOID),ctypes.POINTER(w.UINT)]
    query.restype=w.BOOL
    ignored=w.DWORD()
    # Read fixed binary version data, not a localized display string.
    flags=2  # FILE_VER_GET_NEUTRAL
    length=size(flags,str(path),ctypes.byref(ignored))
    if not 0<length<=MAX_RESOURCE:return None
    buffer=ctypes.create_string_buffer(length)
    if not read(flags,str(path),0,length,buffer):return None
    ptr=w.LPVOID();count=w.UINT()
    if not query(buffer,'\\',ctypes.byref(ptr),ctypes.byref(count)):return None
    address=ptr.value;start=ctypes.addressof(buffer)
    if count.value!=52 or not address or not start<=address<=start+length-52:return None
    data=(ctypes.c_uint32*13).from_buffer_copy(ctypes.string_at(address,52))
    if data[0]!=0xFEEF04BD or data[1]!=0x00010000:return None
    ms,ls=data[2],data[3]
    result=(ms>>16,ms&65535,ls>>16,ls&65535)
    return result if any(result) else None


def _directory_identity(path):
    info=r._info(path)
    if not stat.S_ISDIR(info.st_mode) or not info.st_ino:raise ValueError('Unsafe game directory')
    return (info.st_dev,info.st_ino,info.st_ctime_ns)


@dataclass(frozen=True)
class ExtenderFile:
    name:str
    raw_version:tuple
    sha256:str
    stamp:tuple


@dataclass(frozen=True)
class Extender:
    files:tuple
    version:tuple

    @property
    def display(self):return '.'.join(map(str,self.version[:3]))


@dataclass(frozen=True)
class Observation:
    game:str
    data:Path
    executable:Path
    version:tuple
    sha256:str
    stamp:tuple
    directory:tuple
    root:tuple
    extender:Extender|None=None
    layout:LocalLayout|None=None

    @property
    def game_root(self):return self.layout.root if self.layout is not None else self.data.parent

    @property
    def display(self):return '.'.join(map(str,self.version))


def _digest_executable(path,budget):
    # Windows path-stat synthesizes executable permission bits from .exe;
    # fstat on the open handle does not. Compare identities and regular-file
    # type, not those synthetic bits. Do not relax the shared recovery guard.
    def comparable(info):
        stamp=r._stamp(info)
        return stamp[:4]+stamp[5:6]+(stat.S_IFMT(info.st_mode),) if os.name=='nt' else stamp
    budget.tick()
    before=r._info(path)
    if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or not before.st_ino or not 0<before.st_size<=MAX_EXE:
        raise ValueError('Unsafe executable')
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        opened=os.fstat(stream.fileno())
        if comparable(opened)!=comparable(before):raise ValueError('Executable changed before read')
        while chunk:=stream.read(1024*1024):
            budget.tick(len(chunk));digest.update(chunk)
        if r._stamp(os.fstat(stream.fileno()))!=r._stamp(opened):raise ValueError('Executable changed during read')
    if r._stamp(r._info(path))!=r._stamp(before):raise ValueError('Executable changed after read')
    return digest.hexdigest(),r._stamp(before)


def extender_names(game,version):
    base=EXTENDERS.get(game)
    if base is None or len(version)!=4 or version[3]!=0 or not version[0]:return None
    suffix='_'.join(map(str,version[:3]))
    return (base+'_loader.exe',base+'_'+suffix+'.dll')


def extender_minimum(text):
    value=version_tuple(text)
    if value is None:return None
    # Silverlock resources use 0.major.minor.patch. The predicate is a
    # release version, not a file resource. Four-part nonzero revisions
    # are ambiguous here; do not silently reinterpret them.
    if value[3]!=0:return None
    return value


def _extender_file(path,budget,*,game=None,runtime=None,loader=None):
    first,stamp=_digest_executable(path,budget)
    raw=_fixed_version(path)
    if raw is None or len(raw)!=4 or raw[0]!=0 or not any(raw[1:]):return None
    if game is not None and not extender_core.read_core(path,game,runtime):
        pair=LEGACY_EXTENDER_PAIRS.get((game,runtime,raw))
        if loader is None or pair!=(loader.sha256,first):return None
    second,after=_digest_executable(path,budget)
    if (first,stamp)!=(second,after):return None
    return ExtenderFile(path.name,raw,first,stamp)


def _observe_extender(observation):
    names=extender_names(observation.game,observation.version)
    if names is None:return None
    try:
        budget=r.Budget(MAX_EXE*4,15)
        loader=_extender_file(observation.data.parent/names[0],budget)
        if loader is None:return None
        core=_extender_file(observation.data.parent/names[1],budget,game=observation.game,
                           runtime=observation.version,loader=loader)
        if core is None or loader.raw_version!=core.raw_version:return None
        files=(loader,core)
        if not current(observation,observation.game,observation.data):return None
        if any(r._stamp(r._info(observation.data.parent/f.name))!=f.stamp for f in files):return None
        return Extender(files,files[0].raw_version[1:]+(0,))
    except (OSError,ValueError,TypeError,RuntimeError,AttributeError):return None


def observe(game,data,*,include_extender=False,layout=None):
    """Unknown on absent/ambiguous/changed files. Hash before and after API read."""
    try:
        resolved=resolve(game,data,layout)
        if resolved is None:return None
        data,exe=resolved.target,resolved.executable
        directory=_directory_identity(data);root=_directory_identity(resolved.root)
        before=r._info(exe)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or not 0<before.st_size<=MAX_EXE:return None
        budget=r.Budget(MAX_EXE*2,15)
        first,stamp=_digest_executable(exe,budget)
        version=_fixed_version(exe)
        if version is None:return None
        second,after=_digest_executable(exe,budget)
        if (stamp!=r._stamp(before) or (first,stamp)!=(second,after) or
                directory!=_directory_identity(data) or root!=_directory_identity(resolved.root)):return None
        evidence=Observation(game,data,exe,version,first,stamp,directory,root,layout=resolved.custom)
        if include_extender and resolved.custom is None:
            extension=_observe_extender(evidence)
            if not current(evidence,game,data):return None
            if extension is not None:evidence=replace(evidence,extender=extension)
        return evidence
    except (OSError,ValueError,TypeError,RuntimeError,AttributeError):return None


def current(evidence,game,data):
    """Cheap freshness check for UI; not a new content verification."""
    try:
        if not isinstance(evidence,Observation) or game!=evidence.game:return False
        resolved=resolve(game,data,evidence.layout)
        if resolved is None or (resolved.target,resolved.executable)!=(evidence.data,evidence.executable):return False
        return (_directory_identity(evidence.data)==evidence.directory and
                _directory_identity(resolved.root)==evidence.root and
                r._stamp(r._info(evidence.executable))==evidence.stamp and
                (evidence.extender is None or all(
                    r._stamp(r._info(evidence.data.parent/f.name))==f.stamp for f in evidence.extender.files)))
    except (OSError,ValueError,TypeError,RuntimeError):return False

def binding(evidence):
    """JSON evidence for a specific local target, stable across own Data writes."""
    value={'game':evidence.game,'data':str(evidence.data),'version':list(evidence.version),
            'sha256':evidence.sha256,'stamp':list(evidence.stamp),
            'directory':list(evidence.directory[:2]),'root':list(evidence.root[:2])}
    if evidence.layout is not None:
        value['layout']={'root':str(evidence.layout.root),'executable':evidence.layout.executable}
    if evidence.extender is not None:
        value['extender']={'version':list(evidence.extender.version),'files':[
            {'name':f.name,'raw_version':list(f.raw_version),'sha256':f.sha256,'stamp':list(f.stamp)}
            for f in evidence.extender.files]}
    return value


def validate_binding(value):
    fields={'game','data','version','sha256','stamp','directory','root'}
    if not isinstance(value,dict) or set(value) not in (fields,fields|{'extender'},fields|{'layout'}):
        raise ValueError('Invalid game version binding')
    if not isinstance(value['game'],str) or not isinstance(value['data'],str) or len(value['data'])>4096:
        raise ValueError('Invalid game version target')
    layout=saved_layout(value['game'],value['layout']) if 'layout' in value else None
    resolved=resolve(value['game'],value['data'],layout)
    if resolved is None or str(resolved.target)!=value['data']:raise ValueError('Invalid game version target')
    version=value['version']
    if (not isinstance(version,list) or len(version)!=4 or
            any(type(n) is not int or not 0<=n<=65535 for n in version) or not any(version)):
        raise ValueError('Invalid game version')
    if not isinstance(value['sha256'],str) or not r.HASH.fullmatch(value['sha256']):
        raise ValueError('Invalid executable hash')
    for key,length in (('stamp',7),('directory',2),('root',2)):
        row=value[key]
        if not isinstance(row,list) or len(row)!=length or any(type(n) is not int or n<0 for n in row):
            raise ValueError('Invalid game file identity')
        if not row[1]:raise ValueError('Unknown game file identity')
    if 'extender' in value:
        ext=value['extender']
        names=extender_names(value['game'],version)
        if names is None or not isinstance(ext,dict) or set(ext)!={'version','files'}:
            raise ValueError('Invalid extender binding')
        files=ext['files'];ver=ext['version']
        if (not isinstance(ver,list) or len(ver)!=4 or ver[3]!=0 or
                any(type(n) is not int or not 0<=n<=65535 for n in ver) or not any(ver) or
                not isinstance(files,list) or len(files)!=2):
            raise ValueError('Invalid extender version')
        for file,name in zip(files,names):
            if (not isinstance(file,dict) or set(file)!={'name','raw_version','sha256','stamp'} or
                file['name']!=name or not isinstance(file['raw_version'],list) or
                any(type(n) is not int for n in file['raw_version']) or file['raw_version']!=[0]+ver[:3] or
                not isinstance(file['sha256'],str) or not r.HASH.fullmatch(file['sha256']) or
                not isinstance(file['stamp'],list) or len(file['stamp'])!=7 or
                any(type(n) is not int or n<0 for n in file['stamp']) or not file['stamp'][1]):
                raise ValueError('Invalid extender file evidence')
    return value


def verify_binding(value,target,*,full=True):
    """Check actual target, never a saved version alone. No target writes."""
    try:
        validate_binding(value)
        target=r._absolute(target)
        layout=saved_layout(value['game'],value['layout']) if 'layout' in value else None
        resolved=resolve(value['game'],value['data'],layout)
        data,exe=resolved.target,resolved.executable
        if target!=data:return False
        if full:
            evidence=observe(value['game'],data,include_extender='extender' in value,layout=layout)
            return evidence is not None and binding(evidence)==value
        return (list(_directory_identity(data)[:2])==value['directory'] and
                list(_directory_identity(resolved.root)[:2])==value['root'] and
                list(r._stamp(r._info(exe)))==value['stamp'] and
                all(list(r._stamp(r._info(data.parent/f['name'])))==f['stamp']
                    for f in value.get('extender',{}).get('files',[])))
    except (OSError,ValueError,TypeError,RuntimeError):return False
