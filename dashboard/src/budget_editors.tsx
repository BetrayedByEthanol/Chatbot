import { useState } from "react";
import { WORKLOADS } from "./models";
import type { Spec, Scope as PersonaScope, Workload } from "./models";
import { ruleId, ruleIdentity, validRule, validProfile } from "./budgets";
import type { Rule, Scope, Metric, Inventory, Edit, ProfileBudget } from "./budgets";

type Props={inventory:Inventory;registry:Spec;scopes:PersonaScope[];busy:boolean;submit:(edit:Edit)=>void};
const SCOPES:Scope[]=["GLOBAL","PROVIDER","PROFILE","WORKLOAD","INSTANCE","OPERATION"];

export function ruleLabel(r:Rule,registry:Spec):string {
  const name=r.scope==="PROFILE"?registry.profiles.find(p=>p.profile_id===r.target_id)?.model:
    r.scope==="PROVIDER"?registry.providers.find(p=>p.provider_id===r.target_id)?.kind:undefined;
  return [r.scope,r.workload??name??r.target_id,r.metric,r.window_seconds+" s"].filter(Boolean).join(" · ");
}
function NumberInput({label,value,min,max,optional=false,change}:{
  label:string;value:number|null;min:number;max:number;optional?:boolean;change:(n:number|null)=>void;
}){
  return <label>{label}<input type="number" step={1} min={min} max={max} required={!optional}
    value={value!==null&&Number.isFinite(value)?value:""} onChange={e=>change(
      e.target.value===""&&optional?null:e.target.valueAsNumber)}/></label>;
}
export function BudgetRuleEditor(props:Props){
  const [selected,setSelected]=useState("");
  const existing=props.inventory.spec.rules.find(r=>ruleId(r)===selected);
  return <div className="panel"><h2>Budget rules</h2>
    <p className="muted">Each rule is identified by its scope, target, metric and window. Edit limits in place.
      To change the identity, explicitly remove the old rule and add a new one. Removal can relax enforcement.</p>
    <label>Rule<select value={selected} disabled={props.busy} onChange={e=>setSelected(e.target.value)}>
      <option value="">New rule</option>
      {props.inventory.spec.rules.map(r=><option key={ruleId(r)} value={ruleId(r)}>{ruleLabel(r,props.registry)}</option>)}
    </select></label>
    <RuleForm key={selected||"new"} {...props} existing={existing}/>
    {existing&&<button className="secondary" disabled={props.busy}
      onClick={()=>props.submit({action:"REMOVE_RULE",identity:ruleIdentity(existing)})}>Preview removal of rule</button>}
  </div>;
}
function RuleForm({existing,registry,scopes,inventory,busy,submit}:Props&{existing?:Rule}){
  const [draft,setDraft]=useState<Rule>(()=>existing??{scope:"GLOBAL",target_id:null,workload:null,
    metric:"REQUESTS",window_seconds:86400,hard_limit:null,soft_limit:null,p0_reserved:0});
  const update=(patch:Partial<Rule>)=>setDraft(old=>({...old,...patch}));
  const targets=draft.scope==="PROVIDER"?registry.providers.map(p=>({id:p.provider_id,label:p.kind+" · "+p.provider_id})):
    draft.scope==="PROFILE"?registry.profiles.map(p=>({id:p.profile_id,label:p.model+" · "+p.profile_id})):
    draft.scope==="INSTANCE"?Array.from(new Map([
      [inventory.audit_instance_id,{id:inventory.audit_instance_id,label:inventory.audit_instance_id+" · audit instance"}] as const,
      ...scopes.map(s=>[s.instance_id,{id:s.instance_id,label:s.instance_id+" · "+s.mode}] as const)]).values()):[];
  return <form onSubmit={e=>{e.preventDefault();if(validRule(draft))submit({action:"UPSERT_RULE",rule:draft});}}>
    <fieldset disabled={busy}>
      <fieldset disabled={!!existing}><legend>Rule identity</legend>
        <label>Scope<select value={draft.scope} onChange={e=>{
          const scope=e.target.value as Scope;
          update({scope,target_id:null,workload:scope==="WORKLOAD"?"CONVERSATION":null});
        }}>{SCOPES.map(s=><option key={s}>{s}</option>)}</select></label>
        {draft.scope==="WORKLOAD"&&<label>Workload<select value={draft.workload??""}
          onChange={e=>update({workload:e.target.value as Workload})}>
          {WORKLOADS.map(w=><option key={w}>{w}</option>)}</select></label>}
        {["PROVIDER","PROFILE","INSTANCE"].includes(draft.scope)&&<label>Target<select required value={draft.target_id??""}
          onChange={e=>update({target_id:e.target.value||null})}>
          <option value="">Select target</option>
          {draft.target_id&&!targets.some(t=>t.id===draft.target_id)&&<option value={draft.target_id}>{draft.target_id} · not in current list</option>}
          {targets.map(t=><option key={t.id} value={t.id}>{t.label}</option>)}
        </select></label>}
        {draft.scope==="OPERATION"&&<label>Existing operation UUID<input required value={draft.target_id??""}
          maxLength={36} spellCheck={false} autoComplete="off" onChange={e=>update({target_id:e.target.value||null})}/></label>}
        <label>Metric<select value={draft.metric} onChange={e=>update({metric:e.target.value as Metric})}>
          <option>REQUESTS</option><option>TOKENS</option></select></label>
        <NumberInput label="Fixed UTC window (seconds)" min={60} max={2678400} value={draft.window_seconds}
          change={n=>update({window_seconds:n??NaN})}/>
      </fieldset>
      <NumberInput label="Hard limit (blank = none)" optional min={0} max={1e12} value={draft.hard_limit}
        change={hard_limit=>update({hard_limit})}/>
      <NumberInput label="Soft limit (blank = none)" optional min={0} max={1e12} value={draft.soft_limit}
        change={soft_limit=>update({soft_limit})}/>
      <NumberInput label="Reserved for P0 (same metric)" min={0} max={1e12} value={draft.p0_reserved}
        change={n=>update({p0_reserved:n??NaN})}/>
      <p className="muted">Zero hard limit denies applicable new requests. A blank limit is absent.
        P0 reserve is part of the hard limit, not extra capacity. Hard token rules require an operator-attested input bound
        for each applicable profile. Windows account by admission time, not completion time.</p>
      <button type="submit" disabled={!validRule(draft)}>Preview budget rule</button>
    </fieldset>
  </form>;
}
export function ProfileBudgetEditor(props:Props){
  const [selected,setSelected]=useState("");
  const ids=Array.from(new Set([...props.registry.profiles.map(p=>p.profile_id),...props.inventory.spec.profiles.map(p=>p.profile_id)]));
  const existing=props.inventory.spec.profiles.find(p=>p.profile_id===selected);
  const model=props.registry.profiles.find(p=>p.profile_id===selected);
  return <div className="panel"><h2>Profile reservation settings</h2>
    <label>Model profile<select disabled={props.busy} value={selected} onChange={e=>setSelected(e.target.value)}>
      <option value="">Select profile</option>{ids.map(id=><option key={id} value={id}>
        {props.registry.profiles.find(p=>p.profile_id===id)?.model??"Historical / removed"} · {id}</option>)}</select></label>
    {selected&&<ProfileForm key={selected} existing={existing} profileId={selected}
      capacity={model?.max_concurrent} busy={props.busy} submit={props.submit}/>}
    {existing&&<button className="secondary" disabled={props.busy}
      onClick={()=>props.submit({action:"REMOVE_PROFILE_BUDGET",profile_id:selected})}>Preview removal of profile settings</button>}
  </div>;
}
function ProfileForm({existing,profileId,capacity,busy,submit}:{
  existing?:ProfileBudget;profileId:string;capacity:number|undefined;busy:boolean;submit:(edit:Edit)=>void;
}){
  const [draft,setDraft]=useState<ProfileBudget>(()=>existing??{profile_id:profileId,p0_reserved_slots:0,input_token_bound:null});
  return <form onSubmit={e=>{e.preventDefault();if(validProfile(draft,capacity))submit({action:"UPSERT_PROFILE_BUDGET",profile:draft});}}>
    <fieldset disabled={busy||capacity===undefined}>
      <p>Configured profile concurrency: {capacity??"Unavailable"}.</p>
      <NumberInput label="Slots reserved for P0" min={0} max={capacity??128} value={draft.p0_reserved_slots}
        change={n=>setDraft(old=>({...old,p0_reserved_slots:n??NaN}))}/>
      <NumberInput label="Attested maximum input tokens (blank = no configured bound)" optional min={1} max={2147483647}
        value={draft.input_token_bound} change={input_token_bound=>setDraft(old=>({...old,input_token_bound}))}/>
      <p className="muted">This input bound is an operator assertion, not a tokenizer measurement.
        The existing owner uses it for hard-token admission. Non-P0 work cannot consume protected slots.
        Removing a bound may cause hard-token admission to deny requests.</p>
      <button type="submit" disabled={!validProfile(draft,capacity)}>Preview reservation settings</button>
    </fieldset>
  </form>;
}
