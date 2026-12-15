// ADM-5A owner-qualified observations; decimal strings preserve revisions.
export type Domain="AFFECT"|"RELATIONSHIP"|"COGNITION";
export type Cursor={at:string;id:string};
export type Head={version:string;updated_at:string;source_at:string|null;evidence_revision:string|null;evidence_next_expiry:string|null};
export type ChangeRow={event_id:string;domain:Domain;event_type:string;recorded_at:string;stream_sequence:string;
  evidence_event_id:string|null;previous_event_id:string|null;source_turn_id:string|null;object_id:string|null;previous_version:string|null;
  current_version:string|null;previous_status:string|null;current_status:string|null};
export type HistoryPage={instance_id:string;observed_at:string;domain:Domain;stored_head:Head|null;
  records:ChangeRow[];next_before:Cursor|null;truncated:boolean};
export type Reflection={reflection_id:string;operation_id:string;conversation_id:string;evidence_turn_id:string;
  related_reflection_id?:string|null;kind:string;review_status:string;review_version:string;
  processed_through_sequence:string;created_at:string};
export type ReflectionPage={instance_id:string;observed_at:string;records:Reflection[];next_before:Cursor|null;truncated:boolean};
export type PrivateStamp={instance_id:string;observed_at:string;evidence_revision:string;display_until:string};
export type Mood={valence:number;arousal:number;engagement:number};
export type MoodSample={version:string;recorded_at:string;source_at:string|null;mood:Mood};
export type Reaction={response_id:string;turn_id:string;generated_at:string;delivery_status:string;reaction_hint:string|null};
export type Estimate={label:string;confidence:number;expires_at:string;source_turn_id:string;appraisal_id:string;
  review_version:number;epistemic_status:"TENTATIVE_UNCALIBRATED";source_turn_at:string;source_event_id:string;event_id:string};
export type Appraisal={appraisal_id:string;source_turn_id:string;source_event_id:string;event_id:string;source_turn_at:string;
  created_at:string;state_version:string|null;applied:boolean;mood_contributed:boolean;source_eligible:boolean;
  signal_kind:string|null;estimate_recorded:boolean|null};
export type Affect=PrivateStamp&{version:string;baseline:Mood;persistent_mood:Mood|null;mood_status:string;last_source_at:string|null;
  stored_sample:MoodSample|null;immediate_reaction:Reaction|null;
  last_delivery_evidence:{response_id:string;turn_id:string;delivered_at:string;source_current:true}|null;
  expression_status:"NOT_RECORDED";tentative_user_affect:Estimate|null;appraisals:Appraisal[];appraisals_truncated:boolean;
  reactions:Reaction[];reactions_truncated:boolean};
export type Preference={preference_key:string;scope_key:string;preference_value:string;status:string;version:string;
  source_turn_id:string;updated_at:string;event_id:string|null;previous_version:string|null;previous_value:string|null;
  previous_event_id:string|null;previous_source_turn_id:string|null};
export type Interaction={observation_id:string;source_turn_id:string;source_event_id:string;event_id:string;
  source_turn_at:string;recorded_at:string;feedback:string|null;interaction_count:string|null;
  previous_count:string|null;previous_event_id:string|null};
export type Relationship=PrivateStamp&{version:string;interaction_count:string;familiarity:number;rapport:number|null;
  rapport_status:string;last_interaction_at:string|null;preferences:Preference[];preferences_truncated:boolean;
  interactions:Interaction[];interactions_truncated:boolean};
export type ReflectionContent={subject:string;content:string;confidence:number;temporal_scope:string;
  epistemic_status:"MODEL_INTERPRETED"};
export type PrivateReflection=Reflection&{content:ReflectionContent|null};
export type PrivateReflectionPage=PrivateStamp&{records:PrivateReflection[];next_before:Cursor|null;truncated:boolean};
export type PrivateView={domain:"AFFECT";value:Affect}|{domain:"RELATIONSHIP";value:Relationship}|
  {domain:"COGNITION";value:PrivateReflectionPage};
export type MoodPoint={kind:"STORED_HEAD"|"CURRENT_PROJECTION";at:string;version:string;source_at:string|null;mood:Mood};

export function moodPoints(v:Affect):MoodPoint[]{
  const rows:MoodPoint[]=[];
  if(v.stored_sample)rows.push({kind:"STORED_HEAD",at:v.stored_sample.recorded_at,
    version:v.stored_sample.version,source_at:v.stored_sample.source_at,mood:v.stored_sample.mood});
  if(v.persistent_mood)rows.push({kind:"CURRENT_PROJECTION",at:v.observed_at,version:v.version,
    source_at:v.last_source_at,mood:v.persistent_mood});
  return rows;
}
export function displayed(value:string|number|boolean|null|undefined):string{
  return value==null?"NOT_RECORDED":String(value);
}
export function transition(oldValue:string|null,newValue:string|null):string{
  return displayed(oldValue)+" → "+displayed(newValue);
}
export function displayDuration(stamp:PrivateStamp,elapsedMs:number):number{
  const time=Date.parse(stamp.display_until)-Date.parse(stamp.observed_at);
  return Number.isFinite(time)&&Number.isFinite(elapsedMs)?
    Math.max(0,Math.min(30000,time)-Math.max(0,elapsedMs)):0;
}
export function accessMatches(view:PrivateView,domain:Domain,instance:string):boolean{
  return view.domain===domain&&view.value.instance_id===instance;
}
export function reactionLabel(r:Reaction|null):string{
  return r?.reaction_hint??"NOT_RECORDED_OR_WITHHELD";
}
