import assert from "node:assert/strict";
import test from "node:test";
import { actionHint, canConfirm, matchesReceipt, previewMatches, receiptLabel, receiptRequest } from "./execution_actions.ts";
import type { Change, Preview, Receipt, Target } from "./execution_actions.ts";

const target:Target={kind:"OPERATION",target_id:"operation",status:"RUNNING",version:"9007199254740993",
  task_id:null,effect_class:"READ_ONLY",effect_status:"PREPARED",origin:"USER",execution_policy:"FOREGROUND_ASYNC",
  attempt_count:1,max_attempts:3,deadline:null,has_checkpoint:false,has_result:false};
const change:Change={action:"CANCEL_OPERATION",target_id:target.target_id,expected_version:target.version};
const preview:Preview={type:"operational_admin_preview",instance_id:"instance",request_id:"request",
  change,target,approval_sha256:"d".repeat(64),preview_binding:"b".repeat(64),expires_at:"2026-01-01T00:01:00Z",
  expected_version_matches:true,execution_authorized:false,owner_validation:"PENDING_APPROVAL",semantics:"STOP_REQUEST"};
const now=Date.parse("2026-01-01T00:00:00Z");
test("confirmation binds exact version, action, scope and expiry",()=>{
  assert.equal(previewMatches(preview,"instance","request",change),true);
  assert.equal(previewMatches(preview,"other","request",change),false);
  assert.equal(previewMatches(preview,"instance","request",{...change,expected_version:"9007199254740992"}),false);
  assert.equal(previewMatches(preview,"instance","request",{...change,action:"RESUME_OPERATION"}),false);
  assert.equal(canConfirm(preview,now,false),true);
  assert.equal(canConfirm(preview,now,true),false);
  assert.equal(canConfirm(preview,Date.parse(preview.expires_at),false),false);
  assert.equal(canConfirm({...preview,expected_version_matches:false},now,false),false);
  assert.deepEqual(receiptRequest(preview),{request_id:"request",change,approval_sha256:"d".repeat(64),preview_binding:"b".repeat(64)});
});
const receipt:Receipt={type:"operational_admin_receipt",request_id:"request",action:"CANCEL_OPERATION",
  target_id:"operation",result_version:"9007199254740994",result_status:"CANCEL_REQUESTED",
  current_version:"9007199254740994",current_status:"CANCEL_REQUESTED",event_id:"event",
  approved_at:"2026-01-01T00:00:00Z",approval_source:"AUTHENTICATED_APPLICATION",replayed:false,
  execution_authorized:false,operation_stop_confirmed:false};
test("historical cancellation request never implies confirmed stop",()=>{
  assert.equal(matchesReceipt(receipt,receiptRequest(preview)),true);
  assert.equal(matchesReceipt({...receipt,target_id:"foreign"},receiptRequest(preview)),false);
  assert.match(receiptLabel(receipt),/stop not confirmed/);
  assert.match(receiptLabel({...receipt,replayed:true,current_status:"CANCELLED",operation_stop_confirmed:true}),/not independent proof of physical stop/);
  assert.match(receiptLabel({...receipt,result_status:"OUTCOME_UNKNOWN",current_status:"OUTCOME_UNKNOWN"}),/quarantine remains/);
  assert.match(receiptLabel({...receipt,result_status:"OUTCOME_UNKNOWN",current_status:"FAILED"}),/Historical unknown-outcome receipt; current owner state is FAILED/);
});
test("safe resume does not grant execution or generic retry",()=>{
  assert.match(actionHint(target,"RESUME_OPERATION"),/eligible suspended, undispatched/);
  assert.match(actionHint({...target,effect_status:"DISPATCHED"},"CANCEL_OPERATION"),/quarantine/);
  assert.match(actionHint(target,"CANCEL_TASK"),/Linked operations require separate cancellation/);
  assert.match(receiptLabel({...receipt,action:"RESUME_OPERATION",result_status:"QUEUED",current_status:"QUEUED"}),/execution are not authorized/);
});
