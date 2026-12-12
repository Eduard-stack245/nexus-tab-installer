"""Native archive installation queue; all mutations use ManagerBridge."""
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from nexus_tab_installer.downloads.archives import archive_identity
from nexus_tab_installer.integrations.install_preflight import HIGH_SUFFIXES
from nexus_tab_installer.integrations.manager_ordering import inventory_digest, enabled_ids_digest


@dataclass
class Entry:
    path: Path
    identity: tuple
    state: str = 'waiting'
    installed_id: str | None = None


class NativeInstallQueue:
    def __init__(self):
        self.items=[]
        self.index=0
        self.phase='idle'
        self.stop_requested=False
        self.manager=None
        self.context=None
        self.epoch=None
        self.workspace=None
        self.restored=False
        self.pending_install=None
        self.inventory=None
        self.enabled=None
        self.request_id=None
        self.prior_paths=set()
        self.prior_incomplete=False
        self.review_reasons=()
        self.group=False
        self.manifest=[]
        self.grant_id=None
        self.grant_paths=set()

    @property
    def active(self):
        return self.phase not in ('idle','done','stopped')

    @property
    def current(self):
        return self.items[self.index] if self.index<len(self.items) else None

    def start(self,snapshot,epoch,paths,*,group=False,workspace=None):
        if self.active or not snapshot or not 1<=len(paths)<=500:
            raise ValueError('Invalid native install queue')
        paths=[Path(p) for p in paths]
        if len(set(paths))!=len(paths):raise ValueError('Duplicate archives')
        items=[Entry(p,archive_identity(p)) for p in paths]
        file_ids=[e.identity[:2] for e in items if e.identity[1]]
        if len(set(file_ids))!=len(file_ids):raise ValueError('Duplicate archive identity')
        self.__init__()
        self.items=items
        self.manager=snapshot['manager']
        self.context=deepcopy(snapshot['context'])
        self.epoch=epoch
        self.workspace=workspace
        self.inventory=inventory_digest(snapshot['mods'])
        self.enabled=enabled_ids_digest(snapshot['mods'])
        self.group=bool(group)
        self.phase='preparing_consent' if self.group else 'next'

    def matches(self,snapshot,epoch,*,exact=True):
        return bool(snapshot and snapshot['manager']==self.manager and snapshot['context']==self.context and
                    epoch==self.epoch and (not exact or inventory_digest(snapshot['mods'])==self.inventory))

    def intact(self):
        return self.current is not None and archive_identity(self.current.path)==self.current.identity

    def advance(self,phase):
        self.phase=phase
        if self.current:self.current.state=phase

    def stop(self):
        if not self.active:return
        if self.phase in ('preparing_consent','authorizing','checking','preflight','installing'):
            self.stop_requested=True
        else:self.halt()

    def halt(self,state='stopped'):
        if self.current:self.current.state=state
        self.phase='stopped'
        self.request_id=None
        self.revoke_consent()

    def matches_workspace(self,snapshot,epoch,workspace):
        if self.workspace is not None and workspace!=self.workspace:return False
        return self.matches(snapshot,self.epoch if self.restored else epoch)

    def can_resume(self,snapshot,epoch,*,workspace=None):
        return bool(self.phase=='stopped' and self.current and not self.pending_install and self.current.state in ('stopped','waiting') and self.matches_workspace(snapshot,epoch,workspace))

    def resume(self,snapshot,epoch,*,workspace=None):
        if not self.can_resume(snapshot,epoch,workspace=workspace):raise ValueError('Queue cannot resume')
        if any(archive_identity(e.path)!=e.identity for e in self.items[self.index:]):
            raise ValueError('Archive changed')
        self.stop_requested=False
        self.epoch=epoch
        self.restored=False
        self.revoke_consent()
        self.advance('consent' if self.group and self.manifest else 'preparing_consent' if self.group else 'next')

    def activation_ids(self,snapshot,epoch,*,workspace=None):
        if self.active or self.pending_install or not self.matches_workspace(snapshot,epoch,workspace):return []
        confirmed={e.installed_id for e in self.items if e.state=='confirmed'}
        return sorted(m['id'] for m in snapshot['mods'] if m['id'] in confirmed and not m['enabled'])

    def bind(self,q,phase):
        if not q or q['manager']!=self.manager or q['context']!=self.context:
            raise ValueError('Wrong queued request')
        self.request_id=q['id']
        self.advance(phase)

    def record_publication(self,q,details):
        """Called before the bridge exposes a mutation to the manager."""
        from .bridge_recovery import INSTALL_OPS,ID
        from .manager_ordering import digest_ok
        if (not self.current or self.pending_install or q['op'] not in INSTALL_OPS or
                not ID.fullmatch(q['id']) or q.get('before_inventory')!=self.inventory or
                not digest_ok(q.get('archive_sha256'))):raise ValueError('Invalid queued publication')
        self.remember_preview(details)
        self.bind(q,'installing')
        self.pending_install={'id':q['id'],'sha256':q['archive_sha256'],'op':q['op']}

    def revoke_consent(self):
        self.grant_id=None
        self.grant_paths.clear()

    def prepare_manifest(self):
        """Hash the frozen selection, without making any manager mutation."""
        from nexus_tab_installer.downloads.integrity import fingerprint
        result=[]
        for item in self.items[self.index:]:
            if self.stop_requested:return None
            digest,identity=fingerprint(item.path)
            if identity!=item.identity:raise ValueError('Archive changed')
            result.append((item.path,identity,digest))
        return None if self.stop_requested else result

    def remaining_manifest(self):
        paths={e.path for e in self.items[self.index:]}
        return [r for r in self.manifest if r[0] in paths]

    def authorized(self,q,snapshot,epoch,library):
        if self.phase!='authorizing' or self.request_id!=q['id'] or not self.matches(snapshot,epoch):
            raise ValueError('Wrong group authorization')
        self.grant_id=q['id']
        self.grant_paths={Path(library)/r[0] for r in q['manifest']}
        if not self.current or self.current.path not in self.grant_paths:raise ValueError('Missing current archive')
        self.request_id=None
        self.advance('next')

    def group_ready(self):
        return bool(self.grant_id and self.current and self.current.path in self.grant_paths)

    def verify_group_digest(self,digest):
        if not self.group:return
        if not self.current or not any(p==self.current.path and i==self.current.identity and h==digest for p,i,h in self.manifest):
            raise ValueError('Archive changed after group selection')

    def can_auto_install(self,details,report,assessment):
        reasons=[]
        if not details or not report or not assessment:
            self.review_reasons=('incomplete',)
            return False
        candidates=details['candidates']
        keys={p.casefold() for p in candidates}
        if self.prior_incomplete:reasons.append('earlier_layout')
        if keys&self.prior_paths:reasons.append('queue_overlap')
        if (details['fomod'] or details['executables'] or
                any(PurePosixPath(p).suffix.casefold() in HIGH_SUFFIXES for p in candidates)):
            reasons.append('complex')
        if assessment['required'] or assessment['optional'] or assessment['critical']:reasons.append('dependencies')
        if assessment['partial'] or report['partial'] or details['files']!=len(candidates) or len(candidates)!=report['checked'] or not candidates:
            reasons.append('incomplete')
        if report['matched']:reasons.append('active_overlap')
        if self.manager=='vortex' and report.get('deployment_pending') is not False:reasons.append('deployment')
        self.review_reasons=tuple(reasons)
        return not reasons

    def remember_preview(self,details):
        self.prior_paths.update(p.casefold() for p in details['candidates'])
        if details['fomod'] or details['files']!=len(details['candidates']):self.prior_incomplete=True

    def installed(self,q,ok,snapshot,epoch,installed_id):
        if self.phase!='installing' or self.request_id!=q['id']:
            raise ValueError('Unrelated installation result')
        if not ok:
            self.halt('failed');return
        if (not self.matches(snapshot,epoch,exact=False) or not installed_id
                or not any(m['id']==installed_id for m in snapshot['mods'])):
            self.halt('unconfirmed');return
        self.current.installed_id=installed_id
        if enabled_ids_digest(snapshot['mods'])!=self.enabled:
            self.halt('activation_changed');return
        self.grant_paths.discard(self.current.path)
        self.current.state='confirmed'
        self.pending_install=None
        self.inventory=inventory_digest(snapshot['mods'])
        self.index+=1
        self.request_id=None
        self.phase='done' if self.index==len(self.items) else 'stopped' if self.stop_requested else 'next'
        if self.phase in ('done','stopped'):self.revoke_consent()
        elif self.group and not self.group_ready():self.advance('consent')
