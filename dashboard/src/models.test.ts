import assert from "node:assert/strict";
import test from "node:test";
import { assignmentProfiles, orderedMove, providerEdit, validPolicy, validProfile } from "./models.ts";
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

test("optional profile settings and local fixed-assignment choices",()=>{
  const local:Provider={...provider,kind:"OLLAMA",credential:null,endpoint:"http://127.0.0.1:11434",enabled:true};
  const p:Profile={...profile,allowed_data:["PRIVATE"],thinking:"off",timeout_seconds:90};
  assert.equal(validProfile(p,local),true);
  assert.equal(validProfile({...p,timeout_seconds:301},local),false);
  assert.equal(validProfile({...profile,thinking:"on"},provider),false);
  const spec={providers:[local],profiles:[p],policies:[],restrictions:[],revoked_credentials:[]};
  assert.deepEqual(assignmentProfiles(spec,"CONVERSATION"),[p]);
  assert.deepEqual(assignmentProfiles(spec,"COGNITIVE_REFLECTION"),[]);
  assert.deepEqual(assignmentProfiles({...spec,profiles:[{...p,enabled:false}]},"CONVERSATION"),[]);
});
