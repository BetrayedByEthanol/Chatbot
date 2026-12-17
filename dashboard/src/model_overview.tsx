import { useEffect, useState } from "react";
import { request } from "./api";
import { assignmentProfiles, LIVE_WORKLOADS, LOCAL_ENDPOINTS } from "./models";
import type { Edit, InstalledCatalog, Inventory, RuntimeModelReport, Workload } from "./models";

function useCatalog(endpoint:string) {
  const [catalog,setCatalog]=useState<InstalledCatalog|null>(null);
  const [failed,setFailed]=useState(false);
  const [refresh,setRefresh]=useState(0);
  useEffect(()=>{
    let current=true;
    setCatalog(null);setFailed(false);
    void request<InstalledCatalog>("/models/installed?endpoint="+encodeURIComponent(endpoint))
      .then(value=>{if(current&&value.endpoint===endpoint)setCatalog(value);})
      .catch(()=>{if(current)setFailed(true);});
    return()=>{current=false;};
  },[endpoint,refresh]);
  return {catalog,failed,reload:()=>setRefresh(n=>n+1)};
}
function catalogStatus(catalog:InstalledCatalog|null,failed:boolean) {
  return failed?"Discovery unavailable":!catalog?"Loading local model list…":
    catalog.status==="AVAILABLE"?catalog.models.length+" installed tags"+(catalog.truncated?" (truncated)":""):
      "Discovery "+catalog.status.toLowerCase().replaceAll("_"," ");
}
export function InstalledModelSelect({endpoint,change}:{endpoint:string;change:(model:string)=>void}) {
  const {catalog,failed,reload}=useCatalog(endpoint);
  return <div>
    <label>Installed Ollama models<select value="" onChange={e=>{if(e.target.value)change(e.target.value);}}>
      <option value="">Choose installed tag (optional)</option>
      {catalog?.models.map(m=><option key={m.model} value={m.model}>{m.model}</option>)}
    </select></label>
    <p className="muted">{catalogStatus(catalog,failed)}. Manual tag entry remains available.</p>
    <button type="button" className="secondary" onClick={reload}>Refresh installed models</button>
  </div>;
}
export function ModelOverview({inventory,busy,submit}:{inventory:Inventory;busy:boolean;submit:(edit:Edit)=>void}) {
  const [endpoint,setEndpoint]=useState(LOCAL_ENDPOINTS[0]);
  const {catalog,failed,reload}=useCatalog(endpoint);
  const [runtime,setRuntime]=useState<RuntimeModelReport|null>(null);
  const [runtimeFailed,setRuntimeFailed]=useState(false);
  const [refresh,setRefresh]=useState(0);
  useEffect(()=>{
    let current=true;setRuntime(null);setRuntimeFailed(false);
    void request<RuntimeModelReport>("/models/runtime").then(value=>{if(current)setRuntime(value);})
      .catch(()=>{if(current)setRuntimeFailed(true);});
    return()=>{current=false;};
  },[refresh]);
  const spec=inventory.spec;
  const settings=runtime?.settings;
  return <>
    <div className="panel"><h2>Running model configuration</h2>
      <button className="secondary" disabled={busy} onClick={()=>setRefresh(n=>n+1)}>Refresh running settings</button>
      {settings?<><p>Runtime {runtime?.state} · {settings.routing} routing</p>
        <table><thead><tr><th>Application / worker</th><th>Workloads</th><th>Startup configuration</th></tr></thead>
          <tbody>{settings.bindings.map(row=><tr key={row.role}>
            <td>{row.role}<br/><small>{row.role==="conversation"?runtime?.state:runtime?.worker_states?.[row.role]??"Not configured"}</small></td>
            <td>{row.workloads.join(", ")}</td>
            <td>{!row.configured?"Not configured":settings.routing==="registry"?"Registry-bound; see policy below":
              <>{row.model??"Model identifier unavailable"}<br/>{row.timeout_seconds}s · thinking {row.thinking}</>}</td>
          </tr>)}</tbody></table>
        <p className="muted">Startup settings from the owning supervisor, not launcher environment guesses. Worker state is process liveness only. Registry selection is resolved per inference. Other core workers do not use these model bindings.</p>
        {settings.routing==="legacy"&&<p className="warning">Legacy routing is running. Registry edits below are stored but will not affect it. Configure registry policies/budgets, change routing with just guided-env-file-configure, and restart deliberately.</p>}
      </>:<p className="muted">{runtimeFailed||runtime?"Running model settings unavailable (stopped, older supervisor or unavailable transport).":"Reading running settings…"}</p>}
    </div>
    <div className="panel"><h2>Workload assignments</h2>
      <p className="muted">User-wide registry revision {inventory.revision}; profile settings persist across restarts. Fixed assignment replaces the whole policy for that workload; existing restrictions must remain valid. No legacy fallback or automatic runtime switch.</p>
      {LIVE_WORKLOADS.map(workload=><Assignment key={workload} inventory={inventory} workload={workload} busy={busy} submit={submit}/>)}
      <p className="muted">These are configured policy candidates in declared order, not actual dispatches or eligibility guarantees. Use Route &amp; probes for exact persona/capability/context eligibility and explicit synthetic admission checks.</p>
    </div>
    <div className="panel"><h2>Installed Ollama models</h2>
      <label>Local endpoint<select value={endpoint} disabled={busy} onChange={e=>setEndpoint(e.target.value)}>
        {LOCAL_ENDPOINTS.map(value=><option key={value}>{value}</option>)}</select></label>
      <button className="secondary" disabled={busy} onClick={reload}>Refresh catalog</button>
      <p>{catalogStatus(catalog,failed)}</p>
      {catalog?.models.length? <table><thead><tr><th>Installed tag</th><th>Model file size</th><th>Registry profiles</th></tr></thead>
        <tbody>{catalog.models.map(m=><tr key={m.model}><td>{m.model}</td>
          <td>{m.size_bytes===null?"Unknown":(m.size_bytes/1e9).toFixed(2)+" GB"}</td>
          <td>{spec.profiles.filter(p=>p.model===m.model&&spec.providers.some(v=>v.provider_id===p.provider_id&&v.endpoint===endpoint)).length}</td></tr>)}</tbody>
      </table>:null}
      <p className="muted">Read-only local inventory; no downloads, loading, capability claims or inference. Create or edit a profile in Profiles using an installed tag.</p>
    </div>
  </>;
}
function Assignment({inventory,workload,busy,submit}:{inventory:Inventory;workload:Workload;busy:boolean;submit:(edit:Edit)=>void}) {
  const [selected,setSelected]=useState("");
  const spec=inventory.spec;
  const policy=spec.policies.find(p=>p.workload===workload);
  const candidates=assignmentProfiles(spec,workload);
  const restriction=spec.restrictions.find(r=>r.workload===workload&&r.instance_id===inventory.audit_instance_id);
  return <div className="panel"><h3>{workload}</h3>
    <p>{policy?.mode??"No policy"}</p>
    {policy?.profile_ids.length?<ol>{policy.profile_ids.map(id=>{
      const profile=spec.profiles.find(p=>p.profile_id===id);
      const provider=spec.providers.find(p=>p.provider_id===profile?.provider_id);
      return <li key={id}>{profile?.model??id} · {profile?.timeout_seconds??provider?.timeout_seconds??"?"}s · thinking {profile?.thinking??"default"}
        {(!profile?.enabled||!provider?.enabled)?" · disabled":""}
        {restriction&&!restriction.profile_ids.includes(id)?" · restricted for audit persona":""}</li>;
    })}</ol>:null}
    <label>Assign fixed local profile<select value={selected} disabled={busy} onChange={e=>setSelected(e.target.value)}>
      <option value="">Select compatible local profile</option>
      {candidates.map(p=><option key={p.profile_id} value={p.profile_id}>{p.model} · {p.thinking??"default"} · {p.timeout_seconds??"provider timeout"} · {p.profile_id}</option>)}
    </select></label>
    <button disabled={busy||!candidates.some(p=>p.profile_id===selected)}
      onClick={()=>submit({action:"UPSERT_POLICY",policy:{workload,mode:"FIXED",profile_ids:[selected]}})}>Preview fixed assignment</button>
  </div>;
}
