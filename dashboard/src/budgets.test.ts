import assert from "node:assert/strict";
import test from "node:test";
import { ruleId, ruleIdentity, validRule, validProfile, count, missingSamples } from "./budgets.ts";
import type { Rule } from "./budgets.ts";

const rule:Rule={scope:"GLOBAL",target_id:null,workload:null,metric:"REQUESTS",window_seconds:3600,
  hard_limit:2,soft_limit:1,p0_reserved:1};

test("rule identity excludes limits; zero is distinct from absent",()=>{
  const changed: Rule = {...rule,hard_limit:0,soft_limit:null,p0_reserved:0};
  assert.equal(ruleId(rule),ruleId(changed));
  assert.deepEqual(ruleIdentity(rule),{scope:"GLOBAL",target_id:null,workload:null,metric:"REQUESTS",window_seconds:3600});
  assert.equal(validRule(rule),true);
  assert.equal(validRule({...rule,hard_limit:0,soft_limit:null,p0_reserved:0}),true);
  assert.equal(validRule({...rule,hard_limit:null,soft_limit:null,p0_reserved:0}),false);
  assert.equal(validRule({...rule,p0_reserved:3}),false);
  assert.equal(validRule({...rule,soft_limit:3}),false);
  assert.equal(validRule({...rule,scope:"INSTANCE"}),false);
  assert.equal(validRule({...rule,window_seconds:59}),false);
});
test("profile slots and attested input bound use configured limits",()=>{
  const profile={profile_id:"p",p0_reserved_slots:1,input_token_bound:1000};
  assert.equal(validProfile(profile,2),true);
  assert.equal(validProfile(profile,undefined),false);
  assert.equal(validProfile({...profile,p0_reserved_slots:3},2),false);
  assert.equal(validProfile({...profile,input_token_bound:0},2),false);
  assert.equal(validProfile({...profile,input_token_bound:null},2),true);
});
test("exact counts preserve unknown, zero and large integers",()=>{
  assert.equal(count(null),"Unknown");
  assert.equal(count("0"),"0");
  assert.equal(count("9007199254740993"),9007199254740993n.toLocaleString());
  assert.equal(missingSamples("9007199254740993","9007199254740992"),"1");
});
