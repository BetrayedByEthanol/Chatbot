import type { PrivateStamp } from "./persona_state.ts";

export type Scope="MEMORY"|"CONVERSATION"|"WORKFLOW";
export type Group="Memory"|"Conversation"|"Goals & procedures";
export type Scalar=string|boolean|null;
export type Fields=Record<string,Scalar>;
type Config={group:Group;label:string;scope?:Scope;state?:boolean;related?:string;primary:readonly string[]};
export const views={
  memory:{group:"Memory",label:"Facts, preferences & meanings",scope:"MEMORY",state:true,primary:["memory_kind","record_status","content_state","version","privacy_class","expires_at"]},
  episodes:{group:"Memory",label:"Episodic memory",scope:"MEMORY",related:"Conversation",primary:["conversation_id","source_sequence","summary_id"]},
  entities:{group:"Memory",label:"Entities",scope:"MEMORY",state:true,primary:["entity_kind","record_status","version","expires_at"]},
  "entity-relations":{group:"Memory",label:"Directed entity relationships",scope:"MEMORY",state:true,related:"Entity",primary:["subject_entity_id","object_entity_id","record_status","version"]},
  "entity-links":{group:"Memory",label:"Entity evidence links",related:"Entity",primary:["entity_id","memory_id","memory_version","episode_id"]},
  patterns:{group:"Memory",label:"Meta-episodic patterns",scope:"MEMORY",primary:["version","latest_version","epistemic_status","support_count","counter_count"]},
  knowledge:{group:"Memory",label:"Supplied knowledge",scope:"MEMORY",state:true,primary:["current_version","record_status","privacy_class","expires_at","source_kind"]},
  "extraction-candidates":{group:"Memory",label:"Explicit extraction candidates",state:true,related:"Conversation",primary:["memory_kind","status","target_memory_id","target_version"]},
  "model-candidates":{group:"Memory",label:"Reviewed-model candidates",state:true,related:"Conversation",primary:["memory_kind","status","approved_memory_id","approved_version"]},
  recall:{group:"Memory",label:"Meta-memory: recall observations",related:"Conversation",primary:["route","outcome","recorded_evidence_count","clarification_suppressed"]},
  "recall-feedback":{group:"Memory",label:"Meta-memory: retrieval feedback",related:"Conversation",primary:["outcome","response_id","passage_ordinal"]},
  conversation:{group:"Conversation",label:"Processing watermarks",primary:["revision","next_sequence","summary_watermark","cognitive_watermark","focus_thread_id"]},
  turns:{group:"Conversation",label:"Verbatim turn history",scope:"CONVERSATION",related:"Conversation",primary:["conversation_id","sequence","status","delivery_status"]},
  summaries:{group:"Conversation",label:"Stored summaries",scope:"CONVERSATION",related:"Conversation",primary:["conversation_id","start_sequence","end_sequence"]},
  "summary-jobs":{group:"Conversation",label:"Summary processing ranges",related:"Conversation",primary:["conversation_id","start_sequence","end_sequence","summary_id","operation_status"]},
  "cognitive-jobs":{group:"Conversation",label:"Cognitive processing ranges",related:"Conversation",primary:["conversation_id","start_sequence","end_sequence","committed_at","operation_status"]},
  dialogue:{group:"Conversation",label:"Dialogue threads",scope:"CONVERSATION",state:true,related:"Conversation",primary:["attention_status","resolution_status","revision","conversation_id"]},
  "dialogue-acts":{group:"Conversation",label:"Pending & historical acts/questions",scope:"CONVERSATION",state:true,related:"Thread",primary:["kind","status","resolution_kind","thread_id"]},
  goals:{group:"Goals & procedures",label:"Goal / subgoal graph",scope:"WORKFLOW",state:true,related:"Parent goal",primary:["status","depth","version","horizon","creation_authority","recorded_selected_strategy_id"]},
  "goal-relationships":{group:"Goals & procedures",label:"Goal relationships",related:"Goal",primary:["goal_id","other_goal_id","relationship_kind","status","version"]},
  "goal-evidence":{group:"Goals & procedures",label:"Goal evidence",related:"Goal",primary:["goal_id","goal_version","classification_status","epistemic_status"]},
  strategies:{group:"Goals & procedures",label:"Strategies",scope:"WORKFLOW",related:"Goal",primary:["goal_id","status","origin","recorded_selected"]},
  "strategy-selections":{group:"Goals & procedures",label:"Recorded strategy selections",related:"Goal",primary:["goal_id","strategy_id","goal_version","latest_selection"]},
  tasks:{group:"Goals & procedures",label:"Goal tasks",scope:"WORKFLOW",related:"Goal",primary:["goal_id","status","version","executor","suspended"]},
  templates:{group:"Goals & procedures",label:"Shared approved procedure templates",primary:["current_version","approved"]},
  procedures:{group:"Goals & procedures",label:"Personal procedure variants",related:"Goal",primary:["goal_id","strategy_id","current_revision","pinned_template_version","template_head_version","suitability_status"]},
  runs:{group:"Goals & procedures",label:"Procedure runs",related:"Task",primary:["status","version","task_id","template_version","template_head_version","variant_revision","variant_head_revision"]},
} satisfies Record<string,Config>;
export type View=keyof typeof views;
export const config=(view:View):Config=>views[view];
export const groups:Group[]=["Memory","Conversation","Goals & procedures"];
export const groupViews=(group:Group)=>(Object.keys(views) as View[]).filter(v=>views[v].group===group);
export type Cursor={at:string;id:string};
export type Query={view:View;before:Cursor|null;memory_kind:"FACT"|"PREFERENCE"|"PERSONAL_MEANING"|null;
  state:"ALL"|"ACTIVE"|"HISTORY";related_id:string|null};
