import {test} from "node:test";
import assert from "node:assert/strict";
import {parseModelIds,canStart,statusLabel,metric} from "./evaluation.ts";

test("bounded model IDs and no command, path-traversal or duplicate inputs",()=>{
  assert.deepEqual(parseModelIds("qwen2.5:7b, namespace/qwen3:8b"),["qwen2.5:7b","namespace/qwen3:8b"]);
  for(const value of ["","one,","one,one","--evil","one;two","x/../../secret","a,b,c,d,e,f","a b","a".repeat(129)])
    assert.equal(parseModelIds(value),null);
});
test("no start during active or cancelled-request state; both requires comparison",()=>{
  assert.equal(canStart("RUNNING",["a","b"],"full"),false);
  assert.equal(canStart("CANCEL_REQUESTED",["a","b"],"both"),false);
  assert.equal(canStart("IDLE",["a"],"both"),false);
  assert.equal(canStart("COMPLETED",["a","b"],"both"),true);
});
test("quality is separate and missing metrics are not zero",()=>{
  assert.match(statusLabel("COMPLETED"),/human quality review separate/);
  assert.match(statusLabel("UNKNOWN"),/unconfirmed/);
  assert.equal(metric(null),"—");
  assert.equal(metric(0),"0");
});
