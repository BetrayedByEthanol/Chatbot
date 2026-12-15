import { useEffect, useRef, useState } from "react";
import { denied, request } from "./api";
import type { InspectionSession } from "./api";
import { accessMatches, displayed, displayDuration, moodPoints, reactionLabel, transition } from "./persona_state";
import type { Affect, Cursor, Domain, HistoryPage, PrivateReflectionPage, PrivateView, Reaction, ReflectionPage, Relationship } from "./persona_state";

const base="/persona-state";
const labels:Record<Domain,string>={AFFECT:"Emotion & affect",RELATIONSHIP:"Relationship",COGNITION:"Cognitive reflections"};
const more=(value:boolean)=>value?<p className="notice">Bounded records; additional evidence may exist.</p>:null;
const post=(body:unknown,signal:AbortSignal):RequestInit=>({method:"POST",body:JSON.stringify(body),signal});
const timeline=(at:string,first:number,last:number)=>last===first?260:150+(Date.parse(at)-first)/(last-first)*380;

function MoodChart({value}:{value:Affect}){
  const points=moodPoints(value);
  const dates=points.map(p=>Date.parse(p.at));
  const first=Math.min(...dates),last=Math.max(...dates);
  const axes=["valence","arousal","engagement"] as const;
  const height=210;
  return <div className="panel"><h3>Retained mood sample and current projection</h3>
    <p>Simulated persona state, not the user's emotions. Older numeric mood history: NOT_RECORDED. No interpolation between points.</p>
    {!points.length?<p>No eligible mood value available.</p>:<>
      <svg viewBox={`0 0 570 ${height}`} width="100%" role="img" aria-label="Retained mood head and current projected mood, without interpolation">
        {axes.map((key,i)=>{
          const y=25+i*65, low=key==="valence"?-1:0;
          return <g key={key} fill="currentColor"><text x={8} y={y+23} fontSize={12}>{key}</text>
            <line x1={145} x2={535} y1={y} y2={y} stroke="currentColor" opacity={0.24}/>
            <line x1={145} x2={535} y1={y+44} y2={y+44} stroke="currentColor" opacity={0.24}/>
            <text x={125} y={y+3} fontSize={10}>1</text><text x={120} y={y+44} fontSize={10}>{low}</text>
            {points.map(p=>{
              const x=timeline(p.at,first,last),py=y+(1-p.mood[key])/(1-low)*44;
              return p.kind==="STORED_HEAD"?<rect key={p.kind} x={x-4} y={py-4} width={8} height={8}
                stroke="currentColor" fill="none" strokeWidth={2}><title>{p.kind} {p.mood[key]} at {p.at}</title></rect>:
                <circle key={p.kind} cx={x} cy={py} r={4}><title>{p.kind} {p.mood[key]} at {p.at}</title></circle>;
            })}
          </g>;
        })}
      </svg>
      <p className="muted">Square: retained eligible head. Dot: owner-projected value at the observation time. Horizontal position is actual sample time.</p>
      <div className="table-wrap"><table><thead><tr><th>Sample / version</th><th>Recorded or observed time</th><th>Source time</th><th>Valence / arousal / engagement</th></tr></thead>
        <tbody>{points.map(p=><tr key={p.kind}><td>{p.kind} · {p.version}</td><td>{p.at}</td><td>{displayed(p.source_at)}</td>
          <td>{p.mood.valence} / {p.mood.arousal} / {p.mood.engagement}</td></tr>)}</tbody></table></div>
    </>}
    <p>Baseline: {value.baseline.valence} / {value.baseline.arousal} / {value.baseline.engagement}. Projection status: {value.mood_status}.</p></div>;
}
function ReactionChart({records}:{records:Reaction[]}){
  const categories=["WARMTH","CONCERN","ENTHUSIASM","APPRECIATION","REPAIR","ACKNOWLEDGE_CORRECTION","NOT_RECORDED_OR_WITHHELD"];
  const first=Math.min(...records.map(r=>Date.parse(r.generated_at))),last=Math.max(...records.map(r=>Date.parse(r.generated_at)));
  return records.length?<svg width="100%" viewBox="0 0 700 195" role="img" aria-label="Actual retained intended reaction hints by response time; missing hints are gaps">
    {categories.map((category,i)=><g key={category} fill="currentColor"><text x={4} y={16+25*i} fontSize={10}>{category}</text>
      <line x1={223} x2={680} y1={12+25*i} y2={12+25*i} stroke="currentColor" opacity={0.22}/></g>)}
    {records.map(r=>{
      const category=categories.indexOf(reactionLabel(r));
      const x=last===first?452:230+(Date.parse(r.generated_at)-first)/(last-first)*442;
      return <circle key={r.response_id} cx={x} cy={12+25*(category<0?6:category)} r={3.5}
        fill={r.reaction_hint?"currentColor":"none"} stroke="currentColor"><title>{reactionLabel(r)} · {r.generated_at} · {r.response_id}</title></circle>;
    })}
  </svg>:<p>No retained response samples.</p>;
}

