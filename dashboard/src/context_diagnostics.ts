// Explicit metadata projections; no reconstructed prompts or token attribution.
export type Processing = {
  record_id:string; trace_id:string; response_id:string|null; recorded_at:string;
  code:string; category:string|null; decision:string|null; reason:string;
  source_type:"USER_MEMORY"|"EPISODE"|null; source_id:string|null; rank:number|null;
  score_millionths:number|null; chars:number|null; budget_chars:number|null;
  message_count:number|null; attempt:number|null;
};
export type Allocation = {version:1;unit:"characters";basis:"OWNER_COMPONENTS"|"MESSAGE_ROLES";
  message_count:number;message_chars:number;schema_chars:number;
  categories:Record<string,number>;category_limits_chars:Record<string,number>};
export type RouteCandidate = {profile_id:string;provider_id:string;reason:string;optional_enrichment:string|null};
export type Dispatch = {
  dispatch_id:string;source_kind:"TURN"|"OPERATION";source_id:string;registry_revision:string|null;
  budget_policy_revision:string|null;profile_id:string|null;provider_id:string|null;workload:string|null;
  capability:string;data_class:string;routing_mode:string|null;decisions:RouteCandidate[];
  status:"ACTIVE"|"REJECTED"|"SUCCEEDED"|"FAILED"|"STOPPED";reason:string;created_at:string;
  finished_at:string|null;owner_committed_at:string|null;owner_result_id:string|null;exact_response_link:boolean;
  context_chars:number;output_tokens:number|null;allocation:Allocation|null;input_bound_kind:"CONFIGURED"|"ESTIMATED"|null;
  input_tokens_reserved:string|null;output_tokens_reserved:string|null;input_tokens_reported:string|null;
  output_tokens_reported:string|null;cached_input_tokens_reported:string|null;reasoning_output_tokens_reported:string|null;
  invocation_duration_ms:string|null;soft_limit_findings:number;
};
export type Evidence = {kind:string;source_id:string;source_type:"USER_MEMORY"|"EPISODE"|null;
  response_id:string|null;source_turn_id:string|null;context_turn_id:string|null;delivery_turn_id:string|null;operation_id:string|null;
  recorded_at:string;relation:"COMMITTED_CONTEXT"|"RESPONSE_LINEAGE"|"ACKNOWLEDGED_FOLLOWUP"|"ASSOCIATED_ONLY";
  trace_id:string|null;attempt:number|null};
export type ContextView = {instance_id:string;turn_id:string;response_id:string|null;observed_at:string;
  context_revision:string|null;historical_revision:string|null;response_lineage_current:boolean|null;
  raw_source_turn_ids:string[];components:Processing[];components_truncated:boolean;retrieval:Processing[];
  retrieval_truncated:boolean;dispatches:Dispatch[];dispatches_truncated:boolean;
  recall:{response_id:string;route:string;outcome:string;observed_at:string;
    refs:{kind:string;id:string;version:string|null}[];withheld_refs:number}|null;
  evidence:Evidence[];evidence_truncated:boolean};
export type CandidateContent = {instance_id:string;turn_id:string;record_id:string;source_id:string;
  source_type:"USER_MEMORY"|"EPISODE";observed_at:string;content:string|null;truncated:boolean;
  current_version:string|null;evidence_revision:string};

export function retrievalStage(row:Processing):string {
  if(row.response_id!==null)return "Committed context link";
  if(row.code==="RETRIEVAL_STAGE")return "Retrieval gate";
  if(row.rank!==null)return "Ranked candidate";
  return "Formatting outcome";
}
export function score(value:number|null):string {
  return value===null?"NOT_RECORDED":(value/1_000_000).toFixed(6);
}
export function dispatchLabel(d:Dispatch):string {
  if(d.status==="REJECTED")return "Rejected before invocation";
  if(d.exact_response_link)return "Exact committed response link";
  if(d.status==="ACTIVE")return "Admitted; invocation completion not recorded";
  return "Recorded dispatch outcome; response link not proven";
}
export function evidenceLabel(e:Evidence):string {
  switch(e.relation){
    case "COMMITTED_CONTEXT":return "Supplied in committed model-response context; influence on wording not proven";
    case "RESPONSE_LINEAGE":return "Exact committed owner lineage; influence on wording not proven";
    case "ACKNOWLEDGED_FOLLOWUP":return "Separate tool follow-up delivery; not primary response incorporation";
    case "ASSOCIATED_ONLY":return "Completed associated work; incorporation NOT_RECORDED";
  }
}
