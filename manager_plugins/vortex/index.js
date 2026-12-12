'use strict';
// Explicit session activation starts local polling; no network listener.
const fs=require('fs');
const path=require('path');
const crypto=require('crypto');

function inventory(api, selectors) {
  const state=api.getState();
  const profile=selectors.activeProfile(state);
  if (!profile || !profile.id || !profile.gameId) throw Error('No active Vortex profile');
  const mods=state.persistent.mods[profile.gameId] || {};
  const rows=Object.entries(mods).filter(([id,m])=>m.state==='installed').map(([id,m])=>({
    id, name:String((m.attributes||{}).customFileName || (m.attributes||{}).name || id),
    enabled:!!(profile.modState && profile.modState[id] && profile.modState[id].enabled),
    version:String((m.attributes||{}).version || '')
  }));
  return {context:{game:profile.gameId,profile:profile.id,instance:'Vortex',profile_name:String(profile.name || profile.id)},mods:rows};
}
function same(a,b) { return a && b && ['game','profile','instance','profile_name'].every(k=>a[k]===b[k]); }
// Read only the public connector state; no private DB or profile activation.
function profileCatalog(api,selectors,initial) {
  function collect() {
    const state=api.getState(), active=selectors.activeProfile(state);
    const rows=state.persistent?.profiles;
    const validText=v=>typeof v==='string'&&v.trim()===v&&Array.from(v).length>0&&Array.from(v).length<=240&&!/[\p{C}\p{Zl}\p{Zp}]/u.test(v);
    if(!rows||typeof rows!=='object'||Array.isArray(rows)||Object.keys(rows).length>1000||
       !active||active.id!==initial.context.profile||active.gameId!==initial.context.game)return null;
    const result=[];
    for(const [id,p] of Object.entries(rows)){
      if(!p||p.id!==id||!validText(id)||typeof p.gameId!=='string'||!/^[a-z0-9_-]{2,80}$/.test(p.gameId)||!validText(p.name||id))return null;
      result.push({id,game:p.gameId,name:p.name||id});
    }
    const current=result.find(p=>p.id===active.id);
    if(!current||current.game!==initial.context.game||current.name!==initial.context.profile_name)return null;
    result.sort((a,b)=>compareCodePoints(a.id,b.id));
    return {version:1,profiles:result};
  }
  const first=collect();
  if(!first||JSON.stringify(first)!==JSON.stringify(collect())||!same(initial.context,inventory(api,selectors).context))return null;
  return first;
}


// Match Python's inventory_digest: code-point order, sorted field names,
// and ensure_ascii JSON (including surrogate pairs for non-BMP characters).
function compareCodePoints(a,b) {
  const x=Array.from(a,c=>c.codePointAt(0)),y=Array.from(b,c=>c.codePointAt(0));
  for(let i=0;i<Math.min(x.length,y.length);i++)if(x[i]!==y[i])return x[i]-y[i];
  return x.length-y.length;
}
function asciiDigest(value) {
  const canonical=JSON.stringify(value).replace(/[\x7f-\uffff]/g,c=>'\\u'+c.charCodeAt(0).toString(16).padStart(4,'0'));
  return crypto.createHash('sha256').update(canonical,'ascii').digest('hex');
}
function enabledIdsDigest(rows) {
  return asciiDigest(rows.filter(m=>m.enabled).map(m=>m.id).sort(compareCodePoints));
}
function installInventoryDigest(rows) {
  const sorted=rows.map(m=>({enabled:m.enabled,id:m.id,name:Array.from(m.name).slice(0,240).join(''),
    version:Array.from(m.version).slice(0,60).join('')})).sort((a,b)=>compareCodePoints(a.id,b.id));
  return asciiDigest(sorted);
}
function checkInstallInventory(rows,q) {
  if(rows.length>15000||installInventoryDigest(rows)!==q.before_inventory||
     (['install_checked_v3','install_checked_v4'].includes(q.op)&&enabledIdsDigest(rows)!==q.before_enabled))throw Error('Mod state changed');
}

function safeArchive(folder,q) {
  const root=path.resolve(folder,'..','..','sessions');
  if(typeof q.archive!=='string'||q.archive.split('/').length!==2||q.archive.split('/').some(s=>!s||s==='..'||s==='.'||s.includes('\\')||s.includes(':')))throw Error('Unsafe archive');
  const archive=path.resolve(root,q.archive);
  if(!archive.toLowerCase().startsWith(root.toLowerCase()+path.sep)||fs.realpathSync(archive).toLowerCase()!==archive.toLowerCase()||!['.zip','.7z','.rar'].includes(path.extname(archive).toLowerCase()))throw Error('Unsafe archive');
  const stat=fs.statSync(archive);
  if(!stat.isFile()||stat.size!==q.size||Math.abs(Math.floor(stat.mtimeMs)-q.modified_ms)>2)throw Error('Archive changed');
  return archive;
}
function running(state) {return !!(state.session && state.session.base && Object.keys(state.session.base.toolsRunning||{}).length);}
// Vortex 2.0.2 clears this progress entry via setProgress(undefined,
// undefined); the reducer retains {text:undefined, percent:NaN}.
// Only the exact native cleared marker (or legacy absence/false) is idle.
// Numeric progress including 0/100, and malformed markers remain blocked.
function profileDeploying(state) {
  const marker=state.session?.base?.progress?.profile?.deploying;
  if(marker===undefined||marker===false)return false;
  return !(marker!==null&&typeof marker==='object'&&!Array.isArray(marker)&&
    [Object.prototype,null].includes(Object.getPrototypeOf(marker))&&
    Object.hasOwn(marker,'percent')&&Number.isNaN(marker.percent)&&marker.text===undefined&&
    Object.keys(marker).every(k=>k==='text'||k==='percent'));
}

function confirmedInventory(api,selectors,context) {
  let result;
  try {result=inventory(api,selectors);}catch(e){throw Error('Mutation result not confirmed');}
  if(!same(result.context,context))throw Error('Mutation result not confirmed');
  return result;
}
// Native Vortex may cache the resolved local ID in idHint after deployment.
// Accept only the explicit ID and its identical hint, never a hint alone,
// another ID, or extra predicates as an unconditional local reference.
function exactLocalRef(ref) {
  return !!(ref&&typeof ref==='object'&&!Array.isArray(ref)&&
    [Object.prototype,null].includes(Object.getPrototypeOf(ref))&&
    Object.hasOwn(ref,'id')&&typeof ref.id==='string'&&ref.id.length>0&&
    Object.keys(ref).every(k=>k==='id'||k==='idHint')&&
    (!Object.hasOwn(ref,'idHint')||ref.idHint===ref.id));
}
// A group may include its own dependents, but must not break an active
// mod outside that group. Unknown reference semantics fail closed.
function checkGroupDependents(api,selectors,context,selected,util,otherProfile=null) {
  const state=api.getState(),active=selectors.activeProfile(state),profile=otherProfile||active;
  if(!active||active.id!==context.profile||active.gameId!==context.game||!profile||profile.gameId!==context.game)
    throw Error('Mod state changed');
  const mods=state.persistent?.mods?.[context.game];
  if(!mods||typeof mods!=='object'||Array.isArray(mods)||!profile.modState)
    throw Error('Dependency check unavailable');
  let budget=100000;
  for(const [id,status] of Object.entries(profile.modState)) {
    if(selected.has(id)||!status?.enabled)continue;
    const mod=mods[id];
    if(!mod)throw Error('Dependency check unavailable');
    const rules=mod.rules;
    if(rules===undefined)continue;
    if(!Array.isArray(rules))throw Error('Dependency check unavailable');
    for(const rule of rules) {
      if(--budget<0||!rule||typeof rule!=='object'||Array.isArray(rule)||typeof rule.type!=='string')
        throw Error('Dependency check unavailable');
      if(rule.type!=='requires')continue;
      const ref=rule.reference;
      if(!ref||typeof ref!=='object'||Array.isArray(ref)||!Object.keys(ref).length)
        throw Error('Dependency check unavailable');
      if(typeof ref.id==='string'&&selected.has(ref.id))
        throw Error('An enabled mod depends on this mod');
      if(exactLocalRef(ref))continue;
      if(typeof util.testModReference!=='function')throw Error('Dependency check unavailable');
      for(const target of selected) {
        if(--budget<0)throw Error('Dependency check unavailable');
        let matches;
        try{matches=util.testModReference({...mods[target],id:target},ref);}
        catch(e){throw Error('Dependency check unavailable');}
        if(matches===true)throw Error('An enabled mod depends on this mod');
        if(matches!==false)throw Error('Dependency check unavailable');
      }
    }
  }
}

