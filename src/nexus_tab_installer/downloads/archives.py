"""Safe archive inspection and isolated extraction. Game directories are never touched."""
import os
import ntpath
from contextlib import contextmanager
import hashlib
import re
import shutil
import stat
import tempfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from nexus_tab_installer.downloads.transfer import DownloadError, safe_name

MAX_FILES = 30000
MAX_UNPACKED = 8 * 1024**3
MAX_RATIO = 1000


class ArchiveVerificationError(DownloadError):
    """Fixed diagnostic message, never raw decoder diagnostics."""
    def __init__(self,reason):
        from nexus_tab_installer.core.archive_diagnostics import REASONS,archive_message
        self.reason=reason if reason in REASONS else 'archive_unknown'
        super().__init__(archive_message(self.reason))


def archive_failure_reason(exc):
    """Recognize known decoder failures and our own validation errors."""
    import py7zr.exceptions as seven
    from py7zr.properties import COMPRESSION_METHOD
    from nexus_tab_installer.core.archive_diagnostics import REASONS
    from nexus_tab_installer.downloads import rar_decoder
    # Our own DownloadError messages are matched exactly, except the
    # known unsafe-member prefix. Never persist the message itself.
    known={
        'Контрольная сумма файла в архиве не совпадает.':'archive_crc',
        'Архив защищён паролем.':'archive_password',
        'Архив изменился во время проверки.':'archive_changed',
        'Archive SHA-256 mismatch':'archive_changed',
        'Архив не найден или является ссылкой.':'archive_unavailable',
        'Архив содержит недопустимое имя файла Windows.':'archive_unsafe',
        'Архив содержит повторяющиеся имена файлов.':'archive_unsafe',
        'Архив содержит конфликт файла и каталога.':'archive_unsafe',
        'Архив превышает безопасный лимит распаковки (8 ГБ).':'archive_limit',
        'Архив превышает лимит проверки SHA-256 (8 ГиБ).':'archive_limit',
        'Слишком много файлов в архиве.':'archive_limit',
        'Подозрительно высокая степень сжатия.':'archive_limit',
        'Превышен лимит распакованных файлов.':'archive_limit',
        'Extraction limit exceeded':'archive_limit',
        rar_decoder.ERR_MISSING:'archive_method',
        rar_decoder.ERR_SOLID:'archive_method',
        rar_decoder.ERR_TIMEOUT:'archive_limit',
    }
    for _ in range(8):
        if exc is None:break
        if isinstance(exc,ArchiveVerificationError):
            return exc.reason if exc.reason in REASONS else 'archive_unknown'
        if isinstance(exc,seven.UnsupportedCompressionMethodError):
            return 'archive_bcj2' if exc.data==COMPRESSION_METHOD.P7Z_BCJ2 else 'archive_method'
        if isinstance(exc,seven.PasswordRequired):return 'archive_password'
        if isinstance(exc,seven.CrcError):return 'archive_crc'
        if isinstance(exc,seven.DecompressionBombError):return 'archive_limit'
        if isinstance(exc,zipfile.BadZipFile):
            return 'archive_crc' if str(exc).startswith('Bad CRC-32') else 'archive_invalid'
        if isinstance(exc,seven.Bad7zFile):return 'archive_invalid'
        if isinstance(exc,DownloadError):
            value=str(exc)
            if value in known:return known[value]
            if value.startswith('Опасный путь или ссылка: '):return 'archive_unsafe'
        if isinstance(exc,(FileNotFoundError,PermissionError)):return 'archive_unavailable'
        exc=exc.__cause__
    return 'archive_unknown'


def _member_parts(name, is_dir):
    if not isinstance(name,str) or not name or len(name)>4096:
        raise DownloadError('Архив содержит недопустимое имя файла Windows.')
    raw=name.replace(chr(92),'/')
    if is_dir and raw.endswith('/'):raw=raw[:-1]
    parts=raw.split('/')
    if len(parts)>64 or any(not part or part in ('.','..') or part.rstrip(' .')!=part or
        any(ord(c)<32 or c in ':<>"|?*' for c in part) or
        (ntpath.isreserved(part) if hasattr(ntpath,'isreserved') else
         re.fullmatch(r'(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])',part.split('.')[0].rstrip(' '),re.I))
        for part in parts):
        raise DownloadError('Архив содержит недопустимое имя файла Windows.')
    return tuple(parts)


