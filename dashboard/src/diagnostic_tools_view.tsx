import { useEffect, useRef, useState } from "react";
import { denied, request } from "./api";
import type { InspectionSession } from "./api";
import { UUID_PATTERN } from "./turns";
import { domains, levels, initialQuery, logPage, metadataExport, failureLabel, currentLevelChange } from "./diagnostic_tools";
import type { Domain, Level, LogQuery, LogPage, Export, FailureQuery, Failures, LevelSnapshot, LevelChange, LevelResult } from "./diagnostic_tools";

const show=(v:string|number|boolean|null|undefined)=>v==null?"NOT_RECORDED":String(v);
const post=(body:unknown,signal:AbortSignal):RequestInit=>({method:"POST",body:JSON.stringify(body),signal});
const prefix="/diagnostics";
const localTime=(iso:string|null)=>{if(!iso)return "";const date=new Date(iso);return new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16);};

export function DiagnosticLevels({onDenied}:{onDenied:()=>void}){
  const [snapshot,setSnapshot]=useState<LevelSnapshot|null>(null);
  const [level,setLevel]=useState<Level>("INFO");
  const [confirm,setConfirm]=useState<LevelChange|null>(null);
  const [notice,setNotice]=useState("");
  const [busy,setBusy]=useState(false);
  const pending=useRef(false);
  const active=useRef<AbortController|null>(null);
  const revision=useRef(0);
  useEffect(()=>{
    const c=new AbortController();active.current=c;
    let timer:ReturnType<typeof setTimeout>;
    async function read(){
      const generation=revision.current;
      if(!pending.current){
        try{
          const value=await request<LevelSnapshot|null>("/runtime/diagnostics",{signal:c.signal});
          if(!c.signal.aborted&&generation===revision.current){
            if(value?.raw_content_enabled!==false&&value!==null)throw new Error("invalid scope");
            setSnapshot(value);
          }
        }catch(e){
          if(!c.signal.aborted&&generation===revision.current){
            setSnapshot(null);setConfirm(null);
            if(denied(e)){onDenied();return;}
            setNotice("Diagnostic level readback unavailable.");
          }
        }
      }
      if(!c.signal.aborted)timer=setTimeout(read,5000);
    }
    void read();
    return()=>{c.abort();clearTimeout(timer);active.current=null;};
  },[onDenied]);
  function prepare(){
    if(!snapshot||snapshot.application_control!=="SUPPORTED"||pending.current)return;
    setConfirm({expected_epoch:snapshot.epoch,expected_revision:snapshot.revision,level});
  }
  async function apply(){
    const c=active.current;
    if(!c||!confirm||pending.current||!currentLevelChange(snapshot,confirm))return;
    const change=confirm;
    pending.current=true;revision.current++;setBusy(true);setConfirm(null);setNotice("");
    try{
      const result=await request<LevelResult>("/runtime/diagnostics/action",post({...change,confirmed:true},c.signal));
      if(c.signal.aborted)return;
      if(result.snapshot&&result.snapshot.raw_content_enabled!==false)throw new Error("invalid readback");
      if((result.outcome==="APPLIED"||result.outcome==="NO_CHANGE")&&
         (result.snapshot?.epoch!==change.expected_epoch||result.snapshot.effective_level!==change.level))
        throw new Error("invalid readback");
      setSnapshot(result.snapshot);
      setNotice(result.outcome==="APPLIED"||result.outcome==="NO_CHANGE"?
        "Owner readback: "+result.snapshot?.effective_level+". "+result.outcome:
        "Owner result: "+result.outcome+". Read current state before a new change.");
    }catch(e){
      if(!c.signal.aborted){
        setSnapshot(null);
        if(denied(e))onDenied();else setNotice("Change result unavailable; it may have been accepted. No automatic retry.");
      }
    }finally{
      pending.current=false;
      if(!c.signal.aborted)setBusy(false);
    }
  }
  return <section><p className="eyebrow">LOCAL OPERATOR / PROCESS MANAGEMENT</p><h1>Diagnostic configuration</h1>
    <p>Changes the running application's actual metadata threshold only. No private capture, worker restart or collection opt-in. Runtime restart reloads the configured startup level.</p>
    {notice&&<p role="status" className="notice">{notice}</p>}
    <div className="panel"><h2>Effective level</h2>
      {!snapshot?<p>NOT_AVAILABLE — stopped, older or unreachable supervisor; no effective level inferred.</p>:<>
        <dl><dt>Application threshold</dt><dd>{show(snapshot.effective_level)}</dd><dt>Live adjustment</dt><dd>{snapshot.application_control}</dd>
          <dt>Runtime epoch / revision</dt><dd>{snapshot.epoch} / {snapshot.revision}</dd><dt>Private content enabled</dt><dd>No</dd></dl>
        <label>New application level<select value={level} disabled={busy||!!confirm||snapshot.application_control!=="SUPPORTED"}
          onChange={e=>setLevel(e.target.value as Level)}>{levels.map(l=><option key={l}>{l}</option>)}</select></label>
        {!confirm&&<button disabled={busy||snapshot.application_control!=="SUPPORTED"} onClick={prepare}>Preview level change</button>}
        {confirm&&<div className="confirmation"><p>Confirm application metadata level {confirm.level} for runtime epoch {confirm.expected_epoch}, revision {confirm.expected_revision}?</p>
          {!currentLevelChange(snapshot,confirm)&&<p>Observed runtime changed. Prepare a new confirmation.</p>}
          <button disabled={busy||!currentLevelChange(snapshot,confirm)} onClick={()=>void apply()}>Confirm change</button>{" "}
          <button className="secondary" disabled={busy} onClick={()=>setConfirm(null)}>Cancel</button></div>}
      </>}
    </div>
    <div className="panel"><h2>Worker producer support</h2>
      {!snapshot?<p>NOT_AVAILABLE</p>:<table><thead><tr><th>Registered role</th><th>Startup configuration</th><th>Live adjustment</th><th>Effective level</th></tr></thead>
        <tbody>{snapshot.workers.map(w=><tr key={w.role}><td>{w.role}</td><td>{w.configured?"Configured":"Not opted in"}</td>
          <td>{w.live_adjustment}</td><td>NOT_RECORDED</td></tr>)}</tbody></table>}
      <p className="muted">Worker subprocesses have no live readback/control protocol. Their startup environment is not proof of effective level.</p></div>
    <div className="panel"><h2>Runtime level-change audit</h2>
      <p>Same-UID operator, retained for this runtime only. Not a durable owner receipt or a record of browser delivery.</p>
      {!snapshot?.audit.length?<p>No retained attempts.</p>:<div className="table-wrap"><table><thead><tr><th>Sequence / recorded time</th><th>Previous / requested / effective</th><th>Outcome / revision</th></tr></thead>
        <tbody>{[...snapshot.audit].reverse().map(a=><tr key={a.sequence}><td>{a.sequence}<br/>{a.recorded_at}</td>
          <td>{show(a.previous_level)} / {a.requested_level} / {show(a.effective_level)}</td><td>{a.outcome} · {a.revision}<br/>{a.authority}</td></tr>)}</tbody></table></div>}
      {snapshot?.audit_truncated&&<p>Older attempts evicted from the 32-entry runtime journal.</p>}</div>
  </section>;
}

