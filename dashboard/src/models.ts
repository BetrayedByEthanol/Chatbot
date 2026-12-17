// ADM-2B: views of the existing registry contracts, not a second registry.
export const WORKLOADS = ["CONVERSATION", "SHORT_SUMMARY", "LONG_SUMMARY", "COGNITIVE_REFLECTION",
  "MEMORY_EXTRACTION", "INTENT_ANALYSIS", "EMOTION_ANALYSIS", "GOAL_EVALUATION", "STRATEGY_REVIEW",
  "PROCEDURE_ADVICE", "RESEARCH", "TOOL_SELECTION", "TOOL_DEVELOPMENT", "CODE_REVIEW", "EMBEDDINGS",
  "SEMANTIC_REVIEW"] as const;
export type Workload = typeof WORKLOADS[number];
export type Capability = "TEXT" | "STRUCTURED" | "EMBEDDINGS";
export type DataClass = "PRIVATE" | "SYNTHETIC";
export type Mode = "FIXED" | "FALLBACK" | "ADAPTIVE" | "DISABLED";
export type Kind = "OLLAMA" | "OPENAI";
export const LOCAL_ENDPOINTS = ["http://127.0.0.1:11434", "http://[::1]:11434"];
export const OPENAI_ENDPOINT = "https://api.openai.com/v1";
export type Provider = {provider_id: string; kind: Kind; endpoint: string;
  credential: {credential_id: string} | null; enabled: boolean; timeout_seconds: number};
export type Profile = {profile_id: string; provider_id: string; model: string; enabled: boolean;
  capabilities: Capability[]; allowed_workloads: Workload[]; allowed_data: DataClass[];
  max_context_chars: number; max_output_tokens: number; max_response_chars: number; max_concurrent: number;
  timeout_seconds?: number | null; thinking?: "on" | "off" | null};
export type Policy = {workload: Workload; mode: Mode; profile_ids: string[]};
export type Restriction = {instance_id: string; workload: Workload; profile_ids: string[]};
export type Spec = {providers: Provider[]; profiles: Profile[]; policies: Policy[];
  restrictions: Restriction[]; revoked_credentials: string[]};
export type InstalledCatalog = {endpoint:string; status:"AVAILABLE"|"UNAVAILABLE"|"INVALID_RESPONSE";
  models:{model:string;size_bytes:number|null}[];truncated:boolean};
export type RuntimeModelReport = {state:"RUNNING"|"DRAINING"|"UNAVAILABLE";
  settings:{routing:"legacy"|"registry";bindings:{role:string;workloads:Workload[];
    configured:boolean;model:string|null;timeout_seconds:number|null;thinking:"default"|"on"|"off"|null}[]}|null;
  worker_states:Record<string,string>};
export const LIVE_WORKLOADS = ["CONVERSATION","SHORT_SUMMARY","LONG_SUMMARY","COGNITIVE_REFLECTION","GOAL_EVALUATION"] as const;
export type Inventory = {user_id: string; audit_instance_id: string; revision: string; spec: Spec};
export type Scope = {instance_id: string; persona_id: string; version: string; mode: string};
export type Scopes = {records: Scope[]; truncated: boolean; audit_instance_id: string};
export type LocalAssignment = {action:"ASSIGN_LOCAL_MODEL";workload:Workload;provider_id:string;profile_id:string;
  endpoint:string;model:string;timeout_seconds:number;thinking:"on"|"off"|null;structured:boolean};
export type Edit = LocalAssignment | ({action: "UPSERT_PROVIDER"} & Omit<Provider, "credential">) |
  {action: "UPSERT_PROFILE"; profile: Profile} | {action: "UPSERT_POLICY"; policy: Policy} |
  {action: "UPSERT_RESTRICTION"; restriction: Restriction} |
  {action: "REMOVE_PROVIDER"; provider_id: string} | {action: "REMOVE_PROFILE"; profile_id: string} |
  {action: "REMOVE_POLICY"; workload: Workload} | {action: "REMOVE_RESTRICTION"; instance_id: string; workload: Workload};
export type Plan = {expected_revision: string; edit: Edit; request_id: string; new_credential_id: string | null;
  approval_sha256: string};
export type Preview = {plan: Plan; preview_binding: string};
export type Receipt = {request_id: string; owner_event_id: string; owner_revision: number; replayed: boolean};
export type RouteInput = {expected_revision: string; instance_id: string; workload: Workload;
  capability: Capability; data_class: DataClass; context_chars: number; output_tokens: number};
export type RoutePlan = {registry_revision: number; workload: Workload; mode: Mode | null; reason: string;
  candidates: {profile_id: string; provider_id: string; reason: string}[]};
export type ProbeInput = {expected_revision: string; instance_id: string; profile_id: string | null;
  workload: Workload | null; structured: boolean};
export type ProbePreview = {plan: ProbeInput & {request_id: string; reviewed_profile_ids: string[]; cloud_possible: boolean}; preview_binding: string};
export type ProbeResult = {probe_id: string; registry_revision: number; profile_id: string | null;
  workload: Workload | null; capability: Capability; outcome: string; reason: string; duration_ms: number | null};

export function orderedMove(ids: string[], id: string, delta: -1 | 1): string[] {
  const index = ids.indexOf(id);
  if (index < 0 || index + delta < 0 || index + delta >= ids.length) return ids;
  const copy = [...ids];
  [copy[index], copy[index + delta]] = [copy[index + delta], copy[index]];
  return copy;
}
export function providerEdit(provider: Provider): Edit {
  const {credential: _credential, ...fields} = provider;
  return {action: "UPSERT_PROVIDER", ...fields};
}
export function validPolicy(mode: Mode, ids: string[]): boolean {
  return new Set(ids).size === ids.length && ids.length <= 32 &&
    (mode === "DISABLED" ? ids.length === 0 : mode === "FIXED" ? ids.length === 1 : ids.length > 0);
}
export function validProfile(profile: Profile, provider: Provider | undefined): boolean {
  const bounded = (n: number, min: number, max: number) => Number.isInteger(n) && n >= min && n <= max;
  return !!provider && /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/.test(profile.model) &&
    profile.capabilities.length > 0 && profile.allowed_workloads.length > 0 && profile.allowed_data.length > 0 &&
    (!profile.capabilities.includes("STRUCTURED") || profile.capabilities.includes("TEXT")) &&
    (provider.kind !== "OPENAI" || (profile.allowed_data.length === 1 && profile.allowed_data[0] === "SYNTHETIC")) &&
    (profile.timeout_seconds == null || bounded(profile.timeout_seconds,1,300)) &&
    (profile.thinking == null || (provider.kind==="OLLAMA" && ["on","off"].includes(profile.thinking))) &&
    bounded(profile.max_context_chars, 512, 1000000) && bounded(profile.max_output_tokens, 1, 8192) &&
    bounded(profile.max_response_chars, 1, 12000) && bounded(profile.max_concurrent, 1, 128);
}

/** Fixed local private assignment candidates, not an admission decision. */
export function assignmentProfiles(spec:Spec,workload:Workload):Profile[] {
  return spec.profiles.filter(p=>p.enabled&&p.allowed_workloads.includes(workload)&&
    p.allowed_data.includes("PRIVATE")&&p.capabilities.includes("TEXT")&&
    (workload!=="COGNITIVE_REFLECTION"||p.capabilities.includes("STRUCTURED"))&&
    spec.providers.some(provider=>provider.provider_id===p.provider_id&&provider.enabled&&provider.kind==="OLLAMA"));
}
