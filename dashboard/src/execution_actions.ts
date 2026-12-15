// Exact revision strings and explicit evidence labels for ADM-4B.
export type Action="CANCEL_TASK"|"CANCEL_OPERATION"|"RESUME_OPERATION";
export type Target={kind:"TASK"|"OPERATION";target_id:string;status:string;version:string;task_id:string|null;
  effect_class:string|null;effect_status:string|null;origin:string|null;execution_policy:string|null;
  attempt_count:number|null;max_attempts:number|null;deadline:string|null;has_checkpoint:boolean|null;has_result:boolean|null};
export type Change={action:Action;target_id:string;expected_version:string};
export type Preview={type:"operational_admin_preview";request_id:string;instance_id:string;change:Change;target:Target;
  approval_sha256:string;preview_binding:string;expires_at:string;expected_version_matches:boolean;
  execution_authorized:false;owner_validation:"PENDING_APPROVAL";semantics:string};
export type Receipt={type:"operational_admin_receipt";request_id:string;action:Action;target_id:string;
  result_version:string;result_status:string;current_version:string;current_status:string;event_id:string;
  approved_at:string;approval_source:"AUTHENTICATED_APPLICATION";replayed:boolean;execution_authorized:false;operation_stop_confirmed:boolean};
export type Pending={type:"operational_admin_receipt";request_id:string;status:"PENDING"|"EXPIRED";execution_authorized:false};
export type ReceiptRequest={request_id:string;change:Change;approval_sha256:string;preview_binding:string};
export const receiptRequest=(p:Preview):ReceiptRequest=>({request_id:p.request_id,change:p.change,
  approval_sha256:p.approval_sha256,preview_binding:p.preview_binding});

export function actionHint(target:Target,action:Action):string{
  if(action==="CANCEL_TASK")return "Task state only. Linked operations require separate cancellation.";
  if(action==="CANCEL_OPERATION"){
    if(target.effect_status==="DISPATCHED"||target.status==="OUTCOME_UNKNOWN")
      return "External effect may be unknown. Owner quarantine/reconciliation rules apply; no replay or physical stop implied.";
    return "A cancellation request is not a confirmed stop. The owner checks the exact version.";
  }
  return "Re-admission only for eligible suspended, undispatched generic work. Existing owner checks, version fences and attempt budget remain. No automatic retry.";
}
export function receiptLabel(r:Receipt):string{
  if(r.current_status==="OUTCOME_UNKNOWN")
    return "External outcome unknown; quarantine remains. No retry or reconciliation authorized here.";
  if(r.result_status==="OUTCOME_UNKNOWN")
    return "Historical unknown-outcome receipt; current owner state is "+r.current_status+". No renewed authority.";
  if(r.action==="CANCEL_TASK")return "Task cancellation recorded; linked operations are not automatically stopped.";
  if(r.action==="RESUME_OPERATION")return "Re-admission recorded; subsequent claim and execution are not authorized by this receipt.";
  if(r.operation_stop_confirmed)return "Owner currently records CANCELLED; not independent proof of physical stop.";
  return "Cancellation request recorded; stop not confirmed by the owner.";
}
export function previewMatches(p:Preview,instanceId:string,id:string,change:Change):boolean{
  return p.instance_id===instanceId&&p.request_id===id&&p.change.action===change.action&&
    p.change.target_id===change.target_id&&p.change.expected_version===change.expected_version&&
    p.target.target_id===change.target_id&&p.target.kind===(change.action==="CANCEL_TASK"?"TASK":"OPERATION")&&
    p.execution_authorized===false&&p.expected_version_matches===(p.target.version===change.expected_version);
}
export function canConfirm(p:Preview,now:number,uncertain:boolean):boolean{
  return !uncertain&&p.execution_authorized===false&&p.expected_version_matches&&
    p.target.version===p.change.expected_version&&Date.parse(p.expires_at)>now;
}
export function matchesReceipt(r:Receipt,p:ReceiptRequest):boolean{
  return r.request_id===p.request_id&&r.action===p.change.action&&r.target_id===p.change.target_id&&
    r.execution_authorized===false;
}
export type Monitor={instance_id:string;observed_at:string;
  selections:{operation_id:string;task_id:string|null;goal_id:string;background_epoch:string;event_id:string|null;recorded_at:string;
    selection:"TASK_ADMITTED"|"GOAL_STAGED";job_status:string|null;operation_status:string|null;plan_review_id:string|null}[];
  selections_truncated:boolean;
  alignment_rejections:{task_id:string;goal_id:string;background_epoch:string;decision:"BLOCKED"|"REVIEW";reason:string;verified_at:string}[];
  alignment_truncated:boolean;
  arbitration:{event_id:string;operation_id:string;displaced_operation_id:string;preference_event_id:string;
    kind:"TASK_PREFER_OVER"|"GOAL_RESOURCE_PREFERENCE";recorded_at:string}[];arbitration_truncated:boolean;
  recovery:{event_id:string;operation_id:string;event_type:string;stream_sequence:string;recorded_at:string;recorded_status:string|null}[];
  recovery_truncated:boolean;
  unresolved:{operation_id:string;status:string;effect_class:string;effect_status:string;claim_generation:string;
    attempt_count:number;max_attempts:number;eligible_at:string;lease_until:string|null;has_checkpoint:boolean;
    reserved_units:string;updated_at:string}[];unresolved_truncated:boolean;
  polls:{background_epoch:string;autonomous_polled_at:string|null;goal_autonomy_polled_at:string|null}[];polls_truncated:boolean};
