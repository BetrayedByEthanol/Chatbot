import { useEffect, useRef, useState } from "react";
import { denied, request, RequestError } from "./api";
import { metadata, duration } from "./turns";
import { retrievalStage, score, dispatchLabel, evidenceLabel } from "./context_diagnostics";
import type { ContextView, Processing, Dispatch, Allocation, CandidateContent } from "./context_diagnostics";

const at=(s:string|null)=>s??"NOT_RECORDED";

function AllocationView({value}:{value:Allocation|null}){
  if(!value)return <p>Allocation: NOT_RECORDED.</p>;
  return <div>
    <p>{value.basis} · {value.message_count} messages · {value.message_chars.toLocaleString()} message characters ·
      {value.schema_chars.toLocaleString()} separate schema characters</p>
    <div className="table-wrap"><table><thead><tr><th>Recorded category</th><th>Characters</th><th>Recorded category limit (characters)</th></tr></thead>
      <tbody>{Array.from(new Set([...Object.keys(value.categories),...Object.keys(value.category_limits_chars)])).map(k=>
        <tr key={k}><td>{k}</td><td>{value.categories[k]?.toLocaleString()??"NOT_RECORDED"}</td>
          <td>{value.category_limits_chars[k]?.toLocaleString()??"NOT_RECORDED"}</td></tr>)}</tbody></table></div>
    <p className="muted">Character attribution is dispatch-specific. Role counts are the actual accounting fallback, not inferred semantic categories.
      Provider token counts cannot be divided among these categories.</p>
  </div>;
}

function DispatchView({d}:{d:Dispatch}){
  return <article className="panel">
    <h3>{d.workload??"Unspecified workload"} · {d.status} · {d.reason}</h3>
    <p>{dispatchLabel(d)}</p>
    <dl><dt>Dispatch</dt><dd>{d.dispatch_id}</dd><dt>Source</dt><dd>{d.source_kind} · {d.source_id}</dd>
      <dt>Profile / provider IDs</dt><dd>{metadata(d.profile_id)} / {metadata(d.provider_id)}</dd>
      <dt>Registry / budget revisions</dt><dd>{metadata(d.registry_revision)} / {metadata(d.budget_policy_revision)}</dd>
      <dt>Routing / capability / data</dt><dd>{metadata(d.routing_mode)} · {d.capability} · {d.data_class}</dd>
      <dt>Admission / finish</dt><dd>{at(d.created_at)} / {at(d.finished_at)}</dd>
      <dt>Owner commit / result</dt><dd>{at(d.owner_committed_at)} / {metadata(d.owner_result_id)}</dd>
      <dt>Measured invocation duration</dt><dd>{duration(d.invocation_duration_ms)}</dd>
      <dt>Admission characters / output token limit</dt><dd>{d.context_chars} / {metadata(d.output_tokens)}</dd>
      <dt>Input bound kind</dt><dd>{metadata(d.input_bound_kind)}</dd>
      <dt>Reserved input / output tokens</dt><dd>{metadata(d.input_tokens_reserved)} / {metadata(d.output_tokens_reserved)}</dd>
      <dt>Reported input / output tokens</dt><dd>{metadata(d.input_tokens_reported)} / {metadata(d.output_tokens_reported)}</dd>
      <dt>Reported cached input / reasoning output subsets</dt><dd>{metadata(d.cached_input_tokens_reported)} / {metadata(d.reasoning_output_tokens_reported)}</dd>
      <dt>Recorded soft-limit findings</dt><dd>{d.soft_limit_findings}</dd></dl>
    <h4>Recorded ordered routing decisions</h4>
    {!d.decisions.length?<p>NOT_RECORDED — no candidate decisions in this dispatch record.</p>:
      <div className="table-wrap"><table><thead><tr><th>Order</th><th>Profile / provider</th><th>Decision</th><th>Optional enrichment</th></tr></thead>
        <tbody>{d.decisions.map((r,i)=><tr key={r.profile_id+":"+i}><td>{i+1}</td>
          <td className="identifier">{r.profile_id}<br/>{r.provider_id}</td><td>{r.reason}</td>
          <td>{metadata(r.optional_enrichment)}</td></tr>)}</tbody></table></div>}
    <p className="muted">This is the stored admission evaluation at the recorded revision, not a new route plan.
      Selected candidates, lower preferences and rejected attempts do not establish an invocation.
      A rejected budget attempt can retain a proposed profile identity. No retry or route reevaluation occurs here.</p>
    <h4>Recorded context allocation</h4><AllocationView value={d.allocation}/>
  </article>;
}

