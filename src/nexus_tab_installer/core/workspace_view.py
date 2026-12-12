"""Small presentation-only helpers for bounded workspace rendering.

The complete ModPlan remains the authority for selection, downloads and
persistence. Neither paging nor search changes membership or choices.
"""
from dataclasses import dataclass
import math
import unicodedata


PAGE_SIZE=100


def normalized(value):
    return unicodedata.normalize('NFKC',str(value)).casefold()


@dataclass(frozen=True)
class WorkspacePage:
    items:tuple
    number:int
    pages:int
    first:int
    last:int
    matched:int
    total:int


def matches(item,tokens):
    if not tokens:return True
    text=normalized(' '.join((item.get('title',''),item['game'],str(item['mod_id']),
                              '#'+str(item['mod_id']),item.get('url',''))))
    return all(token in text for token in tokens)


SORTS=('original','name_asc','name_desc','game','id_asc','id_desc')
SELECTIONS=('all','checked','unchecked')


def make_page(items,query='',number=1,*,page_size=PAGE_SIZE,game=None,selection='all',
              sort='original',choices=None,titles=None):
    """Filter and order a presentation snapshot, never mutate the workspace."""
    tokens=normalized(query).split()
    if sort not in SORTS or selection not in SELECTIONS:
        raise ValueError('Invalid workspace view preference')
    choices=choices if choices is not None else {}
    titles=titles if titles is not None else {}
    def key(item):
        return item['game'],item['mod_id']
    def title(item):
        return titles.get(key(item)) or item.get('title','')
    def include(item):
        if game is not None and item['game']!=game:return False
        if selection!='all':
            chosen=getattr(choices.get(key(item)),'selected',False)
            if chosen!=(selection=='checked'):return False
        return matches({**item,'title':title(item)},tokens) if tokens else True
    found=[item for item in items if include(item)]
    if sort in ('name_asc','name_desc'):
        found.sort(key=lambda i:(normalized(title(i)),i['game'],i['mod_id']),reverse=sort=='name_desc')
    elif sort=='game':
        found.sort(key=lambda i:(normalized(i['game']),normalized(title(i)),i['mod_id']))
    elif sort in ('id_asc','id_desc'):
        found.sort(key=lambda i:(i['mod_id'],i['game']),reverse=sort=='id_desc')
    pages=max(1,math.ceil(len(found)/page_size))
    number=max(1,min(number,pages))
    start=(number-1)*page_size
    return WorkspacePage(tuple(found[start:start+page_size]),number,pages,
                         start+1 if found else 0,min(start+page_size,len(found)),len(found),len(items))


def index_file_jobs(file_jobs):
    """Preserve registration order; visit each file mapping exactly once."""
    result={}
    for (game,mid,_fid),jid in file_jobs.items():
        result.setdefault((game,mid),[]).append(jid)
    return result


def retain_rows(cache,items,key):
    """Keep control objects only for currently rendered items."""
    visible={key(item) for item in items}
    for ident in tuple(cache):
        if ident not in visible:del cache[ident]