def _validate_members(members):
    """Validate all members and every parent spelling before writing files."""
    total,count,seen,files=0,0,set(),set()
    spelling={}
    for name,size,compressed,is_dir,is_link in members:
        if is_link:raise DownloadError(f'Опасный путь или ссылка: {name[:120]}')
        parts=_member_parts(name,is_dir)
        key=tuple(part.casefold() for part in parts)
        for n in range(1,len(key)+1):
            if spelling.setdefault(key[:n],parts[:n])!=parts[:n]:
                raise DownloadError('Архив содержит повторяющиеся имена файлов.')
            if len(spelling)>100000:raise DownloadError('Слишком много файлов в архиве.')
        if key in seen:raise DownloadError('Архив содержит повторяющиеся имена файлов.')
        seen.add(key)
        if type(size) is not int or size<0 or (is_dir and size!=0):
            raise DownloadError('Архив превышает безопасный лимит распаковки (8 ГБ).')
        if not is_dir:
            files.add(key);count+=1;total+=size
            if total>MAX_UNPACKED:raise DownloadError('Архив превышает безопасный лимит распаковки (8 ГБ).')
            if size>1024*1024 and compressed is not None and size/max(1,compressed)>MAX_RATIO:
                raise DownloadError('Подозрительно высокая степень сжатия.')
        if len(seen)>MAX_FILES:raise DownloadError('Слишком много файлов в архиве.')
    for key in seen:
        if any(key[:i] in files for i in range(1,len(key))):
            raise DownloadError('Архив содержит конфликт файла и каталога.')
    return count,total


