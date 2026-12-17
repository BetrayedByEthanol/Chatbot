// ADM-3A: metadata-only owner observations. Never infer stages from missing rows.
export type Cursor = {at:string;id:string};
export type TurnRow = {turn_id:string;conversation_id:string;sequence:string;status:string;
  selection_generation:string;created_at:string;updated_at:string};
export type TurnPage = {instance_id:string;records:TurnRow[];next_before:Cursor|null;truncated:boolean};
export type DispatchAttribution = {
  registry_revision:string|null;profile_id:string|null;provider_id:string|null;
  workload:string|null;routing_mode:string|null;model:string|null;provider_kind:string|null;
  configured_timeout_seconds:number|null;configured_thinking:string|null;context_chars:number;
  requested_output_tokens:number|null;input_tokens_reported:string|null;output_tokens_reported:string|null;
};
export type Entry = {
  model_attribution?:DispatchAttribution|null;
  source:"OWNER_TIMESTAMP"|"EVENT"|"DIAGNOSTIC"|"DISPATCH"|"OPERATION"|"INTERPRETATION";
  stage:string;at:string;ref_id:string;association:"TURN"|"LINKED_OPERATION"|"OWNER_EVENT";
  trace_id:string|null;turn_id:string|null;response_id:string|null;operation_id:string|null;
  event_id:string|null;dispatch_id:string|null;correlation_id:string|null;causation_id:string|null;
  domain:string|null;outcome:string|null;reason:string|null;route:string|null;category:string|null;
  decision:string|null;duration_ms:string|null;attempt:number|null;
};
export type Activation = {record_id:string;trace_id:string;at:string;domain:string;code:string;
  category:string|null;decision:string|null;reason:string;outcome:string;attempt:number|null;duration_ms:string|null};
export type IntentSignal = {signal_id:string;intent_kind:string;confidence:number;epistemic_status:string;
  proposal_status:string;source_event_id:string;source_response_id:string|null;related_signal_id:string|null;created_at:string};
export type Dependency = {tool_call_id:string;operation_id:string|null;admission_state:string;
  initial_reply_mode:"DIRECT"|"DEFERRED"|null;committed_reply_mode:"DIRECT"|"DEFERRED"|null;
  followup_state:string;created_at:string;operation_status:string|null;execution_policy:string|null;
  eligible_at:string|null;claimed_at:string|null;operation_created_at:string|null;operation_updated_at:string|null;
  attempt_count:number|null;claim_generation:string|null};
export type CognitiveRange = {operation_id:string;start_sequence:string;end_sequence:string;created_at:string;committed_at:string|null};
export type Timeline = {instance_id:string;turn_id:string;conversation_id:string;sequence:string;turn_status:string;
  response_id:string|null;response_status:string|null;input_at:string;output_ready_ms:number|null;
  delivered_ms:number|null;followup_delivered_ms:number|null;first_token_ms:null;observation_at:string;
  entries:Entry[];diagnostics_truncated:boolean;activation:Activation[];activation_truncated:boolean;
  owner_event_limit_reached:boolean;dispatches_truncated:boolean;intent_signals:IntentSignal[];
  intent_signals_truncated:boolean;tool_dependency:Dependency|null;cognitive_ranges:CognitiveRange[];
  cognitive_ranges_truncated:boolean;general_depth_policy:"UNAVAILABLE";passive_policy:"UNAVAILABLE"};

export const UUID_PATTERN=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const duration = (value:string|number|null):string => value===null?"NOT_MEASURED":value+" ms";
export const metadata = (value:string|number|null):string => value===null?"NOT_RECORDED":String(value);

export function isPreflight(e:Entry):boolean {
  return e.source==="DIAGNOSTIC"&&e.domain==="CONVERSATION"&&e.stage==="DECISION"&&
    e.decision==="SELECTED"&&e.category===null&&e.route!==null&&e.duration_ms!==null;
}
export function isGatewayChoice(e:Entry):boolean {
  return e.source==="DIAGNOSTIC"&&e.domain==="CONVERSATION"&&e.stage==="DECISION"&&
    e.decision==="SELECTED"&&e.category!==null&&e.route!==null&&e.attempt!==null;
}
export function isToolAwait(e:Entry):boolean {
  return e.source==="DIAGNOSTIC"&&e.domain==="TOOL"&&e.stage==="DECISION"&&
    e.route==="TEXT_ANALYSIS"&&e.category==="CAPABILITY"&&e.decision==="SELECTED"&&e.duration_ms!==null;
}
export function stageLabel(e:Entry):string {
  if(isPreflight(e))return "Rule preflight selected "+e.route;
  if(isGatewayChoice(e)){
    const method=e.category==="INTENT"?"Interpreted response":
      e.category==="PROACTIVE"?"Proactive cognitive-goal suggestion":
      e.category==="GOAL_REFLECTION"?(e.route==="GOAL_DIALOGUE"?"Structured cognitive-goal draft":"Goal suggestion"):
      e.category==="OTHER_SYSTEM"?"Plain response method":e.category;
    return "Selected gateway method: "+method;
  }
  if(isToolAwait(e))return e.outcome==="SUCCESS"?"Tool outcome available within wait":
    e.outcome==="DEFERRED"?"Wait ended without available outcome":"Tool await outcome not recorded";
  if(e.source==="DIAGNOSTIC"&&e.domain==="TOOL"&&e.stage==="DECISION"&&
      e.route==="TEXT_ANALYSIS"&&e.decision==="AUTHORIZED")return "Tool scheduling returned";
  if(e.source==="DIAGNOSTIC"&&e.stage==="DECISION"&&e.route!==null&&e.decision===null)
    return "Response dispatch path: "+e.route;
  return e.stage;
}
export function dependencyLabel(d:Dependency|null):string {
  if(!d)return "NOT_RECORDED";
  return d.committed_reply_mode==="DIRECT"?"Recorded tool outcome used for initial reply":
    d.committed_reply_mode==="DEFERRED"?"Acceptance-sufficient initial reply; result not awaited to completion":
    "NOT_RECORDED — no committed direct/deferred reply";
}
