"""Read-only, paginated view of the session library.

Filters only change presentation. Download identity, manifests and integrity
baselines remain owned by the existing library and verification workflows.
"""
from dataclasses import dataclass, asdict
from pathlib import Path
import math
import unicodedata

from nexus_tab_installer.core.file_kinds import is_archive_name
from nexus_tab_installer.core.recovery_center import safe_info, read_record
from nexus_tab_installer.core.session_undo import atomic_json
from nexus_tab_installer.downloads.integrity import is_supported, MAX_HASH_BYTES
from nexus_tab_installer.downloads.archives import archive_identity
from nexus_tab_installer.downloads.transfer import DownloadError

PAGE_SIZE=100
MAX_SELECTION=100
MAX_SELECTION_BYTES=8*1024**3
FORMATS=('all','zip','7z','rar','other','plain')
STATUSES=('all','attention','verified','unchecked','changed','failed','unsupported','unavailable','checking','plain')
ATTENTION=frozenset(('changed','failed','unsupported','unavailable'))
SORTS=('newest','oldest','name_asc','name_desc','size_desc','size_asc')
GROUPS=('session','game','flat')


def normalized(value):
    return unicodedata.normalize('NFKC',str(value)).casefold()


@dataclass(frozen=True)
class LibraryPreferences:
    query: str=''
    game: str='all'
    format: str='all'
    status: str='all'
    sort: str='newest'
    group: str='session'

    @property
    def filtered(self):
        return bool(self.query.strip() or self.game!='all' or self.format!='all' or self.status!='all')


def preferences(data):
    """Ignore invalid/unknown fields and never restore selections or paths."""
    data=data if isinstance(data,dict) else {}
    q=data.get('query')
    q=q[:200] if isinstance(q,str) else ''
    game=data.get('game')
    if not isinstance(game,str) or len(game)>133 or not (game in ('all','unknown') or game.startswith('game:') and len(game)>5):
        game='all'
    def enum(key,values):
        value=data.get(key)
        return value if isinstance(value,str) and value in values else values[0]
    return LibraryPreferences(q,game,enum('format',FORMATS),enum('status',STATUSES),enum('sort',SORTS),enum('group',GROUPS))


def load_preferences(path):
    try:
        data,_=read_record(Path(path).absolute(),16384)
        if data.get('version')!=1:return LibraryPreferences()
        return preferences(data.get('filters'))
    except (OSError,ValueError,TypeError,RuntimeError):
        return LibraryPreferences()


def save_preferences(path,value):
    path=Path(path).absolute()
    path.parent.mkdir(parents=True,exist_ok=True)
    safe_info(path.parent,'directory')
    if path.exists() or path.is_symlink():safe_info(path,'file')
    atomic_json(path,{'version':1,'filters':asdict(preferences(asdict(value)))})


def game_key(game):
    return 'game:'+normalized(game) if game else 'unknown'


def format_key(path):
    ext=Path(path).suffix.casefold()
    if ext in ('.zip','.7z','.rar'):return ext[1:]
    return 'other' if is_archive_name(Path(path).name) else 'plain'


@dataclass(frozen=True)
class LibraryRow:
    session: object
    archive: object
    integrity: object

    @property
    def path(self):return self.archive.path

    @property
    def key(self):return game_key(self.archive.game)

    @property
    def selectable(self):
        return is_supported(self.path) and 0<self.archive.size<=MAX_HASH_BYTES and self.integrity.state!='checking'


@dataclass(frozen=True)
class LibraryPage:
    rows: tuple
    matched: int
    matched_bytes: int
    total: int
    number: int
    pages: int
    first: int
    last: int


def collect_rows(sessions,status):
    return tuple(LibraryRow(session,a,status(a.path)) for session in sessions for a in session.archives)


def game_choices(rows):
    games={}
    for row in rows:
        key=row.key
        if key!='unknown':
            games.setdefault(key,row.archive.game)
    return tuple(sorted(games.items(),key=lambda item:normalized(item[1])))


