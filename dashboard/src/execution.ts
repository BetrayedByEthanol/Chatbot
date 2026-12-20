// ADM-4A: decimal strings preserve PostgreSQL bigint and accounting precision.
export type Cursor={at:string;id:string};
export type OperationStatus="QUEUED"|"RUNNING"|"RETRY_WAIT"|"CANCEL_REQUESTED"|"CANCELLED"|"SUSPEND_REQUESTED"|"SUSPENDED"|"COMPLETED"|"FAILED"|"BLOCKED"|"OUTCOME_UNKNOWN";
export type Priority="P0"|"P1"|"P2";
export type Operation={operation_id:string;task_id:string|null;status:OperationStatus;version:string;
  origin:string;execution_policy:string;priority_class:Priority;selection_generation:string;background_epoch:string|null;
  claim_generation:string;attempt_count:number;max_attempts:number;eligible_at:string;deadline:string|null;
  claimed_at:string|null;lease_until:string|null;effect_class:string;effect_status:string;
  has_checkpoint:boolean;has_result:boolean;has_error:boolean;created_at:string;updated_at:string};
export type Task={task_id:string;goal_id:string;status:string;version:string;executor:string;suspended:boolean;
  exclusive_only:boolean;preferred_over_task_id:string|null;run_after_task_id:string|null;deadline:string|null;updated_at:string};
export type QueuePage={instance_id:string;observed_at:string;kind:"OPERATIONS"|"TASKS";history:boolean;
  operations:Operation[];tasks:Task[];next_before:Cursor|null;truncated:boolean};
export type Dependency={depends_on_id:string;status:OperationStatus;version:string};
export type Reservation={resource_key:string;requested_units:number|null;reserved_units:number|null;claim_generation:string|null;
  capacity_units:number;p0_reserved_units:number};
export type OperationEvent={event_id:string;event_type:string;stream_sequence:string;recorded_at:string;
  claim_generation:string|null;attempt_count:string|null;outbox_id:string|null;dispatched_at:string|null;failure_category?:string|null};
export type Diagnostic={record_id:string;trace_id:string;recorded_at:string;code:string;domain:string;outcome:string;reason:string;
  duration_ms:string|null;attempt:number|null};
export type Checkpoint={claim_generation:string;task_id:string;run_id:string;task_version:string;run_version:string;
  step_version:string;selection_generation:string;background_epoch:string|null;boundary:string;created_at:string};
export type Authorization={run_id:string;task_id:string;state:string;selection_generation:string;approved_background_epoch:string|null;
  authorization_event_id:string;result_event_id:string|null;created_at:string};
import type { DispatchAttribution } from "./turns";
export type DispatchObservation={dispatch_id:string;status:string;reason:string;created_at:string;finished_at:string|null;
  invocation_duration_ms:string|null;claim_generation:string|null;attribution:DispatchAttribution};
export type OperationDetail={instance_id:string;observed_at:string;operation:Operation;failure_category?:string|null;dependencies:Dependency[];
  dependencies_truncated:boolean;resources:Reservation[];resources_truncated:boolean;events:OperationEvent[];
  events_truncated:boolean;diagnostics:Diagnostic[];diagnostics_truncated:boolean;checkpoints:Checkpoint[];
  checkpoints_truncated:boolean;authorization:Authorization|null;model_dispatches:DispatchObservation[];model_dispatches_truncated:boolean};

export type Selection={mode:"FOREGROUND"|"BACKGROUND"|"INACTIVE";generation:string|null;background_epoch:string|null;presence_revision:string|null};
export type Transition={event_id:string;event_type:string;recorded_at:string;mode:Selection["mode"]|null;
  previous_mode:"FOREGROUND"|"BACKGROUND"|null;generation:string|null;background_epoch:string|null;presence_revision:string|null;reason:string|null};
export type Epoch={background_epoch:string;selection_generation:string;presence_revision:string;status:string;preparation_stage:string;
  preparation_updated_at:string;captured_conversation_count:number;alignment_scanned_count:string;created_at:string;
  superseded_at:string|null;certified_at:string|null;checked_tasks:string|null;eligible_tasks:string|null;blocked_tasks:string|null;
  review_tasks:string|null;ready_at:string|null;selected_epoch_matches:boolean};
export type Pool={resource_key:string;capacity_units:number;p0_reserved_units:number;instance_reserved_units:string;instance_non_p0_reserved_units:string};
export type Overview={instance_id:string;observed_at:string;selection:Selection;transitions:Transition[];
  transitions_truncated:boolean;epochs:Epoch[];epochs_truncated:boolean;pools:Pool[];pools_truncated:boolean};