def _handle_stamp(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def _check_handle(stream,path,initial,opened):
    current=_handle_stamp(os.fstat(stream.fileno()))
    if current!=opened or archive_identity(path)!=initial:
        raise DownloadError('Архив изменился во время проверки.')


def _open_complete_rar(stream):
    # rarfile can accept EOF without ENDARC, and volumelist() only counts
    # discovered volumes. Require a modern, explicitly completed single volume.
    import rarfile
    main=False
    ended=False
    headers=0

    def observe(header):
        nonlocal main,ended,headers
        headers+=1
        if headers>MAX_FILES*4:
            raise DownloadError('RAR header limit exceeded')
        if header.type==rarfile.RAR_BLOCK_MAIN:
            if main or header.flags & rarfile.RAR_MAIN_VOLUME:
                raise DownloadError('Ambiguous or multi-volume RAR')
            main=True
        elif header.type==rarfile.RAR_BLOCK_ENDARC:
            if not main or ended or header.flags & rarfile.RAR_ENDARC_NEXT_VOLUME:
                raise DownloadError('Incomplete or multi-volume RAR')
            ended=True
        elif header.type==rarfile.RAR_BLOCK_FILE:
            if not main or ended or header.flags & (rarfile.RAR_FILE_SPLIT_BEFORE|rarfile.RAR_FILE_SPLIT_AFTER):
                raise DownloadError('Incomplete or multi-volume RAR')

    archive=rarfile.RarFile(stream,crc_check=True,errors='strict',info_callback=observe)
    if not main or not ended or archive.needs_password() or len(archive.volumelist())!=1:
        archive.close()
        raise DownloadError('Incomplete, encrypted or multi-volume RAR')
    return archive


@contextmanager
def _open_archive(path, *, expected_identity=None, max_extract_size=MAX_UNPACKED):
    """Keep the original file handle open throughout validation and extraction."""
    path=Path(path).expanduser().absolute()
    initial=archive_identity(path)
    if initial[2]>8*1024**3:raise DownloadError('Архив превышает лимит проверки SHA-256 (8 ГиБ).')
    if expected_identity is not None and initial!=expected_identity:
        raise DownloadError('Архив изменился во время проверки.')
    ext=path.suffix.casefold()
    # System decoding shares the same OS file handle with a child process.
    with path.open('rb',buffering=0 if ext in ('.rar','.7z') else -1) as stream:
        opened=_handle_stamp(os.fstat(stream.fileno()))
        # On Windows fstat and lstat may expose different ctime semantics.
        if (opened[:4]!=initial[:4] or (os.name!='nt' and opened!=initial) or not opened[1]):
            raise DownloadError('Архив изменился во время проверки.')
        _check_handle(stream,path,initial,opened)
        if ext=='.zip':
            backend=zipfile.ZipFile(stream)
        elif ext=='.rar':
            backend=_open_complete_rar(stream)
        elif ext=='.7z':
            import py7zr
            backend=py7zr.SevenZipFile(stream,mode='r',max_extract_size=max_extract_size)
        else:
            raise DownloadError('Поддерживаются архивы ZIP, RAR и 7z.')
        with backend as archive:
            if ext=='.rar':
                from nexus_tab_installer.downloads.rar_decoder import RarReader
                archive=RarReader(archive,stream)
            yield archive,ext,lambda:_check_handle(stream,path,initial,opened),stream


def _rar_checks(entry):
    """Require a supported, verifiable normal file, including empty members."""
    import rarfile
    if (not entry.is_file() or entry.flags & (rarfile.RAR_FILE_SPLIT_BEFORE|rarfile.RAR_FILE_SPLIT_AFTER)
            or getattr(entry,'file_flags',0)&rarfile.RAR5_FILE_FLAG_UNKNOWN_SIZE
            or entry.filename.startswith(('-', '@'))):
        raise DownloadError('RAR содержит неподдерживаемый тип файла или часть многотомного архива.')
    crc=entry.CRC
    digest=entry.blake2sp_hash
    if ((crc is not None and (type(crc) is not int or not 0<=crc<=0xffffffff))
            or (digest is not None and (not isinstance(digest,bytes) or len(digest)!=32))
            or (crc is None and digest is None)):
        raise DownloadError('В RAR отсутствует поддерживаемая контрольная сумма файла.')
    return crc,digest


def _read_rar(archive,entry,*,sink=None,charge=lambda n:None):
    """Verify every declared digest independently of the decoder's CRC check."""
    import rarfile
    expected_crc,expected_hash=_rar_checks(entry)
    crc=0
    digest=rarfile.Blake2SP() if expected_hash is not None else None
    remaining=entry.file_size
    with archive.open(entry) as source:
        while remaining:
            charge(0)
            chunk=source.read(min(remaining,1024*1024))
            if not chunk or len(chunk)>remaining:
                raise DownloadError('Число файлов после распаковки не совпадает с архивом.')
            remaining-=len(chunk)
            if expected_crc is not None:crc=zlib.crc32(chunk,crc)
            if digest is not None:digest.update(chunk)
            if sink is not None:sink.write(chunk)
        if source.read(1):
            raise DownloadError('Превышен лимит распакованных файлов.')
    charge(0)
    if ((expected_crc is not None and crc!=expected_crc)
            or (digest is not None and digest.digest()!=expected_hash)):
        raise DownloadError('Контрольная сумма файла в архиве не совпадает.')


class _Bcj2Reader:
    """Only for an independently inventoried 7z with BCJ2 coders.

    Reuse the bounded stdout-only system decoder. No paths are extracted by
    the child; the original unbuffered archive handle is its only input.
    """
    def __init__(self,archive,stream,entries):
        import time
        from nexus_tab_installer.downloads import rar_decoder
        self.stream=stream
        self.executable=rar_decoder.system_tar()
        if self.executable is None:raise ArchiveVerificationError('archive_bcj2')
        self.deadline=time.monotonic()+rar_decoder.ARCHIVE_SECONDS
        for entry in entries:
            if entry.is_directory:continue
            crc=entry.crc32
            if (type(entry.uncompressed) is not int or entry.uncompressed<0 or
                crc is None and entry.uncompressed!=0 or
                crc is not None and (type(crc) is not int or not 0<=crc<=0xffffffff)):
                raise ArchiveVerificationError('archive_invalid')
        if archive.test() is False:raise ArchiveVerificationError('archive_crc')

    @contextmanager
    def open(self,entry):
        import time
        from types import SimpleNamespace
        from nexus_tab_installer.downloads import rar_decoder
        seconds=min(rar_decoder.MEMBER_SECONDS,self.deadline-time.monotonic())
        if seconds<=0:raise ArchiveVerificationError('archive_limit')
        proxy=SimpleNamespace(filename=entry.filename,file_size=entry.uncompressed)
        try:
            with rar_decoder._system_member(self.stream,proxy,self.executable,seconds) as source:
                yield source
        except ArchiveVerificationError:raise
        except DownloadError as exc:
            reason={rar_decoder.ERR_TIMEOUT:'archive_limit',
                    rar_decoder.ERR_NAME:'archive_bcj2',
                    rar_decoder.ERR_SIZE:'archive_invalid',
                    rar_decoder.ERR_SHORT:'archive_invalid'}.get(str(exc),'archive_unknown')
            raise ArchiveVerificationError(reason) from exc

    def read_verified(self,entry,*,sink=None,charge=lambda n:None):
        remaining=entry.uncompressed
        crc=0
        with self.open(entry) as source:
            while remaining:
                charge(0)
                data=source.read(min(remaining,1024*1024))
                if not data or len(data)>remaining:raise ArchiveVerificationError('archive_invalid')
                remaining-=len(data)
                crc=zlib.crc32(data,crc)
                if sink is not None:sink.write(data)
            if source.read(1):raise ArchiveVerificationError('archive_invalid')
            if crc!=(entry.crc32 if entry.crc32 is not None else 0):
                raise ArchiveVerificationError('archive_crc')


def _bcj2_reader(archive,stream,entries):
    if 'BCJ2*' not in archive.archiveinfo().method_names:return None
    return _Bcj2Reader(archive,stream,entries)


def _inventory(archive,ext):
    if ext=='.zip':
        entries=archive.infolist()
        members=[(i.orig_filename,i.file_size,i.compress_size,i.is_dir(),
                  bool(i.external_attr&0x400) or
                  stat.S_IFMT(i.external_attr>>16) not in (0,stat.S_IFDIR if i.is_dir() else stat.S_IFREG))
                 for i in entries]
    elif ext=='.rar':
        entries=archive.infolist()
        members=[(i.filename,i.file_size,i.compress_size,i.isdir(),
                  bool(i.is_symlink() or getattr(i,'file_redir',None)))
                 for i in entries]
    else:
        entries=archive.list()
        # py7zr's public FileInfo does not expose junctions; check the same
        # parsed ArchiveFile records which its extractor will actually use.
        raw=list(archive.files)
        if len(raw)!=len(entries):raise DownloadError('Число файлов после распаковки не совпадает с архивом.')
        members=[(i.filename,i.uncompressed or 0,i.compressed,i.is_directory,
                  bool(i.is_symlink or f.is_junction or not (i.is_file or i.is_directory)))
                 for i,f in zip(entries,raw)]
        if any(i.filename!=f.filename for i,f in zip(entries,raw)):
            raise DownloadError('Число файлов после распаковки не совпадает с архивом.')
    count,total=_validate_members(members)
    if ext=='.rar':
        for entry in entries:
            if not entry.isdir():_rar_checks(entry)
    return entries,members,count,total


def _details(path,ext,members,count,total,include_members=False):
    result={'files':count,'bytes':total,'name':path.name,'format':ext[1:]}
    if include_members:result['members']=['/'.join(_member_parts(n,d)) for n,_,_,d,_ in members if not d]
    return result


def inspect_archive(path, *, include_members=False):
    path=Path(path).expanduser().absolute()
    try:
        with _open_archive(path) as (archive,ext,check,stream):
            _,members,count,total=_inventory(archive,ext)
            check()
            return _details(path,ext,members,count,total,include_members)
    except DownloadError:raise
    except Exception as exc:
        raise DownloadError('Не удалось проверить содержимое архива. Возможно, он повреждён или недоступен распаковщик.') from exc


def archive_identity(path):
    path=Path(path).expanduser()
    if not path.is_absolute():
        path=path.absolute()
    from nexus_tab_installer.core.recovery_center import safe_info
    try:s=safe_info(path,'file')
    except (OSError,ValueError,RuntimeError) as exc:
        raise DownloadError('Архив не найден или является ссылкой.') from exc
    return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)


