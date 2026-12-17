import { useState } from "react";
import { InstalledModelSelect } from "./model_overview";
import type { FormEvent } from "react";
import { WORKLOADS, LOCAL_ENDPOINTS, OPENAI_ENDPOINT, orderedMove, providerEdit, validPolicy, validProfile } from "./models";
import type { Provider, Profile, Policy, Restriction, Edit, Spec, Scope, Workload, Mode, Capability, DataClass, Kind } from "./models";

type Submit = (edit: Edit) => void;
type Common = {spec: Spec; busy: boolean; submit: Submit};
const profileName = (spec: Spec, id: string) => spec.profiles.find(p => p.profile_id === id)?.model ?? id;
function Multi<T extends string>({label, values, options, change, disabled = false}: {
  label: string; values: T[]; options: readonly T[]; change: (values: T[]) => void; disabled?: boolean;
}) {
  return <fieldset disabled={disabled}><legend>{label}</legend>
    {options.map(value => <label key={value} className="check-option">
      <input type="checkbox" checked={values.includes(value)}
        onChange={e => change(e.target.checked ? [...values, value] : values.filter(v => v !== value))}/>{value}
    </label>)}
  </fieldset>;
}
function NumberField({label, value, min, max, change}: {
  label: string; value: number; min: number; max: number; change: (n: number) => void;
}) {
  return <label>{label}<input type="number" min={min} max={max} step={1} required
    value={Number.isFinite(value) ? value : ""} onChange={e => change(e.target.valueAsNumber)}/></label>;
}
export function OrderedProfiles({spec, ids, allowed, change}: {
  spec: Spec; ids: string[]; allowed: string[]; change: (ids: string[]) => void;
}) {
  const [next, setNext] = useState("");
  return <div><ol>{ids.map((id, i) => <li key={id}>
    {profileName(spec, id)} <small>({id})</small>
    <div className="actions">
      <button type="button" className="secondary" disabled={i === 0} onClick={() => change(orderedMove(ids, id, -1))}>Up</button>
      <button type="button" className="secondary" disabled={i === ids.length - 1} onClick={() => change(orderedMove(ids, id, 1))}>Down</button>
      <button type="button" className="secondary" onClick={() => change(ids.filter(x => x !== id))}>Remove</button>
    </div>
  </li>)}</ol>
    <div className="actions"><select aria-label="Profile to add" value={next} onChange={e => setNext(e.target.value)}>
      <option value="">Select profile</option>
      {allowed.filter(id => !ids.includes(id)).map(id => <option key={id} value={id}>{profileName(spec,id)} ({id})</option>)}
    </select><button type="button" disabled={!allowed.includes(next) || ids.includes(next) || ids.length >= 32}
      onClick={() => {change([...ids, next]); setNext("");}}>Add profile</button></div>
  </div>;
}
export function ProviderEditor({spec, busy, submit}: Common) {
  const [selected, setSelected] = useState("");
  const existing = spec.providers.find(p => p.provider_id === selected);
  return <div className="panel"><h2>Providers</h2>
    <label>Provider<select value={selected} disabled={busy} onChange={e => setSelected(e.target.value)}>
      <option value="">New provider</option>{spec.providers.map(p => <option key={p.provider_id} value={p.provider_id}>
        {p.kind} · {p.endpoint} · {p.enabled ? "enabled" : "disabled"} ({p.provider_id})</option>)}
    </select></label>
    <ProviderForm key={selected || "new"} existing={existing} busy={busy} submit={submit}/>
    {existing && <button className="secondary" disabled={busy} onClick={() => submit({action:"REMOVE_PROVIDER", provider_id:existing.provider_id})}>Preview removal</button>}
  </div>;
}
function ProviderForm({existing, busy, submit}: {existing?: Provider; busy: boolean; submit: Submit}) {
  const [draft, setDraft] = useState<Provider>(() => existing ?? {
    provider_id: crypto.randomUUID(), kind:"OLLAMA", endpoint:LOCAL_ENDPOINTS[0],
    credential:null, enabled:false, timeout_seconds:25});
  const update = (patch: Partial<Provider>) => setDraft(old => ({...old, ...patch}));
  function save(e: FormEvent) { e.preventDefault(); submit(providerEdit(draft)); }
  return <form onSubmit={save}><fieldset disabled={busy}>
    <label>Provider kind<select value={draft.kind} disabled={!!existing} onChange={e => {
      const kind = e.target.value as Kind;
      update({kind, endpoint:kind === "OPENAI" ? OPENAI_ENDPOINT : LOCAL_ENDPOINTS[0], enabled:false});
    }}><option>OLLAMA</option><option>OPENAI</option></select></label>
    <label>Approved endpoint<select value={draft.endpoint} onChange={e => update({endpoint:e.target.value})}>
      {(draft.kind === "OPENAI" ? [OPENAI_ENDPOINT] : LOCAL_ENDPOINTS).map(endpoint =>
        <option key={endpoint}>{endpoint}</option>)}</select></label>
    <NumberField label="Timeout (seconds)" value={draft.timeout_seconds} min={1} max={300} change={timeout_seconds => update({timeout_seconds})}/>
    <label className="check-option"><input type="checkbox" checked={draft.enabled}
      disabled={!existing && draft.kind === "OPENAI"} onChange={e => update({enabled:e.target.checked})}/>Enabled</label>
    {draft.kind === "OPENAI" && <p className="muted">Credential reference: {existing?.credential?.credential_id ?? "Generated by server on preview"}. New cloud providers start disabled. Add the key on Model credentials, then enable here. Cloud data remains synthetic-only.</p>}
    <button type="submit">Preview provider change</button>
  </fieldset></form>;
}
export function ProfileEditor({spec,busy,submit}: Common) {
  const [selected,setSelected] = useState("");
  const existing = spec.profiles.find(p => p.profile_id === selected);
  return <div className="panel"><h2>Model profiles</h2>
    {!spec.providers.length&&<p className="notice">No providers are registered. Use Overview → Workload assignments to save a model directly, or create a provider first in Providers.</p>}
    <label>Profile<select value={selected} disabled={busy} onChange={e => setSelected(e.target.value)}>
      <option value="">New profile</option>{spec.profiles.map(p => <option key={p.profile_id} value={p.profile_id}>
        {p.model} · {p.enabled ? "enabled" : "disabled"} ({p.profile_id})</option>)}</select></label>
    <ProfileForm key={selected || "new"} spec={spec} existing={existing} busy={busy} submit={submit}/>
    {existing && <button className="secondary" disabled={busy} onClick={() => submit({action:"REMOVE_PROFILE", profile_id:existing.profile_id})}>Preview removal</button>}
  </div>;
}
function ProfileForm({spec,existing,busy,submit}: Common & {existing?: Profile}) {
  const [draft,setDraft] = useState<Profile>(() => existing ?? {
    profile_id:crypto.randomUUID(), provider_id:spec.providers[0]?.provider_id ?? "", model:"",
    enabled:false, capabilities:["TEXT"], allowed_workloads:["CONVERSATION"],
    allowed_data:spec.providers[0]?.kind === "OPENAI" ? ["SYNTHETIC"] : ["PRIVATE","SYNTHETIC"],
    max_context_chars:12000,max_output_tokens:1024,max_response_chars:12000,max_concurrent:1});
  const update = (patch: Partial<Profile>) => setDraft(old => ({...old,...patch}));
  const provider = spec.providers.find(p => p.provider_id === draft.provider_id);
  return <form onSubmit={e => {e.preventDefault(); if(validProfile(draft,provider)) submit({action:"UPSERT_PROFILE", profile:draft});}}>
    <fieldset disabled={busy}>
      <label>Provider<select required value={draft.provider_id} onChange={e => {
        const id=e.target.value;
        update({provider_id:id, ...(spec.providers.find(p=>p.provider_id===id)?.kind==="OPENAI" ? {allowed_data:["SYNTHETIC"],thinking:null} : {})});
      }}><option value="">Select provider</option>{spec.providers.map(p => <option key={p.provider_id} value={p.provider_id}>{p.kind} ({p.provider_id})</option>)}</select></label>
      {provider?.kind==="OLLAMA"&&<InstalledModelSelect endpoint={provider.endpoint} change={model=>update({model})}/>}
      <label>Exact model identifier<input required maxLength={128} value={draft.model} autoComplete="off" spellCheck={false} onChange={e=>update({model:e.target.value})}/></label>
      <label className="check-option"><input type="checkbox" checked={draft.enabled} onChange={e=>update({enabled:e.target.checked})}/>Enabled</label>
      <Multi<Capability> label="Capabilities (embedding execution unsupported)" values={draft.capabilities}
        options={["TEXT","STRUCTURED","EMBEDDINGS"]} change={capabilities=>update({capabilities})}/>
      <Multi<Workload> label="Allowed workloads" values={draft.allowed_workloads} options={WORKLOADS}
        change={allowed_workloads=>update({allowed_workloads})}/>
      <Multi<DataClass> label="Allowed data classes" values={draft.allowed_data} options={["PRIVATE","SYNTHETIC"]}
        disabled={provider?.kind==="OPENAI"} change={allowed_data=>update({allowed_data})}/>
      <label>Profile timeout (seconds; blank inherits provider)<input type="number" min={1} max={300} step={1}
        value={draft.timeout_seconds??""} onChange={e=>update({timeout_seconds:e.target.value===""?null:e.target.valueAsNumber})}/></label>
      {provider?.kind==="OLLAMA"&&<label>Thinking mode<select value={draft.thinking??"default"}
        onChange={e=>update({thinking:e.target.value==="default"?null:e.target.value as "on"|"off"})}>
        <option value="default">Model / gateway default</option><option value="off">Off</option><option value="on">On</option>
      </select></label>}
      <p className="muted">Use explicit thinking only with supporting Ollama models. Separate profiles may use different settings for the same model tag. Synthetic probes retain their shorter safety timeout.</p>
      <NumberField label="Context limit (characters)" value={draft.max_context_chars} min={512} max={1000000} change={max_context_chars=>update({max_context_chars})}/>
      <NumberField label="Output limit (tokens)" value={draft.max_output_tokens} min={1} max={8192} change={max_output_tokens=>update({max_output_tokens})}/>
      <NumberField label="Response limit (characters)" value={draft.max_response_chars} min={1} max={12000} change={max_response_chars=>update({max_response_chars})}/>
      <NumberField label="Maximum concurrent dispatches (configured limit)" value={draft.max_concurrent} min={1} max={128} change={max_concurrent=>update({max_concurrent})}/>
      <p className="muted">Limits are configuration, not measured capacity. Structured requires text. Private cloud routing is denied.</p>
      <button type="submit" disabled={!validProfile(draft,provider)}>Preview profile change</button>
    </fieldset>
  </form>;
}
export function PolicyEditor({spec,busy,submit}: Common) {
  const [workload,setWorkload] = useState<Workload>("CONVERSATION");
  const existing = spec.policies.find(p=>p.workload===workload);
  return <div className="panel"><h2>Workload routing</h2>
    <label>Workload<select disabled={busy} value={workload} onChange={e=>setWorkload(e.target.value as Workload)}>
      {WORKLOADS.map(w=><option key={w}>{w}</option>)}</select></label>
    <PolicyForm key={workload} spec={spec} busy={busy} submit={submit} existing={existing} workload={workload}/>
    {existing && <button className="secondary" disabled={busy} onClick={()=>submit({action:"REMOVE_POLICY",workload})}>Preview removal</button>}
  </div>;
}
function PolicyForm({spec,busy,submit,existing,workload}: Common & {existing?:Policy; workload:Workload}) {
  const [draft,setDraft]=useState<Policy>(()=>existing??{workload,mode:"DISABLED",profile_ids:[]});
  return <fieldset disabled={busy}>
    <label>Routing mode<select value={draft.mode} onChange={e=>setDraft(old=>({...old,mode:e.target.value as Mode}))}>
      {["FIXED","FALLBACK","ADAPTIVE","DISABLED"].map(m=><option key={m}>{m}</option>)}</select></label>
    <p className="muted">Adaptive and fallback use declared preference order, not measured model quality. Disabled requires an empty list; fixed exactly one. Dependent persona restrictions must be updated explicitly.</p>
    <OrderedProfiles spec={spec} ids={draft.profile_ids} allowed={spec.profiles.map(p=>p.profile_id)}
      change={profile_ids=>setDraft(old=>({...old,profile_ids}))}/>
    <button disabled={!validPolicy(draft.mode,draft.profile_ids)} onClick={()=>submit({action:"UPSERT_POLICY",policy:draft})}>Preview routing change</button>
  </fieldset>;
}
export function RestrictionEditor({spec,busy,submit,scopes,auditId}: Common & {scopes:Scope[]; auditId:string}) {
  const [instance,setInstance]=useState(auditId);
  const [workload,setWorkload]=useState<Workload>("CONVERSATION");
  const existing=spec.restrictions.find(r=>r.instance_id===instance&&r.workload===workload);
  const policy=spec.policies.find(p=>p.workload===workload);
  return <div className="panel"><h2>Persona restrictions</h2>
    <ScopeSelect scopes={scopes} auditId={auditId} value={instance} change={setInstance} disabled={busy}/>
    <label>Workload<select disabled={busy} value={workload} onChange={e=>setWorkload(e.target.value as Workload)}>
      {WORKLOADS.map(w=><option key={w}>{w}</option>)}</select></label>
    <RestrictionForm key={instance+":"+workload} spec={spec} busy={busy} submit={submit}
      existing={existing} instance={instance} workload={workload} policy={policy}/>
    {existing&&<button disabled={busy} className="secondary" onClick={()=>submit({action:"REMOVE_RESTRICTION",instance_id:instance,workload})}>Preview removal of restriction</button>}
  </div>;
}
function RestrictionForm({spec,busy,submit,existing,instance,workload,policy}: Common & {
  existing?:Restriction; instance:string; workload:Workload; policy?:Policy;
}) {
  const [ids,setIds]=useState<string[]>(()=>existing?.profile_ids??[]);
  return <fieldset disabled={busy||!policy}>
    <p className="muted">A restriction may only narrow the current user-wide policy. Empty disables this workload for this persona; removing the restriction inherits the global policy. Actual preference order stays global.</p>
    <Multi label="Allowed policy profiles" values={ids} options={policy?.profile_ids??[]} change={setIds}/>
    <button disabled={!policy||ids.some(id=>!policy.profile_ids.includes(id))}
      onClick={()=>submit({action:"UPSERT_RESTRICTION",restriction:{instance_id:instance,workload,profile_ids:ids}})}>Preview restriction</button>
  </fieldset>;
}
export function ScopeSelect({scopes,auditId,value,change,disabled}: {
  scopes:Scope[]; auditId:string; value:string; change:(id:string)=>void; disabled:boolean;
}) {
  return <label>Persona instance<select value={value} disabled={disabled} onChange={e=>change(e.target.value)}>
    {!scopes.some(s=>s.instance_id===auditId)&&<option value={auditId}>{auditId} (audit instance)</option>}
    {scopes.map(s=><option key={s.instance_id} value={s.instance_id}>{s.instance_id} · {s.mode}</option>)}</select></label>;
}
