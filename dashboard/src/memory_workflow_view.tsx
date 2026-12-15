import { useEffect, useRef, useState } from "react";
import { denied, request } from "./api";
import type { InspectionSession } from "./api";
import { displayDuration, displayed } from "./persona_state";
import { UUID_PATTERN } from "./turns";
import { config, groups, groupViews, newQuery, pageMatches, privateStamp, goalForest, pinLabel, qualificationLabel } from "./memory_workflow";
import type { Detail, DetailValue, Fields, Goal, GoalNode, Page, PrivateView, Query, Row, Run, Scope, View, Versions } from "./memory_workflow";

const base="/memory-workflow";
const post=(body:unknown,signal:AbortSignal):RequestInit=>({method:"POST",body:JSON.stringify(body),signal});
const pretty=(key:string)=>key.replaceAll("_"," ");
const more=(value:boolean)=>value?<p className="notice">Bounded records; additional evidence may exist.</p>:null;
function FieldsView({fields}:{fields:Fields}){
  return <dl>{Object.entries(fields).map(([k,v])=><div key={k}><dt>{pretty(k)}</dt><dd>{displayed(v)}</dd></div>)}</dl>;
}
function EvidenceTable({records}:{records:Fields[]}){
  return records.length?<div className="table-wrap"><table><thead><tr>{Object.keys(records[0]).map(k=><th key={k}>{pretty(k)}</th>)}</tr></thead>
    <tbody>{records.map((r,i)=><tr key={i}>{Object.keys(records[0]).map(k=><td key={k}>{displayed(r[k])}</td>)}</tr>)}</tbody>
  </table></div>:<p>No retained records.</p>;
}