function removalScope(api,selectors,context,selected,util) {
  const state=api.getState(),profiles=state.persistent?.profiles,active=selectors.activeProfile(state);
  if(!profiles||typeof profiles!=='object'||Array.isArray(profiles)||Object.keys(profiles).length>1000||
     !active||active.id!==context.profile||active.gameId!==context.game||!profiles[active.id])throw Error('Cannot verify other profiles');
  const scope=[];let budget=100000;
  for(const [id,p] of Object.entries(profiles)) {
    if(!p||p.id!==id||typeof p.gameId!=='string')throw Error('Cannot verify other profiles');
    if(p.gameId!==context.game)continue;
    if(!p.modState||typeof p.modState!=='object'||Array.isArray(p.modState))throw Error('Cannot verify other profiles');
    const enabled=[];
    for(const [mod,status] of Object.entries(p.modState)) {
      if(--budget<0||!status||typeof status!=='object'||Array.isArray(status)||
         (status.enabled!==undefined&&typeof status.enabled!=='boolean'))throw Error('Cannot verify other profiles');
      if(status.enabled) {
        if(selected.has(mod))throw Error('Mod enabled in another profile');
        enabled.push(mod);
      }
    }
    checkGroupDependents(api,selectors,context,selected,util,p);
    scope.push([id,String(p.name||id),enabled.sort(compareCodePoints)]);
  }
  return asciiDigest(scope.sort((a,b)=>compareCodePoints(a[0],b[0])));
}
async function removeNative(api,context,id) {
  await new Promise((resolve,reject)=>{
    api.events.emit('remove-mod',context.game,id,err=>err?reject(err):resolve());
  });
}
// Vortex 2.0.2 reports remove-mod completion before clearing its
// session.base.activity.mods marker. Do not overlap that native activity.
function removalActivity(state,ownId=null) {
  const activity=state.session?.base?.activity;
  if(!activity||typeof activity!=='object'||Array.isArray(activity))
    throw Error('Manager activity unavailable or busy');
  let pending=false;
  for(const [group,ids] of Object.entries(activity)) {
    if(!Array.isArray(ids))throw Error('Manager activity unavailable or busy');
    if(!ids.length)continue;
    if(ownId===null||group!=='mods'||ids.length!==1||ids[0]!=='removing_'+ownId)
      throw Error('Manager activity unavailable or busy');
    pending=true;
  }
  return pending;
}
async function waitRemovalActivity(api,selectors,context,id,expires) {
  const deadline=Math.min(expires*1000,Date.now()+5000);
  // Yield even for an already cleared marker, then observe fresh state.
  // This confirms native activity only, not completion of every extension hook.
  for(let attempts=0;attempts<101;attempts++) {
    if(Date.now()>deadline)throw Error('Mutation result not confirmed');
    const state=api.getState(),profile=selectors.activeProfile(state);
    if(!profile||profile.id!==context.profile||profile.gameId!==context.game||running(state))
      throw Error('Mutation result not confirmed');
    const pending=removalActivity(state,id);
    if(attempts>0&&!pending)return;
    if(attempts<100)await new Promise(resolve=>setTimeout(resolve,50));
  }
  throw Error('Mutation result not confirmed');
}
async function removeBatch(api,selectors,q,approve,initial,util) {
  const ids=q.mod_ids;
  if(!Array.isArray(ids)||ids.length<1||ids.length>500||ids.some(i=>typeof i!=='string'||!i||Array.from(i).length>4096)||new Set(ids).size!==ids.length)
    throw Error('Mod state changed');
  const selected=new Set(ids),context=initial.context;
  const eligible=new Set(initial.mods.filter(m=>!m.enabled).map(m=>m.id));
  if(initial.mods.length>15000||ids.some(i=>!eligible.has(i))||installInventoryDigest(initial.mods)!==q.before_inventory||
     installInventoryDigest(initial.mods.filter(m=>!selected.has(m.id)))!==q.result_inventory)throw Error('Mod state changed');
  function guard(targets) {
    if(Date.now()/1000>q.expires)throw Error('Request expired');
    if(running(api.getState()))throw Error('A game or tool is running');
    removalActivity(api.getState());
    return removalScope(api,selectors,context,targets,util);
  }
  const scope=guard(selected);
  const names=initial.mods.filter(m=>selected.has(m.id)).map(m=>m.name);
  const summary=String(ids.length)+'\n'+names.slice(0,8).join('\n')+(ids.length>8?'\n... (+'+(ids.length-8)+')':'');
  if(!await approve('remove',summary,context.profile_name))throw Error('Cancelled');
  let current=initial.mods,started=false;
  try {
    for(const id of ids) {
      const fresh=inventory(api,selectors);
      if(!same(fresh.context,context)||installInventoryDigest(fresh.mods)!==installInventoryDigest(current)||guard(selected)!==scope)
        throw Error('Mod state changed');
      if(!current.some(m=>m.id===id&&!m.enabled))throw Error('Mod state changed');
      started=true;
      await removeNative(api,context,id);
      await waitRemovalActivity(api,selectors,context,id,q.expires);
      const result=confirmedInventory(api,selectors,context);
      if(installInventoryDigest(result.mods)!==installInventoryDigest(current.filter(m=>m.id!==id)))throw Error('Mutation result not confirmed');
      selected.delete(id);
      if(removalScope(api,selectors,context,selected,util)!==scope)throw Error('Mutation result not confirmed');
      current=result.mods;
    }
    if(installInventoryDigest(current)!==q.result_inventory)throw Error('Mutation result not confirmed');
  } catch(e) {if(started)throw Error('Mutation result not confirmed');throw e;}
  return {context,mods:current};
}

async function toggleBatch(api,selectors,actions,q,approve,initial,util) {
  const desired=q.op==='enable_batch',ids=q.mod_ids;
  if(!Array.isArray(ids)||ids.length<1||ids.length>500||ids.some(i=>typeof i!=='string'||!i||Array.from(i).length>4096)||new Set(ids).size!==ids.length)
    throw Error('Mod state changed');
  const selected=new Set(ids);
  function validate(rows) {
    const eligible=new Set(rows.filter(m=>m.enabled!==desired).map(m=>m.id));
    if(rows.length>15000||ids.some(id=>!eligible.has(id))||installInventoryDigest(rows)!==q.before_inventory||
       installInventoryDigest(rows.map(m=>selected.has(m.id)?{...m,enabled:desired}:m))!==q.result_inventory)
      throw Error('Mod state changed');
  }
  validate(initial.mods);
  if(!desired)checkGroupDependents(api,selectors,initial.context,selected,util);
  const names=initial.mods.filter(m=>selected.has(m.id)).map(m=>m.name);
  const summary=String(ids.length)+'\n'+names.slice(0,8).join('\n')+(ids.length>8?'\n... (+'+(ids.length-8)+')':'');
  if(!await approve(desired?'enable':'disable',summary,initial.context.profile_name))
    throw Error('Cancelled');
  if(Date.now()/1000>q.expires)throw Error('Request expired');
  const fresh=inventory(api,selectors);
  if(!same(fresh.context,initial.context)||JSON.stringify(fresh.mods)!==JSON.stringify(initial.mods))throw Error('Mod state changed');
  validate(fresh.mods);
  if(!desired)checkGroupDependents(api,selectors,fresh.context,selected,util);
  if(running(api.getState()))throw Error('A game or tool is running');
  if(typeof actions.setModsEnabled!=='function')throw Error('Unsupported Vortex API version');
  try {
    await actions.setModsEnabled(api,fresh.context.profile,ids,desired);
    const result=confirmedInventory(api,selectors,initial.context);
    if(installInventoryDigest(result.mods)!==q.result_inventory)throw Error('Mutation result not confirmed');
    return result;
  } catch(e) {throw Error('Mutation result not confirmed');}
}

const GROUP_TTL_MS=1800000;
const GROUP_HIGH=new Set(['.esp','.esm','.esl','.dll','.exe','.pex','.psc','.bat','.cmd','.ps1','.com','.msi','.scr']);
function clearGroup(session) {
  if(session)for(const key of Object.keys(session))delete session[key];
}
function groupRows(folder,q) {
  const rows=q.manifest,seen=new Set();
  if(!Array.isArray(rows)||rows.length<1||rows.length>500)throw Error('Group consent unavailable');
  for(const row of rows) {
    if(!Array.isArray(row)||row.length!==4||typeof row[0]!=='string'||/[\x00-\x1f]/.test(row[0])||
       typeof row[1]!=='string'||!/^[0-9a-f]{64}$/.test(row[1])||
       !Number.isSafeInteger(row[2])||row[2]<0||row[2]>8*1024**3||
       !Number.isSafeInteger(row[3])||seen.has(row[0].toLowerCase()))throw Error('Group consent unavailable');
    safeArchive(folder,{archive:row[0],size:row[2],modified_ms:row[3]});
    seen.add(row[0].toLowerCase());
  }
  return rows;
}
async function authorizeGroup(api,selectors,q,approve,folder,session) {
  if(!session)throw Error('Group consent unavailable');
  clearGroup(session);
  const initial=inventory(api,selectors);
  if(!same(initial.context,q.context))throw Error('Active profile changed');
  if(running(api.getState()))throw Error('A game or tool is running');
  if(initial.mods.length>15000||installInventoryDigest(initial.mods)!==q.before_inventory||
     enabledIdsDigest(initial.mods)!==q.before_enabled)throw Error('Mod state changed');
  const manifest=groupRows(folder,q);
  const names=manifest.map(r=>path.basename(r[0]));
  const summary=String(names.length)+'\n'+names.slice(0,8).join('\n')+(names.length>8?'\n... (+'+(names.length-8)+')':'');
  if(!await approve('install_group',summary,initial.context.profile_name))throw Error('Cancelled');
  if(Date.now()/1000>q.expires)throw Error('Request expired');
  if(running(api.getState()))throw Error('A game or tool is running');
  if(JSON.stringify(initial)!==JSON.stringify(inventory(api,selectors)))throw Error('Mod state changed');
  groupRows(folder,q);
  Object.assign(session,{id:q.id,context:initial.context,inventory:q.before_inventory,
    enabled:q.before_enabled,manifest:manifest.map(r=>r.slice()),paths:new Set(),deadline:Date.now()+GROUP_TTL_MS});
  return {...initial,queue_id:q.id};
}
function groupPreflight(session,q,result) {
  if(!session?.id)return;
  delete session.preflight;
  if(Date.now()>session.deadline||!same(result.context,session.context)||
     installInventoryDigest(result.mods)!==session.inventory||
     !session.manifest.some(r=>r[0]===q.archive&&r[2]===q.size&&r[3]===q.modified_ms)) {
    clearGroup(session);return;
  }
  if(plainGroupReport(q,result.analysis)&&!q.candidates.some(p=>session.paths.has(p.toLowerCase())))session.preflight={...q};
}
function plainGroupReport(q,r) {
  return r?.partial===false&&Array.isArray(r.matched_paths)&&r.matched_paths.length===0&&
     Array.isArray(r.overlaps)&&r.overlaps.length===0&&r.guard_version===1&&r.deployment_pending===false&&
     !q.masters?.length&&!q.candidates.some(p=>GROUP_HIGH.has(path.extname(p).toLowerCase())||p.toLowerCase().split('/').includes('fomod'));
}
function groupMember(session,q) {
  if(!session?.id||session.id!==q.queue_id||Date.now()>session.deadline||
     !same(session.context,q.context)||session.inventory!==q.before_inventory||session.enabled!==q.before_enabled||
     !q.master_guard||Object.keys(q.master_guard).length)
    throw Error('Group consent unavailable');
  const preflight=session.preflight;
  delete session.preflight;
  if(!preflight||!same(preflight.context,q.context)||['archive','size','modified_ms','game'].some(k=>preflight[k]!==q[k]))throw Error('Group consent unavailable');
  const member=session.manifest.findIndex(r=>r[0]===q.archive&&r[1]===q.archive_sha256&&r[2]===q.size&&r[3]===q.modified_ms);
  if(member<0)throw Error('Group consent unavailable');
  return {member,preflight};
}
function checkFreshGroup(api,selectors,util,q,preflight) {
  const checked={...preflight,expires:q.expires};
  const result=analyzeMod(api,selectors,util,checked);
  if(!same(result.context,q.context)||!plainGroupReport(checked,result.analysis))throw Error('Group consent unavailable');
  checkInstallInventory(result.mods,q);
}

