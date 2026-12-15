import assert from "node:assert/strict";
import test from "node:test";
import { orderedMove, providerEdit, validPolicy, validProfile } from "./models.ts";
import type { Provider, Profile } from "./models.ts";

const provider: Provider = {provider_id:"p",kind:"OPENAI",endpoint:"https://api.openai.com/v1",
  credential:{credential_id:"opaque"},enabled:false,timeout_seconds:25};
const profile: Profile = {profile_id:"m",provider_id:"p",model:"model",enabled:true,
  capabilities:["TEXT"],allowed_workloads:["CONVERSATION"],allowed_data:["SYNTHETIC"],
  max_context_chars:12000,max_output_tokens:128,max_response_chars:12000,max_concurrent:1};
test("ordered routing preserves preference and validates mode cardinality",()=>{
  const values=["a","b","c"];
  assert.deepEqual(orderedMove(values,"b",-1),["b","a","c"]);
  assert.deepEqual(orderedMove(values,"b",1),["a","c","b"]);
  assert.deepEqual(values,["a","b","c"]);
  assert.equal(validPolicy("FIXED",["a"]),true);
  assert.equal(validPolicy("FIXED",values),false);
  assert.equal(validPolicy("FALLBACK",[]),false);
  assert.equal(validPolicy("ADAPTIVE",["a","a"]),false);
  assert.equal(validPolicy("DISABLED",[]),true);
});
test("provider edits cannot carry a secret reference and cloud data stays synthetic",()=>{
  assert.equal("credential" in providerEdit(provider),false);
  assert.equal(validProfile(profile,provider),true);
  assert.equal(validProfile({...profile,allowed_data:["PRIVATE"]},provider),false);
  assert.equal(validProfile({...profile,capabilities:["STRUCTURED"]},provider),false);
  assert.equal(validProfile({...profile,max_context_chars:511},provider),false);
  assert.equal(validProfile({...profile,max_concurrent:1.5},provider),false);
});
