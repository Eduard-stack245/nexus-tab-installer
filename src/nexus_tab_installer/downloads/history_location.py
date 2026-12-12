"""Locate downloaded archives without trusting stale paths in history."""
from collections import defaultdict
from pathlib import Path


class HistoryLocations:
    """Index metadata once per presentation refresh; validate candidate paths live."""
    def __init__(self,archives,root):
        self.root=Path(root).resolve()
        self.by_file=defaultdict(list)
        self.legacy=defaultdict(list)
        for archive in archives:
            if archive.file_id:
                self.by_file[(archive.game,archive.mod_id,archive.file_id)].append(archive)
            else:
                self.legacy[archive.path.name].append(archive)

    def valid_path(self,archive):
        try:
            path=archive.path.resolve()
            if self.root in path.parents and archive.path.is_file() and not archive.path.is_symlink():
                return path
        except (OSError,ValueError,RuntimeError):
            pass
        return None

    def locate(self,job):
        if job.state!='finished':
            return None
        try:
            expected=Path(job.directory).resolve()/Path(job.filename).name
        except (OSError,ValueError,RuntimeError):
            expected=None
        first=None
        if job.file_id>0:
            for archive in self.by_file.get((job.game,job.mod_id,job.file_id),()):
                path=self.valid_path(archive)
                if path is not None:
                    if path==expected:return path
                    if first is None:first=path
        if expected is not None:
            for archive in self.legacy.get(job.filename,()):
                path=self.valid_path(archive)
                if path==expected and path.name==job.filename:return path
        return first


def history_archive(job,archives,root):
    return HistoryLocations(archives,root).locate(job) if job.state=='finished' else None
