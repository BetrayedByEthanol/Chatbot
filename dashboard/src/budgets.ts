import type { Workload } from "./models";
export type Scope = "GLOBAL" | "PROVIDER" | "PROFILE" | "WORKLOAD" | "INSTANCE" | "OPERATION";
export type Metric = "REQUESTS" | "TOKENS";
export type RuleKey = {scope: Scope; target_id: string | null; workload: Workload | null;
  metric: Metric; window_seconds: number};
export type Rule = RuleKey & {hard_limit: number | null; soft_limit: number | null; p0_reserved: number};
export type ProfileBudget = {profile_id: string; p0_reserved_slots: number; input_token_bound: number | null};
export type Inventory = {user_id: string; audit_instance_id: string; revision: string; registry_revision: string;
  spec: {rules: Rule[]; profiles: ProfileBudget[]}};
export type Edit = {action:"UPSERT_RULE"; rule:Rule} | {action:"REMOVE_RULE"; identity:RuleKey} |
  {action:"UPSERT_PROFILE_BUDGET"; profile:ProfileBudget} | {action:"REMOVE_PROFILE_BUDGET"; profile_id:string};
export type Plan = {expected_revision:string; expected_registry_revision:string; edit:Edit;
  request_id:string; approval_sha256:string};
export type Preview = {plan:Plan; preview_binding:string};
export type Receipt = {request_id:string; owner_event_id:string; owner_revision:number; replayed:boolean};
export type Totals = {requests:string; tokens:string; unknown:string; non_p0_requests:string;
  non_p0_tokens:string; non_p0_unknown:string; active_requests:string; stopped_requests:string;
  input_tokens_reported:string|null; output_tokens_reported:string|null; active_input_reserved:string|null;
  active_output_reserved:string|null; incomplete_reported_requests:string};
export type Window = {rule:Rule; window_start:string; window_end:string; totals:Totals;
  hard_remaining:string|null; non_p0_remaining:string|null; soft_exceeded:boolean|null; accounted_unknown:boolean};
export type Windows = {audit_instance_id:string; revision:string; registry_revision:string; as_of:string;
  records:Window[]; next_offset:number|null};
export type UsageGroup = {workload:string|null; data_class:string; source_kind:string; admitted_attempts:string;
  succeeded:string; failed:string; active:string; stopped:string;
  input_known_attempts:string; input_tokens_reported:string|null; output_known_attempts:string; output_tokens_reported:string|null;
  cache_known_attempts:string; cached_input_tokens_reported:string|null; reasoning_known_attempts:string; reasoning_output_tokens_reported:string|null;
  configured_input_reserved:string|null; configured_input_samples:string; estimated_input_reserved:string|null; estimated_input_samples:string;
  unclassified_input_reserved:string|null; unclassified_input_samples:string; output_tokens_reserved:string|null; output_reserved_samples:string;
  latency_samples:string; latency_min_ms:string|null; latency_max_ms:string|null; latency_mean_ms:string|null};
export type ActiveProfile = {profile_id:string; configured_limit:number|null; configured_p0_reserved_slots:number|null;
  active_requests:string; active_non_p0:string; available_slots:string|null; non_p0_available_slots:string|null};
export type Dispatch = {dispatch_id:string; instance_id:string; registry_revision:string|null; budget_policy_revision:string|null;
  profile_id:string|null; provider_id:string|null; workload:string|null; data_class:string; source_kind:string;
  priority_class:string|null; status:string; reason:string; created_at:string; finished_at:string|null; input_bound_kind:string|null;
  input_tokens_reserved:string|null; output_tokens_reserved:string|null; input_tokens_reported:string|null;
  output_tokens_reported:string|null; cached_input_tokens_reported:string|null; reasoning_output_tokens_reported:string|null;
  invocation_duration_ms:string|null; soft_limit_findings:string};
export type Usage = {audit_instance_id:string; revision:string; registry_revision:string; as_of:string;
  groups:UsageGroup[]; groups_truncated:boolean; active_profiles:ActiveProfile[]; active_profiles_truncated:boolean;
  dispatches:Dispatch[]; dispatches_truncated:boolean; monetary_cost:null; currency:null; rate_revision:null};

export const ruleIdentity = (r: Rule): RuleKey => ({scope:r.scope,target_id:r.target_id,workload:r.workload,
  metric:r.metric,window_seconds:r.window_seconds});
export const ruleId = (r: RuleKey): string => JSON.stringify([r.scope,r.target_id,r.workload,r.metric,r.window_seconds]);
export const boundedInt = (n: number, min: number, max: number) => Number.isSafeInteger(n) && n>=min && n<=max;
export function validRule(r:Rule):boolean {
  const validTarget = r.scope==="GLOBAL" ? r.target_id===null&&r.workload===null :
    r.scope==="WORKLOAD" ? r.target_id===null&&r.workload!==null :
    r.target_id!==null&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(r.target_id)&&r.workload===null;
  const limit=(v:number|null)=>v===null||boundedInt(v,0,1e12);
  return validTarget&&boundedInt(r.window_seconds,60,2678400)&&limit(r.hard_limit)&&limit(r.soft_limit)&&
    (r.hard_limit!==null||r.soft_limit!==null)&&
    (r.hard_limit===null||r.soft_limit===null||r.soft_limit<=r.hard_limit)&&
    boundedInt(r.p0_reserved,0,1e12)&&(r.p0_reserved===0||r.hard_limit!==null&&r.p0_reserved<=r.hard_limit);
}
export function validProfile(p:ProfileBudget, capacity:number|undefined):boolean {
  return capacity!==undefined&&boundedInt(p.p0_reserved_slots,0,capacity)&&
    (p.input_token_bound===null||boundedInt(p.input_token_bound,1,2147483647));
}
export function count(value:string|null):string {
  // Decimal-string integers are exact, including above JS safe integer range.
  if(value===null)return "Unknown";
  return /^[0-9]+$/.test(value)?BigInt(value).toLocaleString(): "Unknown";
}
export const missingSamples = (total:string,known:string):string =>
  count((BigInt(total)-BigInt(known)).toString());