def preflight_candidates(members):
    """Bound the manifest to the bridge request budget; no extraction/layout guesses."""
    import json
    paths=[]
    used=set()
    budget=9000
    for raw in members:
        name=PurePosixPath(raw).as_posix()
        if name.lower().startswith('data/'):
            name=name[5:]
        if len(name)>300 or not name or ':' in name or any(ord(c)<32 for c in name) or any(c in ('','.','..') for c in name.split('/')):
            continue
        key=name.lower()
        if key in used:
            continue
        cost=len(json.dumps(name,ensure_ascii=False).encode('utf-8'))+2
        if len(paths)>=500 or cost>budget:
            break
        paths.append(name)
        used.add(key)
        budget-=cost
    return paths


def verify_archive(path, *, game=None):
    """Read payload/CRC with no extraction, and return a bounded preview.

    SHA-256 is a local fingerprint, not a Nexus signature. Multi-volume and
    encrypted archives are not accepted by this verification workflow.
    """
    path=Path(path).expanduser().absolute()
    try:
        initial=archive_identity(path)
        if initial[2]>8*1024**3:
            raise DownloadError('Архив превышает лимит проверки SHA-256 (8 ГиБ).')
        with _open_archive(path,expected_identity=initial) as (archive,ext,check,stream):
            entries,inventory,count,total=_inventory(archive,ext)
            if not count:raise DownloadError('В архиве нет файлов.')
            details=_details(path,ext,inventory,count,total,True)
            members=details.pop('members')
            seven_reader=None
            if ext=='.zip':
                if any(i.flag_bits&1 for i in entries):
                    raise DownloadError('Архив защищён паролем.')
                if archive.testzip() is not None:
                    raise DownloadError('Контрольная сумма файла в архиве не совпадает.')
            elif ext=='.7z':
                if archive.needs_password():raise DownloadError('Архив защищён паролем.')
                seven_reader=_bcj2_reader(archive,stream,entries)
                if seven_reader is not None:
                    for entry in entries:
                        if not entry.is_directory:seven_reader.read_verified(entry)
                elif archive.test() is False or archive.testzip() is not None:
                    raise DownloadError('Контрольная сумма файла в архиве не совпадает.')
            else:
                if archive.needs_password() or len(archive.volumelist())!=1:
                    raise DownloadError('Пароль или многотомный RAR не поддерживается проверкой.')
                for entry in entries:
                    if not entry.isdir():_read_rar(archive,entry)
            check()
            from nexus_tab_installer.downloads.plugin_masters import inspect_masters
            dependencies=(inspect_masters(archive,members,game,ext) if seven_reader is None else
                          inspect_masters(archive,members,game,ext,seven_reader=seven_reader))
            check()
            h=hashlib.sha256();stream.seek(0);remaining=initial[2]
            while remaining:
                chunk=stream.read(min(remaining,1024*1024))
                if not chunk:raise DownloadError('Архив изменился во время проверки.')
                remaining-=len(chunk);h.update(chunk)
            if stream.read(1):raise DownloadError('Архив изменился во время проверки.')
            check()
        if archive_identity(path)!=initial:
            raise DownloadError('Архив изменился во время проверки.')
        details.update(identity=initial,sha256=h.hexdigest(),dependencies=dependencies,candidates=preflight_candidates(members),samples=[p if len(p)<=300 else p[:297]+'…' for p in members[:30]],
                       fomod=any(p.casefold().endswith('/fomod/moduleconfig.xml') or p.casefold()=='fomod/moduleconfig.xml' for p in members),
                       executables=sum(PurePosixPath(p).suffix.casefold() in ('.exe','.msi','.bat','.cmd','.ps1','.scr','.com','.dll') for p in members))
        return details
    except DownloadError:
        raise
    except Exception as exc:
        # Keep backend error text / paths out of the diagnostics and UI.
        raise ArchiveVerificationError(archive_failure_reason(exc)) from exc


