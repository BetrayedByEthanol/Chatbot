import { parseFrame } from "./stream.ts";
import type { Frame, DiagnosticRow } from "./stream.ts";

export const levels=["TRACE","DEBUG","INFO","WARNING","ERROR"] as const;
export type Level=typeof levels[number];
export const domains=["APPLICATION","CONVERSATION","MEMORY","COGNITION","EMOTION","RELATIONSHIP","GOAL",
  "PROCEDURE","EXECUTION","MODEL","TOOL","RUNTIME","COMMUNICATION"] as const;
export type Domain=typeof domains[number];
const severity:Record<Level,number>={TRACE:5,DEBUG:10,INFO:20,WARNING:30,ERROR:40};
export type LogQuery={after:string;minimum_level:Level;domain:Domain|null;trace_id:string|null;
  turn_id:string|null;operation_id:string|null;since:string|null};
export const initialQuery=():LogQuery=>({after:"0",minimum_level:"TRACE",domain:null,trace_id:null,turn_id:null,operation_id:null,since:null});
export type LogPage=Frame&{filtered:number;query:LogQuery};
export type Export={format:"persona-diagnostic-metadata.v1";metadata_only:true;private_content_included:false;
  access_audit:"READ_METADATA";page:LogPage};
export type Cursor={at:string;id:string};
export type FailureObservation={record_id:string;trace_id:string;recorded_at:string;code:string;outcome:string;reason:string};
export type OperationFailure={operation_id:string;task_id:string|null;status:"FAILED"|"OUTCOME_UNKNOWN";
  effect_class:string;effect_status:string;attempt_count:number;max_attempts:number;created_at:string;updated_at:string;
  claim_generation:string;error_reference_present:boolean;failure_category?:string|null;last_failure_observation:FailureObservation|null};
export type ModelFailure={dispatch_id:string;source_kind:string;source_id:string;profile_id:string|null;
  status:"FAILED"|"REJECTED"|"STOPPED";reason:string;created_at:string;finished_at:string|null;invocation_duration_ms:string|null};
export type FailureQuery={operation_before:Cursor|null;model_before:Cursor|null};
export type Failures={instance_id:string;observed_at:string;operations:OperationFailure[];operation_next_before:Cursor|null;
  model_dispatches:ModelFailure[];model_next_before:Cursor|null};
export type LevelChange={expected_epoch:string;expected_revision:string;level:Level};
export type Audit={sequence:string;recorded_at:string;previous_level:Level|null;requested_level:Level;effective_level:Level|null;
  revision:string;outcome:string;authority:"SAME_UID_OPERATOR"};
export type LevelSnapshot={epoch:string;revision:string;effective_level:Level|null;application_control:"SUPPORTED"|"UNSUPPORTED"|"DRAINING";
  workers:{role:string;configured:boolean;live_adjustment:"UNSUPPORTED";effective_level:null}[];
  audit:Audit[];audit_truncated:boolean;audit_persistence:"RUNTIME_LIFETIME";raw_content_enabled:false};
export type LevelResult={outcome:"APPLIED"|"NO_CHANGE"|"STALE"|"BLOCKED"|"UNSUPPORTED"|"BUSY"|"UNKNOWN"|"UNAVAILABLE";
  snapshot:LevelSnapshot|null};

function exactRow(row:DiagnosticRow):DiagnosticRow{
  return {collection_sequence:row.collection_sequence,record_id:row.record_id,trace_id:row.trace_id,recorded_at:row.recorded_at,
    severity:row.severity,domain:row.domain,code:row.code,outcome:row.outcome,reason:row.reason,turn_id:row.turn_id,
    operation_id:row.operation_id,duration_ms:row.duration_ms};
}
export function logPage(value:LogPage,instance:string,query:LogQuery):LogPage{
  if(typeof value.filtered!=="number")throw new Error("missing filtered count");
  const f=parseFrame(value,instance,query.after,value.filtered);
  const expected=value.query;
  if(!expected||expected.after!==query.after||expected.minimum_level!==query.minimum_level||
      expected.domain!==query.domain||expected.trace_id!==query.trace_id||expected.turn_id!==query.turn_id||
      expected.operation_id!==query.operation_id||(expected.since===null)!==(query.since===null)||
      (query.since!==null&&Date.parse(expected.since!)!==Date.parse(query.since)))
    throw new Error("filter mismatch");
  for(const r of f.records){
    if(r.severity<severity[query.minimum_level]||(query.domain!==null&&r.domain!==query.domain)||
      (query.trace_id!==null&&r.trace_id!==query.trace_id)||(query.turn_id!==null&&r.turn_id!==query.turn_id)||
      (query.operation_id!==null&&r.operation_id!==query.operation_id)||
      (query.since!==null&&!(Date.parse(r.recorded_at)>=Date.parse(query.since))))
      throw new Error("record filter mismatch");
  }
  return {type:f.type,instance_id:f.instance_id,records:f.records.map(exactRow),next_after:f.next_after,
    high_watermark:f.high_watermark,has_more:f.has_more,unavailable_collected:f.unavailable_collected,
    filtered:value.filtered,query:{after:query.after,minimum_level:query.minimum_level,domain:query.domain,
      trace_id:query.trace_id,turn_id:query.turn_id,operation_id:query.operation_id,since:query.since}};
}
export function metadataExport(value:Export,instance:string,query:LogQuery):Export{
  if(value.format!=="persona-diagnostic-metadata.v1"||value.metadata_only!==true||
     value.private_content_included!==false||value.access_audit!=="READ_METADATA")throw new Error("invalid export");
  return {format:value.format,metadata_only:true,private_content_included:false,access_audit:value.access_audit,
    page:logPage(value.page,instance,query)};
}
export function currentLevelChange(snapshot:LevelSnapshot|null,change:LevelChange):boolean{
  return !!snapshot&&snapshot.application_control==="SUPPORTED"&&snapshot.raw_content_enabled===false&&
    snapshot.epoch===change.expected_epoch&&snapshot.revision===change.expected_revision&&levels.includes(change.level);
}
export function failureLabel(status:OperationFailure["status"]):string{
  return status==="OUTCOME_UNKNOWN"?"External outcome unknown — quarantined; no retry":"Owner records FAILED";
}
