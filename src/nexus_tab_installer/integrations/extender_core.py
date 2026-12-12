"""Read the eight-byte Silverlock core version export as PE data, not code.

Only a bounded AMD64 PE32+ DLL with an ordinary data export is supported.
Never load the DLL, invoke an export, or follow a forwarded export.
"""
import os
import stat
import struct
from . import pending_install_recovery as r

MAX_SIZE=512*1024**2
MAX_SECTIONS=96
MAX_EXPORTS=8192
MAX_HEADERS=1024**2
SYMBOLS={'skyrimspecialedition':b'SKSECore_Version','fallout4':b'F4SECore_Version'}


def packed_runtime(version):
    if (len(version)!=4 or any(type(n) is not int or n<0 for n in version)
            or not 1<=version[0]<=255 or version[1]>255 or version[2]>4095 or version[3]!=0):
        return None
    major,minor,build,_=version
    return (major<<24)|(minor<<16)|(build<<4)


def read_core(path,game,version):
    """Return true only for the exact supported runtime and version-data ABI."""
    symbol=SYMBOLS.get(game);expected=packed_runtime(version)
    if symbol is None or expected is None:return False
    try:
        before=r._info(path)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or not before.st_ino or not 0<before.st_size<=MAX_SIZE:return False
        with path.open('rb') as stream:
            opened=os.fstat(stream.fileno())
            if not r._handle_matches(opened,before):return False
            def read(offset,count):
                if not 0<=offset<=before.st_size or not 0<=count<=before.st_size-offset:raise ValueError('PE bounds')
                stream.seek(offset)
                data=stream.read(count)
                if len(data)!=count:raise ValueError('PE truncated')
                return data
            def u32(offset):return struct.unpack('<I',read(offset,4))[0]
            if read(0,2)!=b'MZ':return False
            pe=u32(0x3c)
            if not 64<=pe<=MAX_HEADERS or read(pe,4)!=b'PE\0\0':return False
            machine,count,_,_,_,optional_size,flags=struct.unpack('<HHIIIHH',read(pe+4,20))
            if machine!=0x8664 or not 1<=count<=MAX_SECTIONS or not flags&0x2000 or not 120<=optional_size<=4096:return False
            optional=pe+24
            if struct.unpack('<H',read(optional,2))[0]!=0x20b or not u32(optional+108):return False
            export_rva,export_size=struct.unpack('<II',read(optional+112,8))
            if not export_rva or not 40<=export_size<=MAX_HEADERS or export_rva+export_size>2**32:return False
            sections=[];raw_ranges=[];virtual_ranges=[]
            for i in range(count):
                row=read(optional+optional_size+i*40,40)
                virtual,addr,length,offset=struct.unpack_from('<IIII',row,8)
                attrs=struct.unpack_from('<I',row,36)[0]
                extent=max(virtual,length)
                if extent and (not addr or addr+extent>2**32):return False
                if length and (offset<optional+optional_size+count*40 or offset+length>before.st_size):return False
                if length:raw_ranges.append((offset,offset+length))
                if extent:virtual_ranges.append((addr,addr+extent))
                sections.append((addr,min(virtual or length,length),offset,attrs))
            for ranges in (raw_ranges,virtual_ranges):
                ranges.sort()
                if any(a[1]>b[0] for a,b in zip(ranges,ranges[1:])):return False
            def map_rva(addr,length,*,data=False):
                if not addr or length<=0 or addr+length>2**32:raise ValueError('Invalid RVA')
                matches=[(offset+addr-start,attrs) for start,size,offset,attrs in sections
                         if start<=addr and addr+length<=start+size]
                if len(matches)!=1:raise ValueError('Ambiguous RVA')
                offset,attrs=matches[0]
                if not attrs&0x40000000 or (data and attrs&0x20000000):raise ValueError('Not readable data')
                return offset
            fields=struct.unpack('<IIHHIIIIIII',read(map_rva(export_rva,40),40))
            functions,names,functions_rva,names_rva,ordinals_rva=fields[6:]
            if not 1<=names<=functions<=MAX_EXPORTS:return False
            name_table=read(map_rva(names_rva,names*4),names*4)
            ordinal_table=read(map_rva(ordinals_rva,names*2),names*2)
            function_table=read(map_rva(functions_rva,functions*4),functions*4)
            matches=[]
            for i in range(names):
                addr=struct.unpack_from('<I',name_table,i*4)[0]
                # Compare only the required name and its terminating NUL.
                # Other names may be shorter, so map their first byte first.
                if read(map_rva(addr,1),1)!=symbol[:1]:continue
                try:value=read(map_rva(addr,len(symbol)+1),len(symbol)+1)
                except ValueError:continue
                if value==symbol+b'\0':matches.append(struct.unpack_from('<H',ordinal_table,i*2)[0])
            if len(matches)!=1 or matches[0]>=functions:return False
            addr=struct.unpack_from('<I',function_table,matches[0]*4)[0]
            if export_rva<=addr<export_rva+export_size:return False
            core=struct.unpack('<II',read(map_rva(addr,8,data=True),8))
            if r._stamp(os.fstat(stream.fileno()))!=r._stamp(opened):return False
        return core==(1,expected) and r._stamp(r._info(path))==r._stamp(before)
    except (OSError,ValueError,TypeError,RuntimeError,struct.error):return False