def _copy_member(source,target,size):
    remaining=size
    with target.open('xb') as sink:
        while remaining:
            chunk=source.read(min(remaining,1024*1024))
            if not chunk or len(chunk)>remaining:raise DownloadError('Число файлов после распаковки не совпадает с архивом.')
            sink.write(chunk);remaining-=len(chunk)
        if source.read(1):raise DownloadError('Превышен лимит распакованных файлов.')


def _check_expanded(root,members):
    from nexus_tab_installer.core.recovery_center import safe_info
    expected={_member_parts(n,d):size for n,size,_,d,_ in members if not d}
    allowed_dirs={parts[:i] for n,_,_,d,_ in members for parts in [_member_parts(n,d)]
                  for i in range(1,len(parts)+(1 if d else 0))}
    observed={};stack=[root];count=0
    while stack:
        folder=stack.pop();safe_info(folder,'directory')
        with os.scandir(folder) as listing:
            for entry in listing:
                path=Path(entry.path);info=safe_info(path);parts=path.relative_to(root).parts
                count+=1
                if count>MAX_FILES*64:raise DownloadError('Превышен лимит распакованных файлов.')
                if stat.S_ISDIR(info.st_mode):
                    if parts not in allowed_dirs:raise DownloadError('Число файлов после распаковки не совпадает с архивом.')
                    stack.append(path)
                else:
                    if info.st_nlink!=1 or parts not in expected or info.st_size!=expected[parts]:
                        raise DownloadError('Число файлов после распаковки не совпадает с архивом.')
                    observed[parts]=info.st_size
    if observed!=expected:raise DownloadError('Число файлов после распаковки не совпадает с архивом.')


