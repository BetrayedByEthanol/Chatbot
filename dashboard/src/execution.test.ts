import assert from "node:assert/strict";
import test from "node:test";
import { budgetPercent, budgetRemaining, lifecycleLabel, queueState, reservationLabel } from "./execution.ts";
import type { BudgetWindow, Epoch, Operation } from "./execution.ts";

const window:BudgetWindow={
  rule:{scope:"INSTANCE",target_id:"instance",workload:null,metric:"TOKENS",window_seconds:60,
    hard_limit:1000,soft_limit:900,p0_reserved:100},
  window_start:"2026-01-01T00:00:00Z",window_end:"2026-01-01T00:01:00Z",
  scope_complete:true,accounted_unknown:false,totals:{tokens:"250"},
  hard_remaining:"750",non_p0_remaining:"650",soft_exceeded:false,
};
test("budget accounting does not infer shared or unknown headroom",()=>{
  assert.equal(budgetPercent(window),25);
  assert.equal(budgetRemaining(window),"750");
  assert.equal(budgetRemaining(window,true),"650");
  assert.equal(budgetPercent({...window,scope_complete:false}),null);
  assert.equal(budgetRemaining({...window,scope_complete:false}),"WITHHELD_SHARED_SCOPE");
  assert.equal(budgetPercent({...window,accounted_unknown:true}),null);
  assert.equal(budgetRemaining({...window,accounted_unknown:true}),"UNKNOWN_ACCOUNTING");
  assert.equal(budgetPercent({...window,totals:{tokens:"9007199254740993000"}}),100);
  assert.equal(budgetPercent({...window,totals:{tokens:"0"}}),0);
  assert.equal(budgetPercent({...window,totals:{tokens:null}}),null);
  assert.equal(budgetPercent({...window,rule:{...window.rule,hard_limit:0}}),null);
  assert.equal(budgetRemaining({...window,hard_remaining:"0"}),"0");
});
const epoch:Epoch={background_epoch:"1",selection_generation:"1",presence_revision:"1",status:"PENDING",
  preparation_stage:"READY",preparation_updated_at:window.window_start,captured_conversation_count:0,
  alignment_scanned_count:"0",created_at:window.window_start,superseded_at:null,
  certified_at:window.window_start,checked_tasks:"0",eligible_tasks:"0",blocked_tasks:"0",review_tasks:"0",
  ready_at:window.window_start,selected_epoch_matches:true};
test("readiness record is not execution permission",()=>{
  assert.match(lifecycleLabel(epoch),/admission not established/);
  assert.match(lifecycleLabel({...epoch,ready_at:null}),/Readiness not established/);
  assert.match(lifecycleLabel({...epoch,selected_epoch_matches:false}),/Historical/);
  assert.match(lifecycleLabel({...epoch,preparation_stage:"BLOCKED"}),/blocked/);
});
const operation:Operation={operation_id:"operation",task_id:null,status:"RUNNING",version:"1",origin:"USER",
  execution_policy:"FOREGROUND_ASYNC",priority_class:"P1",selection_generation:"1",background_epoch:null,
  claim_generation:"1",attempt_count:1,max_attempts:3,eligible_at:window.window_start,deadline:null,
  claimed_at:window.window_start,lease_until:window.window_end,effect_class:"READ_ONLY",effect_status:"PREPARED",
  has_checkpoint:false,has_result:false,has_error:false,created_at:window.window_start,updated_at:window.window_start};
test("stored claim and cancellation request do not prove worker liveness or stop",()=>{
  assert.match(queueState(operation),/liveness not established/);
  assert.match(queueState({...operation,status:"QUEUED"}),/eligibility not established/);
  assert.match(queueState({...operation,status:"CANCEL_REQUESTED"}),/not confirmed stopped/);
  assert.match(queueState({...operation,status:"OUTCOME_UNKNOWN"}),/may retain resources/);
  const r={resource_key:"test",requested_units:1,reserved_units:1,claim_generation:"1",capacity_units:4,p0_reserved_units:1};
  assert.match(reservationLabel(r),/1 reserved units/);
  assert.equal(reservationLabel({...r,reserved_units:null,claim_generation:null}),"No retained reservation");
});
