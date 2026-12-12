"""Bounded duplicate discovery and guarded cleanup of registered archives.

SHA-256 equality is content evidence, not archive validity or Nexus authenticity.
Only identical positive Nexus identities AND formats are eligible for cleanup.
A group has a fixed, non-selectable keeper. Never alter library metadata here.
"""
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import hashlib
import time

from .storage_cleanup import scan_cleanup, validate_candidate, Candidate, MAX_MANIFEST
from .recovery_center import read_record
from nexus_tab_installer.downloads.integrity import IntegrityStore

MAX_FILES=1000
MAX_GROUPS=50
MAX_ROWS=200
MAX_BYTES=8*1024**3
MAX_SECONDS=30
MAX_SELECTED=40


@dataclass(frozen=True)
class Member:
    candidate: Candidate
    nexus: tuple
    sha256: str
    integrity: str='unchecked'

    @property
    def path(self):return self.candidate.path

    @property
    def size(self):return self.candidate.size


@dataclass(frozen=True)
class DuplicateGroup:
    members: tuple
    eligible: bool
    reason: str=''

    @property
    def keeper(self):return self.members[0]

    @property
    def potential(self):return sum(m.size for m in self.members[1:]) if self.eligible else 0


@dataclass(frozen=True)
class DuplicateReport:
    groups: tuple
    partial: bool
    hashed: int
    bytes_read: int

    @property
    def potential(self):return sum(g.potential for g in self.groups)


@dataclass(frozen=True)
class Choice:
    member: Member
    keeper: Member


class Budget:
    def __init__(self,max_bytes,max_seconds):
        self.remaining=max_bytes
        self.initial=max_bytes
        self.deadline=time.monotonic()+max_seconds

    def tick(self,n=0):
        self.remaining-=n
        if self.remaining<0 or time.monotonic()>=self.deadline:
            raise TimeoutError('Duplicate scan budget exhausted')


def nexus_identity(root,candidate,*,restored=False):
    path=validate_candidate(root,candidate,restored=restored)
    raw,_=read_record(path.parent/'collection.json',MAX_MANIFEST)
    files=raw.get('files')
    if not isinstance(files,list):raise ValueError('Invalid manifest')
    matches=[r for r in files if isinstance(r,dict) and isinstance(r.get('name'),str) and r['name'].casefold()==path.name.casefold()]
    if len(matches)!=1 or matches[0]['name']!=path.name or matches[0].get('bytes')!=candidate.size:
        raise ValueError('Ambiguous archive metadata')
    row=matches[0]
    game,mod,file=row.get('game'),row.get('mod_id'),row.get('file_id')
    if (not isinstance(game,str) or not game or len(game)>100 or
        type(mod) is not int or type(file) is not int or min(mod,file)<=0):
        return ()
    return (game,mod,file,path.suffix.casefold())


def integrity_evidence(root,path,digest,records):
    """Use prior baseline evidence only; do not write or reclassify the cache."""
    if records is None:return 'attention'
    row=records.get(path.relative_to(root).as_posix().casefold())
    if not row:return 'unchecked'
    return 'verified' if row['state']=='verified' and row['sha256']==row['baseline']==digest else 'attention'


def hash_member(root,candidate,budget,records,*,restored=False):
    budget.tick()
    nexus=nexus_identity(root,candidate,restored=restored)
    if candidate.size<=0 or candidate.size>budget.remaining:
        raise TimeoutError('Duplicate scan byte budget')
    h=hashlib.sha256()
    read=0
    with candidate.path.open('rb') as stream:
        while True:
            budget.tick()
            chunk=stream.read(1024*1024)
            if not chunk:break
            read+=len(chunk)
            budget.tick(len(chunk))
            if read>candidate.size:raise OSError('Archive grew during hashing')
            h.update(chunk)
    if read!=candidate.size or nexus_identity(root,candidate,restored=restored)!=nexus:
        raise OSError('Archive changed during hashing')
    digest=h.hexdigest()
    return Member(candidate,nexus,digest,integrity_evidence(root,candidate.path,digest,records))