def _require_sha256(stream, expected, charge):
    position=stream.tell()
    try:
        stream.seek(0)
        h=hashlib.sha256()
        while chunk:=stream.read(1024*1024):
            charge(len(chunk));h.update(chunk)
        if h.hexdigest()!=expected:
            raise DownloadError('Archive SHA-256 mismatch')
    finally:
        stream.seek(position)


def stage_archive(path, staging_root, *, expected_identity=None, expected_sha256=None,
                  max_unpacked=MAX_UNPACKED, charge=lambda n:None):
    path=Path(path).expanduser().absolute()
    root=Path(staging_root).expanduser().absolute()
    from nexus_tab_installer.core.recovery_center import safe_info
    temp=None
    try:
        if type(max_unpacked) is not int or not 0<max_unpacked<=MAX_UNPACKED:
            raise DownloadError('Invalid extraction limit')
        with _open_archive(path,expected_identity=expected_identity,max_extract_size=max_unpacked) as (archive,ext,check,stream):
            if expected_sha256 is not None:
                _require_sha256(stream,expected_sha256,charge)
                check()
            entries,members,count,total=_inventory(archive,ext)
            if total>max_unpacked:
                raise DownloadError('Extraction limit exceeded')
            charge(total)
            if not count:raise DownloadError('В архиве нет файлов.')
            if ext=='.zip' and any(i.flag_bits&1 for i in entries):
                raise DownloadError('Архив защищён паролем.')
            if ext=='.rar' and (archive.needs_password() or len(archive.volumelist())!=1):
                raise DownloadError('Пароль или многотомный RAR не поддерживается проверкой.')
            if ext=='.7z' and archive.needs_password():raise DownloadError('Архив защищён паролем.')
            seven_reader=_bcj2_reader(archive,stream,entries) if ext=='.7z' else None
            check()
            if root.resolve()!=root:raise DownloadError('Архив не найден или является ссылкой.')
            root.mkdir(parents=True,exist_ok=True);safe_info(root,'directory')
            destination=root/(safe_name(path.stem)+'-'+hashlib.sha256(str(path).encode()).hexdigest()[:10])
            if os.path.lexists(destination):
                raise DownloadError('Архив уже подготовлен. Удалите папку staging для повторной обработки.')
            temp=Path(tempfile.mkdtemp(prefix='.nexus-stage-',dir=root))
            if ext in ('.zip','.rar') or seven_reader is not None:
                for entry,(name,size,_,directory,_) in zip(entries,members):
                    if directory:continue
                    target=temp.joinpath(*_member_parts(name,directory))
                    target.parent.mkdir(parents=True,exist_ok=True)
                    safe_info(target.parent,'directory')
                    if seven_reader is not None:
                        with target.open('xb') as sink:
                            seven_reader.read_verified(entry,sink=sink,charge=charge)
                    elif ext=='.rar':
                        with target.open('xb') as sink:
                            _read_rar(archive,entry,sink=sink,charge=charge)
                    else:
                        with archive.open(entry) as source:_copy_member(source,target,size)
            else:
                archive.extractall(path=temp)
            _check_expanded(temp,members)
            charge(0)
            if expected_sha256 is not None:
                _require_sha256(stream,expected_sha256,charge)
            check()
        safe_info(root,'directory');safe_info(temp,'directory')
        if os.path.lexists(destination):
            raise DownloadError('Архив уже подготовлен. Удалите папку staging для повторной обработки.')
        temp.rename(destination)
        temp=None
        return destination,_details(path,ext,members,count,total)
    except DownloadError:raise
    except Exception as exc:
        raise DownloadError('Не удалось проверить содержимое архива. Возможно, он повреждён или недоступен распаковщик.') from exc
    finally:
        if temp is not None:
            try:safe_info(temp,'directory');shutil.rmtree(temp)
            except OSError:pass


# Compatibility with earlier UI/tests.
def inspect_zip(path):
    if Path(path).suffix.lower() != '.zip':
        raise DownloadError('Ожидается ZIP-архив.')
    return inspect_archive(path)

def stage_zip(path, staging_root):
    if Path(path).suffix.lower() != '.zip':
        raise DownloadError('Ожидается ZIP-архив.')
    return stage_archive(path, staging_root)


def verify_zip(path):
    """Compatibility entry point for full ZIP verification."""
    if Path(path).suffix.casefold() != '.zip':
        inspect_zip(path)
    return verify_archive(path)
