"""Read-only comparison of durable installation evidence with current disk state."""
from dataclasses import dataclass
from pathlib import Path
from collections import Counter
import os
import time
from . import managed_install as m
from .rollback_preview import (Budget, Limit, MAX_BYTES, MAX_SECONDS, read_install,
                               checked_path, relative, overlap)
from nexus_tab_installer.core.recovery_center import safe_info
from nexus_tab_installer.core.settings_transfer import write_new


@dataclass(frozen=True)
class FileEvidence:
    path: str
    current: str
    backup: str
    expected: str


@dataclass(frozen=True)
class InstallationAudit:
    mid: str
    state: str
    target: str
    rows: tuple
    total: int
    complete: bool
    warnings: tuple
    observed: int

    @property
    def counts(self):
        return dict(Counter(r.current for r in self.rows))

    @property
    def result(self):
        if not self.complete:return 'unknown'
        if any(r.current=='unsafe' for r in self.rows):return 'unknown'
        if self.state=='rollback_pending':return 'rollback_pending'
        if any(r.current=='changed' for r in self.rows):return 'different'
        after=all(r.current in ('installed','both') for r in self.rows)
        before=all(r.current in ('original','absent_original','both') for r in self.rows)
        if self.state=='removed':return 'before' if before else 'different'
        if after and before:return 'indistinguishable'
        if after:return 'expected'
        if before:return 'before'
        if any(r.current=='missing' for r in self.rows):return 'different'
        return 'mixed'


def _read(journal,mid):
    work=journal/mid
    # read_install validates ID and all relative paths.
    # A present but corrupt final manifest must never fall back to the intent.
    from .rollback_preview import ID
    if not isinstance(mid,str) or not ID.fullmatch(mid):raise ValueError('Invalid ID')
    safe_info(work,'directory')
    intent=not os.path.lexists(work/'manifest.json')
    data,target,stamp=read_install(journal,mid,intent=intent)
    if not intent and os.path.lexists(work/'install-intent.json'):
        plan,_,_=read_install(journal,mid,intent=True)
        for k in ('id','target','files','installed_at_ns','fomod','target_identity'):
            if plan.get(k)!=data.get(k):raise ValueError('Installation plan mismatch')
    return data,target,stamp,intent


def inspect(journal,mid,*,max_bytes=MAX_BYTES,max_seconds=MAX_SECONDS):
    root=Path(journal).absolute()
    budget=Budget(max_bytes,max_seconds)
    warnings=[];rows=[];state='unknown';target_text='';total=0;complete=False
    observed=int(time.time())
    try:
        # Keep audit and in-process writes serialized. No cross-process guarantee.
        with m._lock:
            data,target,stamp,intent=_read(root,mid)
            state=data['status'];target_text=str(target);total=len(data['files'])
            for row in data['files']:
                budget.tick()
                rel=relative(row['path'])
                old,new=row['old_hash'],row['new_hash']
                try:
                    value,_=budget.hash(checked_path(target,rel))
                    if value==old==new:current='both'
                    elif value==new:current='installed'
                    elif value==old:current='original' if row['existed'] else 'absent_original'
                    elif value is None:current='missing'
                    else:current='changed'
                except Limit:raise
                except (OSError,ValueError,RuntimeError):current='unsafe'
                backup='not_required'
                if row['existed']:
                    try:
                        value,_=budget.hash(checked_path(root/mid/'backup',rel))
                        backup='valid' if value==old else 'missing' if value is None else 'changed'
                    except Limit:raise
                    except (OSError,ValueError,RuntimeError):backup='unsafe'
                expected='original' if state=='removed' and row['existed'] else 'absent_original' if state=='removed' else 'installed'
                rows.append(FileEvidence(row['path'],current,backup,expected))
            # Other installs may legitimately supersede a historical file.
            try:
                if overlap(root,mid,data,target,budget):warnings.append('overlap')
            except (OSError,ValueError,TypeError,KeyError,RuntimeError):warnings.append('overlap_unknown')
            fresh,_,fresh_stamp,fresh_intent=_read(root,mid)
            if fresh_stamp!=stamp or fresh_intent!=intent or fresh!=data:
                warnings.append('journal_changed')
            else:complete=True
    except m.TargetChanged:warnings.append('target_changed')
    except Limit:warnings.append('limit')
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):warnings.append('journal')
    return InstallationAudit(mid,state,target_text,tuple(rows),total,complete,tuple(warnings),observed)


def export(path,report):
    # Local diagnostic, contains relative paths (possibly user-specific names).
    # No absolute target, ID, hashes, token or account information.
    return write_new(Path(path).absolute(),{
        'format':'nexus-tab-installation-audit-v1','state':report.state,'observed':report.observed,
        'complete':report.complete,'result':report.result,'total':report.total,
        'counts':report.counts,'warnings':list(report.warnings),
        'files':[{'path':r.path,'current':r.current,'expected':r.expected,'backup':r.backup} for r in report.rows],
        'execution_proven':False,'automatic_repair':False,
    },8*1024**2)