type Props={session:InspectionSession;onDenied:()=>void;onTurn:(id:string)=>void};
export function DiagnosticTools({session,onDenied,onTurn}:Props){
  const [mode,setMode]=useState<"logs"|"failures">("logs");
  const [draft,setDraft]=useState<LogQuery>(initialQuery);
  const [query,setQuery]=useState<LogQuery>(initialQuery);
  const [failureQuery,setFailureQuery]=useState<FailureQuery>({operation_before:null,model_before:null});
  const [page,setPage]=useState<LogPage|null>(null);
  const [failures,setFailures]=useState<Failures|null>(null);
  const [busy,setBusy]=useState(true);
  const [exporting,setExporting]=useState(false);
  const [confirmExport,setConfirmExport]=useState(false);
  const [notice,setNotice]=useState("");
  const [refresh,setRefresh]=useState(0);
  const exportController=useRef<AbortController|null>(null);
  function reset(){
    exportController.current?.abort();exportController.current=null;setExporting(false);setConfirmExport(false);
    setPage(null);setFailures(null);
  }
  function applyQuery(q:LogQuery){
    reset();setMode("logs");setQuery(q);setRefresh(n=>n+1);
  }
  function failurePage(q:FailureQuery){
    reset();setMode("failures");setFailureQuery(q);setRefresh(n=>n+1);
  }
  useEffect(()=>{
    const c=new AbortController();let timer:ReturnType<typeof setTimeout>;
    reset();setBusy(true);setNotice("");
    function failed(e:unknown){
      if(c.signal.aborted)return;
      reset();setBusy(false);
      if(denied(e))onDenied();else setNotice("Inspection unavailable or cursor invalid. Refresh or reset to the first page.");
    }
    async function read(){
      try{
        if(mode==="logs"){
          const v=await request<LogPage>(prefix+"/page",post(query,c.signal));
          if(c.signal.aborted)return;
          setPage(logPage(v,session.instance_id,query));
        }else{
          const v=await request<Failures>(prefix+"/failures",post(failureQuery,c.signal));
          if(c.signal.aborted)return;
          if(v.instance_id!==session.instance_id||v.operations.length>32||v.model_dispatches.length>32)
            throw new Error("invalid failure page");
          setFailures(v);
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
    void read();
    return()=>{c.abort();clearTimeout(timer);exportController.current?.abort();exportController.current=null;};
  },[session,mode,query,failureQuery,refresh,onDenied]);
  const idsValid=[draft.trace_id,draft.turn_id,draft.operation_id].every(id=>id===null||UUID_PATTERN.test(id));
  function submitFilters(){
    if(!idsValid)return;
    const lower=(v:string|null)=>v?.toLowerCase()??null;
    applyQuery({...draft,after:"0",trace_id:lower(draft.trace_id),turn_id:lower(draft.turn_id),operation_id:lower(draft.operation_id)});
  }
  function inspectOperation(id:string){
    const q={...initialQuery(),operation_id:id};
    setDraft(q);applyQuery(q);
  }
  async function download(){
    if(!page||!confirmExport||exportController.current||busy)return;
    const c=new AbortController();exportController.current=c;setExporting(true);setNotice("");
    try{
      const raw=await request<Export>(prefix+"/export",post({query,confirmed:true},c.signal));
      if(c.signal.aborted||exportController.current!==c)return;
      const data=metadataExport(raw,session.instance_id,query);
      const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)+"\n"],{type:"application/json"}));
      try{
        const a=document.createElement("a");a.href=url;a.download="persona-diagnostics.json";
        document.body.append(a);a.click();a.remove();
        setNotice("Authorized metadata snapshot prepared for download. Saved copies are outside runtime retention.");
      }finally{URL.revokeObjectURL(url);}
    }catch(e){
      if(!c.signal.aborted){
        if(denied(e)){reset();onDenied();}else setNotice("Export unavailable; no file prepared.");
      }
    }finally{
      if(exportController.current===c){exportController.current=null;setExporting(false);setConfirmExport(false);}
    }
  }
  return <section><p className="eyebrow">AUTHORIZED INSPECTION / COLLECTED METADATA</p><h1>Logs & failures</h1>
    <div className="actions"><button className="secondary" aria-pressed={mode==="logs"} onClick={()=>applyQuery(query)}>Filtered logs</button>
      <button className="secondary" aria-pressed={mode==="failures"} onClick={()=>failurePage(failureQuery)}>Failure overview</button>
      <button className="secondary" onClick={()=>{reset();setRefresh(n=>n+1);}}>Refresh</button></div>
    {notice&&<p role="status" className="notice">{notice}</p>}{busy&&<p role="status">Reading scoped records…</p>}
    {mode==="logs"&&<><form onSubmit={e=>{e.preventDefault();submitFilters();}}>
      <label>Minimum severity<select value={draft.minimum_level} onChange={e=>setDraft({...draft,minimum_level:e.target.value as Level})}>
        {levels.map(l=><option key={l}>{l}</option>)}</select></label>
      <label>Domain<select value={draft.domain??""} onChange={e=>setDraft({...draft,domain:(e.target.value||null) as Domain|null})}>
        <option value="">All domains</option>{domains.map(d=><option key={d}>{d}</option>)}</select></label>
      {(["trace_id","turn_id","operation_id"] as const).map(k=><label key={k}>{k.replaceAll("_"," ")} (optional)
        <input value={draft[k]??""} maxLength={36} autoComplete="off" spellCheck={false}
          onChange={e=>setDraft({...draft,[k]:e.target.value.trim()||null})}/></label>)}
      <label>Recorded at or after (optional, local time)<input type="datetime-local" value={localTime(draft.since)}
        onChange={e=>setDraft({...draft,since:e.target.value&&Number.isFinite(Date.parse(e.target.value))?new Date(e.target.value).toISOString():null})}/></label>
      <div className="actions"><button type="submit" disabled={!idsValid||exporting}>Apply exact filters</button>
        <button className="secondary" type="button" onClick={()=>{const q=initialQuery();setDraft(q);applyQuery(q);}}>Reset filters</button></div></form>
      {page&&<div className="panel"><h2>Collected diagnostic page</h2>
        <p>Scanned cursor {query.after} → {page.next_after} / watermark {page.high_watermark}. Filtered out {page.filtered}; unavailable collected {page.unavailable_collected}.</p>
        <p>Applied filters: {query.minimum_level} and above · domain {query.domain??"All"} · trace {query.trace_id??"All"} · turn {query.turn_id??"All"} · operation {query.operation_id??"All"} · since {query.since??"Any retained time"}.</p>
        <p className="muted">A page scans up to 64 retained rows before filtering. Empty filtered pages can have a continuation. Gaps do not measure producer-side loss. New records can arrive later.</p>
        {!page.records.length?<p>No matching retained records in this scan.</p>:<div className="table-wrap"><table><thead><tr>
          <th>Sequence / time</th><th>Severity / domain / code</th><th>Outcome / reason</th><th>Correlation / duration</th></tr></thead><tbody>
          {page.records.map(r=><tr key={r.record_id}><td>{r.collection_sequence}<br/>{r.recorded_at}</td>
            <td>{levels[[5,10,20,30,40].indexOf(r.severity)]} · {r.domain}<br/>{r.code}</td><td>{r.outcome}<br/>{r.reason}</td>
            <td className="identifier">Trace {r.trace_id}<br/>Record {r.record_id}<br/>Operation {show(r.operation_id)}<br/>Duration {r.duration_ms===null?"NOT_MEASURED":r.duration_ms+" ms"}
              {r.turn_id&&<><br/><button className="secondary" onClick={()=>onTurn(r.turn_id!)}>Inspect turn</button></>}</td></tr>)}</tbody></table></div>}
        <div className="actions"><button className="secondary" disabled={query.after==="0"||exporting} onClick={()=>applyQuery({...query,after:"0"})}>First scan</button>
          <button className="secondary" disabled={!page.has_more||exporting} onClick={()=>applyQuery({...query,after:page.next_after})}>Next scan</button>
          <button className="secondary" disabled={exporting||confirmExport} onClick={()=>setConfirmExport(true)}>Export page metadata</button></div>
        {confirmExport&&<div className="confirmation"><p>Read the exact filtered cursor again and export at most 64 metadata records as JSON? The snapshot may differ from the displayed page. Correlation IDs and timestamps may be sensitive; store and share the file deliberately. No prompts, private text, source content or provider error strings are included.</p>
          <button disabled={exporting} onClick={()=>void download()}>Confirm JSON export</button>{" "}
          <button className="secondary" disabled={exporting} onClick={()=>setConfirmExport(false)}>Cancel</button></div>}
      </div>}</>}
    {mode==="failures"&&failures&&<><div className="panel"><h2>Failed operations and unknown external outcomes</h2><p>Observed {failures.observed_at}</p>
      {!failures.operations.length?<p>No retained records on this page.</p>:failures.operations.map(o=><article className="panel" key={o.operation_id}>
        <h3>{failureLabel(o.status)}</h3><p>{o.operation_id} · task {show(o.task_id)}</p>
        <p>{o.effect_class} / {o.effect_status} · attempts {o.attempt_count}/{o.max_attempts} · claim {o.claim_generation}</p>
        <p>Created {o.created_at} · updated {o.updated_at}. Stored error present: {String(o.error_reference_present)}.</p>
        <p>Sanitized owner failure category: {show(o.failure_category)}</p>
        {o.last_failure_observation?<p>Latest retained failed observation: {o.last_failure_observation.code} / {o.last_failure_observation.reason}
          <br/>{o.last_failure_observation.recorded_at} · trace {o.last_failure_observation.trace_id} · record {o.last_failure_observation.record_id}</p>:null}
        <button className="secondary" onClick={()=>inspectOperation(o.operation_id)}>Filter operation logs</button>
      </article>)}
      <p className="muted">A retained failed observation may relate to an earlier attempt, not the terminal cause. No raw error text or automatic retry.</p>
      <div className="actions"><button className="secondary" disabled={!failureQuery.operation_before} onClick={()=>failurePage({...failureQuery,operation_before:null})}>Newest operations</button>
        <button className="secondary" disabled={!failures.operation_next_before} onClick={()=>failurePage({...failureQuery,operation_before:failures.operation_next_before})}>Older operations</button></div></div>
      <div className="panel"><h2>Model dispatch failures, denials and confirmed stops</h2>
        {!failures.model_dispatches.length?<p>No retained records on this page.</p>:<div className="table-wrap"><table><thead><tr><th>Dispatch / source</th><th>Owner status / reason</th><th>Recorded times / duration</th></tr></thead>
          <tbody>{failures.model_dispatches.map(d=><tr key={d.dispatch_id}><td className="identifier">{d.dispatch_id}<br/>{d.source_kind} {d.source_id}<br/>Profile {show(d.profile_id)}</td>
            <td>{d.status} · {d.reason}</td><td>{d.created_at}<br/>{show(d.finished_at)}<br/>{show(d.invocation_duration_ms)} ms
              {d.source_kind==="TURN"&&<><br/><button className="secondary" onClick={()=>onTurn(d.source_id)}>Inspect turn</button></>}</td></tr>)}</tbody></table></div>}
        <p className="muted">Admission rejection, invocation failure and confirmed stop are different owner outcomes. No provider exception body is returned.</p>
        <div className="actions"><button className="secondary" disabled={!failureQuery.model_before} onClick={()=>failurePage({...failureQuery,model_before:null})}>Newest dispatches</button>
          <button className="secondary" disabled={!failures.model_next_before} onClick={()=>failurePage({...failureQuery,model_before:failures.model_next_before})}>Older dispatches</button></div>
      </div></>}
  </section>;
}
