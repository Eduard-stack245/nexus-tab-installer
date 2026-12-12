"""Verified archive staging for a pending direct installation, never an install."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
import struct
import tempfile
import zipfile
from . import pending_install_recovery as r

MAX_ARCHIVE=2*1024**3
MAX_EXPANDED=4*1024**3
MAX_ENTRIES=30000
MAX_CENTRAL=16*1024**2


@dataclass(frozen=True)
class PreparedArchive:
    stage:Path
    archive_sha256:str
    files:int
    size:int
    plan:r.Plan


def _central_directory(stream,length):
    r._require(length>=22,'invalid ZIP length')
    stream.seek(max(0,length-65557))
    tail=stream.read(65557);at=tail.rfind(b'PK\x05\x06')
    r._require(at>=0 and len(tail)-at>=22,'missing ZIP end record')
    sig,disk,cd_disk,count_disk,count,size,offset,comment=struct.unpack_from('<4s4H2LH',tail,at)
    end=length-len(tail)+at
    r._require(disk==cd_disk==0 and count_disk==count and 0<count<=MAX_ENTRIES and
        0<size<=MAX_CENTRAL and offset+size==end and end+22+comment==length,'unsupported or excessive ZIP directory')
    stream.seek(0)
    r._require(stream.read(4)==b'PK\x03\x04','unsupported ZIP prefix')
    return count,offset


def _index(z,count,central_offset,budget):
    infos=z.infolist()
    r._require(len(infos)==count,'ZIP directory count mismatch')
    files={};dirs=set();spellings={};expanded=0
    for info in infos:
        budget.tick()
        name=info.orig_filename
        r._require(name==info.filename and isinstance(name,str),'invalid ZIP name')
        directory=info.is_dir();rel=r._relative(name[:-1] if directory else name)
        key=tuple(p.casefold() for p in rel.parts)
        for n in range(1,len(key)+1):
            previous=spellings.setdefault(key[:n],rel.parts[:n])
            r._require(previous==rel.parts[:n],'case-colliding ZIP paths')
        kind=stat.S_IFMT(info.external_attr>>16) if info.create_system==3 else 0
        r._require(kind in (0,stat.S_IFDIR if directory else stat.S_IFREG) and not info.external_attr&0x400,
            'link or unsupported ZIP entry')
        r._require(not info.flag_bits&1 and info.compress_type in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED),
            'encrypted or unsupported ZIP compression')
        r._require(0<=info.header_offset<central_offset and 0<=info.compress_size<=MAX_ARCHIVE and
            0<=info.file_size<=MAX_EXPANDED,'invalid ZIP entry size')
        r._require(key not in files and key not in dirs,'duplicate ZIP entry')
        if directory:
            r._require(info.file_size==0,'nonempty ZIP directory');dirs.add(key)
        else:
            files[key]=info;expanded+=info.file_size
            r._require(expanded<=MAX_EXPANDED,'ZIP expansion limit')
    for key in (*files,*dirs):
        r._require(not any(key[:n] in files for n in range(1,len(key))),'ZIP file/directory collision')
    return files


def prepare(journal,mid,archive,expected_sha256,staging_parent,*,prefix='',
            max_bytes=r.MAX_BYTES,max_seconds=r.MAX_SECONDS):
    with r.managed_install._lock:
        return _prepare(journal,mid,archive,expected_sha256,staging_parent,prefix=prefix,
                        max_bytes=max_bytes,max_seconds=max_seconds)


def _prepare_compressed(root,mid,archive,expected_sha256,parent,prefix_parts,budget,
                        work,data,receipt,target,rows,other,initial,max_bytes,max_seconds):
    """Reuse the bounded same-handle extractor, then retain only planned files."""
    from nexus_tab_installer.downloads import archives
    from nexus_tab_installer.downloads.transfer import DownloadError
    stage=None
    try:
        identity=archives.archive_identity(archive)
        r._require(identity==r._stamp(initial)[:5],'archive changed before preparation')
        # The original archive is never copied or altered. Unselected expanded
        # files live only in a private temporary directory below staging.
        with tempfile.TemporaryDirectory(prefix='.nexus-recovery-expand-',dir=parent) as tmp:
            expanded,_=archives.stage_archive(archive,Path(tmp),expected_identity=identity,
                expected_sha256=expected_sha256,max_unpacked=MAX_EXPANDED,charge=budget.tick)
            indexed={}
            for source in expanded.rglob('*'):
                budget.tick()
                info=r._info(source)
                if stat.S_ISDIR(info.st_mode):
                    continue
                rel=source.relative_to(expanded).as_posix()
                parts=r._relative(rel).parts
                indexed[parts]=source
            selected=[];total=0
            for row in rows:
                budget.tick();rel=r._relative(row['path']);full=prefix_parts+rel.parts
                source=indexed.get(full)
                r._require(source is not None,'planned file missing or spelling differs in archive')
                actual,stamp=budget.digest(source)
                r._require(actual==row['new_hash'] and stamp is not None,'planned file SHA-256 differs')
                total+=stamp[2]
                r._require(total<=MAX_EXPANDED,'selected archive data limit')
                selected.append((rel,source,stamp))
            r._require(r._stamp(r._info(archive))==r._stamp(initial),'archive changed during preparation')
            r._require(r._record(work/'install-intent.json',budget)[1]==receipt and
                not os.path.lexists(work/'manifest.json'),'installation plan changed')
            r._require(r._other_journals(root,mid,target,data['installed_at_ns'],budget)==other,
                'other installation journal changed')
            r._directory(parent)
            stage=Path(tempfile.mkdtemp(prefix='.nexus-recovery-stage-',dir=parent))
            for rel,source,stamp in selected:
                budget.tick()
                r._require(r._stamp(r._info(source))==stamp,'staged file changed')
                dest=stage/rel
                dest.parent.mkdir(parents=True,exist_ok=True);r._directory(dest.parent)
                r._require(not os.path.lexists(dest),'staging collision')
                source.rename(dest)
            plan=r.inspect(root,mid,'complete',stage=stage,max_bytes=max_bytes,max_seconds=max_seconds)
            r._require(plan.intent_stamp==receipt and plan.other_receipts==other and plan.ready,
                'completion plan blocked or changed')
            return PreparedArchive(stage,expected_sha256,len(selected),total,plan)
    except (DownloadError,OSError,ValueError,r.RecoveryError) as exc:
        if stage is not None:
            raise r.RecoveryError(f'Archive staging preparation failed; review retained directory: {stage}') from exc
        raise r.RecoveryError('Archive staging preparation failed') from exc


def _prepare(journal,mid,archive,expected_sha256,staging_parent,*,prefix='',max_bytes=r.MAX_BYTES,max_seconds=r.MAX_SECONDS):
    r._require(isinstance(expected_sha256,str) and r.HASH.fullmatch(expected_sha256),'trusted archive SHA-256 required')
    prefix_parts=r._relative(prefix).parts if prefix else ()
    root=r._absolute(journal);archive=r._absolute(archive);parent=r._absolute(staging_parent)
    budget=r.Budget(max_bytes,max_seconds)
    work,data,receipt,target,rows=r._read_plan(root,mid,budget)
    r._directory(parent)
    r._require(not r._overlaps(parent,target) and not r._overlaps(parent,root),'staging overlaps protected location')
    other=r._other_journals(root,mid,target,data['installed_at_ns'],budget)
    initial=r._info(archive)
    r._require(stat.S_ISREG(initial.st_mode) and initial.st_nlink==1 and initial.st_ino and
        0<initial.st_size<=MAX_ARCHIVE and archive.suffix.casefold() in ('.zip','.7z','.rar'),
        'unsafe or excessive archive')
    if archive.suffix.casefold()!='.zip':
        r._require('fomod' not in data,'FOMOD recovery requires registered archive and saved recipe')
        return _prepare_compressed(root,mid,archive,expected_sha256,parent,prefix_parts,budget,
            work,data,receipt,target,rows,other,initial,max_bytes,max_seconds)
    stamp=r._stamp(initial)
    with archive.open('rb') as stream:
        opened=os.fstat(stream.fileno())
        r._require(r._handle_matches(opened,initial),'archive changed before opening')
        h=hashlib.sha256()
        while chunk:=stream.read(1024*1024):
            budget.tick(len(chunk));h.update(chunk)
        r._require(h.hexdigest()==expected_sha256 and r._stamp(os.fstat(stream.fileno()))==r._stamp(opened) and
            r._stamp(r._info(archive))==stamp,'archive SHA-256 or identity mismatch')
        count,offset=_central_directory(stream,initial.st_size)
        with zipfile.ZipFile(stream,'r') as z:
            indexed=_index(z,count,offset,budget);selected=[];total=0
            for row in rows:
                budget.tick();rel=r._relative(row['path']);full=prefix_parts+rel.parts
                info=indexed.get(tuple(p.casefold() for p in full))
                r._require(info is not None and info.filename=='/'.join(full),'planned file missing or spelling differs in ZIP')
                total+=info.file_size
                r._require(total<=MAX_EXPANDED and total<=budget.remaining,'selected ZIP data limit')
                selected.append((row,rel,info))
            r._directory(parent)
            stage=Path(tempfile.mkdtemp(prefix='.nexus-recovery-stage-',dir=parent))
            try:
                for row,rel,info in selected:
                    budget.tick();dest=stage/rel
                    dest.parent.mkdir(parents=True,exist_ok=True);r._directory(dest.parent)
                    h=hashlib.sha256();size=0
                    with z.open(info,'r') as inp,dest.open('xb') as out:
                        while chunk:=inp.read(1024*1024):
                            budget.tick(len(chunk));size+=len(chunk)
                            r._require(size<=info.file_size,'ZIP member exceeds declared size')
                            h.update(chunk);out.write(chunk)
                        out.flush();os.fsync(out.fileno())
                    r._require(size==info.file_size and h.hexdigest()==row['new_hash'],'planned file SHA-256 differs')
                r._require(r._stamp(os.fstat(stream.fileno()))==r._stamp(opened) and r._stamp(r._info(archive))==stamp,
                    'archive changed during preparation')
                r._require(r._record(work/'install-intent.json',budget)[1]==receipt and
                    not os.path.lexists(work/'manifest.json'),'installation plan changed')
                r._require(r._other_journals(root,mid,target,data['installed_at_ns'],budget)==other,'other installation journal changed')
                plan=r.inspect(root,mid,'complete',stage=stage,max_bytes=max_bytes,max_seconds=max_seconds)
                r._require(plan.intent_stamp==receipt and plan.other_receipts==other and plan.ready,'completion plan blocked or changed')
                return PreparedArchive(stage,expected_sha256,len(selected),total,plan)
            except Exception as exc:
                raise r.RecoveryError(f'ZIP staging preparation failed; review retained directory: {stage}') from exc


def prepare_registered(journal,mid,archive,store,staging_parent,*,prefix=''):
    """Only previously verified, registered session archives are accepted here."""
    path=Path(archive).expanduser().absolute()
    with r.managed_install._lock:
        evidence=store.status(path)
        r._require(evidence.state=='verified' and evidence.sha256==evidence.baseline and
            bool(r.HASH.fullmatch(evidence.baseline)),'verified archive baseline required')
        root=r._absolute(journal)
        _,record,_,_,_=r._read_plan(root,mid,r.Budget(r.MAX_BYTES,r.MAX_SECONDS))
        if 'fomod' in record:
            from . import fomod
            return fomod.rebuild_pending(root,mid,path,store,staging_parent,record,prefix=prefix)
        return prepare(journal,mid,path,evidence.baseline,staging_parent,prefix=prefix)
