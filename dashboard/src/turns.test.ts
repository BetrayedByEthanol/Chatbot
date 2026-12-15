import assert from "node:assert/strict";
import test from "node:test";
import { duration, metadata, stageLabel, dependencyLabel, isPreflight, isGatewayChoice, isToolAwait } from "./turns.ts";
import type { Entry, Dependency } from "./turns.ts";

const base:Entry={source:"DIAGNOSTIC",stage:"DECISION",at:"2026-01-01T00:00:00Z",
  ref_id:"record",association:"TURN",trace_id:"trace",turn_id:"turn",response_id:null,
  operation_id:null,event_id:null,dispatch_id:null,correlation_id:null,causation_id:null,
  domain:"CONVERSATION",outcome:"SUCCESS",reason:"COMPLETED",route:"MODEL",category:null,
  decision:null,duration_ms:null,attempt:null};

test("distinguish observed rule choice from selected dispatch and enrichment",()=>{
  const preflight:Entry={...base,decision:"SELECTED",duration_ms:"0"};
  const method:Entry={...base,decision:"SELECTED",category:"INTENT",attempt:1};
  assert.equal(isPreflight(preflight),true);
  assert.equal(isPreflight(base),false);
  assert.equal(isGatewayChoice(method),true);
  assert.equal(isPreflight(method),false);
  assert.equal(stageLabel(base),"Response dispatch path: MODEL");
  assert.equal(stageLabel(preflight),"Rule preflight selected MODEL");
  assert.equal(stageLabel(method),"Selected gateway method: Interpreted response");
});
test("deferred wait is explicit, never inferred from missing outcome",()=>{
  const wait:Entry={...base,domain:"TOOL",route:"TEXT_ANALYSIS",category:"CAPABILITY",
    decision:"SELECTED",duration_ms:"8",outcome:"DEFERRED"};
  assert.equal(isToolAwait(wait),true);
  assert.equal(stageLabel(wait),"Wait ended without available outcome");
  assert.equal(stageLabel({...wait,outcome:"SUCCESS"}),"Tool outcome available within wait");
  assert.equal(dependencyLabel(null),"NOT_RECORDED");
  const dependency:Dependency={tool_call_id:"tool",operation_id:"op",admission_state:"QUEUED",
    initial_reply_mode:null,committed_reply_mode:"DEFERRED",followup_state:"PENDING",created_at:base.at,
    operation_status:"QUEUED",execution_policy:"FOREGROUND_ASYNC",eligible_at:null,claimed_at:null,
    operation_created_at:base.at,operation_updated_at:base.at,attempt_count:0,claim_generation:"0"};
  assert.match(dependencyLabel(dependency),/Acceptance-sufficient/);
  assert.match(dependencyLabel({...dependency,committed_reply_mode:"DIRECT"}),/outcome used/);
  assert.match(dependencyLabel({...dependency,committed_reply_mode:null}),/^NOT_RECORDED/);
});
test("zero and exact durations remain distinct from missing observations",()=>{
  assert.equal(duration(null),"NOT_MEASURED");
  assert.equal(duration(0),"0 ms");
  assert.equal(duration("9007199254740993"),"9007199254740993 ms");
  assert.equal(metadata(null),"NOT_RECORDED");
});