export const newQuery=(view:View,related_id:string|null=null):Query=>({view,before:null,memory_kind:null,state:"ALL",related_id});
export type Row={id:string;at:string;metadata:Fields;source_status:"ELIGIBLE"|"WITHHELD"|"NOT_CHECKED";
  content:Fields|null;content_truncated:boolean};
export type Page={instance_id:string;observed_at:string;view:View;records:Row[];next_before:Cursor|null;truncated:boolean;
  content_scope:Scope|null;evidence_revision:string|null;display_until:string|null};
export type Run={instance_id:string;observed_at:string;run:Fields;branch_state:string;
  steps:{position:number;executor:string;status:string;version:string;last_step_event_id:string|null;
    evidence_current:boolean;independently_verified:boolean;content:Fields|null}[];
  truncated:boolean;step_events:Fields[];events_truncated:boolean;alignment_checks:Fields[];alignment_truncated:boolean;
  execution_authorized:false;content_scope:"WORKFLOW"|null;evidence_revision:string;display_until:string|null};
export type Goal={instance_id:string;observed_at:string;goal:Fields;direct_origin_current:boolean|null;
  alignment_decision:string;alignment_reason:string;alignment_versions:Record<string,string>;
  recorded_assessments:Fields[];assessments_truncated:boolean;latest_recorded_closure:Fields|null;
  effective_achievement:boolean;achievement_status:string;lifecycle:Fields;latest_effective_assessment:Fields|null;
  evidence_revision:string;execution_authorized:false};
export type Versions={instance_id:string;observed_at:string;kind:"TEMPLATE"|"VARIANT";target_id:string;
  current_version:string;records:Fields[];next_before:string|null;truncated:boolean};
export type Detail={kind:"goal";id:string}|{kind:"run";id:string}|{kind:"versions";id:string;versionKind:"TEMPLATE"|"VARIANT";before:string|null};
export type DetailValue={kind:"goal";value:Goal}|{kind:"run";value:Run}|{kind:"versions";value:Versions};
export type PrivateView={kind:"page";value:Page}|{kind:"run";value:Run};

export function privateStamp(v:PrivateView,instance:string,scope:Scope):PrivateStamp|null{
  const p=v.value;
  return p.instance_id===instance&&p.content_scope===scope&&p.evidence_revision!==null&&p.display_until!==null?
    {instance_id:p.instance_id,observed_at:p.observed_at,evidence_revision:p.evidence_revision,display_until:p.display_until}:null;
}
export function pageMatches(page:Page,q:Query,instance:string,privateRead:boolean):boolean{
  return page.instance_id===instance&&page.view===q.view&&page.content_scope===(privateRead?config(q.view).scope??null:null)
    &&(privateRead||page.records.every(r=>r.content===null));
}
export type GoalNode={row:Row;children:GoalNode[]};
export type EdgeIssue="PAGE_BOUNDARY"|"UNAVAILABLE_EDGE"|"CYCLE"|"INVALID_EDGE";
export type GoalForest={roots:GoalNode[];unresolved:{row:Row;reason:EdgeIssue}[]};
export function goalForest(rows:Row[]):GoalForest{
  // Use only exact retained parent pointers on this page. Never synthesize
  // a parent or promote an off-page child to a root from its stored depth.
  const byId=new Map(rows.map(r=>[r.id,r]));
  const result:GoalForest={roots:[],unresolved:[]};
  const nodes=new Map<string,GoalNode>();
  function issue(row:Row):EdgeIssue|null{
    const seen=new Set<string>();
    const path:Row[]=[];
    let cur:Row=row;
    let distance=0;
    for(;;){
      if(seen.has(cur.id))return "CYCLE";
      seen.add(cur.id);path.push(cur);
      const parent=cur.metadata.parent_goal_id;
      if(parent===null){
        return path.every((r,i)=>r.metadata.depth===String(distance-i))?null:"INVALID_EDGE";
      }
      if(typeof parent!=="string"||!parent)return "INVALID_EDGE";
      if(cur.metadata.parent_present===false)return "UNAVAILABLE_EDGE";
      const p=byId.get(parent);
      if(!p)return cur.metadata.parent_present===true?"PAGE_BOUNDARY":"UNAVAILABLE_EDGE";
      cur=p;distance++;
    }
  }
  for(const row of rows){
    const reason=issue(row);
    if(reason)result.unresolved.push({row,reason});
    else nodes.set(row.id,{row,children:[]});
  }
  for(const node of nodes.values()){
    const parent=node.row.metadata.parent_goal_id;
    if(parent===null)result.roots.push(node);
    else if(typeof parent==="string"&&nodes.has(parent))nodes.get(parent)!.children.push(node);
    else result.unresolved.push({row:node.row,reason:"INVALID_EDGE"});
  }
  return result;
}
export function pinLabel(pin:Scalar|undefined,head:Scalar|undefined):string{
  if(typeof pin!=="string"||typeof head!=="string")return "NOT_RECORDED";
  return pin===head?"Matches observed head":"Different from observed head (retained pin)";
}
export function qualificationLabel(r:Row):string{
  return r.source_status==="ELIGIBLE"?"Owner-qualified source (not execution authority)":
    r.source_status==="WITHHELD"?"Withheld / not currently source-qualified":"Currentness not checked";
}