export type AlignmentCheck={task_id:string;task_version:string;goal_id:string;procedure_run_id:string|null;
  procedure_run_version:string|null;decision:string;reason:string;priority_rank:number;verified_at:string;
  observed_task_version:string|null;observed_run_version:string|null;task_version_matches:boolean|null;
  run_version_matches:boolean|null;recorded_goal_versions_match:boolean;dependency_pins_recorded:boolean};
export type Alignment={instance_id:string;observed_at:string;background_epoch:string;checks:AlignmentCheck[];
  next_after_task:string|null;truncated:boolean;critical:{conversation_id:string;source_turn_id:string;source_sequence:string;
  domain:string;status:string;decided_at:string|null;created_at:string}[];critical_truncated:boolean;
  conversations:{conversation_id:string;target_sequence:string;summary_watermark:string;cognitive_watermark:string;
  critical_committed_watermark:string;critical_scan_sequence:string}[];conversations_truncated:boolean;
  stages:{event_id:string;stream_sequence:string;recorded_at:string;previous_stage:string|null;stage:string|null;reason:string|null}[];
  stages_truncated:boolean;execution_authorized:false};
export type BudgetRule={scope:string;target_id:string|null;workload:string|null;metric:"REQUESTS"|"TOKENS";
  window_seconds:number;hard_limit:number|null;soft_limit:number|null;p0_reserved:number};
export type BudgetWindow={rule:BudgetRule;window_start:string;window_end:string;scope_complete:boolean;accounted_unknown:boolean;
  totals:Record<string,string|null>;hard_remaining:string|null;non_p0_remaining:string|null;soft_exceeded:boolean|null};
export type DispatchUsage={dispatch_id:string;source_kind:string;source_id:string;workload:string|null;
  profile_id:string|null;priority_class:string|null;status:string;reason:string;created_at:string;finished_at:string|null;
  budget_policy_revision:string|null;input_bound_kind:string|null;input_tokens_reserved:string|null;output_tokens_reserved:string|null;
  input_tokens_reported:string|null;output_tokens_reported:string|null;invocation_duration_ms:string|null;soft_limit_findings:number};
export type Budgets={instance_id:string;observed_at:string;budget_revision:string;windows:BudgetWindow[];
  next_offset:number|null;revision_changed:boolean;dispatches:DispatchUsage[];dispatches_truncated:boolean};

export function lifecycleLabel(epoch:Epoch):string{
  if(!epoch.selected_epoch_matches||epoch.status!=="PENDING")return "Historical or non-current epoch";
  if(epoch.preparation_stage==="BLOCKED")return "Recorded preparation blocked";
  if(epoch.preparation_stage==="READY"&&epoch.ready_at!==null&&epoch.certified_at!==null)
    return "Recorded readiness barrier and certificate present; admission not established";
  return "Readiness not established by recorded barrier and certificate";
}
export function budgetRemaining(w:BudgetWindow,nonP0=false):string{
  if(!w.scope_complete)return "WITHHELD_SHARED_SCOPE";
  if(w.accounted_unknown)return "UNKNOWN_ACCOUNTING";
  if(w.rule.hard_limit===null)return "NO_HARD_LIMIT";
  return (nonP0?w.non_p0_remaining:w.hard_remaining)??"NOT_RECORDED";
}
export function reservationLabel(r:Reservation):string{
  if(r.reserved_units===null)return "No retained reservation";
  return r.reserved_units+" reserved units · claim "+(r.claim_generation??"NOT_RECORDED");
}
export function queueState(op:Operation):string{
  if(op.status==="OUTCOME_UNKNOWN")return "External outcome unknown; may retain resources";
  if(op.status==="CANCEL_REQUESTED"||op.status==="SUSPEND_REQUESTED")return "Requested, not confirmed stopped";
  if(op.status==="RUNNING")return "Stored claim state; worker liveness not established";
  if(op.status==="QUEUED"||op.status==="RETRY_WAIT")return "Waiting; actual claim eligibility not established";
  return "Stored owner state";
}


// Visualize only complete, known accounting against a positive hard limit.
// Shared-scope or incomplete totals never imply free capacity.
export function budgetPercent(w:BudgetWindow):number|null{
  const limit=w.rule.hard_limit;
  if(!w.scope_complete||w.accounted_unknown||limit===null||limit<=0)return null;
  const raw=w.totals[w.rule.metric==="TOKENS"?"tokens":"requests"];
  if(raw==null||!/^\d+$/.test(raw))return null;
  const used=BigInt(raw),cap=BigInt(limit);
  return Number((used>cap?cap:used)*10000n/cap)/100;
}