def _matches(row,p,tokens):
    a=row.archive
    if p.game!='all' and p.game!=row.key:return False
    if p.format!='all' and p.format!=format_key(a.path):return False
    if p.status=='attention' and row.integrity.state not in ATTENTION:return False
    if p.status not in ('all','attention') and p.status!=row.integrity.state:return False
    if not tokens:return True
    text=normalized(' '.join((a.path.name,a.title,a.game,row.session.folder.name,
                             str(a.mod_id) if a.mod_id else '',str(a.file_id) if a.file_id else '',
                             '#'+str(a.mod_id) if a.mod_id else '','#'+str(a.file_id) if a.file_id else '')))
    return all(token in text for token in tokens)


def ordered_rows(rows,p):
    tokens=normalized(p.query).split()
    matched=[r for r in rows if _matches(r,p,tokens)]
    # Stable ties preserve original session/file identity.
    matched.sort(key=lambda r:normalized(str(r.path)))
    if p.sort in ('newest','oldest'):
        matched.sort(key=lambda r:(r.session.when,normalized(r.session.folder.name)),reverse=p.sort=='newest')
    elif p.sort in ('size_desc','size_asc'):
        matched.sort(key=lambda r:r.archive.size,reverse=p.sort=='size_desc')
    else:
        matched.sort(key=lambda r:normalized(r.archive.title or r.path.name),reverse=p.sort=='name_desc')
    if p.group!='flat':
        groups={}
        for row in matched:
            key=row.session.folder if p.group=='session' else row.key
            groups.setdefault(key,[]).append(row)
        matched=[r for group in groups.values() for r in group]
    return tuple(matched)


def slice_page(matched,total,matched_bytes,number=1,*,page_size=PAGE_SIZE):
    pages=max(1,math.ceil(len(matched)/page_size))
    number=max(1,min(number,pages))
    start=(number-1)*page_size
    return LibraryPage(tuple(matched[start:start+page_size]),len(matched),
                       matched_bytes,total,number,pages,
                       start+1 if matched else 0,min(start+page_size,len(matched)))


def make_page(rows,p,number=1,*,page_size=PAGE_SIZE):
    matched=ordered_rows(rows,p)
    return slice_page(matched,len(rows),sum(r.archive.size for r in matched),number,page_size=page_size)


class PageCache:
    """One sorted/filtered presentation snapshot, never an integrity receipt.

    Caller replaces the immutable row tuple whenever the library is rescanned.
    File identities still have to be revalidated for every selection or action.
    """
    def __init__(self):
        self.rows=None
        self.prefs=None
        self.matched=()
        self.matched_bytes=0

    def page(self,rows,prefs,number=1):
        if self.rows is not rows or self.prefs!=prefs:
            matched=ordered_rows(rows,prefs)
            self.rows,self.prefs,self.matched=rows,prefs,matched
            self.matched_bytes=sum(r.archive.size for r in matched)
        return slice_page(self.matched,len(rows),self.matched_bytes,number)


def selection_receipt(row,store):
    if not row.selectable:raise ValueError('Unsupported selection')
    store.key(row.path)
    stamp=archive_identity(row.path)
    if stamp[2]!=row.archive.size:raise ValueError('Archive changed')
    return stamp


def reconcile_selection(selected,rows,store):
    """Only keep selections on this page with the original file identity."""
    result={}
    for row in rows:
        if row.path not in selected:continue
        try:
            if selection_receipt(row,store)==selected[row.path]:result[row.path]=selected[row.path]
        except (OSError,ValueError,RuntimeError,DownloadError):pass
    return result


def selection_size(selected):
    return sum(stamp[2] for stamp in selected.values())


def add_selection(selected,row,store):
    if row.path in selected:return dict(selected)
    stamp=selection_receipt(row,store)
    if len(selected)>=MAX_SELECTION or selection_size(selected)+stamp[2]>MAX_SELECTION_BYTES:
        raise ValueError('Selection limit')
    return {**selected,row.path:stamp}
