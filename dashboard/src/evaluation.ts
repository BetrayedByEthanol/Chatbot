export type Suite="dialogue"|"preference";
export type Mode="model-only"|"full"|"both";
export type Thinking="default"|"on"|"off";
export type State="IDLE"|"RUNNING"|"CANCEL_REQUESTED"|"COMPLETED"|"FAILED"|"CANCELLED"|"UNKNOWN";
export type CaseResult={
  case_id:string;model:string;mode:Exclude<Mode,"both">;evidence:"VERIFIED"|"MISSING"|"INVALID"|"NOT_RUN";
  contract_passed:boolean|null;behavioral_checks_passed:boolean|null;delivered:number|null;timed:number|null;
  median_ms:number|null;p95_ms:number|null;mean_words:number|null;review_status:string;
};
export type EvaluationView={
  enabled:boolean;run_id:string|null;state:State;
  request:{suite:Suite;models:string[];mode:Mode;thinking:Thinking}|null;
  cases:CaseResult[];reason:"NONE"|"INFRASTRUCTURE_OR_EVIDENCE_UNCONFIRMED";
};
export function parseModelIds(value:string):string[]|null {
  const parts=value.split(",").map(x=>x.trim());
  return parts.length>=1&&parts.length<=5&&new Set(parts).size===parts.length&&
    parts.every(x=>/^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}$/.test(x)&&!x.includes(".."))?parts:null;
}
export function canStart(state:State,models:string[],mode:Mode):boolean {
  return state!=="RUNNING"&&state!=="CANCEL_REQUESTED"&&!(models.length===1&&mode==="both");
}
export function statusLabel(state:State):string{
  return ({
    IDLE:"No run in this dashboard session",RUNNING:"Runner active (not a completion claim)",
    CANCEL_REQUESTED:"Cancellation requested",COMPLETED:"Runner completed; human quality review separate",
    FAILED:"Runner reported a failure",CANCELLED:"Cancellation observed",UNKNOWN:"Outcome unconfirmed",
  } satisfies Record<State,string>)[state];
}
export const metric=(n:number|null):string=>n===null?"—":String(n);
