import { useEffect, useState } from "react";
import { post, request } from "./api";
import { LIVE_WORKLOADS, LOCAL_ENDPOINTS } from "./models";
import type { Edit, InstalledCatalog, Inventory, RuntimeModelReport, Workload } from "./models";

function useCatalog(endpoint:string) {
  const [catalog,setCatalog]=useState<InstalledCatalog|null>(null);
  const [failed,setFailed]=useState(false);
  const [refresh,setRefresh]=useState(0);
  useEffect(()=>{
    let current=true;
    setCatalog(null);setFailed(false);
    void post<InstalledCatalog>("/models/installed",{endpoint})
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
export function ModelOverview({inventory,busy,submit,unified=false,editorEpoch=0}:{inventory:Inventory;busy:boolean;submit:(edit:Edit)=>void;unified?:boolean;editorEpoch?:number}) {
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
        <table aria-label="Running model configuration"><thead><tr>
          <th scope="col">Application / worker</th><th scope="col">Workloads</th>
          <th scope="col">Model</th><th scope="col">Timeout (seconds)</th><th scope="col">Thinking</th>
        </tr></thead>
          <tbody>{settings.bindings.map(row=><tr key={row.role}>
            <td>{row.role}<br/><small>{row.role==="conversation"?runtime?.state:runtime?.worker_states?.[row.role]??"Not configured"}</small></td>
            <td>{row.workloads.join(", ")}</td>
            <td>{!row.configured?"Not configured":settings.routing==="registry"?<>
              {row.workloads.map(workload=>{
                const policy=spec.policies.find(p=>p.workload===workload);
                const names=policy?.profile_ids.map(id=>spec.profiles.find(p=>p.profile_id===id)?.model??id).join(", ");
                return <div key={workload}><small>{workload}</small><br/>{policy?.mode??"No policy"}{names?" · "+names:""}</div>;
              })}<small>Current policy, not actual dispatch</small></>:row.model??"Model identifier unavailable"}</td>
            <td>{row.timeout_seconds??"—"}</td><td>{row.thinking??"—"}</td>
          </tr>)}</tbody></table>
        <p className="muted">Startup settings from the owning supervisor, not launcher environment guesses. Worker state is process liveness only. Registry selection is resolved per inference. Other core workers do not use these model bindings.</p>
        {settings.routing==="legacy"&&<p className="warning">Legacy routing is running. Registry edits below are stored but will not affect it. Configure registry policies/budgets, save registry routing and restart deliberately. For separate configuration launchers, use just guided-env-file-configure.</p>}
      </>:<p className="muted">{runtimeFailed||runtime?"Running model settings unavailable (stopped, older supervisor or unavailable transport).":"Reading running settings…"}</p>}
    </div>
    {unified&&<DeploymentSettings runtime={runtime} busy={busy} tags={catalog?.models.map(m=>m.model)??[]} refresh={()=>setRefresh(n=>n+1)}/>}
    <div className="panel"><h2>Workload assignments</h2>
      <p className="muted">User-wide registry revision {inventory.revision}; profile settings persist across restarts. Fixed assignment replaces the whole policy for that workload; existing restrictions must remain valid. No legacy fallback or automatic runtime switch.</p>
      <p className="muted">Choose a model tag directly. Saving creates the enabled local provider if absent, creates or updates a dedicated profile and assigns it in one reviewed registry revision. Existing advanced policies are replaced only on confirmation.</p>
      {LIVE_WORKLOADS.map(workload=><Assignment key={workload+":"+endpoint+":"+editorEpoch} inventory={inventory} workload={workload} busy={busy} submit={submit}
        endpoint={endpoint} tags={catalog?.models.map(m=>m.model)??[]} runtime={runtime}/> )}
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
      <p className="muted">Read-only local inventory; no downloads, loading, capability claims or inference. Select a tag in the workload editor above or use the advanced Profiles editor.</p>
    </div>
  </>;
}
function Assignment({inventory,workload,busy,submit,endpoint,tags,runtime}:{inventory:Inventory;workload:Workload;busy:boolean;submit:(edit:Edit)=>void;endpoint:string;tags:string[];runtime:RuntimeModelReport|null}) {
  const spec=inventory.spec;
  const policy=spec.policies.find(p=>p.workload===workload);
  const provider=spec.providers.find(p=>p.kind==="OLLAMA"&&p.endpoint===endpoint&&p.enabled) ??
    spec.providers.find(p=>p.kind==="OLLAMA"&&p.endpoint===endpoint);
  const prior=policy?.mode==="FIXED"?spec.profiles.find(p=>p.profile_id===policy.profile_ids[0]):undefined;
  const reusable=prior&&prior.provider_id===provider?.provider_id&&prior.allowed_workloads.length===1&&prior.allowed_workloads[0]===workload&&
    prior.allowed_data.includes("PRIVATE")&&!spec.policies.some(p=>p.workload!==workload&&p.profile_ids.includes(prior.profile_id))?prior:undefined;
  const running=runtime?.settings?.bindings.find(b=>b.workloads.includes(workload));
  const [model,setModel]=useState(prior?.model??"");
  const [timeout,setTimeoutSeconds]=useState(prior?.timeout_seconds??spec.providers.find(p=>p.provider_id===prior?.provider_id)?.timeout_seconds??(workload==="CONVERSATION"?90:25));
  const [thinking,setThinking]=useState<"default"|"on"|"off">(prior?.thinking??"default");
  const [structured,setStructured]=useState(prior?.capabilities.includes("STRUCTURED")??false);
  const restriction=spec.restrictions.find(r=>r.workload===workload&&r.instance_id===inventory.audit_instance_id);
  const valid=/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/.test(model)&&Number.isInteger(timeout)&&timeout>=1&&timeout<=300&&
    (workload!=="COGNITIVE_REFLECTION"||structured)&&(!provider||provider.enabled);
  return <div className="panel"><h3>{workload}</h3>
    <p>Configured policy: {policy?.mode??"No policy"}{running&&!running.configured?" · worker not enabled":""}</p>
    {policy?.profile_ids.length?<ol>{policy.profile_ids.map(id=>{
      const profile=spec.profiles.find(p=>p.profile_id===id);
      const source=spec.providers.find(p=>p.provider_id===profile?.provider_id);
      return <li key={id}>{profile?.model??id} · {profile?.timeout_seconds??source?.timeout_seconds??"?"}s · thinking {profile?.thinking??"default"}
        {(!profile?.enabled||!source?.enabled)?" · disabled":""}
        {restriction&&!restriction.profile_ids.includes(id)?" · restricted for audit persona":""}</li>;
    })}</ol>:null}
    <fieldset disabled={busy}><legend>Direct fixed assignment</legend>
      <label>Installed model for {workload}<select aria-label={`Installed model for ${workload}`} value={tags.includes(model)?model:""} onChange={e=>{if(e.target.value)setModel(e.target.value);}}>
        <option value="">Select installed model</option>{tags.map(tag=><option key={tag} value={tag}>{tag}</option>)}
      </select></label>
      <label>Exact model tag<input value={model} maxLength={128} onChange={e=>setModel(e.target.value)}/></label>
      <label>Timeout (seconds)<input type="number" min={1} max={300} step={1} value={Number.isFinite(timeout)?timeout:""} onChange={e=>setTimeoutSeconds(e.target.valueAsNumber)}/></label>
      <label>Thinking<select value={thinking} onChange={e=>setThinking(e.target.value as "default"|"on"|"off")}>
        <option value="default">Default</option><option value="off">Off</option><option value="on">On</option>
      </select></label>
      <label className="check-option"><input type="checkbox" checked={structured} onChange={e=>setStructured(e.target.checked)}/>I have verified this model supports structured JSON output{workload==="COGNITIVE_REFLECTION"?" (required)":""}</label>
      {!provider?.enabled&&provider&&<p className="warning">Enable the existing local provider explicitly in Providers first.</p>}
      <p className="muted">{provider?"Uses existing local provider.":"Creates the local Ollama provider."} {reusable?"Updates the existing dedicated profile.":"Creates a dedicated profile (48,000 context characters; 4,096 output tokens; one concurrent slot)."} Existing restrictions are never rewritten. Verify capability and budgets.</p>
      <button data-model-review={workload} disabled={!valid} onClick={()=>submit({action:"ASSIGN_LOCAL_MODEL",workload,endpoint,model,
        provider_id:provider?.provider_id??crypto.randomUUID(),profile_id:reusable?.profile_id??crypto.randomUUID(),
        timeout_seconds:timeout,thinking:thinking==="default"?null:thinking,structured})}>Save assignment (review)</button>
    </fieldset>
  </div>;
}
type RoutingView={routing:"legacy"|"registry";model:string;revision:string};
function DeploymentSettings({runtime,busy,tags,refresh}:{runtime:RuntimeModelReport|null;busy:boolean;tags:string[];refresh:()=>void}) {
  const [saved,setSaved]=useState<RoutingView|null>(null);
  const [routing,setRouting]=useState<RoutingView["routing"]>("legacy");
  const [model,setModel]=useState("");
  const [saving,setSaving]=useState(false);
  const [message,setMessage]=useState("");
  useEffect(()=>{
    let live=true;
    void request<RoutingView>("/models/deployment").then(v=>{if(live){setSaved(v);setRouting(v.routing);setModel(v.model);}})
      .catch(()=>{if(live)setMessage("Saved deployment configuration unavailable.");});
    return()=>{live=false;};
  },[]);
  const dirty=saved&&(saved.routing!==routing||saved.model!==model);
  const restartRequired=!!saved&&!!runtime?.settings&&(runtime.settings.routing!==saved.routing||
    (saved.routing==="legacy"&&runtime.settings.bindings.find(b=>b.role==="conversation")?.model!==saved.model));
  async function save(){
    if(!saved||!dirty||saving)return;
    setSaving(true);setMessage("");
    try{
      const v=await post<RoutingView>("/models/deployment",{routing,model,expected_revision:saved.revision,confirmed:true});
      setSaved(v);setRouting(v.routing);setModel(v.model);setMessage("Deployment saved. Apply with a deliberate runtime restart.");
    }catch{setMessage("Save rejected or stale. Registry activation requires an eligible private profile for every configured model worker. Refresh the registry and check assignments.");}
    finally{setSaving(false);}
  }
  async function restart(){
    if(!saved||dirty||saving)return;
    setSaving(true);setMessage("");
    try{
      const r=await post<{outcome:string}>("/runtime/action",{action:"restart",confirmed:true});
      setMessage("Runtime restart: "+r.outcome+". Verify running settings below.");refresh();
    }catch{setMessage("Restart outcome unavailable. Check runtime state before retrying.");}
    finally{setSaving(false);}
  }
  return <div className="panel"><h2>Deployment routing</h2>
    <p>Saved: {saved?.routing??"Unavailable"} · Running: {runtime?.settings?.routing??"Unavailable"}</p>
    {restartRequired&&<p className="warning">Restart required: saved and running routing settings differ.</p>}
    <fieldset disabled={busy||saving||!saved}>
      <label>Routing mode<select value={routing} onChange={e=>setRouting(e.target.value as RoutingView["routing"])}>
        <option value="legacy">Legacy</option><option value="registry">Registry</option></select></label>
      <label>Legacy fallback model tag<input value={model} maxLength={160} onChange={e=>setModel(e.target.value)}/></label>
      <label>Choose installed legacy tag<select value={tags.includes(model)?model:""} onChange={e=>{if(e.target.value)setModel(e.target.value);}}>
        <option value="">Select installed model</option>{tags.map(tag=><option key={tag}>{tag}</option>)}</select></label>
      <p className="muted">The legacy tag is not a registry fallback. Registry activation checks configured workload eligibility; budgets, capacity and actual model support still need verification.</p>
      <button disabled={!dirty||!saved||(routing==="legacy"&&!model)} onClick={()=>void save()}>Save routing configuration</button>
      <button className="secondary" disabled={!!dirty||!saved} onClick={()=>void restart()}>Apply saved routing (restart runtime)</button>
    </fieldset>{message&&<p className="notice" role="status">{message}</p>}
  </div>;
}