type Navigation=(view:View,related?:string)=>void;
type Inspect=(detail:Detail)=>void;
function RowActions({row,view,navigate,inspect}:{row:Row;view:View;navigate:Navigation;inspect:Inspect}){
  const id=row.id,m=row.metadata;
  switch(view){
    case "conversation":return <div className="actions">
      {(["turns","summaries","summary-jobs","cognitive-jobs","dialogue"] as const).map(v=><button key={v} className="secondary"
        onClick={()=>navigate(v,id)}>{config(v).label}</button>)}</div>;
    case "dialogue":return <button className="secondary" onClick={()=>navigate("dialogue-acts",id)}>Acts for this thread</button>;
    case "entities":return <div className="actions"><button className="secondary" onClick={()=>navigate("entity-relations",id)}>Related entities</button>
      <button className="secondary" onClick={()=>navigate("entity-links",id)}>Evidence links</button></div>;
    case "goals":return <div className="actions"><button className="secondary" onClick={()=>inspect({kind:"goal",id})}>Inspect goal evidence</button>
      <button className="secondary" onClick={()=>navigate("goals",id)}>Children</button>
      {typeof m.parent_goal_id==="string"&&m.parent_present===true&&<button className="secondary" onClick={()=>inspect({kind:"goal",id:m.parent_goal_id as string})}>Inspect exact parent</button>}
      {(["strategies","strategy-selections","goal-evidence","goal-relationships","tasks","procedures"] as const).map(v=><button key={v} className="secondary"
        onClick={()=>navigate(v,id)}>{config(v).label}</button>)}</div>;
    case "strategies":case "strategy-selections":case "goal-evidence":case "goal-relationships":
      return typeof m.goal_id==="string"?<button className="secondary" onClick={()=>inspect({kind:"goal",id:m.goal_id as string})}>Inspect exact goal</button>:null;
    case "tasks":return <button className="secondary" onClick={()=>navigate("runs",id)}>Procedure runs</button>;
    case "templates":return <button className="secondary" onClick={()=>inspect({kind:"versions",id,versionKind:"TEMPLATE",before:null})}>Template versions</button>;
    case "procedures":return <div className="actions"><button className="secondary" onClick={()=>inspect({kind:"versions",id,versionKind:"VARIANT",before:null})}>Variant revisions</button>
      {typeof m.template_id==="string"&&<button className="secondary" onClick={()=>inspect({kind:"versions",id:m.template_id as string,versionKind:"TEMPLATE",before:null})}>Template versions</button>}</div>;
    case "runs":return <button className="secondary" onClick={()=>inspect({kind:"run",id})}>Inspect steps & evidence</button>;
    default:return null;
  }
}
function RecordCard({row,view,navigate,inspect,privateRead=false}:{row:Row;view:View;navigate:Navigation;inspect:Inspect;privateRead?:boolean}){
  const m=row.metadata;
  return <article className="panel"><h3>{typeof m.memory_kind==="string"?m.memory_kind:config(view).label} · {row.id}</h3>
    <p className="muted">{row.at} · {qualificationLabel(row)}</p>
    <FieldsView fields={Object.fromEntries(config(view).primary.map(k=>[k,m[k]??null]))}/>
    {view==="goals"&&<p>Exact parent: {displayed(m.parent_goal_id)} · Parent present: {displayed(m.parent_present)}</p>}
    {view==="procedures"&&<p>Template pin: {pinLabel(m.pinned_template_version,m.template_head_version)}</p>}
    {view==="runs"&&<p>Template pin: {pinLabel(m.template_version,m.template_head_version)}; variant pin: {pinLabel(m.variant_revision,m.variant_head_revision)}</p>}
    <details><summary>All retained metadata & provenance</summary><FieldsView fields={m}/></details>
    {privateRead&&<><h4>Eligible private values</h4>{row.content?<FieldsView fields={row.content}/>:<p>WITHHELD — owner policy did not establish current private content.</p>}
      {row.content_truncated&&<p className="muted">Bounded excerpt; additional content is not returned.</p>}</>}
    <RowActions row={row} view={view} navigate={navigate} inspect={inspect}/>
  </article>;
}
function GoalTree({page,navigate,inspect}:{page:Page;navigate:Navigation;inspect:Inspect}){
  const graph=goalForest(page.records);
  function node(n:GoalNode){
    return <li key={n.row.id}><RecordCard row={n.row} view="goals" navigate={navigate} inspect={inspect}/>
      {!!n.children.length&&<ul>{n.children.map(node)}</ul>}</li>;
  }
  return <><p className="muted">Only exact parent edges within this page are drawn. Stored depth is not a substitute for an edge. A filtered or paginated result is not the whole hierarchy.</p>
    {graph.roots.length>0&&<ul>{graph.roots.map(node)}</ul>}
    {graph.unresolved.length>0&&<div className="panel"><h3>Unresolved or off-page ancestry</h3>
      {graph.unresolved.map(({row,reason})=><div key={row.id}><p><strong>{reason}</strong> — no root or inferred hierarchy drawn.</p>
        <RecordCard row={row} view="goals" navigate={navigate} inspect={inspect}/></div>)}</div>}</>;
}
function RunView({run,privateRead=false}:{run:Run;privateRead?:boolean}){
  return <><div className="panel"><h2>Procedure run</h2><p>Observed {run.observed_at}</p>
    <FieldsView fields={run.run}/><p>Branch state: {run.branch_state}. Execution authorized: false.</p>
    <p className="muted">Pinned definition and owner-qualified step progress. A reported completion or stored READY status is not execution permission.</p></div>
    <div className="panel"><h2>Step progress</h2>{run.steps.length===0?<p>No retained steps.</p>:
      <div className="table-wrap"><table><thead><tr><th>Position / executor</th><th>Stored status / revision</th><th>Source / verification</th><th>Last step event</th>
        {privateRead&&<th>Eligible pinned instruction</th>}</tr></thead>
        <tbody>{run.steps.map(s=><tr key={s.position}><td>{s.position} · {s.executor}</td><td>{s.status} · {s.version}</td>
          <td>Evidence current: {String(s.evidence_current)}<br/>Independently verified: {String(s.independently_verified)}</td>
          <td>{displayed(s.last_step_event_id)}</td>{privateRead&&<td>{s.content?<FieldsView fields={s.content}/>: "WITHHELD"}</td>}</tr>)}</tbody></table></div>}
      {more(run.truncated)}</div>
    {!privateRead&&<><div className="panel"><h2>Recorded step changes</h2><EvidenceTable records={run.step_events}/>{more(run.events_truncated)}</div>
      <div className="panel"><h2>Retained ALIGN-01 findings</h2><EvidenceTable records={run.alignment_checks}/>{more(run.alignment_truncated)}
        <p>Historical epoch and version pins; not a new alignment or admission check.</p></div></>}</>;
}
function DetailPanel({detail,inspect,navigate}:{detail:DetailValue;inspect:Inspect;navigate:Navigation}){
  if(detail.kind==="run")return <RunView run={detail.value}/>;
  if(detail.kind==="versions"){
    const v=detail.value;
    return <div className="panel"><h2>{v.kind==="TEMPLATE"?"Shared template versions":"Personal variant revisions"}</h2>
      <p>{v.target_id} · Observed head {v.current_version} · {v.observed_at}</p>
      <EvidenceTable records={v.records}/>{more(v.truncated)}
      <button className="secondary" onClick={()=>inspect({kind:"versions",id:v.target_id,versionKind:v.kind,before:null})}>Newest</button>{" "}
      <button className="secondary" disabled={!v.next_before} onClick={()=>inspect({kind:"versions",id:v.target_id,versionKind:v.kind,before:v.next_before})}>Older versions</button>
      <p className="muted">A shared template's publisher identity, source evidence and definition text are not exposed.</p></div>;
  }
  const v=detail.value;
  return <><div className="panel"><h2>Exact goal owner evidence</h2><p>Observed {v.observed_at}</p><FieldsView fields={v.goal}/>
    <p>Alignment: {v.alignment_decision} · {v.alignment_reason}. Direct origin current: {displayed(v.direct_origin_current)}.</p>
    <details><summary>Observed alignment version pins</summary><FieldsView fields={v.alignment_versions}/></details>
    <p>Achievement: {v.achievement_status} · Effective achievement: {String(v.effective_achievement)}.</p>
    <FieldsView fields={v.lifecycle}/><p>Execution authorized: false.</p>
    {typeof v.goal.goal_id==="string"&&<div className="actions">
      {(["goals","strategies","strategy-selections","goal-evidence","goal-relationships","tasks","procedures"] as const).map(k=><button key={k}
        className="secondary" onClick={()=>navigate(k,v.goal.goal_id as string)}>{k==="goals"?"Browse children":config(k).label}</button>)}</div>}</div>
    <div className="panel"><h3>Retained outcome assessments</h3><EvidenceTable records={v.recorded_assessments}/>{more(v.assessments_truncated)}
      <h3>Latest owner-qualified assessment</h3>{v.latest_effective_assessment?<FieldsView fields={v.latest_effective_assessment}/>:<p>NOT_RECORDED</p>}
      <h3>Latest retained closure</h3>{v.latest_recorded_closure?<FieldsView fields={v.latest_recorded_closure}/>:<p>NOT_RECORDED</p>}
      <p>Historical findings and current owner source checks do not grant work or prove an outcome beyond recorded evidence.</p></div></>;
}