async function execute(api, selectors, actions, q, approve, folder, util={},groupPreflightRequest=null) {
  const initial=inventory(api,selectors);
  if (q.op==='list') {
    const catalog=profileCatalog(api,selectors,initial);
    return catalog?{...initial,profile_catalog:catalog}:initial;
  }
  if (!same(initial.context,q.context)) throw Error('Active profile changed');
  if(['enable_batch','disable_batch'].includes(q.op))return toggleBatch(api,selectors,actions,q,approve,initial,util);
  if(['remove_batch','remove_batch_v2'].includes(q.op))return removeBatch(api,selectors,q,approve,initial,util);
  if(['install','install_checked','install_checked_v2','install_checked_v3','install_checked_v4','deploy'].includes(q.op)) {
    const archive=q.op!=='deploy'?safeArchive(folder,q):null;
    if(archive&&q.game!==initial.context.game)throw Error('Wrong game');
    if(['install_checked','install_checked_v2','install_checked_v3','install_checked_v4'].includes(q.op))checkInstallInventory(initial.mods,q);
    if(q.op==='install_checked_v4') {
      if(!groupPreflightRequest||running(api.getState())||api.getState().persistent.deployment?.needToDeploy?.[initial.context.game]!==false)throw Error('Group consent unavailable');
    } else if(!await approve(['install_checked','install_checked_v2','install_checked_v3'].includes(q.op)?'install':q.op,archive?path.basename(archive):initial.context.game,initial.context.profile_name))throw Error('Cancelled');
    if(Date.now()/1000>q.expires||!same(inventory(api,selectors).context,initial.context)||running(api.getState()))throw Error('Profile changed, running game or expired request');
    if(q.op==='deploy') {
      await new Promise((resolve,reject)=>api.events.emit('deploy-mods',err=>err?reject(err):resolve(),initial.context.profile,undefined,{manual:true}));
      const result=confirmedInventory(api,selectors,initial.context);
      if(api.getState().persistent.deployment?.needToDeploy?.[initial.context.game]===true)
        throw Error('Mutation result not confirmed');
      return result;
    }
    if(safeArchive(folder,q)!==archive)throw Error('Archive changed');
    if(['install_checked','install_checked_v2','install_checked_v3','install_checked_v4'].includes(q.op)) {
      checkInstallInventory(inventory(api,selectors).mods,q);
      checkInstallGuard(api,selectors,q,archive);
      const reviewed=inventory(api,selectors);
      if(!same(reviewed.context,initial.context)||running(api.getState())||safeArchive(folder,q)!==archive||Date.now()/1000>q.expires)throw Error('Active profile changed');
      checkInstallInventory(reviewed.mods,q);
    }
    if(q.op==='install_checked_v4')checkFreshGroup(api,selectors,util,q,groupPreflightRequest);
    const ids=await new Promise(resolve=>api.events.emit('import-downloads',[archive],resolve,true));
    if(!Array.isArray(ids)||ids.length!==1||!same(inventory(api,selectors).context,initial.context)||running(api.getState()))throw Error('Archive import or active profile changed');
    if(['install_checked','install_checked_v2','install_checked_v3','install_checked_v4'].includes(q.op)) {
      if(Date.now()/1000>q.expires)throw Error('Request expired');
      checkMasterGuard(api,selectors,q);
      const reviewed=inventory(api,selectors);
      if(!same(reviewed.context,initial.context)||running(api.getState())||Date.now()/1000>q.expires)throw Error('Active profile changed');
      checkInstallInventory(reviewed.mods,q);
    }
    if(q.op==='install_checked_v4') {
      checkFreshGroup(api,selectors,util,q,groupPreflightRequest);
      if(running(api.getState())||Date.now()/1000>q.expires||safeArchive(folder,q)!==archive)throw Error('Group consent unavailable');
    }
    // Native Vortex accepts a boolean allowAutoEnable; undefined delegates to
    // automation settings and can also deploy. This command approves installation only.
    const installed_id=await new Promise((resolve,reject)=>api.events.emit('start-install-download',ids[0],false,(err,id)=>err?reject(err):resolve(id)));
    const result=confirmedInventory(api,selectors,initial.context);
    if(typeof installed_id!=='string'||!installed_id||!result.mods.some(m=>m.id===installed_id))
      throw Error('Mutation result not confirmed');
    if(['install_checked_v3','install_checked_v4'].includes(q.op) && (result.mods.length>15000||enabledIdsDigest(result.mods)!==q.before_enabled))
      throw Error('Mutation result not confirmed');
    return {...result,installed_id};
  }
  const mod=initial.mods.find(m=>m.id===q.mod);
  if (!mod || typeof q.expected!=='boolean' || mod.enabled!==q.expected) throw Error('Mod state changed');
  const replay=['replay_enable','replay_disable'].includes(q.op);
  if ((replay || Object.hasOwn(q,'version')) && (q.name!==Array.from(mod.name).slice(0,240).join('') || q.version!==Array.from(mod.version).slice(0,60).join(''))) throw Error('Mod state changed');
  if(replay)q={...q,op:q.op.slice(7)};
  if (q.op==='remove' && mod.enabled) throw Error('Disable mod first');
  if (!await approve(q.op,mod.name,initial.context.profile_name)) throw Error('Cancelled');
  if (Date.now()/1000>q.expires) throw Error('Request expired');
  const fresh=inventory(api,selectors);
  const match=fresh.mods.find(m=>m.id===mod.id);
  if (!same(fresh.context,initial.context) || !match || match.enabled!==mod.enabled || match.name!==mod.name || match.version!==mod.version) throw Error('Mod or profile changed');
  const state=api.getState();
  if (running(state)) throw Error('A game or tool is running');
  if (['disable','remove'].includes(q.op)) {
    const mods=state.persistent.mods[fresh.context.game];
    const profile=selectors.activeProfile(state);
    const profiles=q.op==='remove'?Object.values(state.persistent.profiles||{}).filter(p=>p.gameId===fresh.context.game):[profile];
    if(q.op==='remove'&&!profiles.some(p=>p.id===profile.id))throw Error('Cannot verify other profiles');
    for(const [id,dependent] of Object.entries(mods)) {
      if(id===mod.id||!profiles.some(p=>p.modState?.[id]?.enabled))continue;
      for(const rule of dependent.rules||[]) {
        if(rule.type!=='requires'||!rule.reference)continue;
        if(rule.reference.id===mod.id||typeof util.testModReference!=='function'||util.testModReference({...mods[mod.id],id:mod.id},rule.reference))throw Error('An enabled mod depends on this mod');
      }
    }
  }
  if (q.op==='remove') {
    // All profiles for this game share installed mods. Refuse when enabled anywhere.
    if (!state.persistent.profiles) throw Error('Cannot verify other profiles');
    if (Object.values(state.persistent.profiles).some(p=>p.gameId===fresh.context.game && p.modState && p.modState[mod.id] && p.modState[mod.id].enabled)) throw Error('Mod enabled in another profile');
    await removeNative(api,fresh.context,mod.id);
  } else if (['enable','disable'].includes(q.op)) {
    if (typeof actions.setModsEnabled!=='function') throw Error('Unsupported Vortex API version');
    await actions.setModsEnabled(api,fresh.context.profile,[mod.id],q.op==='enable');
  } else throw Error('Unknown command');
  const result=confirmedInventory(api,selectors,initial.context);
  const observed=result.mods.find(m=>m.id===mod.id);
  if(q.op==='remove' ? !!observed : (!observed||observed.enabled!==(q.op==='enable')||
      observed.name!==mod.name||observed.version!==mod.version))
    throw Error('Mutation result not confirmed');
  return result;
}
// Only simple explicit rules are editable. A full bounded receipt protects
// all other rule data and the profile membership of this game.
function exactRule(rule,known) {
  return rule&&typeof rule==='object'&&!Array.isArray(rule)&&
    Object.keys(rule).length===2&&['before','after'].includes(rule.type)&&
    Object.hasOwn(rule,'type')&&Object.hasOwn(rule,'reference')&&
    exactLocalRef(rule.reference)&&known.has(rule.reference.id);
}
function boundedCanonical(value,budget,depth=0) {
  if(depth>16||--budget.nodes<0)throw Error('Rule receipt limit');
  if(value===null||typeof value==='boolean')return value;
  if(typeof value==='number'&&Number.isFinite(value))return value;
  if(typeof value==='string') {
    budget.bytes-=Buffer.byteLength(value);if(budget.bytes<0)throw Error('Rule receipt limit');return value;
  }
  if(Array.isArray(value))return value.map(v=>boundedCanonical(v,budget,depth+1));
  if(value&&typeof value==='object'&&[Object.prototype,null].includes(Object.getPrototypeOf(value))) {
    const entries=[];
    for(const k of Object.keys(value).sort()) {
      budget.bytes-=Buffer.byteLength(k);if(budget.bytes<0)throw Error('Rule receipt limit');
      if(value[k]!==undefined)entries.push([k,boundedCanonical(value[k],budget,depth+1)]);
    }
    return Object.fromEntries(entries);
  }
  throw Error('Unsupported rule state');
}
function ruleHash(value){return crypto.createHash('sha256').update(JSON.stringify(value)).digest('hex');}
function ruleKey(row){return JSON.stringify(row);}
function explicitEdges(rules) {
  const edges=new Map();
  for(const [a,type,b] of rules) {
    const edge=type==='before'?[a,b]:[b,a];edges.set(ruleKey(edge),edge);
  }
  return [...edges.values()];
}
function hasCycle(ids,edges) {
  const next=new Map(ids.map(id=>[id,new Set()])),count=new Map(ids.map(id=>[id,0]));
  for(const [a,b] of edges) {
    if(!next.has(a)||!next.has(b))throw Error('Invalid rule graph');
    if(!next.get(a).has(b)){next.get(a).add(b);count.set(b,count.get(b)+1);}
  }
  const queue=ids.filter(id=>count.get(id)===0);
  for(let i=0;i<queue.length;i++)for(const target of next.get(queue[i])) {
    count.set(target,count.get(target)-1);if(count.get(target)===0)queue.push(target);
  }
  return queue.length!==ids.length;
}
function ruleSnapshot(api,selectors,actions,initial) {
  const state=api.getState(),game=initial.context.game,mods=state.persistent.mods[game]||{};
  const known=new Set(initial.mods.map(m=>m.id));
  const short=s=>typeof s==='string'&&s.length>0&&Array.from(s).length<=240&&!/[\x00-\x1f]/.test(s);
  // No mutation while an unknown mod is being installed or a profile is changing.
  if(Object.keys(mods).length!==known.size||known.size>2000||[...known].some(id=>!short(id)))return null;
  const profiles=state.persistent.profiles;
  if(!profiles||typeof profiles!=='object'||Array.isArray(profiles)||Object.keys(profiles).length>1000)return null;
  if(Object.entries(profiles).some(([id,p])=>!p||p.id!==id||typeof p.gameId!=='string'))return null;
  const relevant=Object.entries(profiles).filter(([,p])=>p?.gameId===game).sort(([a],[b])=>a<b?-1:a>b?1:0);
  if(!relevant.length||relevant.length>128||!relevant.some(([id])=>id===initial.context.profile))return null;
  let enabledCount=0;
  const scope=[];
  for(const [id,p] of relevant) {
    if(p.id!==id||!short(id)||!p.modState||typeof p.modState!=='object'||Array.isArray(p.modState))return null;
    const name=String(p.name||id);
    if(!short(name)||Object.keys(p.modState).length>10000)return null;
    const enabled=[];
    for(const [modId,status] of Object.entries(p.modState)) {
      if(!status||typeof status!=='object'||Array.isArray(status)||
         (status.enabled!==undefined&&typeof status.enabled!=='boolean'))return null;
      if(status.enabled===true) {
        if(!known.has(modId)||++enabledCount>10000)return null;
        enabled.push(modId);
      }
    }
    scope.push({id,name,enabled:enabled.sort()});
  }
  const active=scope.find(p=>p.id===initial.context.profile);
  if(active.name!==initial.context.profile_name||initial.mods.some(m=>m.enabled!==active.enabled.includes(m.id)))return null;
  const rules=[],raw=[],nativeRules=new Map(),blocked=new Set(),budget={nodes:100000,bytes:1024*1024};
  let count=0;
  try {
    for(const id of [...known].sort()) {
      const mod=mods[id];
      if(!mod||mod.state!=='installed'||(mod.rules!==undefined&&!Array.isArray(mod.rules)))return null;
      const canonical=[];
      for(const rule of mod.rules||[]) {
        if(++count>10000||!rule||typeof rule!=='object'||Array.isArray(rule))return null;
        const value=boundedCanonical(rule,budget);
        // Keep semantic receipts stable across native cache enrichment, but
        // retain the actual exact ordering record for the native remove action.
        // Unknown/conditional rules remain byte-semantically bound as before.
        if(Object.keys(rule).length===2&&Object.hasOwn(rule,'type')&&Object.hasOwn(rule,'reference')&&
           ['before','after','requires','recommends','conflicts','provides'].includes(rule.type)&&
           exactLocalRef(rule.reference)&&known.has(rule.reference.id))delete value.reference.idHint;
        canonical.push(JSON.stringify(value));
        if(['before','after'].includes(rule.type)) {
          // Unresolved/ignored/metadata-bearing rules cannot safely be edited.
          if(!exactRule(rule,known))return null;
          const row=[id,rule.type,rule.reference.id];
          rules.push(row);nativeRules.set(ruleKey(row),{type:rule.type,reference:{...rule.reference}});
        } else {
          // Preserve other dependency rules; conservatively do not edit their owner.
          blocked.add(id);
          if(!['requires','recommends','conflicts','provides'].includes(rule.type))return null;
        }
      }
      // Exact independent ordering rules form a set. Preserve other owners' rule sequence.
      raw.push([id,blocked.has(id)?canonical:canonical.sort()]);
    }
  } catch(e){return null;}
  if(rules.length>2000||new Set(rules.map(ruleKey)).size!==rules.length)return null;
  const identity=initial.mods.map(m=>[m.id,m.name,m.version,m.enabled]).sort((a,b)=>a[0]<b[0]?-1:a[0]>b[0]?1:0);
  const receipt={identity,scope,raw};
  const settings=state.settings?.profiles;
  const ready=settings?.activeProfileId===initial.context.profile&&settings?.nextProfileId===initial.context.profile&&
    typeof selectors.activeGameId==='function'&&selectors.activeGameId(state)===game&&
    state.session?.base?.toolsRunning&&typeof state.session.base.toolsRunning==='object'&&!Array.isArray(state.session.base.toolsRunning)&&!running(state)&&
    state.session?.base?.activity&&typeof state.session.base.activity==='object'&&!Array.isArray(state.session.base.activity)&&
    Object.values(state.session.base.activity).every(v=>Array.isArray(v)&&v.length===0)&&
    state.settings?.automation?.deploy===false;
  const editable=!!(ready&&typeof actions?.addModRule==='function'&&typeof actions?.removeModRule==='function'&&
    typeof actions?.setDeploymentNecessary==='function'&&typeof api.store?.dispatch==='function');
  const editing={stamp:ruleHash(receipt),rules,profiles:scope,blocked:[...blocked].sort(),editable};
  if(Buffer.byteLength(JSON.stringify(editing))>1024*1024)return null;
  return {receipt,editing,nativeRules};
}
function ruleChangePlan(snapshot,q) {
  const {receipt,editing,nativeRules}=snapshot;
  if(!editing.editable||editing.stamp!==q.stamp||!['add','remove'].includes(q.rule_action)||
     !['before','after'].includes(q.relation)||q.mod===q.other||
     !receipt.identity.some(m=>m[0]===q.mod)||!receipt.identity.some(m=>m[0]===q.other)||
     editing.blocked.includes(q.mod))throw Error('Rule state changed or unavailable');
  const row=[q.mod,q.relation,q.other],key=ruleKey(row),rules=editing.rules;
  const present=rules.some(r=>ruleKey(r)===key);
  if((q.rule_action==='add')===present)throw Error('Rule state changed or unavailable');
  // Never rely on Vortex's implicit replacement of the opposite rule.
  if(rules.some(r=>ruleKey(r)!==key&&((r[0]===q.mod&&r[2]===q.other)||(r[0]===q.other&&r[2]===q.mod))))throw Error('Rule state changed or unavailable');
  if(hasCycle(receipt.identity.map(m=>m[0]),explicitEdges(rules)))throw Error('Rule cycle');
  const after=q.rule_action==='add'?[...rules,row]:rules.filter(r=>ruleKey(r)!==key);
  if(after.length>2000||hasCycle(receipt.identity.map(m=>m[0]),explicitEdges(after)))throw Error('Rule cycle');
  const rule={type:q.relation,reference:{id:q.other}};
  const serialized=JSON.stringify(boundedCanonical(rule,{nodes:100,bytes:4096}));
  const expected={...receipt,raw:receipt.raw.map(([id,rows])=>[id,id!==q.mod?rows:
    (q.rule_action==='add'?[...rows,serialized]:rows.filter(r=>r!==serialized)).sort()])};
  return {rule:q.rule_action==='remove'?nativeRules.get(key):rule,expected:ruleHash(expected)};
}
async function changeRule(api,selectors,actions,q,approve) {
  const initial=inventory(api,selectors);
  if(!same(initial.context,q.context))throw Error('Active profile changed');
  let snapshot=ruleSnapshot(api,selectors,actions,initial);
  if(!snapshot)throw Error('Rule state changed or unavailable');
  const plan=ruleChangePlan(snapshot,q);
  if(q.op==='replay_rule'&&q.result_stamp!==plan.expected)throw Error('Rule state changed or unavailable');
  const names=new Map(initial.mods.map(m=>[m.id,m.name]));
  const scope=snapshot.editing.profiles,affected=scope.filter(p=>p.enabled.includes(q.mod)&&p.enabled.includes(q.other));
  const label=names.get(q.mod)+' '+q.relation.toUpperCase()+' '+names.get(q.other)+
    '\n'+q.rule_action.toUpperCase()+' · '+affected.length+' / '+scope.length+' profiles';
  if(!await approve(q.rule_action==='add'?'rule_add':'rule_remove',label,initial.context.profile_name))throw Error('Cancelled');
  if(Date.now()/1000>q.expires)throw Error('Request expired');
  const fresh=inventory(api,selectors);
  if(!same(fresh.context,initial.context))throw Error('Active profile changed');
  snapshot=ruleSnapshot(api,selectors,actions,fresh);
  if(!snapshot)throw Error('Rule state changed or unavailable');
  const freshPlan=ruleChangePlan(snapshot,q);
  if(freshPlan.expected!==plan.expected||!freshPlan.rule)throw Error('Rule state changed or unavailable');
  if(Date.now()/1000>q.expires)throw Error('Request expired');
  // One rule mutation and a separate native deployment-needed marker. Never deploy here.
  // Any failure after dispatch is reported partial, not retried or automatically undone.
  try {
    const game=fresh.context.game;
    api.store.dispatch((q.rule_action==='add'?actions.addModRule:actions.removeModRule)(game,q.mod,freshPlan.rule));
    const actual=inventory(api,selectors),after=ruleSnapshot(api,selectors,actions,actual);
    if(!same(actual.context,fresh.context)||!after||after.editing.stamp!==plan.expected)throw Error('Rule result not confirmed');
    api.store.dispatch(actions.setDeploymentNecessary(game,true));
    const result=orderReport(api,selectors,q,actions);
    if(!result.ordering.editing||result.ordering.editing.stamp!==plan.expected||result.ordering.deployment_pending!==true)
      throw Error('Rule result not confirmed');
    return result;
  } catch(e){throw Error('Rule result not confirmed');}
}
// Read only: exact installed-ID rules. Unresolved references are not guessed.
function orderReport(api,selectors,q,actions={}) {
  const before=inventory(api,selectors);
  if(!same(before.context,q.context)||before.mods.length>2000)throw Error('Mod state changed');
  const state=api.getState(), mods=state.persistent.mods[before.context.game]||{}, known=new Set(before.mods.map(m=>m.id));
  if(Object.keys(mods).length>2000)throw Error('Mod state changed');
  const edges=[],seen=new Set();let unresolved=0,partial=false,count=0;
  outer:for(const [id,mod] of Object.entries(mods)) {
    if(!known.has(id)){if((mod.rules||[]).length)partial=true;continue;}
    if(mod.rules!==undefined&&!Array.isArray(mod.rules)){partial=true;continue;}
    for(const rule of mod.rules||[]) {
      if(++count>100000){partial=true;break outer;}
      if(!rule||typeof rule!=='object'){unresolved++;continue;}
      if(!['before','after'].includes(rule.type))continue;
      if(rule.ignored===true){unresolved++;continue;}
      const ref=rule.reference;
      if(!exactLocalRef(ref)||!known.has(ref.id)){unresolved++;continue;}
      const edge=rule.type==='before'?[id,ref.id]:[ref.id,id],key=JSON.stringify(edge);
      if(seen.has(key))continue;
      if(edges.length>=2000){partial=true;break outer;}
      seen.add(key);edges.push(edge);
    }
  }
  if(state.persistent.mods[before.context.game]!==api.getState().persistent.mods[before.context.game]||JSON.stringify(before)!==JSON.stringify(inventory(api,selectors)))throw Error('Mod state changed');
  const ordering={kind:'vortex',edges,unresolved,partial};
  const pending=state.persistent.deployment?.needToDeploy?.[before.context.game];
  if(typeof pending==='boolean')ordering.deployment_pending=pending;
  const snapshot=!partial&&!unresolved?ruleSnapshot(api,selectors,actions,before):null;
  if(snapshot)ordering.editing=snapshot.editing;
  return {...before,ordering};
}
// Pairwise explicit rules, not a deployment order or a graph solver.
function directRelation(mods,selected,other,util) {
  let before=false, after=false;
  for(const [source,target,reverse] of [[selected,other,false],[other,selected,true]]) {
    for(const rule of mods[source]?.rules||[]) {
      if(!['before','after'].includes(rule.type)||!rule.reference)continue;
      const ref=rule.reference;
      // Use manager matching for references with extra predicates; do not
      // turn a failed or unavailable version match into an affirmative rule.
      let match=false;
      if(ref.id!=null&&ref.id!==target)continue;
      if(ref.id===target&&exactLocalRef(ref))match=true;
      else if(typeof util.testModReference==='function')match=!!util.testModReference({...mods[target],id:target},ref);
      if(!match)continue;
      if((rule.type==='before')!==reverse)before=true;else after=true;
    }
  }
  return before&&after?'contradictory':before?'selected_before':after?'selected_after':'unknown';
}
// Gamebryo plugin management keeps deployed plugin metadata in session.plugins
// and enabled flags in the root loadOrder reducer. Never infer absence from
// an empty or unavailable snapshot. Native plugins are implicitly enabled.
const MASTER_GAMES=new Set(['skyrim','skyrimse','skyrimspecialedition','skyrimvr','fallout4','fallout4vr']);
function validMasterNames(names) {
  return Array.isArray(names)&&names.length<=100&&
    names.every(n=>typeof n==='string'&&n.length>=5&&n.length<=180&&
      /^[\x20-\x7e]+$/.test(n)&&!/[\\/:<>"|?*]/.test(n)&&/\.(esp|esm|esl)$/i.test(n))&&
    new Set(names.map(n=>n.toLowerCase())).size===names.length;
}
function masterStates(state,profile,names,activeGame) {
  if(!validMasterNames(names))throw Error('Unsafe archive');
  const result=Object.fromEntries(names.map(n=>[n,'unknown']));
  const game=profile?.gameId, list=state.session?.plugins?.pluginList, order=state.loadOrder;
  if(!MASTER_GAMES.has(game)||activeGame!==game||
     state.persistent?.deployment?.needToDeploy?.[game]!==false||
     !list||typeof list!=='object'||Array.isArray(list)||
     !order||typeof order!=='object'||Array.isArray(order))return result;
  const profiles=state.settings?.profiles;
  if(profiles?.activeProfileId!==profile.id||profiles?.nextProfileId!==profile.id||
     profileDeploying(state))return result;
  for(const name of names) {
    const key=name.toLowerCase();
    if(!Object.hasOwn(list,key))continue;
    const plugin=list[key];
    if(!plugin||plugin.deployed!==true||typeof plugin.isNative!=='boolean'||
       typeof plugin.filePath!=='string'||path.win32.basename(plugin.filePath).toLowerCase()!==key||
       typeof plugin.modId!=='string')continue;
    if(plugin.modId&&profile.modState?.[plugin.modId]?.enabled!==true)continue;
    if(plugin.isNative){result[name]='active';continue;}
    const enabled=Object.hasOwn(order,key)?order[key]?.enabled:undefined;
    if(enabled===true)result[name]='active';
    else if(enabled===false)result[name]='inactive';
  }
  return result;
}
function checkMasterGuard(api,selectors,q) {
  const guard=q.master_guard;
  if(!guard||typeof guard!=='object'||Array.isArray(guard)||!validMasterNames(Object.keys(guard))||
     Object.values(guard).some(v=>!['active','unknown'].includes(v)))throw Error('Unsafe archive');
  if(!Object.keys(guard).length)return;
  const state=api.getState();
  const actual=masterStates(state,selectors.activeProfile(state),Object.keys(guard),
    typeof selectors.activeGameId==='function'?selectors.activeGameId(state):undefined);
  if(Object.keys(guard).some(n=>actual[n]!==guard[n]))throw Error('Master state changed');
}
function checkInstallGuard(api,selectors,q,archive) {
  if(typeof q.archive_sha256!=='string'||!(/^[0-9a-f]{64}$/).test(q.archive_sha256))throw Error('Unsafe archive');
  const before=fs.statSync(archive);
  if(before.size>8*1024**3)throw Error('Unsafe archive');
  const fd=fs.openSync(archive,'r'),h=crypto.createHash('sha256'),buf=Buffer.alloc(1024*1024);
  let count=0;
  try {
    let n;
    while((n=fs.readSync(fd,buf,0,buf.length,null))>0) {
      count+=n;
      if(count>before.size||Date.now()/1000>q.expires)throw Error('Request expired');
      h.update(buf.subarray(0,n));
    }
  } finally {fs.closeSync(fd);}
  const after=fs.statSync(archive);
  if(count!==before.size||h.digest('hex')!==q.archive_sha256||['dev','ino','size','mtimeMs','ctimeMs'].some(k=>before[k]!==after[k]))throw Error('Archive changed');
  checkMasterGuard(api,selectors,q);
}
function analyzeMod(api,selectors,util,q) {
  const before=inventory(api,selectors), selected=before.mods.find(m=>m.id===q.mod);
  const preflight=q.op==='preflight';
  if(!same(before.context,q.context)||(!preflight&&(!selected||selected.enabled!==q.expected||
     Array.from(selected.name).slice(0,240).join('')!==q.name||Array.from(selected.version).slice(0,60).join('')!==q.version)))throw Error('Mod state changed');
  const state=api.getState(), game=before.context.game, mods=state.persistent.mods[game];
  if(typeof selectors.installPathForGame!=='function')throw Error('Unsupported Vortex API version');
  const staging=selectors.installPathForGame(state,game);
  if(typeof staging!=='string'||!path.isAbsolute(staging)||fs.realpathSync(staging).toLowerCase()!==path.resolve(staging).toLowerCase())throw Error('Unsafe staging folder');
  let remaining=100000, partial=false;
  const deadline=Math.min(q.expires*1000,Date.now()+6000);
  function* paths(mod) {
    const rel=mods[mod.id]?.installationPath;
    if(typeof rel!=='string'||!rel||rel==='.'||rel==='..'||/[\\/:]/.test(rel)){partial=true;return;}
    const root=path.resolve(staging,rel);
    try {
      if(fs.realpathSync(root).toLowerCase()!==root.toLowerCase()||!fs.statSync(root).isDirectory()){partial=true;return;}
    } catch(e){partial=true;return;}
    const stack=[root];
    while(stack.length) {
      const folder=stack.pop();
      let dir;
      try {
        dir=fs.opendirSync(folder);
        let entry;
        while((entry=dir.readSync())!==null) {
          if(remaining<=0||Date.now()>deadline){partial=true;return;}
          remaining--;
          if(entry.name==='__folder_managed_by_vortex')continue;
          if(entry.isSymbolicLink()){partial=true;continue;}
          const full=path.join(folder,entry.name);
          if(entry.isDirectory()) {
            if(fs.realpathSync(full).toLowerCase()!==full.toLowerCase()){partial=true;continue;}
            stack.push(full);
          } else if(entry.isFile())yield path.relative(root,full).split(path.sep).join('/');
        }
      } catch(e){partial=true;}
      finally {if(dir)dir.closeSync();}
    }
  }
  const names=new Set(Array.from(preflight?q.candidates:paths(selected),p=>p.toLowerCase()));
  const overlaps=[], dependents=[], archiveMatches=new Set(), owners=new Map();
  for(const mod of before.mods) {
    if((!preflight&&mod.id===selected.id)||!mod.enabled)continue;
    for(const rule of preflight?[]:(mods[mod.id]?.rules||[])) {
      if(rule.type!=='requires'||!rule.reference)continue;
      if(rule.reference.id===selected.id||(typeof util.testModReference==='function'&&util.testModReference({...mods[selected.id],id:selected.id},rule.reference))) {
        if(dependents.length<100)dependents.push(Array.from(mod.name).slice(0,240).join(''));
        else partial=true;
        break;
      }
      if(typeof util.testModReference!=='function')partial=true;
    }
    // Different mod types may deploy to different roots; do not claim a match.
    if(preflight?(!!mods[mod.id].type):((mods[mod.id].type||'')!==(mods[selected.id].type||''))){partial=true;continue;}
    if(remaining<=0||Date.now()>deadline||overlaps.length>=100){partial=true;continue;}
    let count=0; const samples=[], matched=new Set();
    for(const p of paths(mod))if(names.has(p.toLowerCase())&&!matched.has(p.toLowerCase())){matched.add(p.toLowerCase());count++;if(samples.length<5&&Array.from(p).length<=300)samples.push(p);}
    if(preflight)for(const p of matched) {
      archiveMatches.add(p);
      if(!owners.has(p))owners.set(p,{ids:[],truncated:false});
      const row=owners.get(p);
      if(row.ids.length<8&&Array.from(mod.id).length<=240)row.ids.push(mod.id);
      else row.truncated=true;
    }
    if(count)overlaps.push(preflight?{id:mod.id,count,samples}:{id:mod.id,count,samples,relation:directRelation(mods,selected.id,mod.id,util),
      file_overrides:[mods[selected.id],mods[mod.id]].some(m=>Array.isArray(m.fileOverrides)&&m.fileOverrides.length>0)});
  }
  if(JSON.stringify(before)!==JSON.stringify(inventory(api,selectors)))throw Error('Mod state changed');
  const report={selected:preflight?q.archive:selected.id,scanned:100000-remaining,partial,overlaps,dependents};
  if(preflight) {
    report.guard_version=1;
    report.providers=q.candidates.filter(p=>archiveMatches.has(p.toLowerCase())).slice(0,100)
      .map(p=>({path:p,...owners.get(p.toLowerCase())})).filter(row=>row.ids.length>0);
    report.matched_paths=q.candidates.filter(p=>archiveMatches.has(p.toLowerCase()));
    report.master_states=masterStates(state,selectors.activeProfile(state),q.masters||[],
      typeof selectors.activeGameId==='function'?selectors.activeGameId(state):undefined);
  }
  const pending=state.persistent.deployment?.needToDeploy?.[game];
  if(typeof pending==='boolean')report.deployment_pending=pending;
  return {...before,analysis:report};
}
// Read-only physical observation. The target is derived from the active game API,
// never from a path supplied by a bridge request. No deployment manifest rewrite.
function fileAudit(api,selectors,util,q) {
  const before=inventory(api,selectors),selected=before.mods.find(m=>m.id===q.mod);
  if(!same(before.context,q.context)||!selected||selected.enabled!==q.expected||
     Array.from(selected.name).slice(0,240).join('')!==q.name||Array.from(selected.version).slice(0,60).join('')!==q.version)throw Error('Mod state changed');
  const state=api.getState(),game=before.context.game,profile=selectors.activeProfile(state);
  const mods=state.persistent.mods[game];
  const deadline=Math.min(q.expires*1000,Date.now()+6000);
  const cap=256*1024*1024;
  let remaining=cap,scanned=0,partial=false,probes=0;
  const validPart=p=>typeof p==='string'&&p.length>0&&p!=='.'&&p!=='..'&&!/[\\/:<>\"|?*\x00-\x1f]/.test(p)&&
     !/[ .]$/.test(p)&&! /^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$/i.test(p.split('.')[0]);
  const validRel=p=>Array.from(p).length<=300&&p.split('/').every(validPart);
  const key=p=>path.resolve(p).toLowerCase();
  const inside=(a,b)=>{const rel=path.relative(b,a);return rel===''||(!path.isAbsolute(rel)&&rel!=='..'&&!rel.startsWith('..'+path.sep));};
  function safe(full,kind,missing=false) {
    if(typeof full!=='string'||!path.isAbsolute(full)||path.resolve(full)!==full)throw Error('Unsafe path');
    const chain=[];let p=full;
    while(true){chain.push(p);const parent=path.dirname(p);if(parent===p)break;p=parent;}
    for(const entry of chain.reverse()){
      let s;
      try{s=fs.lstatSync(entry,{bigint:true});}
      catch(e){if(missing&&e.code==='ENOENT')return null;throw e;}
      if(s.isSymbolicLink()||key(fs.realpathSync(entry))!==key(entry)||entry!==full&&!s.isDirectory())throw Error('Unsafe path');
      if(entry===full){
        if(kind==='file'&&!s.isFile()||kind==='directory'&&!s.isDirectory())throw Error('Unsafe type');
        return s;
      }
    }
  }
  const stamp=s=>[s.dev,s.ino,s.size,s.mtimeNs,s.ctimeNs,s.mode,s.nlink].map(String).join(':');
  function digest(full) {
    if(Date.now()>deadline)throw Error('Budget');
    const info=safe(full,'file');
    if(info.ino===0n||info.size>BigInt(remaining))throw Error('Budget');
    const fd=fs.openSync(full,'r'),h=crypto.createHash('sha256'),buf=Buffer.alloc(1024*1024);
    try{
      if(stamp(fs.fstatSync(fd,{bigint:true}))!==stamp(info))throw Error('File changed');
      let unread=Number(info.size);
      while(unread>0){
        const n=fs.readSync(fd,buf,0,Math.min(buf.length,unread,remaining),null);
        if(!n)throw Error('File truncated or budget');
        unread-=n;
        remaining-=n;if(remaining<0||Date.now()>deadline)throw Error('Budget');
        h.update(buf.subarray(0,n));
      }
      if(stamp(fs.fstatSync(fd,{bigint:true}))!==stamp(info))throw Error('File changed');
    }finally{fs.closeSync(fd);}
    if(stamp(safe(full,'file'))!==stamp(info))throw Error('File changed');
    return {hash:h.digest('hex'),identity:String(info.dev)+':'+String(info.ino),stamp:stamp(info)};
  }
  function locations(current) {
    if(typeof selectors.installPathForGame!=='function')throw Error('Unsupported staging API');
    const staging=selectors.installPathForGame(current,game);
    safe(staging,'directory');
    const entry=current.persistent.mods[game][selected.id];
    const rel=entry?.installationPath;
    if(!validPart(rel))throw Error('Unsafe staging folder');
    const root=path.join(staging,rel);safe(root,'directory');
    let target=null;
    // Only the default, merged layout with an explicitly returned game root.
    // Specialized deployment types and subdirectory/mapped layouts are not inferred.
    try{
      if((entry.type||'')!==''||typeof selectors.activeGameId!=='function'||selectors.activeGameId(current)!==game||
          current.settings?.profiles?.activeProfileId!==profile.id||current.settings?.profiles?.nextProfileId!==profile.id||
          profileDeploying(current)||running(current))return {staging,root,target};
      const g=typeof util.getGame==='function'?util.getGame(game):null;
      const discovery=typeof selectors.discoveryByGame==='function'?selectors.discoveryByGame(current,game):null;
      if(g?.mergeMods===true&&typeof g.getModPaths==='function'&&typeof discovery?.path==='string'&&path.isAbsolute(discovery.path)){
        const gameRoot=path.resolve(discovery.path);safe(gameRoot,'directory');
        const roots=g.getModPaths(gameRoot);
        const dst=roots?.[''];
        if(typeof dst==='string'&&path.isAbsolute(dst)&&inside(dst,gameRoot)&&!inside(dst,staging)&&!inside(staging,dst)){
          safe(dst,'directory');target=dst;
        }
      }
    }catch(e){target=null;}
    return {staging,root,target};
  }
  const signature=s=>JSON.stringify(before.mods.map(m=>[m.id,s.persistent.mods[game][m.id]?.installationPath,s.persistent.mods[game][m.id]?.type]));
  const initialSignature=signature(state);
  const loc=locations(state);
  const pending=state.persistent.deployment?.needToDeploy?.[game];
  const activeRoots=[];
  const rootKeys=new Set([key(loc.root)]);
  for(const m of before.mods) {
    if(!loc.target||!m.enabled||m.id===selected.id||(mods[m.id]?.type||'')!=='')continue;
    if(activeRoots.length>=128||Date.now()>deadline){partial=true;break;}
    try{
      const rel=mods[m.id]?.installationPath;
      if(!validPart(rel))throw Error('Unsafe mod folder');
      const root=path.join(loc.staging,rel);safe(root,'directory');
      if(rootKeys.has(key(root)))throw Error('Duplicate mod folder');
      rootKeys.add(key(root));activeRoots.push({id:m.id,root});
    }catch(e){partial=true;}
  }
  const files=[],stack=[loc.root],seen=new Set();
  while(stack.length&&files.length<200&&scanned<20000&&Date.now()<deadline){
    const folder=stack.pop();let dir;
    try{
      safe(folder,'directory');dir=fs.opendirSync(folder);let entry;
      while((entry=dir.readSync())!==null){
        if(files.length>=200||scanned>=20000||Date.now()>deadline){partial=true;break;}
        scanned++;
        if(entry.name==='__folder_managed_by_vortex')continue;
        const full=path.join(folder,entry.name),rel=path.relative(loc.root,full).split(path.sep).join('/');
        if(!validRel(rel)){partial=true;continue;}
        let info;
        try{info=safe(full);}catch(e){partial=true;continue;}
        if(info.isDirectory()){stack.push(full);continue;}
        if(!info.isFile()||seen.has(rel.toLowerCase())||info.size>BigInt(Number.MAX_SAFE_INTEGER)){partial=true;continue;}
        seen.add(rel.toLowerCase());
        const row={path:rel,size:Number(info.size),status:'unknown',provider:null,link:false,matches:[]};
        try{
          const source=digest(full);
          if(source.stamp!==stamp(info))throw Error('Source changed');
          if(loc.target){
            const destination=path.join(loc.target,...rel.split('/'));
            if(safe(destination,'file',true)===null){row.status='missing';}
            else {
              const actual=digest(destination);
              row.status=source.hash===actual.hash?'same':'different';
              row.link=source.hash===actual.hash&&source.identity===actual.identity;
              for(const other of activeRoots){
                if(++probes>20000||Date.now()>deadline||remaining<=0){partial=true;break;}
                try{
                  const candidate=path.join(other.root,...rel.split('/'));
                  if(safe(candidate,'file',true)!==null&&digest(candidate).hash===actual.hash){
                    if(row.matches.length<8)row.matches.push(other.id);else partial=true;
                  }
                }catch(e){partial=true;}
              }
              if(stamp(safe(destination,'file'))!==actual.stamp)throw Error('Destination changed');
            }
          }
          if(stamp(safe(full,'file'))!==source.stamp)throw Error('Source changed');
          if(row.status==='missing'&&safe(path.join(loc.target,...rel.split('/')),'file',true)!==null)throw Error('Destination appeared');
        }catch(e){row.status='unknown';row.link=false;row.matches=[];partial=true;}
        files.push(row);
        if(remaining<=0){partial=true;break;}
      }
    }catch(e){partial=true;}
    finally{if(dir)dir.closeSync();}
    if(remaining<=0)break;
  }
  if(stack.length||files.length>=200||scanned>=20000||Date.now()>=deadline)partial=true;
  const fresh=api.getState(),end=inventory(api,selectors);
  // Compare the relevant deployment configuration as well as inventory.
  if(JSON.stringify(before)!==JSON.stringify(end)||initialSignature!==signature(fresh)||
     fresh.persistent.deployment?.needToDeploy?.[game]!==pending||
     JSON.stringify(locations(fresh))!==JSON.stringify(loc))throw Error('Mod state changed');
  return {...before,file_audit:{version:1,scope:'vortex_relative',selected:selected.id,partial,
    scanned,bytes_read:cap-Math.max(0,remaining),deployment_pending:typeof pending==='boolean'?pending:null,
    target_known:loc.target!==null,files}};
}

function isolatedToggle(q,before,after) {
  if(!['enable','disable','replay_enable','replay_disable'].includes(q.op)||!same(before.context,after.context))return false;
  const old=new Map(before.mods.map(m=>[m.id,m])), newer=new Map(after.mods.map(m=>[m.id,m]));
  const m=old.get(q.mod), desired=['enable','replay_enable'].includes(q.op);
  if(!m||m.enabled!==q.expected||m.enabled===desired||old.size!==newer.size)return false;
  old.set(q.mod,{...m,enabled:desired});
  return [...old].every(([id,a])=>{const b=newer.get(id);return b&&a.name===b.name&&a.version===b.version&&a.enabled===b.enabled;});
}
function errorReason(e) {
  const message=e&&e.message;
  if(message==='Duplicate command')return 'manager_duplicate';
  if(message==='Cancelled')return 'manager_cancelled';
  if(['Active profile changed','Mod state changed','Mod or profile changed','Archive import or active profile changed'].includes(message))return 'manager_profile_changed';
  if(['Rule result not confirmed','Mutation result not confirmed'].includes(message))return 'manager_partial';
  if(message==='Rule cycle')return 'manager_rule_cycle';
  if(message==='Rule state changed or unavailable')return 'manager_rule_changed';
  if(message==='Master state changed')return 'manager_master_changed';
  if(message==='An enabled mod depends on this mod')return 'manager_dependency';
  if(message==='Dependency check unavailable')return 'manager_dependency_unknown';
  if(message==='Group consent unavailable')return 'manager_queue_consent';
  if(['Mod enabled in another profile','Cannot verify other profiles'].includes(message))return 'manager_other_profile';
  if(message==='A game or tool is running')return 'manager_game_running';
  if(message==='Manager activity unavailable or busy')return 'manager_activity_busy';
  if(['Unsafe archive','Archive changed','Wrong game'].includes(message))return 'manager_archive_changed';
  if(['Request expired','Invalid or expired request'].includes(message))return 'manager_expired';
  return 'manager_error';
}
function existsEntry(file) {
  try{fs.lstatSync(file);return true;}catch(e){if(e.code==='ENOENT')return false;throw e;}
}
function pluginOrder(api,selectors,q) {
  const before=inventory(api,selectors);
  if(!same(before.context,q.context))throw Error('Mod state changed');
  const deadline=Math.min(q.expires*1000,Date.now()+6000);
  function collect() {
    const s=api.getState(),profile=selectors.activeProfile(s),game=before.context.game;
    const list=s.session?.plugins?.pluginList,order=s.loadOrder;
    const rows=[],known=new Set(before.mods.map(m=>m.id));
    if(!MASTER_GAMES.has(game)||typeof selectors.activeGameId!=='function'||selectors.activeGameId(s)!==game||
       s.persistent?.deployment?.needToDeploy?.[game]!==false||s.settings?.profiles?.activeProfileId!==profile?.id||
       s.settings?.profiles?.nextProfileId!==profile?.id||profileDeploying(s)||
       !list||typeof list!=='object'||Array.isArray(list)||!order||typeof order!=='object'||Array.isArray(order))
       return {version:1,scope:'vortex',partial:true,plugins:rows};
    let partial=false;
    for(const n of Object.keys(list)){
      if(rows.length>=2000||Date.now()>deadline){partial=true;break;}
      if(!validMasterNames([n])||n!==n.toLowerCase()){partial=true;continue;}
      const p=list[n];
      const name=typeof p?.filePath==='string'?path.win32.basename(p.filePath):n;
      if(name.toLowerCase()!==n||!validMasterNames([name])){partial=true;continue;}
      const active=masterStates(s,profile,[name],game)[name];
      const position=order[n]?.loadOrder;
      rows.push({name,active:active==='unknown'?null:active==='active',order:Number.isInteger(position)&&position>=0&&position<=1000000?position:null,
        masters:null,protected:true,provider:known.has(p?.modId)?p.modId:null});
      // This API observation has no verified complete master graph.
      partial=true;
    }
    return {version:1,scope:'vortex',partial:true,plugins:rows};
  }
  const report=collect();
  if(JSON.stringify(before)!==JSON.stringify(inventory(api,selectors))||JSON.stringify(report)!==JSON.stringify(collect()))throw Error('Mod state changed');
  return {...before,plugin_order:report};
}

function dependencyGraph(api,selectors,q) {
  const before=inventory(api,selectors);
  if(!same(before.context,q.context)||before.mods.length>2000)throw Error('Mod state changed');
  const deadline=Math.min(q.expires*1000,Date.now()+6000);
  const known=new Set(before.mods.map(m=>m.id));
  const validId=id=>typeof id==='string'&&id.length>0&&id.length<=240&&!Array.from(id).some(c=>c.charCodeAt(0)<32||c==='/'||c===String.fromCharCode(92)||c===':');
  function collect() {
    const state=api.getState(),mods=state.persistent.mods[before.context.game]||{};
    const edges=[],seen=new Set();let partial=false,unresolved=0,count=0;
    if(Object.keys(mods).length>2000)return {version:1,partial:true,unresolved:0,edges};
    outer:for(const id of known) {
      const rules=mods[id]?.rules;
      if(rules===undefined)continue;
      if(!Array.isArray(rules)){partial=true;continue;}
      for(const rule of rules) {
        if(++count>100000||Date.now()>deadline){partial=true;break outer;}
        if(!rule||typeof rule!=='object'||Array.isArray(rule)){partial=true;continue;}
        if(rule.type!=='requires')continue;
        const ref=rule.reference;
        // Exact unconditional local ID only. Ignore no unknown predicates.
        if(!validId(id)||Object.keys(rule).some(k=>!['type','reference'].includes(k))||
           !exactLocalRef(ref)||!validId(ref.id)){
          unresolved++;continue;
        }
        const edge=[id,ref.id],key=JSON.stringify(edge);
        if(seen.has(key))continue;
        if(edges.length>=2000){partial=true;break outer;}
        seen.add(key);edges.push(edge);
      }
    }
    return {version:1,partial,unresolved,edges};
  }
  const report=collect();
  if(JSON.stringify(report)!==JSON.stringify(collect())||JSON.stringify(before)!==JSON.stringify(inventory(api,selectors)))throw Error('Mod state changed');
  return {...before,dependency_graph:report};
}

function reserveCommand(folder,q) {
  if(['list','analyze','preflight','order_list','file_audit','plugin_order','dependency_graph'].includes(q.op))return;
  const root=path.join(folder,'executed');
  try{fs.mkdirSync(root);}catch(e){if(e.code!=='EEXIST')throw e;}
  if(!fs.lstatSync(root).isDirectory()||fs.realpathSync(root).toLowerCase()!==path.resolve(root).toLowerCase())throw Error('Unsafe command journal');
  const dir=fs.opendirSync(root);
  try{
    let count=0;
    while(dir.readSync())if(++count>=10000)throw Error('Command journal limit');
  }finally{dir.closeSync();}
  let fd;
  try{fd=fs.openSync(path.join(root,q.id+'.json'),'wx');}
  catch(e){if(e.code==='EEXIST')throw Error('Duplicate command');throw e;}
  try{fs.writeFileSync(fd,JSON.stringify({op:q.op,started:Date.now()/1000}));fs.fsyncSync(fd);}
  finally{fs.closeSync(fd);}
}
function requestSnapshot(file) {
  const info=()=>{
    const s=fs.lstatSync(file,{bigint:true});
    if(!s.isFile()||s.isSymbolicLink()||s.nlink!==1n||s.ino===0n||s.size<=0n||s.size>16384n||
       fs.realpathSync(file).toLowerCase()!==path.resolve(file).toLowerCase())throw Error('Unsafe request file');
    return s;
  };
  const stamp=s=>[s.dev,s.ino,s.size,s.mtimeNs,s.mode,s.nlink].map(String).join(':');
  const before=info(),identity=stamp(before),fd=fs.openSync(file,'r');
  const buffer=Buffer.alloc(16385);
  let length=0;
  try {
    if(stamp(fs.fstatSync(fd,{bigint:true}))!==identity)throw Error('Request file changed');
    while(length<buffer.length){
      const count=fs.readSync(fd,buffer,length,buffer.length-length,null);
      if(!count)break;
      length+=count;
    }
    if(stamp(fs.fstatSync(fd,{bigint:true}))!==identity)throw Error('Request file changed');
  } finally {fs.closeSync(fd);}
  if(BigInt(length)!==before.size||stamp(info())!==identity)throw Error('Request file changed');
  return {identity,raw:buffer.subarray(0,length)};
}
function sameRequest(a,b){return a.identity===b.identity&&a.raw.equals(b.raw);}

async function processRequest(api,selectors,actions,config,approve,util={},queueSession=null) {
  const folder=config.folder;
  if (!path.isAbsolute(folder) || fs.realpathSync(folder).toLowerCase()!==path.resolve(folder).toLowerCase()) throw Error('Unsafe bridge directory');
  const pending=path.join(folder,'request.json'), claimed=path.join(folder,'claimed.json');
  const lock=path.join(folder,'claim.lock');
  let reviewed;
  fs.mkdirSync(lock); // exclusive, also works on FAT/exFAT portable drives
  try {
    if (existsEntry(claimed) || existsEntry(path.join(folder,'response.json')) || !existsEntry(pending)) throw Error('No available request');
    reviewed=requestSnapshot(pending);
    fs.renameSync(pending,claimed);
    if(!sameRequest(reviewed,requestSnapshot(claimed)))throw Error('Request changed during claim');
  } finally {fs.rmdirSync(lock);}
  let q,reply;
  try {
    q=JSON.parse(reviewed.raw.toString('utf8'));
    if(q.protocol!==1 || q.manager!=='vortex' || q.token!==config.token || !['list','enable_batch','disable_batch','remove_batch','remove_batch_v2','enable','disable','remove','install','install_checked','install_checked_v2','install_checked_v3','install_checked_v4','authorize_install_queue','deploy','replay_enable','replay_disable','analyze','preflight','order_list','rule_change','replay_rule','file_audit','plugin_order','dependency_graph'].includes(q.op) ||
       !Number.isFinite(q.expires) || q.expires<Date.now()/1000 || q.expires>Date.now()/1000+125 || typeof q.id!=='string' || !/^[0-9a-f]{32}$/.test(q.id)) throw Error('Invalid or expired request');
    reserveCommand(folder,q);
    if(!['authorize_install_queue','preflight','install_checked_v4'].includes(q.op))clearGroup(queueSession);
    const before=['enable','disable','replay_enable','replay_disable'].includes(q.op)?inventory(api,selectors):null;
    if(q.op==='preflight') {
      safeArchive(folder,q);
      if(Object.hasOwn(q,'masters')&&!validMasterNames(q.masters))throw Error('Unsafe archive');
      if(q.game!==q.context?.game||!Array.isArray(q.candidates)||q.candidates.length<1||q.candidates.length>500||q.candidates.some(p=>typeof p!=='string'||!p||Array.from(p).length>300||p.includes(':')||p.includes('\\')||/[\x00-\x1f]/.test(p)||p.split('/').some(s=>!s||s==='.'||s==='..')))throw Error('Unsafe archive');
    }
    const group=q.op==='install_checked_v4'?groupMember(queueSession,q):null;
    const result=q.op==='authorize_install_queue'?await authorizeGroup(api,selectors,q,approve,folder,queueSession):['rule_change','replay_rule'].includes(q.op)?await changeRule(api,selectors,actions,q,approve):q.op==='order_list'?orderReport(api,selectors,q,actions):q.op==='file_audit'?fileAudit(api,selectors,util,q):q.op==='plugin_order'?pluginOrder(api,selectors,q):q.op==='dependency_graph'?dependencyGraph(api,selectors,q):['analyze','preflight'].includes(q.op)?analyzeMod(api,selectors,util,q):await execute(api,selectors,actions,q,approve,folder,util,group?.preflight||null);
    if(q.op==='preflight'){safeArchive(folder,q);groupPreflight(queueSession,q,result);}
    if(group){queueSession.manifest=queueSession.manifest.slice(group.member+1);queueSession.inventory=installInventoryDigest(result.mods);for(const p of group.preflight.candidates)queueSession.paths.add(p.toLowerCase());if(!queueSession.manifest.length)clearGroup(queueSession);}
    reply={id:q.id,token:config.token,ok:true,...result,single_toggle:!!before&&isolatedToggle(q,before,result)};
  } catch(e) { clearGroup(queueSession);reply={id:q&&q.id,token:config.token,ok:false,reason:errorReason(e)}; }
  if(!sameRequest(reviewed,requestSnapshot(claimed)))throw Error('Claim changed during execution');
  const temp=path.join(folder,'reply-'+crypto.randomBytes(8).toString('hex')+'.tmp');
  try {
    const fd=fs.openSync(temp,'wx');
    try{fs.writeFileSync(fd,JSON.stringify(reply));fs.fsyncSync(fd);}finally{fs.closeSync(fd);}
    if(existsEntry(path.join(folder,'response.json')))throw Error('Unconsumed response');
    fs.renameSync(temp,path.join(folder,'response.json'));
  } finally {if(fs.existsSync(temp))fs.unlinkSync(temp);}
  // Preserve evidence if the result could not be published or the claim changed.
  if(!sameRequest(reviewed,requestSnapshot(claimed)))throw Error('Claim changed during execution');
  fs.unlinkSync(claimed);
  return reply.ok;
}
const MESSAGES={
  en:['Connected for this session','Disconnected','Result sent','Request rejected','No request or bridge unavailable','Prepare the plugin again','Profile','Close the game and check dependencies first.','Removal affects every profile for this game.','Cancel','Continue','Enable','Disable','Remove','Install','Deploy','Installation only: automatic activation and deployment are not requested.'],
  ru:['Подключено на текущую сессию','Связь отключена','Результат передан','Команда отклонена','Нет команды или связь недоступна','Подготовьте плагин заново','Профиль','Закройте игру и проверьте зависимости.','Удаление затрагивает все профили этой игры.','Отмена','Продолжить','Включить','Отключить','Удалить','Установить','Развернуть','Только установка: автоматическая активация и развёртывание не запрашиваются.'],
  uk:['Підключено на поточну сесію','Зв’язок вимкнено','Результат передано','Команду відхилено','Немає команди або зв’язок недоступний','Підготуйте плагін знову','Профіль','Закрийте гру й перевірте залежності.','Видалення стосується всіх профілів цієї гри.','Скасувати','Продовжити','Увімкнути','Вимкнути','Видалити','Установити','Розгорнути','Лише встановлення: автоматична активація та розгортання не запитуються.']
};
function messages(config){return MESSAGES[config?.language]||MESSAGES.en;}
function presence(config,connected) {
  const folder=config.folder;
  if(!path.isAbsolute(folder)||fs.realpathSync(folder).toLowerCase()!==path.resolve(folder).toLowerCase())throw Error('Bridge folder unavailable');
  const temp=path.join(folder,'pulse-'+crypto.randomBytes(8).toString('hex')+'.tmp');
  try {fs.writeFileSync(temp,JSON.stringify({protocol:1,manager:'vortex',token:config.token,connected,timestamp:Date.now()/1000,recovery:1,remove_batch_revision:2}),{flag:'wx'});fs.renameSync(temp,path.join(folder,'presence.json'));}
  finally {if(fs.existsSync(temp))fs.unlinkSync(temp);}
}
function init(context) {
  const {selectors,actions,util}=require('vortex-api');
  let busy=false, timer=null, config=null, lastPulse=0;
  const queueSession={};
  const api=context.api;
  const tick=async()=>{
    if(!config)return;
    if(!busy&&running(api.getState()))clearGroup(queueSession);
    try {if(Date.now()-lastPulse>=2000){presence(config,true);lastPulse=Date.now();}}
    catch(e){clearInterval(timer);timer=null;config=null;return;}
    if(busy||!fs.existsSync(path.join(config.folder,'request.json')))return;
    busy=true;
    try {
      const msg=messages(config);
      const approve=async(op,name,profile)=>{
        const ruleOp=['rule_add','rule_remove'].includes(op);
        const rulesMsg={ru:['Создать правило','Удалить правило','Правило общее для всех профилей этой игры. Deploy не запускается.'],uk:['Створити правило','Видалити правило','Правило спільне для всіх профілів цієї гри. Deploy не запускається.'],en:['Add rule','Remove rule','Rule applies to all profiles of this game. Deployment is not started.']}[config.language]||['Add rule','Remove rule','Rule applies to all profiles of this game. Deployment is not started.'];
        const groupMsg={ru:['Установить группу архивов','Только выбранный список в NTI. Сложные архивы потребуют отдельного подтверждения. Без автоматической активации и Deploy.'],uk:['Встановити групу архівів','Лише вибраний список у NTI. Складні архіви потребують окремого підтвердження. Без автоматичної активації та Deploy.'],en:['Install archive group','Only the selected list in NTI. Complex archives require separate confirmation. No automatic activation or deployment.']}[config.language]||['Install archive group','Only the selected list in NTI. Complex archives require separate confirmation. No automatic activation or deployment.'];
        const result=await api.showDialog('question','Nexus Tab Installer',
          {text:(op==='install_group'?groupMsg[0]:ruleOp?rulesMsg[op==='rule_add'?0:1]:msg[11+['enable','disable','remove','install','deploy'].indexOf(op)])+': '+name+'\n'+msg[6]+': '+profile+'\n'+msg[7]+(op==='install_group'?' '+groupMsg[1]:op==='remove'?' '+msg[8]:ruleOp?' '+rulesMsg[2]:op==='install'?' '+msg[15]:'')},
          [{label:msg[9]},{label:msg[10]}]);
        return result.action===msg[10];
      };
      const ok=await processRequest(api,selectors,actions,config,approve,util,queueSession);
      api.sendNotification({type:ok?'success':'warning',message:'Nexus Tab Installer: '+msg[ok?2:3]});
    } catch(e) {clearGroup(queueSession);api.sendNotification({type:'warning',message:'Nexus Tab Installer: '+messages(config)[4]});}
    finally {busy=false;}
  };
  context.registerAction('global-icons',100,'show',{},'Nexus Tab Installer',()=>{
    if(busy)return;
    clearGroup(queueSession);
    if(timer){clearInterval(timer);timer=null;try{presence(config,false);}catch(e){}const msg=messages(config);config=null;api.sendNotification({type:'info',message:'Nexus Tab Installer: '+msg[1]});return;}
    try {
      config=JSON.parse(fs.readFileSync(path.join(__dirname,'connection.json'),'utf8'));
      if(!fs.existsSync(config.folder))throw Error('Bridge folder unavailable');
      presence(config,true);lastPulse=Date.now();
      timer=setInterval(tick,1000);
      api.sendNotification({type:'success',message:'Nexus Tab Installer: '+messages(config)[0]});
      void tick();
    } catch(e){api.sendNotification({type:'warning',message:'Nexus Tab Installer: '+messages(config)[5]});}
  });
  return true;
}
exports.default=init;
exports.inventory=inventory;
exports.execute=execute;
exports.processRequest=processRequest;
exports.directRelation=directRelation;
exports.masterStates=masterStates;

exports.fileAudit=fileAudit;