type Props={instanceId:string;turnId:string;responseId:string|null;onDenied:()=>void};
export function ContextDiagnostics({instanceId,turnId,responseId,onDenied}:Props){
  const [value,setValue]=useState<ContextView|null>(null);
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState("");
  const [candidate,setCandidate]=useState<CandidateContent|null>(null);
  const active=useRef<AbortController|null>(null);
  const hideTimer=useRef<ReturnType<typeof setTimeout>|null>(null);
  const hide=()=>{
    if(hideTimer.current!==null)clearTimeout(hideTimer.current);
    hideTimer.current=null;setCandidate(null);
  };
  useEffect(()=>()=>{
    active.current?.abort();
    if(hideTimer.current!==null)clearTimeout(hideTimer.current);
  },[]);
  const path="/turns/"+encodeURIComponent(turnId);
  async function load(){
    if(active.current)return;
    const controller=new AbortController();active.current=controller;
    setBusy(true);setValue(null);hide();setNotice("");
    try{
      const data=await request<ContextView>(path+"/context",{signal:controller.signal});
      if(controller.signal.aborted)return;
      if(data.instance_id!==instanceId||data.turn_id!==turnId||data.response_id!==responseId)
        throw new Error("turn observation changed");
      setValue(data);
    }catch(e){
      if(controller.signal.aborted)return;
      if(denied(e))onDenied();else setNotice("Context unavailable or response changed. Refresh the turn timeline.");
    }finally{
      if(!controller.signal.aborted){active.current=null;setBusy(false);}
    }
  }
  async function readCandidate(row:Processing){
    if(active.current||row.source_id===null||row.source_type===null)return;
    hide();setNotice("");setBusy(true);
    const controller=new AbortController();active.current=controller;
    try{
      const result=await request<CandidateContent>(path+"/candidates/"+encodeURIComponent(row.record_id),
        {signal:controller.signal});
      if(controller.signal.aborted)return;
      if(result.instance_id!==instanceId||result.turn_id!==turnId||result.record_id!==row.record_id||
          result.source_id!==row.source_id||result.source_type!==row.source_type)throw new Error("candidate scope changed");
      setCandidate(result);
      // The private read is explicit and ephemeral; never cache, refresh
      // automatically or render it as the historical excerpt.
      hideTimer.current=setTimeout(()=>{setCandidate(null);hideTimer.current=null;},5000);
    }catch(e){
      if(controller.signal.aborted)return;
      if(e instanceof RequestError&&e.status===403){
        setNotice("Candidate content withheld: live Memory consent, source eligibility or retained candidate required.");
      }else if(denied(e))onDenied();
      else setNotice("Candidate content unavailable.");
    }finally{
      if(!controller.signal.aborted){active.current=null;setBusy(false);}
    }
  }
  return <section className="panel">
    <h2>Context, retrieval, model routing & evidence</h2>
    <p className="muted">Explicit read of recorded evidence for this turn. No extra inference, retrieval, route simulation or prompt capture.</p>
    <button className="secondary" disabled={busy} onClick={()=>void load()}>{value?"Refresh context evidence":"Read context evidence"}</button>
    {busy&&<p role="status">Reading scoped evidence…</p>}
    {notice&&<p className="notice" role="status">{notice}</p>}
    {candidate&&<div className="panel" role="region" aria-label="Private candidate content">
      <h3>Current eligible source projection · private Memory consent</h3>
      <p>Source {candidate.source_id} · version {metadata(candidate.current_version)} · read at {candidate.observed_at}</p>
      <p className="muted">Not the historical excerpt, not a saved prompt. May differ from the version used then.
        This display clears after five seconds or navigation. No automatic private refresh.</p>
      {candidate.content===null?<p>WITHHELD — source not currently eligible or unavailable.</p>:
        <pre className="model-preview">{candidate.content}{candidate.truncated?" [display truncated]":""}</pre>}
      <button className="secondary" onClick={hide}>Hide private content</button>
    </div>}
    {value&&<>
      <p>Observation started {value.observed_at} · context revision {metadata(value.context_revision)} ·
        historical revision {metadata(value.historical_revision)} · lineage current {value.response_lineage_current===null?
          "NOT_RECORDED":String(value.response_lineage_current)}</p>
      <h3>Composition and budget decisions</h3>
      <p className="muted">Assembly observations per trace and attempt. Component sizes are host characters;
        optional/replaced blocks and repeated attempts must not be added as one prompt. Dispatch-specific allocations below
        record final wire-message characters when available, not provider tokens.</p>
      {!value.components.length?<p>Context composition: NOT_RECORDED.</p>:
        <div className="table-wrap"><table><thead><tr><th>Category / observation</th><th>Decision / reason</th>
          <th>Characters / budget</th><th>Trace / attempt</th></tr></thead>
          <tbody>{value.components.map(r=><tr key={r.record_id}><td>{metadata(r.category)} · {r.code}</td>
            <td>{metadata(r.decision)} · {r.reason}</td><td>{metadata(r.chars)} / {metadata(r.budget_chars)}
              {r.message_count!==null&&<><br/>{r.message_count} messages</>}</td>
            <td className="identifier">{r.trace_id}<br/>Attempt {metadata(r.attempt)} · {r.recorded_at}</td></tr>)}</tbody></table></div>}
      {value.components_truncated&&<p className="notice">Component page bounded to 200 records.</p>}
      <h3>Actual retrieval and ranking</h3>
      <p className="muted">Only retained actual bounded candidate pools. Ranking score is the recorded retrieval score
        (millionths converted to decimal), not confidence or a probability. Ranking selection, formatting and committed
        context links are separate observations. Missing records are not rejected candidates. No reranking.</p>
      {!value.retrieval.length?<p>Retrieval evidence: NOT_RECORDED.</p>:
        <div className="table-wrap"><table><thead><tr><th>Stage / source</th><th>Rank / score</th><th>Decision / reason</th>
          <th>Characters / budget</th><th>Trace / attempt</th><th>Private source</th></tr></thead>
          <tbody>{value.retrieval.map(r=><tr key={r.record_id}><td>{retrievalStage(r)}<br/>{metadata(r.source_type)}
            {r.source_id&&<><br/><small>{r.source_id}</small></>}{r.response_id&&<><br/><small>Response {r.response_id}</small></>}</td>
            <td>{metadata(r.rank)} / {score(r.score_millionths)}</td><td>{metadata(r.decision)} · {r.reason}</td>
            <td>{metadata(r.chars)} / {metadata(r.budget_chars)}</td>
            <td className="identifier">{r.trace_id}<br/>Attempt {metadata(r.attempt)} · {r.recorded_at}</td>
            <td>{r.source_id&&r.source_type&&<button className="secondary" disabled={busy}
              onClick={()=>void readCandidate(r)}>Read eligible current source</button>}</td></tr>)}</tbody></table></div>}
      {value.retrieval_truncated&&<p className="notice">Retrieval page bounded to 200 records. Additional observations may exist.</p>}
      {value.recall&&<div><h4>Owner-committed recall observation</h4>
        <p>{value.recall.route} · {value.recall.outcome} · response {value.recall.response_id} · {value.recall.observed_at}</p>
        <p className="muted">Recorded references describe owner outcome or supplied context, not verification of model prose.</p>
        {value.recall.refs.map((r,i)=><p key={r.kind+":"+r.id+":"+i}>{r.kind} · {r.id} · version {metadata(r.version)}</p>)}
        {value.recall.withheld_refs>0&&<p>{value.recall.withheld_refs} unrecognized reference forms withheld.</p>}</div>}
      <h3>Actual model routing and dispatches</h3>
      {!value.dispatches.length?<p>Registered dispatch: NOT_RECORDED. Legacy or deterministic paths do not acquire a fabricated registry identity.</p>:
        value.dispatches.map(d=><DispatchView key={d.dispatch_id} d={d}/>)}
      {value.dispatches_truncated&&<p className="notice">Dispatch records bounded to 32 per exact source.</p>}
      <h3>Asynchronous evidence and response incorporation</h3>
      <p className="muted">Exact committed context links and lineage are distinct from separate follow-up delivery or
        associated completed work. No claim that a model acted on an individual source. Cognitive ranges from the timeline
        remain association only unless an exact response link is recorded. Missing links do not prove omission.</p>
      {!value.evidence.length?<p>Exact late-evidence linkage: NOT_RECORDED.</p>:
        <div className="table-wrap"><table><thead><tr><th>Evidence</th><th>Recorded relationship</th><th>Exact references</th><th>Observed time</th></tr></thead>
          <tbody>{value.evidence.map((e,i)=><tr key={e.kind+":"+e.source_id+":"+i}>
            <td>{e.kind} · {metadata(e.source_type)}<br/><small>{e.source_id}</small></td>
            <td>{evidenceLabel(e)}</td><td className="identifier">
              {e.response_id&&<>Response {e.response_id}<br/></>}{e.source_turn_id&&<>Source turn {e.source_turn_id}<br/></>}
              {e.context_turn_id&&<>Lineage context turn {e.context_turn_id}<br/></>}{e.delivery_turn_id&&<>Delivery turn {e.delivery_turn_id}<br/></>}{e.operation_id&&<>Operation {e.operation_id}<br/></>}
              {e.trace_id&&<>Trace {e.trace_id}<br/>Attempt {metadata(e.attempt)}</>}</td><td>{e.recorded_at}</td></tr>)}</tbody></table></div>}
      {value.evidence_truncated&&<p className="notice">Evidence list bounded; additional records may exist.</p>}
      <details><summary>Recorded raw dependency turn IDs ({value.raw_source_turn_ids.length})</summary>
        <p className="muted">Stored raw-source dependencies may include inherited or grounding lineage, not exact message inclusion.</p>
        {value.raw_source_turn_ids.map(id=><p key={id}>{id}</p>)}</details>
    </>}
  </section>;
}
