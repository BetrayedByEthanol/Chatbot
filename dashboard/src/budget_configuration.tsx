import { useEffect, useRef, useState } from "react";
import { denied, post, request, RequestError } from "./api";
import type { Inventory as ModelInventory, Scopes } from "./models";
import type { Inventory, Edit, Preview, Receipt, Windows, Usage } from "./budgets";
import { BudgetRuleEditor, ProfileBudgetEditor } from "./budget_editors";
import { BudgetWindows, BudgetUsage } from "./budget_observations";

export function BudgetConfiguration({instanceId,onDenied}:{instanceId:string;onDenied:()=>void}){
  const [inventory,setInventory]=useState<Inventory|null>(null);
  const [models,setModels]=useState<ModelInventory|null>(null);
  const [scopes,setScopes]=useState<Scopes|null>(null);
  const [windows,setWindows]=useState<Windows|null>(null);
  const [usage,setUsage]=useState<Usage|null>(null);
  const [offset,setOffset]=useState(0);
  const [preview,setPreview]=useState<Preview|null>(null);
  const [receipt,setReceipt]=useState<Receipt|null>(null);
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState("");
  const [epoch,setEpoch]=useState(0);
  const [tab,setTab]=useState<"settings"|"windows"|"usage">("settings");
  const alive=useRef(true);
  const running=useRef(false);
  const revisions=(v:Inventory)=>({expected_revision:v.revision,expected_registry_revision:v.registry_revision});
  function failure(e:unknown,message:string){
    if(!alive.current)return;
    if(e instanceof RequestError&&e.status===401)onDenied();
    else setNotice(message);
  }
  async function load(){
    setInventory(null);setModels(null);setScopes(null);setWindows(null);setUsage(null);setOffset(0);
    try{
      const [inv,registry,scope]=await Promise.all([
        request<Inventory>("/budgets"),request<ModelInventory>("/models"),request<Scopes>("/models/scopes")]);
      if(!alive.current)return;
      if(inv.audit_instance_id!==instanceId||registry.audit_instance_id!==instanceId||scope.audit_instance_id!==instanceId||
          inv.user_id!==registry.user_id||inv.registry_revision!==registry.revision)
        throw new Error("scope or revision changed");
      setInventory(inv);setModels(registry);setScopes(scope);setEpoch(e=>e+1);
    }catch(e){if(!alive.current)return;if(denied(e))onDenied();else setNotice("Configuration unavailable or changed during read. Refresh.");}
  }
  useEffect(()=>{
    alive.current=true;running.current=true;setBusy(true);
    void load().finally(()=>{running.current=false;if(alive.current)setBusy(false);});
    return()=>{alive.current=false;};
  },[instanceId,onDenied]);
  async function run(callback:()=>Promise<void>){
    if(running.current)return;
    running.current=true;setBusy(true);setNotice("");
    try{await callback();}finally{running.current=false;if(alive.current)setBusy(false);}
  }
  function prepare(edit:Edit){
    if(!inventory||preview)return;
    void run(async()=>{
      setReceipt(null);
      try{
        const p=await post<Preview>("/budgets/preview",{...revisions(inventory),edit});
        if(!alive.current)return;
        if(p.plan.expected_revision!==inventory.revision||p.plan.expected_registry_revision!==inventory.registry_revision||
           p.plan.edit.action!==edit.action)throw new Error("unexpected plan");
        setPreview(p);
      }catch(e){failure(e,"Edit rejected or stale. Check limits, target scope, profile capacity and both revisions.");}
    });
  }
  function apply(readOnly=false){
    if(!preview)return;
    void run(async()=>{
      try{
        const r=await post<Receipt>(readOnly?"/budgets/receipt":"/budgets/apply",readOnly?preview:{...preview,confirmed:true});
        if(!alive.current)return;
        if(r.request_id!==preview.plan.request_id)throw new Error("unexpected receipt");
        setReceipt(r);setPreview(null);
        await load();
        if(alive.current)setNotice(r.replayed?"Historical receipt returned.":"Budget owner revision committed. Refresh observations explicitly.");
      }catch(e){failure(e,"Result unavailable or rejected. Read the exact receipt before preparing a new change; discard and refresh if stale.");}
    });
  }
  function readWindows(next:number){
    if(!inventory||preview)return;
    void run(async()=>{
      setWindows(null);setOffset(next);
      try{
        const result=await post<Windows>("/budgets/windows",{...revisions(inventory),offset:next});
        if(!alive.current)return;
        if(result.audit_instance_id!==instanceId||result.revision!==inventory.revision||
          result.registry_revision!==inventory.registry_revision)throw new Error("unexpected observation");
        setWindows(result);
      }catch(e){failure(e,"Window observations unavailable or stale. Refresh configuration before reading again.");}
    });
  }
  function readUsage(){
    if(!inventory||preview)return;
    void run(async()=>{
      setUsage(null);
      try{
        const result=await request<Usage>("/budgets/usage");
        if(!alive.current)return;
        if(result.audit_instance_id!==instanceId||result.revision!==inventory.revision||
           result.registry_revision!==inventory.registry_revision)throw new Error("unexpected observation");
        setUsage(result);
      }catch(e){failure(e,"Usage observations unavailable or changed. Refresh configuration before reading again.");}
    });
  }
  const locked=busy||!!preview;
  return <section>
    <p className="eyebrow">TRUSTED LOCAL CONFIGURATION</p><h1>Resource budgets & model usage</h1>
    <p className="muted">User-wide configuration and accounting, not an instance inspection view. Existing Execution owner
      controls admission, P0 protections and reconciliation. No operation can be canceled, retried or authorized here.</p>
    {notice&&<p className="notice" role="status">{notice}</p>}
    <button className="secondary" disabled={locked} onClick={()=>void run(load)}>Refresh configuration (discard unsaved edits)</button>
    {inventory&&models&&scopes&&<>
      <p className="muted">User {inventory.user_id} · audit instance {inventory.audit_instance_id} · budget revision {inventory.revision} · registry {inventory.registry_revision}</p>
      {inventory.revision==="0"&&<p className="warning">No configured budget policy. Existing registered-model admission uses its unconfigured behavior; do not infer a zero or unlimited resource guarantee.</p>}
      <div className="actions">{(["settings","windows","usage"] as const).map(t=>
        <button key={t} disabled={locked} className={tab===t?"":"secondary"} onClick={()=>setTab(t)}>
          {t==="settings"?"Budget settings":t==="windows"?"Window accounting":"Model usage"}</button>)}</div>
      {tab==="settings"&&<div key={epoch}>
        {scopes.truncated&&<p className="notice">Instance picker is bounded to 128; audit instance remains selectable.</p>}
        <BudgetRuleEditor inventory={inventory} registry={models.spec} scopes={scopes.records} busy={locked} submit={prepare}/>
        <ProfileBudgetEditor inventory={inventory} registry={models.spec} scopes={scopes.records} busy={locked} submit={prepare}/>
      </div>}
      {tab==="windows"&&<>
        <button disabled={locked} onClick={()=>readWindows(offset)}>Read current window page</button>
        <BudgetWindows value={windows} registry={models.spec} offset={offset} busy={locked} page={readWindows}/>
      </>}
      {tab==="usage"&&<>
        <button disabled={locked} onClick={readUsage}>Read current model usage</button>
        <BudgetUsage value={usage} registry={models.spec}/>
      </>}
    </>}
    {preview&&<div className="panel confirmation">
      <h2>Exact budget preview</h2>
      <p>Request {preview.plan.request_id} · expected budget revision {preview.plan.expected_revision} · expected registry revision {preview.plan.expected_registry_revision}</p>
      <pre className="model-preview">{JSON.stringify(preview.plan.edit,null,2)}</pre>
      <p>Changes affect future admission only; existing reservations and dispatch records remain. Removing a limit or P0 reserve can relax admission; removing an attested bound can deny future hard-token requests.</p>
      <div className="actions">
        <button disabled={busy} onClick={()=>apply()}>Confirm budget change</button>
        <button disabled={busy} className="secondary" onClick={()=>apply(true)}>Read exact receipt</button>
        <button disabled={busy} className="secondary" onClick={()=>setPreview(null)}>Discard preview</button>
      </div>
    </div>}
    {receipt&&<div className="panel"><h2>Owner receipt</h2>
      <p>Request {receipt.request_id} · event {receipt.owner_event_id}</p>
      <p>Committed revision {Number.isSafeInteger(receipt.owner_revision)?receipt.owner_revision:"See refreshed configuration"} · {receipt.replayed?"replay":"committed"}</p></div>}
  </section>;
}