def scan_duplicates(root,*,max_bytes=MAX_BYTES,max_seconds=MAX_SECONDS,max_files=MAX_FILES):
    root=Path(root).absolute()
    budget=Budget(max_bytes,max_seconds)
    records=IntegrityStore(root).snapshot()
    report=scan_cleanup(root,max_seconds=min(3,max_seconds),max_candidates=max_files)
    by_size=defaultdict(list)
    for c in report.candidates:
        if c.size>0:by_size[c.size].append(c)
    by_hash=defaultdict(list)
    partial=report.partial
    hashed=0
    # Prefer smaller size buckets so a huge archive does not starve small groups.
    for size,rows in sorted(by_size.items()):
        if len(rows)<2:continue
        for c in rows:
            if c.size>budget.remaining or time.monotonic()>=budget.deadline:
                partial=True
                break
            try:
                member=hash_member(root,c,budget,records)
                by_hash[(size,member.sha256)].append(member)
                hashed+=1
            except (OSError,ValueError,TypeError,RuntimeError,RecursionError):
                partial=True
        if time.monotonic()>=budget.deadline:break
    groups=[]
    for members in by_hash.values():
        if len(members)<2:continue
        members.sort(key=lambda m:(m.integrity!='verified',str(m.path).casefold(),str(m.path)))
        identity_ok=bool(members[0].nexus and all(m.nexus==members[0].nexus for m in members))
        integrity_ok=all(m.integrity!='attention' for m in members)
        groups.append(DuplicateGroup(tuple(members),identity_ok and integrity_ok,
                                     'identity' if not identity_ok else 'integrity' if not integrity_ok else ''))
    groups.sort(key=lambda g:(-g.potential,-g.keeper.size,str(g.keeper.path).casefold()))
    visible=[];count=0
    for g in groups:
        if len(visible)>=MAX_GROUPS or count+len(g.members)>MAX_ROWS:
            partial=True
            continue
        visible.append(g);count+=len(g.members)
    return DuplicateReport(tuple(visible),partial,hashed,max(0,budget.initial-budget.remaining))


def choices_for(report,paths):
    paths=set(paths)
    if not paths or len(paths)>MAX_SELECTED:raise ValueError('Invalid duplicate selection')
    choices=tuple(Choice(m,g.keeper) for g in report.groups if g.eligible for m in g.members[1:] if m.path in paths)
    if {c.member.path for c in choices}!=paths:raise ValueError('Protected duplicate selection')
    return choices


def validation_bytes(choices):
    members={m.path:m for c in choices for m in (c.member,c.keeper)}
    return sum(m.size for m in members.values())


def validate_choices(root,choices,*,max_bytes=MAX_BYTES,max_seconds=MAX_SECONDS,restored=False):
    choices=tuple(choices)
    root=Path(root).absolute()
    if not 1<=len(choices)<=MAX_SELECTED or len({c.member.path for c in choices})!=len(choices):
        raise ValueError('Invalid duplicate plan')
    selected={c.member.path for c in choices}
    expected={}
    for c in choices:
        if (c.keeper.path in selected or not c.member.nexus or c.member.nexus!=c.keeper.nexus or
                c.member.sha256!=c.keeper.sha256 or c.member.size!=c.keeper.size or
                c.member.integrity=='attention' or c.keeper.integrity=='attention' or
                (c.member.integrity=='verified' and c.keeper.integrity!='verified')):
            raise ValueError('Invalid duplicate keeper')
        for m in (c.member,c.keeper):
            if m.path in expected and expected[m.path]!=m:raise ValueError('Conflicting receipt')
            expected[m.path]=m
    if validation_bytes(choices)>max_bytes:raise ValueError('Duplicate validation byte limit')
    budget=Budget(max_bytes,max_seconds)
    records=IntegrityStore(root).snapshot()
    for m in expected.values():
        current=hash_member(root,m.candidate,budget,records,restored=restored and m.path in selected)
        if current!=m:raise OSError('Duplicate content or Nexus identity changed')
    for c in choices:validate_choice_metadata(root,c,restored=restored,records=records)
    return choices


_MISSING=object()

def validate_choice_metadata(root,choice,*,restored=False,records=_MISSING):
    root=Path(root).absolute()
    if records is _MISSING:records=IntegrityStore(root).snapshot()
    for m,was_restored in ((choice.keeper,False),(choice.member,restored)):
        if (nexus_identity(root,m.candidate,restored=was_restored)!=m.nexus or
                integrity_evidence(root,m.path,m.sha256,records)!=m.integrity):
            raise OSError('Duplicate metadata changed')
    return choice.member.path
