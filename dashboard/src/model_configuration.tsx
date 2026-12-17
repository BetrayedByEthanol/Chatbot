import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { denied, post, request } from "./api";
import { WORKLOADS } from "./models";
import type { Inventory, Scopes, Edit, Preview, Receipt, RouteInput, RoutePlan, ProbeInput, ProbePreview, ProbeResult, Workload, Capability, DataClass } from "./models";
import { ProviderEditor, ProfileEditor, PolicyEditor, RestrictionEditor, ScopeSelect } from "./model_editors";
import { ModelOverview } from "./model_overview";

export function ModelConfiguration({instanceId,onDenied,unified=false}: {instanceId:string; onDenied:()=>void;unified?:boolean}) {
  const [inventory,setInventory]=useState<Inventory|null>(null);
  const [scopes,setScopes]=useState<Scopes|null>(null);
  const [preview,setPreview]=useState<Preview|null>(null);
  const [receipt,setReceipt]=useState<Receipt|null>(null);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const [tab,setTab]=useState<"overview"|"providers"|"profiles"|"routing"|"restrictions"|"probes">("overview");
  const alive=useRef(true);
  const active=useRef(false);
  const [editorEpoch,setEditorEpoch]=useState(0);
  const sectionRef=useRef<HTMLElement>(null);
  const dialogRef=useRef<HTMLDialogElement>(null);
  const headingRef=useRef<HTMLHeadingElement>(null);
  const originRef=useRef<{element:HTMLElement|null;key:string|null;top:number|null;scrollY:number}|null>(null);
  async function load() {
    try {
      const [inv,scope]=await Promise.all([request<Inventory>("/models"),request<Scopes>("/models/scopes")]);
      if(!alive.current) return;
      if(inv.audit_instance_id!==instanceId||scope.audit_instance_id!==instanceId) throw new Error("scope mismatch");
      setInventory(inv);setScopes(scope);setEditorEpoch(n=>n+1);
    } catch(e) {
      if(!alive.current) return;
      setInventory(null);setScopes(null);
      if(denied(e))onDenied();else setMessage("Model registry unavailable.");
    }
  }
  useEffect(()=>{
    alive.current=true;active.current=true;setBusy(true);
    void load().finally(()=>{active.current=false;if(alive.current)setBusy(false);});
    return()=>{alive.current=false;};
  },[instanceId,onDenied]);
  async function run(fn:()=>Promise<void>) {
    if(active.current)return;
    active.current=true;setBusy(true);
    try{await fn();}finally{active.current=false;if(alive.current)setBusy(false);}
  }
  function prepare(edit:Edit) {
    if(!inventory||preview||active.current)return;
    const element=document.activeElement instanceof HTMLElement?document.activeElement:null;
    originRef.current={element,key:element?.dataset.modelReview??null,
      top:element?.getBoundingClientRect().top??null,scrollY:window.scrollY};
    void run(async()=>{
      setMessage("");setReceipt(null);
      try{
        const p=await post<Preview>("/models/preview",{edit,expected_revision:inventory.revision});
        if(!alive.current)return;
        if(p.plan.expected_revision!==inventory.revision||p.plan.edit.action!==edit.action)throw new Error("unexpected plan");
        setPreview(p);
      }catch{if(alive.current)setMessage("Edit rejected or stale. Check limits, references, dependent restrictions and current revision.");}
    });
  }
  function apply(readOnly=false) {
    if(!preview)return;
    void run(async()=>{
      try{
        const r=await post<Receipt>(readOnly?"/models/receipt":"/models/apply",
          readOnly?preview:{...preview,confirmed:true});
        if(!alive.current)return;
        if(r.request_id!==preview.plan.request_id)throw new Error("unexpected receipt");
        setReceipt(r);setPreview(null);setMessage(r.replayed?"Historical receipt returned.":"Registry revision committed.");await load();
      }catch{if(alive.current)setMessage("Result unavailable or rejected. Read the exact receipt before preparing a new change; refresh if stale.");}
    });
  }
  const locked=busy||!!preview;
  useLayoutEffect(()=>{
    const dialog=dialogRef.current;
    if(!dialog)return;
    if(preview){
      if(!dialog.open){dialog.showModal();headingRef.current?.focus({preventScroll:true});}
      return;
    }
    if(dialog.open)dialog.close();
    if(busy||!originRef.current)return;
    const origin=originRef.current;
    originRef.current=null;
    const replacement=origin.key?Array.from(sectionRef.current?.querySelectorAll<HTMLElement>("[data-model-review]")??[])
      .find(node=>node.dataset.modelReview===origin.key):undefined;
    const target=replacement??(origin.element?.isConnected?origin.element:sectionRef.current);
    target?.focus({preventScroll:true});
    if(replacement&&origin.top!==null){
      window.scrollBy(0,replacement.getBoundingClientRect().top-origin.top);
    }else window.scrollTo(0,origin.scrollY);
  },[preview,busy]);
  return <section ref={sectionRef} tabIndex={-1}>
    <p className="eyebrow">TRUSTED LOCAL CONFIGURATION</p><h1>Model registry</h1>
    <p className="muted">User-wide provider, profile and routing configuration. Changes require an exact owner preview and explicit approval. Configuration does not grant execution or cloud disclosure authority.</p>
    {!preview&&message&&<p className="notice" role="status">{message}</p>}
    <button className="secondary" disabled={locked} onClick={()=>void run(async()=>{setMessage("");await load();})}>Refresh registry (discard unsaved edits)</button>
    <dialog ref={dialogRef} className="model-confirmation-dialog" aria-labelledby="model-preview-heading"
      onCancel={e=>{e.preventDefault();if(!busy)setPreview(null);}}>
      {preview&&<>
      <h2 id="model-preview-heading" ref={headingRef} tabIndex={-1}>Exact edit preview</h2>
      {message&&<p className="notice" role="status">{message}</p>}<p>Expected revision {preview.plan.expected_revision}. Request {preview.plan.request_id}.</p>
      <pre className="model-preview">{JSON.stringify(preview.plan.edit,null,2)}</pre>
      {preview.plan.new_credential_id&&<p>New opaque credential reference: {preview.plan.new_credential_id}. No key has been stored.</p>}
      <div className="actions">
        <button disabled={busy} onClick={()=>apply()}>Confirm edit</button>
        <button disabled={busy} className="secondary" onClick={()=>apply(true)}>Read exact receipt</button>
        <button disabled={busy} className="secondary" onClick={()=>setPreview(null)}>Discard preview</button>
      </div>
      </>}
    </dialog>
    {inventory&&scopes&&<>
      <p className="muted">User {inventory.user_id} · audit instance {inventory.audit_instance_id} · revision {inventory.revision}</p>
      {scopes.truncated&&<p className="notice">Persona scope list is bounded to 128; the configured audit instance remains selectable.</p>}
      <div className="actions">{(["overview","providers","profiles","routing","restrictions","probes"] as const).map(t=>
        <button key={t} className={tab===t?"":"secondary"} disabled={locked} onClick={()=>setTab(t)}>{t==="probes"?"Route & probes":t}</button>)}</div>
      <div key={tab==="overview"?tab:editorEpoch+":"+tab}>
        {tab==="overview"&&<ModelOverview inventory={inventory} busy={locked} submit={prepare} unified={unified} editorEpoch={editorEpoch}/>}
        {tab==="providers"&&<ProviderEditor spec={inventory.spec} busy={locked} submit={prepare}/>}
        {tab==="profiles"&&<ProfileEditor spec={inventory.spec} busy={locked} submit={prepare}/>}
        {tab==="routing"&&<PolicyEditor spec={inventory.spec} busy={locked} submit={prepare}/>}
        {tab==="restrictions"&&<RestrictionEditor spec={inventory.spec} busy={locked} submit={prepare} scopes={scopes.records} auditId={instanceId}/>}
        {tab==="probes"&&<ProbePanel inventory={inventory} scopes={scopes} busy={locked}/>}
      </div>
    </>}
    {receipt&&<div className="panel"><h2>Owner receipt</h2><p>Request {receipt.request_id} · event {receipt.owner_event_id}</p>
      <p>Committed revision {Number.isSafeInteger(receipt.owner_revision)?receipt.owner_revision:"See refreshed registry"} · {receipt.replayed?"replay":"committed"}</p></div>}
  </section>;
}
function ProbePanel({inventory,scopes,busy:parentBusy}: {inventory:Inventory; scopes:Scopes; busy:boolean}) {
  const [instance,setInstance]=useState(inventory.audit_instance_id);
  const [workload,setWorkload]=useState<Workload>("CONVERSATION");
  const [capability,setCapability]=useState<Capability>("TEXT");
  const [data,setData]=useState<DataClass>("PRIVATE");
  const [chars,setChars]=useState(64);
  const [tokens,setTokens]=useState(128);
  const [route,setRoute]=useState<RoutePlan|null>(null);
  const [profile,setProfile]=useState("");
  const [structured,setStructured]=useState(false);
  const [preview,setPreview]=useState<ProbePreview|null>(null);
  const [result,setResult]=useState<ProbeResult|null>(null);
  const [message,setMessage]=useState("");
  const [busy,setBusy]=useState(false);
  const active=useRef(false);
  const alive=useRef(true);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  const locked=parentBusy||busy||!!preview;
  async function run(fn:()=>Promise<void>){
    if(active.current||parentBusy)return;
    active.current=true;setBusy(true);setMessage("");
    try{await fn();}catch{if(alive.current)setMessage("Request unavailable, stale or denied. No automatic retry.");}
    finally{active.current=false;if(alive.current)setBusy(false);}
  }
  function inspect(){
    void run(async()=>{
      setRoute(null);
      const body:RouteInput={expected_revision:inventory.revision,instance_id:instance,workload,
        capability,data_class:data,context_chars:chars,output_tokens:tokens};
      const value=await post<RoutePlan>("/models/route",body);
      if(alive.current)setRoute(value);
    });
  }
  function prepareProbe(){
    void run(async()=>{
      setResult(null);
      const body:ProbeInput={expected_revision:inventory.revision,instance_id:instance,
        profile_id:profile||null,workload:profile?null:workload,structured};
      const p=await post<ProbePreview>("/models/probes/preview",body);
      if(alive.current)setPreview(p);
    });
  }
  function invoke(){
    if(!preview||active.current)return;
    const p=preview;
    setPreview(null);setResult(null);
    void run(async()=>{
      try {
        const value=await post<ProbeResult>("/models/probes/run",{...p,confirmed:true});
        if(value.probe_id!==p.plan.request_id)throw new Error("probe identity mismatch");
        if(alive.current)setResult(value);
      } catch {
        if(alive.current)setMessage("Outcome unknown or request denied. Inspect probe "+p.plan.request_id+
          " in existing dispatch diagnostics before any new probe. No automatic retry.");
      }
    });
  }
  const bounded=Number.isInteger(chars)&&chars>=1&&chars<=1000000&&Number.isInteger(tokens)&&tokens>=1&&tokens<=8192;
  return <div className="panel">
    <h2>Route eligibility</h2>
    <ScopeSelect scopes={scopes.records} auditId={inventory.audit_instance_id} value={instance} change={v=>{setInstance(v);setRoute(null);}} disabled={locked}/>
    <label>Workload<select disabled={locked} value={workload} onChange={e=>{setWorkload(e.target.value as Workload);setRoute(null);}}>
      {WORKLOADS.map(w=><option key={w}>{w}</option>)}</select></label>
    <label>Capability<select disabled={locked} value={capability} onChange={e=>{setCapability(e.target.value as Capability);setRoute(null);}}>
      {["TEXT","STRUCTURED","EMBEDDINGS"].map(c=><option key={c}>{c}</option>)}</select></label>
    <label>Data class<select disabled={locked} value={data} onChange={e=>{setData(e.target.value as DataClass);setRoute(null);}}>
      <option>PRIVATE</option><option>SYNTHETIC</option></select></label>
    <label>Context characters<input disabled={locked} type="number" min={1} max={1000000} value={Number.isFinite(chars)?chars:""} onChange={e=>{setChars(e.target.valueAsNumber);setRoute(null);}}/></label>
    <label>Output tokens<input disabled={locked} type="number" min={1} max={8192} value={Number.isFinite(tokens)?tokens:""} onChange={e=>{setTokens(e.target.valueAsNumber);setRoute(null);}}/></label>
    <button disabled={locked||!bounded} onClick={inspect}>Evaluate eligibility (no inference)</button>
    {route&&<div><p>{route.mode??"No policy"} · {route.reason}. Reviewed revision {inventory.revision}.</p>
      <ol>{route.candidates.map(c=><li key={c.profile_id}>{inventory.spec.profiles.find(p=>p.profile_id===c.profile_id)?.model??c.profile_id} · {c.reason}</li>)}</ol>
      <p className="muted">Eligibility only; capacity, budgets, credentials and live authority are checked separately at admission.</p></div>}
    <h2>Explicit synthetic probe</h2>
    <label>Probe target<select disabled={locked} value={profile} onChange={e=>setProfile(e.target.value)}>
      <option value="">Selected workload policy</option>{inventory.spec.profiles.map(p=><option key={p.profile_id} value={p.profile_id}>{p.model} ({p.profile_id})</option>)}</select></label>
    <label className="check-option"><input disabled={locked} type="checkbox" checked={structured} onChange={e=>setStructured(e.target.checked)}/>Structured output probe</label>
    <p className="muted">One bounded synthetic inference, possibly billable. No user text, private conversation data or automatic retry. A direct profile test is not workload authorization.</p>
    <button disabled={locked} onClick={prepareProbe}>Preview synthetic probe</button>
    {preview&&<div className="confirmation"><p>Target: {preview.plan.profile_id??preview.plan.workload} · instance {preview.plan.instance_id} · revision {preview.plan.expected_revision} · {preview.plan.structured?"structured":"text"}.</p>
      <p>Reviewed candidates: {preview.plan.reviewed_profile_ids.map(id=>inventory.spec.profiles.find(p=>p.profile_id===id)?.model??id).join(", ")||"None eligible"}.</p>
      {preview.plan.cloud_possible&&<p className="warning">This confirmation may send the fixed synthetic probe to the approved OpenAI endpoint and incur a charge.</p>}
      <p>Confirm one provider invocation at most, with up to 128 output tokens and the existing owner budget/capacity checks.</p>
      <button disabled={parentBusy||busy} onClick={invoke}>Confirm potentially billable probe</button>
      <button className="secondary" disabled={busy} onClick={()=>setPreview(null)}>Discard preview</button></div>}
    {busy&&<p role="status">Request in progress. Do not retry.</p>}
    {message&&<p className="notice" role="status">{message}</p>}
    {result&&<div><p>Probe {result.probe_id}: {result.outcome} · {result.reason} · {result.duration_ms===null?"Not measured":result.duration_ms+" ms"}</p>
      {result.reason==="TIMEOUT"&&<p className="warning">Transport timed out; remote execution or billing may remain uncertain.</p>}
      <p>Profile {result.profile_id??"None selected"} · {result.capability} · registry revision {Number.isSafeInteger(result.registry_revision)?result.registry_revision:"Not representable in browser"}</p></div>}
  </div>;
}