export function MemoryWorkflow({session,onDenied}:{session:InspectionSession;onDenied:()=>void}){
  const [query,setQuery]=useState<Query>(()=>newQuery("memory"));
  const [related,setRelated]=useState("");
  const [detail,setDetail]=useState<Detail|null>(null);
  const [page,setPage]=useState<Page|null>(null);
  const [detailValue,setDetailValue]=useState<DetailValue|null>(null);
  const [privateView,setPrivateView]=useState<PrivateView|null>(null);
  const [notice,setNotice]=useState("");
  const [busy,setBusy]=useState(true);
  const [privateBusy,setPrivateBusy]=useState(false);
  const [revision,setRevision]=useState(0);
  const privateController=useRef<AbortController|null>(null);
  const deadline=useRef<ReturnType<typeof setTimeout>|null>(null);
  function hide(){
    privateController.current?.abort();privateController.current=null;
    if(deadline.current!==null){clearTimeout(deadline.current);deadline.current=null;}
    setPrivateView(null);setPrivateBusy(false);
  }
  function change(q:Query){
    hide();setPage(null);setDetailValue(null);setDetail(null);setQuery(q);setRelated(q.related_id??"");
    setRevision(n=>n+1);
  }
  const navigate:Navigation=(view,id)=>change(newQuery(view,id??null));
  const inspect:Inspect=d=>{hide();setPage(null);setDetailValue(null);setDetail(d);setRevision(n=>n+1);};
  function refresh(){hide();setPage(null);setDetailValue(null);setRevision(n=>n+1);}
  useEffect(()=>{
    const c=new AbortController();let timer:ReturnType<typeof setTimeout>;
    hide();setPage(null);setDetailValue(null);setBusy(true);setNotice("");
    function failed(e:unknown){
      if(c.signal.aborted)return;
      hide();setPage(null);setDetailValue(null);setBusy(false);
      if(denied(e))onDenied();else setNotice("Inspection unavailable. Display cleared; refresh to reconnect.");
    }
    async function read(){
      try{
        if(detail){
          let value:DetailValue;
          if(detail.kind==="goal")value={kind:"goal",value:await request<Goal>(base+"/goal",post({goal_id:detail.id},c.signal))};
          else if(detail.kind==="run")value={kind:"run",value:await request<Run>(base+"/run",post({run_id:detail.id},c.signal))};
          else value={kind:"versions",value:await request<Versions>(base+"/versions",post({kind:detail.versionKind,target_id:detail.id,before:detail.before},c.signal))};
          if(c.signal.aborted)return;
          if(value.value.instance_id!==session.instance_id||
             (value.kind==="goal"&&value.value.goal.goal_id!==detail.id)||
             (value.kind==="run"&&(value.value.run.run_id!==detail.id||value.value.content_scope!==null||value.value.steps.some(s=>s.content!==null)))||
             (value.kind==="versions"&&(value.value.target_id!==detail.id||detail.kind!=="versions"||value.value.kind!==detail.versionKind)))
            throw new Error("scope mismatch");
          setDetailValue(value);
        }else{
          const value=await request<Page>(base+"/page",post(query,c.signal));
          if(c.signal.aborted)return;
          if(!pageMatches(value,query,session.instance_id,false))throw new Error("scope mismatch");
          setPage(value);
        }
        setBusy(false);timer=setTimeout(check,5000);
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
    const visibility=()=>{if(document.hidden)hide();};
    document.addEventListener("visibilitychange",visibility);
    void read();
    return()=>{c.abort();clearTimeout(timer);privateController.current?.abort();privateController.current=null;
      if(deadline.current!==null){clearTimeout(deadline.current);deadline.current=null;}
      document.removeEventListener("visibilitychange",visibility);};
  },[session,query,detail,revision,onDenied]);
  const scope:Scope|undefined=detail?.kind==="run"?"WORKFLOW":detail?undefined:config(query.view).scope;
  useEffect(()=>{
    if(!privateView||!scope)return;
    const c=new AbortController();let timer:ReturnType<typeof setTimeout>;
    const stamp=privateStamp(privateView,session.instance_id,scope);
    if(!stamp){hide();return;}
    async function check(){
      try{
        if(!stamp)return;
        const v=await request<{instance_id:string;valid:boolean}>(base+"/access",post({
          domain:scope,evidence_revision:stamp.evidence_revision,display_until:stamp.display_until},c.signal));
        if(c.signal.aborted)return;
        if(v.instance_id!==session.instance_id||!v.valid){hide();setNotice("Private evidence changed or expired. Read again.");return;}
        timer=setTimeout(check,5000);
      }catch{if(!c.signal.aborted){hide();setNotice("Private access ended or unavailable. Private display cleared.");}}
    }
    timer=setTimeout(check,5000);
    return()=>{c.abort();clearTimeout(timer);};
  },[privateView,scope,session]);
  async function reveal(){
    if(!scope||privateController.current||busy)return;
    const c=new AbortController();privateController.current=c;setPrivateBusy(true);setNotice("");
    const start=performance.now();
    try{
      let value:PrivateView;
      if(detail?.kind==="run"){
        const v=await request<Run>(base+"/run/private",post({run_id:detail.id},c.signal));
        if(v.run.run_id!==detail.id||v.execution_authorized!==false)throw new Error("run mismatch");
        value={kind:"run",value:v};
      }else{
        const v=await request<Page>(base+"/private",post(query,c.signal));
        if(!pageMatches(v,query,session.instance_id,true))throw new Error("page mismatch");
        value={kind:"page",value:v};
      }
      if(c.signal.aborted||privateController.current!==c)return;
      const stamp=privateStamp(value,session.instance_id,scope);
      if(!stamp)throw new Error("private scope mismatch");
      const ms=displayDuration(stamp,performance.now()-start);
      if(ms<=0||document.hidden){hide();return;}
      setPrivateView(value);deadline.current=setTimeout(()=>{hide();setNotice("Private display expired. Read again.");},ms);
    }catch(e){
      if(!c.signal.aborted){hide();setNotice(denied(e)?"Exact private consent required or source evidence unavailable.":"Private inspection unavailable.");}
    }finally{
      if(privateController.current===c){privateController.current=null;setPrivateBusy(false);}
    }
  }
  const viewConfig=config(query.view);
  return <section><p className="eyebrow">AUTHORIZED INSPECTION</p><h1>Memory & workflow</h1>
    <p className="muted">Existing owner records only. No reprocessing, inferred hierarchy, new memory or execution authorization.</p>
    <div className="actions">{groups.map(g=><button key={g} className="secondary" aria-pressed={!detail&&viewConfig.group===g}
      onClick={()=>navigate(groupViews(g)[0])}>{g}</button>)}<button className="secondary" onClick={refresh}>Refresh</button></div>
    {detail?<p><button className="secondary" onClick={()=>change(query)}>Return to browser page</button></p>:<div className="panel">
      <label>Category<select value={query.view} onChange={e=>navigate(e.target.value as View)}>
        {groupViews(viewConfig.group).map(v=><option key={v} value={v}>{config(v).label}</option>)}</select></label>
      {query.view==="memory"&&<label>Memory kind<select value={query.memory_kind??""}
        onChange={e=>change({...query,before:null,memory_kind:(e.target.value||null) as Query["memory_kind"]})}>
        <option value="">All kinds</option><option>FACT</option><option>PREFERENCE</option><option>PERSONAL_MEANING</option></select></label>}
      {viewConfig.state&&<label>Stored-state filter<select value={query.state} onChange={e=>change({...query,before:null,state:e.target.value as Query["state"]})}>
        <option value="ALL">All stored states</option><option value="ACTIVE">Recorded active / pending</option><option value="HISTORY">Other / historical</option></select></label>}
      {viewConfig.related&&<form onSubmit={e=>{e.preventDefault();if(!related.trim()||UUID_PATTERN.test(related.trim()))
        change({...query,before:null,related_id:related.trim().toLowerCase()||null});}}>
        <label>{viewConfig.related} UUID (optional)<input value={related} onChange={e=>setRelated(e.target.value)}
          maxLength={36} autoComplete="off" spellCheck={false}/></label>
        <button type="submit" disabled={!!related.trim()&&!UUID_PATTERN.test(related.trim())}>Apply exact relation filter</button>{" "}
        <button type="button" className="secondary" onClick={()=>change({...query,before:null,related_id:null})}>Clear filter</button></form>}
      <p className="muted">Category and state filters are stored classifications, not claims of currently actionable records.</p>
    </div>}
    {busy&&<p role="status">Reading scoped records…</p>}{notice&&<p role="status" className="notice">{notice}</p>}
    {page&&<><p>Observed {page.observed_at} · {page.records.length} records · Evidence revision {displayed(page.evidence_revision)}</p>
      {query.view==="conversation"&&<p className="muted">Summary and cognitive watermarks are independent owner progress markers. Next sequence is allocation state, not proof every earlier turn is delivered or eligible.</p>}
      {query.view==="summaries"&&<p className="muted">Range currentness is checked with the stored source set. Stale summary text stays withheld; no regeneration.</p>}
      {query.view==="memory"&&<p className="muted">Privacy, content disposition, expiry and erasure-request status are independent of stored ACTIVE state. A pending request is not an erasure certificate.</p>}
      {query.view==="strategy-selections"&&<p className="muted">Latest recorded selection is distinct from current source qualification. No prior selection is revived when its successor is stale.</p>}
      {!page.records.length?<p>No retained records on this page.</p>:query.view==="goals"?<GoalTree page={page} navigate={navigate} inspect={inspect}/>:
        page.records.map(row=><RecordCard key={row.id} row={row} view={page.view} navigate={navigate} inspect={inspect}/>)}
      <div className="actions"><button className="secondary" disabled={!query.before} onClick={()=>change({...query,before:null})}>Newest records</button>
        <button className="secondary" disabled={!page.next_before} onClick={()=>change({...query,before:page.next_before})}>Older records</button></div>{more(page.truncated)}</>}
    {detailValue&&<DetailPanel detail={detailValue} inspect={inspect} navigate={navigate}/>}
    {(page||detailValue)&&scope&&<div className="panel"><h2>Private projection</h2>
      <p>Requires live {scope} consent. Explicit read of this exact page or run, no persistence. Display expires in at most 30 seconds; exact-class and evidence reauthorization every five seconds.</p>
      {privateView?<button className="secondary" onClick={hide}>Hide private values</button>:
        <button disabled={privateBusy||busy} onClick={()=>void reveal()}>{privateBusy?"Reading…":"Read eligible private values"}</button>}
      {privateView&&<p className="muted">Separate owner snapshot observed {privateView.value.observed_at} · evidence revision {displayed(privateView.value.evidence_revision)}</p>}
    </div>}
    {privateView?.kind==="page"&&<div className="panel"><h2>Private page</h2>
      {privateView.value.records.map(row=><RecordCard key={row.id} row={row} view={privateView.value.view}
        navigate={navigate} inspect={inspect} privateRead/>)}
      {!privateView.value.records.length&&<p>No retained records on this private page.</p>}
      {more(privateView.value.truncated)}
      <button className="secondary" disabled={!privateView.value.next_before}
        onClick={()=>change({...query,before:privateView.value.next_before})}>Older private-page records (read again)</button></div>}
    {privateView?.kind==="run"&&<RunView run={privateView.value} privateRead/>}
  </section>;
}
