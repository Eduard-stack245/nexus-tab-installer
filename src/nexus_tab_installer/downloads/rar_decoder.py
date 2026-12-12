"""Bounded Windows system-bsdtar fallback for validated RAR members.

Keep the existing rarfile backend when a supported external executable is
available. The fallback reads the original unbuffered archive handle on stdin
and only returns bytes from stdout; it never asks tar to write files.
"""
from contextlib import contextmanager
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

from nexus_tab_installer.downloads.transfer import DownloadError

MEMBER_SECONDS=30
ARCHIVE_SECONDS=120
CHUNK=1024*1024

ERR_TIMEOUT='Превышено время работы распаковщика RAR.'
ERR_READ='Недопустимый размер запроса к распаковщику RAR.'
ERR_SIZE='Распаковщик RAR превысил заявленный размер файла.'
ERR_SHORT='Распаковщик RAR вернул неполные данные.'
ERR_NAME='Системный распаковщик RAR не поддерживает это имя файла.'
ERR_EXIT='Системный распаковщик RAR завершился с ошибкой.'
ERR_MISSING='Не найден совместимый распаковщик RAR.'
ERR_SOLID='Для solid-RAR требуется совместимый внешний распаковщик.'


def system_tar():
    if os.name!='nt':return None
    # Do not resolve the fallback through PATH or an environment-controlled
    # SystemRoot. The OS supplies its own system directory.
    buffer=ctypes.create_unicode_buffer(32768)
    length=ctypes.windll.kernel32.GetSystemDirectoryW(buffer,len(buffer))
    if not 0<length<len(buffer):return None
    candidate=Path(buffer.value)/'tar.exe'
    return candidate if candidate.is_file() else None


def legacy_available():
    import rarfile
    return any(shutil.which(getattr(rarfile,key)) for key in
               ('UNRAR_TOOL','UNAR_TOOL','SEVENZIP_TOOL','SEVENZIP2_TOOL','BSDTAR_TOOL'))


def _spawn(executable,stream,name):
    # No shell, no archive-controlled executable or output path. Discard
    # decoder diagnostics (never mix them into payload bytes).
    return subprocess.Popen([str(executable),'-xOf','-','--',name],
        stdin=stream,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        cwd=executable.parent,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))


class _Pipe:
    def __init__(self,process,size,expired):
        self.process=process
        self.remaining=size
        self.expired=expired
        self.eof=False

    def check_time(self):
        if self.expired.is_set():raise DownloadError(ERR_TIMEOUT)

    def read(self,size):
        if type(size) is not int or not 0<=size<=CHUNK:
            raise DownloadError(ERR_READ)
        self.check_time()
        if not size:return b''
        limit=min(size,self.remaining+1)
        data=self.process.stdout.read(limit)
        self.check_time()
        if len(data)>self.remaining:
            raise DownloadError(ERR_SIZE)
        self.remaining-=len(data)
        self.eof=len(data)<limit
        if self.eof and self.remaining:
            raise DownloadError(ERR_SHORT)
        return data


@contextmanager
def _system_member(stream,entry,executable,seconds):
    if seconds<=0:raise DownloadError(ERR_TIMEOUT)
    if (type(entry.file_size) is not int or entry.file_size<0 or
            not isinstance(entry.filename,str) or not entry.filename or
            entry.filename.startswith(('-', '@','/')) or
            any(c in entry.filename for c in '*?[]\\')):
        raise DownloadError(ERR_NAME)
    position=stream.tell()
    process=timer=None
    expired=threading.Event()
    started=time.monotonic()
    try:
        # The underlying OS file offset must really be reset. archives.py
        # deliberately opens RAR in unbuffered mode for this purpose.
        stream.seek(0)
        process=_spawn(executable,stream,entry.filename)
        def expire():
            expired.set()
            try:process.kill()
            except OSError:pass
        timer=threading.Timer(max(0,seconds-(time.monotonic()-started)),expire)
        timer.daemon=True
        timer.start()
        source=_Pipe(process,entry.file_size,expired)
        yield source
        source.check_time()
        if source.remaining==0:
            # Even exact-length data is not success until EOF and exit 0.
            if not source.eof:source.read(1)
            try:code=process.wait(timeout=max(.001,seconds-(time.monotonic()-started)))
            except subprocess.TimeoutExpired as exc:
                raise DownloadError(ERR_TIMEOUT) from exc
            source.check_time()
            if code!=0:raise DownloadError(ERR_EXIT)
        elif process.poll() not in (None,0):
            raise DownloadError(ERR_EXIT)
        # A caller may intentionally read a plugin header only, after the
        # full verification pass. Stop its unused decoder output on close.
    finally:
        if timer is not None:
            timer.cancel()
            timer.join()
        try:
            if process is not None:
                try:
                    if process.poll() is None:process.kill()
                finally:
                    try:process.stdout.close()
                    finally:process.wait(timeout=5)
        finally:
            stream.seek(position)


class RarReader:
    """Expose the same validated inventory and choose a decoder per archive."""
    def __init__(self,archive,stream):
        self.archive=archive
        self.stream=stream
        self.selected=False
        self.legacy=False
        self.executable=None
        self.deadline=None

    def infolist(self):return self.archive.infolist()
    def needs_password(self):return self.archive.needs_password()
    def volumelist(self):return self.archive.volumelist()

    def open(self,entry):
        import rarfile
        if entry.compress_type==rarfile.RAR_M0 or os.name!='nt':
            return self.archive.open(entry)
        if not self.selected:
            self.legacy=legacy_available()
            if not self.legacy:self.executable=system_tar()
            self.selected=True
        if self.legacy:return self.archive.open(entry)
        if self.executable is None:raise DownloadError(ERR_MISSING)
        if self.archive.is_solid() or entry.flags & rarfile.RAR_FILE_SOLID:
            raise DownloadError(ERR_SOLID)
        if self.deadline is None:self.deadline=time.monotonic()+ARCHIVE_SECONDS
        seconds=min(MEMBER_SECONDS,self.deadline-time.monotonic())
        if seconds<=0:raise DownloadError(ERR_TIMEOUT)
        return _system_member(self.stream,entry,self.executable,seconds)