function AffectPanel({value:v}:{value:Affect}){
  const cue=v.tentative_user_affect;
  return <><MoodChart value={v}/><div className="panel"><h3>Current tentative user-affect estimate</h3>
    {cue?<><p><strong>{cue.label}</strong> · confidence {cue.confidence} (uncalibrated)</p>
      <dl><dt>Epistemic status / review</dt><dd>{cue.epistemic_status} / {cue.review_version}</dd>
        <dt>Source time / expiry</dt><dd>{cue.source_turn_at}<br/>{cue.expires_at}</dd>
        <dt>Source turn / appraisal / events</dt><dd>{cue.source_turn_id}<br/>{cue.appraisal_id}<br/>{cue.source_event_id}<br/>{cue.event_id}</dd></dl></>:
      <p>No current eligible estimate. Expired, corrected, dismissed or withdrawn estimates are not replaced with older feelings.</p>}
    <p className="muted">An estimate is not a verified user emotion. Confidence is owner-recorded, not a calibrated probability.</p>
    <h3>Recorded appraisals</h3>
    <div className="table-wrap"><table><thead><tr><th>Source / observation</th><th>Recorded signal</th><th>Applied / mood contribution</th><th>Recorded revision / event</th></tr></thead>
      <tbody>{v.appraisals.map(a=><tr key={a.appraisal_id}><td>{a.source_turn_at}<br/>{a.created_at}<br/><small>{a.source_turn_id}</small></td>
        <td>{displayed(a.signal_kind)}<br/>{a.source_eligible?"Eligible source":"Source withheld"}<br/>Estimate recorded: {displayed(a.estimate_recorded)}</td>
        <td>{displayed(a.applied)} / {displayed(a.mood_contributed)}</td><td>{displayed(a.state_version)}<br/>{a.event_id}</td></tr>)}</tbody></table></div>
    {!v.appraisals.length&&<p>No retained appraisal records.</p>}{more(v.appraisals_truncated)}
    <p className="muted">Historical appraisal flags are not current estimates or numeric mood samples.</p></div>
    <div className="panel"><h3>Intended reaction history</h3>
      <p>Latest committed response guidance: {reactionLabel(v.immediate_reaction)}. Expressed affect: {v.expression_status}.</p>
      {v.last_delivery_evidence&&<p>Last eligible acknowledged delivery: {v.last_delivery_evidence.delivered_at} · response {v.last_delivery_evidence.response_id}.</p>}
      <ReactionChart records={v.reactions}/>
      <div className="table-wrap"><table><thead><tr><th>Response / source turn</th><th>Generated time</th><th>Intended guidance</th><th>Delivery state</th></tr></thead>
        <tbody>{v.reactions.map(r=><tr key={r.response_id}><td>{r.response_id}<br/>{r.turn_id}</td><td>{r.generated_at}</td>
          <td>{reactionLabel(r)}</td><td>{r.delivery_status}</td></tr>)}</tbody></table></div>{more(v.reactions_truncated)}
      <p className="muted">Guidance supplied to a committed response is not measured expression. Delivery is not proof of the emotion expressed. Hollow marks are missing or withheld hints.</p></div></>;
}

