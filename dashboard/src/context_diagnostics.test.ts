import assert from "node:assert/strict";
import test from "node:test";
import { retrievalStage, score, dispatchLabel, evidenceLabel } from "./context_diagnostics.ts";
import type { Processing, Dispatch, Evidence } from "./context_diagnostics.ts";

const candidate:Processing={record_id:"record",trace_id:"trace",response_id:null,recorded_at:"2026-01-01T00:00:00Z",
  code:"RETRIEVAL_CANDIDATE",category:"TOPIC_RECALL",decision:"SELECTED",reason:"COMPLETED",
  source_type:"EPISODE",source_id:"episode",rank:1,score_millionths:1830000,chars:40,budget_chars:500,
  message_count:null,attempt:1};

test("actual rank, formatting and committed context stay separate",()=>{
  assert.equal(retrievalStage(candidate),"Ranked candidate");
  assert.equal(score(candidate.score_millionths),"1.830000");
  assert.equal(score(null),"NOT_RECORDED");
  assert.equal(score(0),"0.000000");
  assert.equal(retrievalStage({...candidate,rank:null,decision:"FORMATTING_EXCLUDED"}),"Formatting outcome");
  assert.equal(retrievalStage({...candidate,rank:null,response_id:"response",decision:"INCLUDED"}),"Committed context link");
  assert.equal(retrievalStage({...candidate,code:"RETRIEVAL_STAGE",rank:null,source_id:null}),"Retrieval gate");
});

const dispatch:Dispatch={dispatch_id:"dispatch",source_kind:"TURN",source_id:"turn",registry_revision:"1",
  budget_policy_revision:"1",profile_id:"profile",provider_id:"provider",workload:"CONVERSATION",
  capability:"TEXT",data_class:"PRIVATE",routing_mode:"FIXED",decisions:[],status:"ACTIVE",reason:"ADMITTED",
  created_at:candidate.recorded_at,finished_at:null,owner_committed_at:null,owner_result_id:null,
  exact_response_link:false,context_chars:500,output_tokens:100,allocation:null,input_bound_kind:null,
  input_tokens_reserved:null,output_tokens_reserved:null,input_tokens_reported:null,output_tokens_reported:null,
  cached_input_tokens_reported:null,reasoning_output_tokens_reported:null,invocation_duration_ms:null,soft_limit_findings:0};
test("candidate identity and successful dispatch do not establish response linkage",()=>{
  assert.equal(dispatchLabel(dispatch),"Admitted; invocation completion not recorded");
  assert.equal(dispatchLabel({...dispatch,status:"REJECTED",reason:"BUDGET"}),"Rejected before invocation");
  assert.match(dispatchLabel({...dispatch,status:"SUCCEEDED"}),/not proven/);
  assert.equal(dispatchLabel({...dispatch,status:"SUCCEEDED",owner_result_id:"response",exact_response_link:true}),
    "Exact committed response link");
});
const evidence:Evidence={kind:"TOPIC_CONTEXT",source_id:"episode",source_type:"EPISODE",response_id:"response",
  source_turn_id:"earlier",context_turn_id:null,delivery_turn_id:null,operation_id:"job",recorded_at:candidate.recorded_at,
  relation:"COMMITTED_CONTEXT",trace_id:"trace",attempt:1};
test("late evidence labels do not invent causal use",()=>{
  assert.match(evidenceLabel(evidence),/influence on wording not proven/);
  assert.match(evidenceLabel({...evidence,relation:"RESPONSE_LINEAGE"}),/owner lineage/);
  assert.match(evidenceLabel({...evidence,relation:"ACKNOWLEDGED_FOLLOWUP"}),/not primary response incorporation/);
  assert.match(evidenceLabel({...evidence,relation:"ASSOCIATED_ONLY"}),/incorporation NOT_RECORDED/);
});
