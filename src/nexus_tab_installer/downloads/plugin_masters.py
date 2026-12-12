"""Bounded TES4 header inspection for Skyrim and Fallout 4 archives.

Reads declared MAST subrecords only, not plugin records or script dependencies.
No archive member is written to disk. Unsupported or malformed data is unknown.
"""
import struct
from pathlib import PurePosixPath

GAMES=frozenset(('skyrim','skyrimspecialedition','skyrimse','skyrimvr','fallout4','fallout4vr'))
MAX_HEADER=64*1024
MAX_PLUGINS=48
MAX_MASTERS=100
MAX_PLUGIN_BYTES=64*1024**2
EXTS=('.esp','.esm','.esl')


def valid_plugin_name(name):
    return (isinstance(name,str) and 5<=len(name)<=180 and name.isascii()
            and all(32<=ord(c)<127 and c not in '\\/:<>\"|?*' for c in name)
            and name.rstrip(' .')==name and PurePosixPath(name).suffix.lower() in EXTS)


def parse_masters(data):
    """TES4 24-byte record header, six-byte subrecord headers."""
    if len(data)<30 or data[:4]!=b'TES4':
        raise ValueError('Unsupported plugin header')
    size,flags=struct.unpack_from('<II',data,4)
    if flags&0x40000 or size>MAX_HEADER-24 or size<18 or len(data)<24+size:
        raise ValueError('Unsupported plugin header size')
    end=24+size
    pos=24
    masters=[]
    seen=set()
    first=True
    while pos<end:
        if end-pos<6:
            raise ValueError('Truncated subrecord')
        kind,length=struct.unpack_from('<4sH',data,pos)
        pos+=6
        if kind==b'XXXX':
            # Extended records are deliberately not interpreted.
            raise ValueError('Extended header unsupported')
        if pos+length>end:
            raise ValueError('Truncated subrecord data')
        value=data[pos:pos+length]
        pos+=length
        if first and (kind!=b'HEDR' or length!=12):
            raise ValueError('Missing HEDR')
        first=False
        if kind==b'MAST':
            if not value.endswith(b'\0') or b'\0' in value[:-1]:
                raise ValueError('Invalid master name')
            name=value[:-1].decode('ascii')
            if not valid_plugin_name(name) or name.lower() in seen or len(masters)>=MAX_MASTERS:
                raise ValueError('Invalid or excessive masters')
            masters.append(name)
            seen.add(name.lower())
    return masters


def _prefixes_7z(archive, names):
    from py7zr.io import Py7zIO,WriterFactory
    class Prefix(Py7zIO):
        def __init__(self):
            self.buffer=bytearray()
            self.pos=0
            self.length=0
        def write(self,s):
            n=len(s)
            if self.pos<MAX_HEADER:
                end=min(MAX_HEADER,self.pos+n)
                if end>len(self.buffer):
                    self.buffer.extend(b'\0'*(end-len(self.buffer)))
                self.buffer[self.pos:end]=s[:end-self.pos]
            self.pos+=n
            self.length=max(self.length,self.pos)
            return n
        def read(self,size=None):
            end=len(self.buffer) if size is None or size<0 else min(len(self.buffer),self.pos+size)
            result=bytes(self.buffer[self.pos:end])
            self.pos+=len(result)
            return result
        def seek(self,offset,whence=0):
            pos=(0 if whence==0 else self.pos if whence==1 else self.length)+offset
            if pos<0:
                raise ValueError('Negative seek')
            self.pos=pos
            return pos
        def size(self):return self.length
        def flush(self):
            """In-memory prefix sink has no buffered external writes to flush."""
    class Factory(WriterFactory):
        def __init__(self):self.products={}
        def create(self,filename):
            if len(self.products)>=MAX_PLUGINS:
                raise ValueError('Too many plugin streams')
            sink=Prefix()
            self.products[filename.replace('\\','/')]=sink
            return sink
    factory=Factory()
    selected=[i for i in archive.list() if i.filename.replace('\\','/') in names]
    if sum(i.uncompressed or 0 for i in selected)>MAX_PLUGIN_BYTES:
        return {}
    archive.reset()
    archive.extract(targets=[i.filename for i in selected],factory=factory)
    return {name:bytes(sink.buffer) for name,sink in factory.products.items()}


def inspect_masters(archive,members,game,ext,*,seven_reader=None):
    """Read from the already validated, still-open archive backend."""
    if str(game or '').lower() not in GAMES:
        return None
    plugins=[p for p in members if PurePosixPath(p).suffix.lower() in EXTS]
    names={PurePosixPath(p).name.lower() for p in plugins}
    def direct(p):
        parts=PurePosixPath(p).parts
        return len(parts)==1 or (len(parts)==2 and parts[0].lower()=='data')
    selected=sorted(plugins,key=lambda p:not direct(p))[:MAX_PLUGINS]
    result={'total':len(plugins),'parsed':0,'partial':len(selected)<len(plugins),'masters':[]}
    prefixes={}
    try:
        if selected and seven_reader is not None:
            for info in archive.list():
                name=info.filename.replace('\\','/')
                if name in selected:
                    with seven_reader.open(info) as stream:
                        prefixes[name]=stream.read(min(MAX_HEADER,info.uncompressed))
        elif selected and ext=='.7z':
            prefixes=_prefixes_7z(archive,set(selected))
        elif selected:
            for info in archive.infolist():
                name=info.filename.replace('\\','/')
                if name in selected:
                    with archive.open(info) as stream:
                        prefixes[name]=stream.read(MAX_HEADER)
    except Exception:
        result['partial']=True
    found={}
    for plugin in selected:
        try:
            masters=parse_masters(prefixes[plugin])
        except (ValueError,KeyError,UnicodeError,struct.error):
            result['partial']=True
            continue
        result['parsed']+=1
        for name in masters:
            key=name.lower()
            if key not in found:
                if len(found)>=MAX_MASTERS:
                    result['partial']=True
                    continue
                found[key]={'name':name,'bundled':key in names,'required_by':[]}
            row=found[key]
            if len(row['required_by'])<5:
                row['required_by'].append(plugin[:300])
    result['masters']=list(found.values())
    return result


def bridge_master_names(report,*,priority=()):
    """Keep the request below the shared bridge size limit."""
    if not report:
        return []
    names=[]
    budget=3000
    preferred=set(priority)
    for row in sorted(report['masters'],key=lambda r:r['name'] not in preferred):
        name=row['name']
        if len(name)+4>budget:
            break
        names.append(name)
        budget-=len(name)+4
    return names