function RelationshipPanel({value:v}:{value:Relationship}){
  return <><div className="panel"><h3>Current owner-qualified relationship projection</h3>
    <dl><dt>Stored version / last interaction</dt><dd>{v.version} / {displayed(v.last_interaction_at)}</dd>
      <dt>Recorded interaction count</dt><dd>{v.interaction_count}</dd>
      <dt>Familiarity</dt><dd>{v.familiarity}</dd><dt>Effective rapport</dt><dd>{displayed(v.rapport)} · {v.rapport_status}</dd></dl>
    <p>Older familiarity and rapport values: NOT_RECORDED. These are owner-defined interaction measures, not verified attachment.</p>
    <h3>Current eligible explicit preferences</h3>
    {!v.preferences.length?<p>No current eligible preferences.</p>:<div className="table-wrap"><table><thead><tr><th>Preference / scope</th><th>Previous → current value / version</th><th>Evidence</th></tr></thead>
      <tbody>{v.preferences.map(p=><tr key={p.preference_key+":"+p.scope_key}><td>{p.preference_key}<br/>{p.scope_key}</td>
        <td>{transition(p.previous_value,p.preference_value)}<br/>{transition(p.previous_version,p.version)} · {p.status}</td><td>Current turn {p.source_turn_id}<br/>Event {displayed(p.event_id)}<br/>{p.updated_at}<br/>Previous turn {displayed(p.previous_source_turn_id)}<br/>Previous event {displayed(p.previous_event_id)}</td></tr>)}</tbody></table></div>}
    {more(v.preferences_truncated)}<p className="muted">Historical fixed-enum values appear only for an eligible predecessor of the current active slot. They are not current instructions. Withdrawn or free-text historical values remain withheld.</p></div>
    <div className="panel"><h3>Recorded interaction changes</h3>
      {!v.interactions.length?<p>No retained interaction observations.</p>:<div className="table-wrap"><table><thead><tr><th>Observed source / time</th><th>Feedback</th><th>Previous → recorded count</th><th>Evidence events</th></tr></thead>
        <tbody>{v.interactions.map(r=><tr key={r.observation_id}><td>{r.source_turn_at}<br/>{r.recorded_at}<br/>{r.source_turn_id}</td>
          <td>{displayed(r.feedback)}</td><td>{transition(r.previous_count,r.interaction_count)}</td>
          <td>{displayed(r.previous_event_id)}<br/>{r.event_id}<br/>Source {r.source_event_id}</td></tr>)}</tbody></table></div>}
      {more(v.interactions_truncated)}<p className="muted">Old/new counts require two adjacent retained, source-eligible records; missing or withdrawn predecessors are unknown, not zero.</p></div></>;
}
function PrivateReflections({value:v,next}:{value:PrivateReflectionPage;next:(cursor:Cursor)=>void}){
  return <div className="panel"><h3>Eligible persisted model interpretations</h3>
    {!v.records.length?<p>No retained reflections on this page.</p>:v.records.map(r=><article key={r.reflection_id} className="panel">
      <h4>{r.kind} · {r.review_status} · version {r.review_version}</h4>
      <p>{r.content?r.content.content:"WITHHELD — current eligibility or review requirement not met."}</p>
      {r.content&&<p>{r.content.subject} · {r.content.temporal_scope} · {r.content.epistemic_status} · confidence {r.content.confidence} (uncalibrated)</p>}
      <p className="muted">Reflection {r.reflection_id}<br/>Evidence turn {r.evidence_turn_id}<br/>Operation {r.operation_id}<br/>Processed through {r.processed_through_sequence} · created {r.created_at}</p>
    </article>)}
    <button className="secondary" disabled={!v.next_before} onClick={()=>{if(v.next_before)next(v.next_before);}}>Next page of metadata (private read again)</button>
    {more(v.truncated)}<p>Persisted proposals are not verified facts, raw model reasoning or execution grants.</p></div>;
}

