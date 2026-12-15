import assert from "node:assert/strict";
import test from "node:test";
import { accessMatches, displayed, displayDuration, moodPoints, reactionLabel, transition } from "./persona_state.ts";
import type { Affect, PrivateView, Reaction } from "./persona_state.ts";

const value:Affect={
  instance_id:"instance",observed_at:"2026-01-01T00:00:30Z",evidence_revision:"9007199254740993",
  display_until:"2026-01-01T00:01:00Z",version:"9007199254740994",
  baseline:{valence:0,arousal:.25,engagement:.5},persistent_mood:{valence:.2,arousal:.3,engagement:.6},
  mood_status:"OWNER_PROJECTED",last_source_at:"2026-01-01T00:00:00Z",
  stored_sample:{version:"9007199254740994",recorded_at:"2026-01-01T00:00:01Z",
    source_at:"2026-01-01T00:00:00Z",mood:{valence:.25,arousal:.35,engagement:.65}},
  immediate_reaction:null,last_delivery_evidence:null,expression_status:"NOT_RECORDED",tentative_user_affect:null,
  appraisals:[],appraisals_truncated:false,reactions:[],reactions_truncated:false
};
test("mood points preserve actual timestamps, versions and missing samples",()=>{
  const points=moodPoints(value);
  assert.equal(points.length,2);
  assert.equal(points[0].kind,"STORED_HEAD");
  assert.equal(points[0].at,value.stored_sample?.recorded_at);
  assert.equal(points[1].kind,"CURRENT_PROJECTION");
  assert.equal(points[1].at,value.observed_at);
  assert.equal(points[1].version,"9007199254740994");
  assert.equal(moodPoints({...value,stored_sample:null}).length,1);
  assert.deepEqual(moodPoints({...value,persistent_mood:null,stored_sample:null}),[]);
});
test("private display deadline is bounded by the recorded fence and elapsed request",()=>{
  assert.equal(displayDuration(value,200),29800);
  assert.equal(displayDuration({...value,display_until:"2026-01-01T00:00:33Z"},1000),2000);
  assert.equal(displayDuration({...value,display_until:"2026-01-01T00:00:00Z"},0),0);
  assert.equal(displayDuration({...value,display_until:"invalid"},0),0);
  assert.equal(displayDuration({...value,display_until:"2026-01-01T00:04:00Z"},0),30000);
  assert.equal(displayDuration(value,31000),0);
  const view:PrivateView={domain:"AFFECT",value};
  assert.equal(accessMatches(view,"AFFECT","instance"),true);
  assert.equal(accessMatches(view,"RELATIONSHIP","instance"),false);
  assert.equal(accessMatches(view,"AFFECT","foreign"),false);
});
test("unknown values and intended reaction are not interpreted as neutral or expression",()=>{
  assert.equal(displayed(0),"0");
  assert.equal(displayed(false),"false");
  assert.equal(transition(null,"1"),"NOT_RECORDED → 1");
  assert.equal(transition("9007199254740993","9007199254740994"),"9007199254740993 → 9007199254740994");
  const reaction:Reaction={response_id:"response",turn_id:"turn",generated_at:value.observed_at,delivery_status:"DELIVERED",reaction_hint:"WARMTH"};
  assert.equal(reactionLabel(reaction),"WARMTH");
  assert.equal(reactionLabel({...reaction,reaction_hint:null}),"NOT_RECORDED_OR_WITHHELD");
  assert.equal(reactionLabel(null),"NOT_RECORDED_OR_WITHHELD");
});