export function PersonaState({session,onDenied}:{session:InspectionSession;onDenied:()=>void}){
  const [domain,setDomain]=useState<Domain>("AFFECT");
  const [historyCursor,setHistoryCursor]=useState<Cursor|null>(null);
  const [reflectionCursor,setReflectionCursor]=useState<Cursor|null>(null);
  const [history,setHistory]=useState<HistoryPage|null>(null);
  const [reflections,setReflections]=useState<ReflectionPage|null>(null);
  const [privateView,setPrivateView]=useState<PrivateView|null>(null);
  const [notice,setNotice]=useState("");
  const [busy,setBusy]=useState(true);
  const [privateBusy,setPrivateBusy]=useState(false);
  const [revision,setRevision]=useState(0);
  const privateController=useRef<AbortController|null>(null);
  const expiry=useRef<ReturnType<typeof setTimeout>|null>(null);
  function hide(){
    privateController.current?.abort();privateController.current=null;
    if(expiry.current!==null){clearTimeout(expiry.current);expiry.current=null;}
    setPrivateView(null);setPrivateBusy(false);
  }
  useEffect(()=>{
    const c=new AbortController();let timer:ReturnType<typeof setTimeout>;
    hide();setHistory(null);setReflections(null);setBusy(true);setNotice("");
    function failed(e:unknown){
      if(c.signal.aborted)return;
      hide();setHistory(null);setReflections(null);setBusy(false);
      if(denied(e))onDenied();else setNotice("Inspection unavailable. Display cleared; refresh to reconnect.");
    }
    async function read(){
      try{
        const h=await request<HistoryPage>(base+"/history",post({domain,before:historyCursor},c.signal));
        if(c.signal.aborted)return;
        if(h.instance_id!==session.instance_id||h.domain!==domain)throw new Error("scope mismatch");
        let p:ReflectionPage|null=null;
        if(domain==="COGNITION"){
          p=await request<ReflectionPage>(base+"/reflections",post({before:reflectionCursor},c.signal));
          if(c.signal.aborted)return;
          if(p.instance_id!==session.instance_id)throw new Error("scope mismatch");
        }
        setHistory(h);setReflections(p);setBusy(false);timer=setTimeout(check,5000);
      }catch(e){failed(e);}
    }
    async function check(){
      try{
        const v=await request<{instance_id:string}>("/turns/access",{signal:c.signal});
        if(c.signal.aborted)return;
        if(v.instance_id!==session.instance_id)throw new Error("scope mismatch");
        timer=setTimeout(check,5000);
      }catch(e){failed(e);}
    }
    function visibility(){if(document.hidden)hide();}
    document.addEventListener("visibilitychange",visibility);
    void read();
    return()=>{c.abort();clearTimeout(timer);privateController.current?.abort();privateController.current=null;
      if(expiry.current!==null)clearTimeout(expiry.current);
      document.removeEventListener("visibilitychange",visibility);};
  },[session,domain,historyCursor,reflectionCursor,revision,onDenied]);
  useEffect(()=>{
    if(!privateView)return;
    const c=new AbortController();let timer:ReturnType<typeof setTimeout>;
    async function check(){
      if(!privateView)return;
      try{
        const v=await request<{instance_id:string;valid:boolean}>(base+"/access",post({
          domain:privateView.domain,evidence_revision:privateView.value.evidence_revision,
          display_until:privateView.value.display_until},c.signal));
        if(c.signal.aborted)return;
        if(v.instance_id!==session.instance_id||!v.valid){hide();setNotice("Private evidence changed or expired. Read again.");return;}
        timer=setTimeout(check,5000);
      }catch(e){if(!c.signal.aborted){hide();setNotice("Private access ended or unavailable. Private display cleared.");}}
    }
    timer=setTimeout(check,5000);
    return()=>{c.abort();clearTimeout(timer);};
  },[privateView,session]);
  async function reveal(){
    if(privateController.current)return;
    const c=new AbortController();privateController.current=c;setPrivateBusy(true);setNotice("");
    const start=performance.now();
    try{
      let view:PrivateView;
      if(domain==="AFFECT")view={domain,value:await request<Affect>(base+"/affect",{signal:c.signal})};
      else if(domain==="RELATIONSHIP")view={domain,value:await request<Relationship>(base+"/relationship",{signal:c.signal})};
      else view={domain,value:await request<PrivateReflectionPage>(base+"/reflections/private",post({before:reflectionCursor},c.signal))};
      if(c.signal.aborted||privateController.current!==c)return;
      if(!accessMatches(view,domain,session.instance_id))throw new Error("scope mismatch");
      const duration=displayDuration(view.value,performance.now()-start);
      if(duration<=0||document.hidden){hide();return;}
      setPrivateView(view);expiry.current=setTimeout(()=>{hide();setNotice("Private display expired. Read again.");},duration);
    }catch(e){
      if(!c.signal.aborted){hide();setNotice(denied(e)?"Exact private consent required or source evidence unavailable.":"Private inspection unavailable.");}
    }finally{
      if(privateController.current===c){privateController.current=null;setPrivateBusy(false);}
    }
  }
  const go=(d:Domain)=>{hide();setDomain(d);setHistoryCursor(null);setReflectionCursor(null);setRevision(n=>n+1);};
  return <section><p className="eyebrow">AUTHORIZED INSPECTION</p><h1>Persona state</h1>
    <p className="muted">Read-only owner projections and retained observations. No reclassification, inference, state update or raw hidden reasoning.</p>
    <div className="actions">{(Object.keys(labels) as Domain[]).map(d=><button key={d} className="secondary" aria-pressed={domain===d}
      onClick={()=>go(d)}>{labels[d]}</button>)}<button className="secondary" onClick={()=>{hide();setRevision(n=>n+1);}}>Refresh metadata</button></div>
    {busy&&<p role="status">Reading scoped records…</p>}{notice&&<p className="notice" role="status">{notice}</p>}
    {history&&<><div className="panel"><h2>Stored head and observed state-change history</h2><p>Observed {history.observed_at}</p>
      {history.stored_head?<dl><dt>Owner version / evidence revision</dt><dd>{history.stored_head.version} / {displayed(history.stored_head.evidence_revision)}</dd>
        <dt>Updated / source time</dt><dd>{history.stored_head.updated_at}<br/>{displayed(history.stored_head.source_at)}</dd>
        <dt>Evidence next expiry</dt><dd>{displayed(history.stored_head.evidence_next_expiry)}</dd></dl>:<p>No retained state head for this domain.</p>}
      {!history.records.length?<p>No retained change events on this page.</p>:<div className="table-wrap"><table><thead><tr><th>Recorded event / time</th><th>Previous → recorded revision / status</th><th>Exact evidence</th></tr></thead>
        <tbody>{history.records.map(r=><tr key={r.event_id}><td>{r.event_type}<br/>Stream {r.stream_sequence} · {r.recorded_at}<br/>{r.event_id}</td>
          <td>{transition(r.previous_version,r.current_version)}<br/>{transition(r.previous_status,r.current_status)}</td>
          <td>Object {displayed(r.object_id)}<br/>Turn {displayed(r.source_turn_id)}<br/>Evidence event {displayed(r.evidence_event_id)}<br/>Previous event {displayed(r.previous_event_id)}</td></tr>)}</tbody></table></div>}
      <div className="actions"><button className="secondary" disabled={!historyCursor} onClick={()=>{hide();setHistoryCursor(null);}}>Newest events</button>
        <button className="secondary" disabled={!history.next_before} onClick={()=>{hide();setHistoryCursor(history.next_before);}}>Older events</button></div>
      {more(history.truncated)}<p className="muted">Retained owner revisions and status transitions only. Numeric mood/rapport history and unavailable previous values remain unknown. Evidence IDs are not proof of current source eligibility.</p></div>
      {reflections&&<div className="panel"><h2>Persisted reflection metadata</h2><p>Observed {reflections.observed_at}</p>
        <div className="table-wrap"><table><thead><tr><th>Kind / review</th><th>Evidence / related proposal</th><th>Processing range / timestamp</th></tr></thead>
          <tbody>{reflections.records.map(r=><tr key={r.reflection_id}><td>{r.kind} · {r.review_status} · {r.review_version}<br/>{r.reflection_id}</td>
            <td>Turn {r.evidence_turn_id}<br/>Related {displayed(r.related_reflection_id)}<br/>Operation {r.operation_id}</td>
            <td>Conversation {r.conversation_id}<br/>Through {r.processed_through_sequence}<br/>{r.created_at}</td></tr>)}</tbody></table></div>
        {!reflections.records.length&&<p>No retained reflections on this page.</p>}
        <div className="actions"><button className="secondary" disabled={!reflectionCursor} onClick={()=>{hide();setReflectionCursor(null);}}>Newest reflections</button>
          <button className="secondary" disabled={!reflections.next_before} onClick={()=>{hide();setReflectionCursor(reflections.next_before);}}>Older reflections</button></div>
        {more(reflections.truncated)}</div>}
      <div className="panel"><h2>Private {labels[domain].toLowerCase()} projection</h2>
        <p>Requires live {domain} consent. Explicit read, no browser persistence. Maximum 30-second display with five-second exact-class and evidence reauthorization. Hide on tab change, navigation, denial or refresh.</p>
        {privateView?<button className="secondary" onClick={hide}>Hide private values</button>:
          <button disabled={privateBusy||busy} onClick={()=>void reveal()}>{privateBusy?"Reading…":"Read eligible private values"}</button>}
        {privateView&&<p className="muted">Observed {privateView.value.observed_at} · evidence revision {privateView.value.evidence_revision}</p>}
      </div>
      {privateView?.domain==="AFFECT"&&<AffectPanel value={privateView.value}/>}
      {privateView?.domain==="RELATIONSHIP"&&<RelationshipPanel value={privateView.value}/>}
      {privateView?.domain==="COGNITION"&&<PrivateReflections value={privateView.value} next={cursor=>{hide();setReflectionCursor(cursor);}}/>}
    </>}
  </section>;
}
