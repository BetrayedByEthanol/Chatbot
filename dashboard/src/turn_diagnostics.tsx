import { useEffect, useState } from "react";
import { denied, request } from "./api";
import { ContextDiagnostics } from "./context_view";
import { DispatchMetadata } from "./dispatch_metadata";
import type { InspectionSession } from "./api";
import { duration, metadata, stageLabel, dependencyLabel, isPreflight, isGatewayChoice, isToolAwait, UUID_PATTERN } from "./turns";
import type { Cursor, TurnPage, Timeline, Entry } from "./turns";

type Props={session:InspectionSession; initialTurn:string|null; onDenied:()=>void};
const stamp=(value:string|null)=>value===null?"NOT_RECORDED":value; // preserve server timestamp precision
const entryKey=(e:Entry)=>e.source+":"+e.ref_id+":"+e.stage;

function StageRows({entries}:{entries:Entry[]}){
  return <div className="table-wrap"><table>
    <thead><tr><th>Observed time (ISO)</th><th>Stage / evidence</th><th>Outcome / duration</th><th>Correlation</th></tr></thead>
    <tbody>{entries.map(e=><tr key={entryKey(e)}>
      <td><small>{stamp(e.at)}</small></td>
      <td>{stageLabel(e)}<br/><small>{e.source} · {e.association}{e.domain?" · "+e.domain:""}
        {e.attempt!==null?" · attempt "+e.attempt:""}</small>
        {(e.category||e.decision)&&<><br/>{metadata(e.category)} · {metadata(e.decision)}</>}</td>
      <td>{metadata(e.outcome)} · {metadata(e.reason)}<br/>{duration(e.duration_ms)}
        {e.source==="DISPATCH"&&<DispatchMetadata value={e.model_attribution}/>}</td>
      <td className="identifier">Record {e.ref_id}
        {e.trace_id&&<><br/>Trace {e.trace_id}</>}
        {e.turn_id&&<><br/>Turn {e.turn_id}</>}
        {e.response_id&&<><br/>Response {e.response_id}</>}
        {e.operation_id&&<><br/>Operation {e.operation_id}</>}
        {e.dispatch_id&&<><br/>Dispatch {e.dispatch_id}</>}
        {e.event_id&&<><br/>Event {e.event_id}</>}
        {e.correlation_id&&<><br/>Correlation {e.correlation_id}</>}
        {e.causation_id&&<><br/>Recorded causation ID {e.causation_id}</>}</td>
    </tr>)}</tbody>
  </table></div>;
}

function Details({value}:{value:Timeline}){
  const preflight=value.entries.filter(isPreflight);
  const methods=value.entries.filter(isGatewayChoice);
  const awaitRows=value.entries.filter(isToolAwait);
  const skipped=value.entries.filter(e=>e.source==="DIAGNOSTIC"&&e.stage==="INFERENCE_SKIPPED");
  const dependency=value.tool_dependency;
  return <>
    <div className="panel"><h2>Turn {value.sequence} · {value.turn_status}</h2>
      <dl><dt>Conversation</dt><dd>{value.conversation_id}</dd><dt>Turn</dt><dd>{value.turn_id}</dd>
        <dt>Response</dt><dd>{metadata(value.response_id)} · {metadata(value.response_status)}</dd>
        <dt>Input persisted</dt><dd>{stamp(value.input_at)}</dd><dt>Read started</dt><dd>{stamp(value.observation_at)}</dd></dl>
      <div className="metrics">
        <article><span>Input to output ready</span><strong>{duration(value.output_ready_ms)}</strong></article>
        <article><span>Input to delivery ACK</span><strong>{duration(value.delivered_ms)}</strong></article>
        <article><span>Input to follow-up ACK</span><strong>{duration(value.followup_delivered_ms)}</strong></article>
        <article><span>First token</span><strong>NOT_MEASURED</strong></article>
      </div>
      <p className="muted">Ready and ACK are durable owner timings, not first-token latency or proof of user perception.
        Multiple guarded reads may observe concurrent changes; this is not a historical replay or atomic snapshot.</p>
    </div>
    <div className="panel"><h2>Preflight and interpretation</h2>
      {!preflight.length?<p>Rule preflight: NOT_RECORDED</p>:preflight.map(e=><p key={entryKey(e)}>
        {stageLabel(e)} · {duration(e.duration_ms)} · trace <small>{e.trace_id}</small></p>)}
      <p className="muted">Rule selection has no numerical confidence recorded. Recorded interpretation signals are tentative,
        not verified user intent, approved goals or execution authority.</p>
      {!value.intent_signals.length?<p>Interpretation signal: NOT_RECORDED</p>:
        <div className="table-wrap"><table><thead><tr><th>Signal</th><th>Recorded confidence</th><th>Source / status</th></tr></thead>
          <tbody>{value.intent_signals.map(s=><tr key={s.signal_id}><td>{s.intent_kind}<br/><small>{s.signal_id}</small></td>
            <td>{s.confidence}</td><td>{s.epistemic_status} · {s.proposal_status}
              <br/><small>{s.created_at}<br/>Event {s.source_event_id}
              {s.source_response_id&&<><br/>Response {s.source_response_id}</>}
              {s.related_signal_id&&<><br/>Related signal {s.related_signal_id}</>}</small></td></tr>)}</tbody></table></div>}
      {value.intent_signals_truncated&&<p className="notice">Intent signal list bounded to 16.</p>}
    </div>
    <div className="panel"><h2>Observed activation and processing depth</h2>
      <p>General multi-level depth policy: {value.general_depth_policy}. Recorded branch choices below are the existing
        gateway methods, not a new depth score or proof of which provider executed.</p>
      {!methods.length?<p>Gateway method selection: NOT_RECORDED</p>:methods.map(e=><p key={entryKey(e)}>
        {stageLabel(e)} · attempt {e.attempt} · trace <small>{e.trace_id}</small></p>)}
      {!skipped.length?<p>Explicit inference skip: NOT_RECORDED</p>:skipped.map(e=><p key={entryKey(e)}>
        Inference skipped · {metadata(e.route)} · {metadata(e.reason)} · attempt {metadata(e.attempt)}</p>)}
      <p className="muted">Component observations describe actual assembly/retrieval gates, not a domain-wide execution sweep.
        NO_CONTENT is not proof of skipping a subsystem. Absence of telemetry never proves omission.</p>
      {!value.activation.length?<p>Subsystem/component observations: NOT_RECORDED</p>:
        <div className="table-wrap"><table><thead><tr><th>Observed category</th><th>Decision / reason</th><th>Evidence</th></tr></thead>
          <tbody>{value.activation.map(a=><tr key={a.record_id}><td>{metadata(a.category)} · {a.domain}<br/>{a.code}</td>
            <td>{metadata(a.decision)} · {a.reason}<br/>{a.outcome} · {duration(a.duration_ms)}</td>
            <td><small>{a.at}<br/>Trace {a.trace_id}<br/>Attempt {metadata(a.attempt)}</small></td></tr>)}</tbody></table></div>}
      {value.activation_truncated&&<p className="notice">Activation observations truncated to 100. No omitted decision inferred.</p>}
    </div>
    <div className="panel"><h2>Timing and response dependencies</h2>
      <p>Inline invocation and direct paths: see recorded gateway/dispatch and commit stages below. General passive policy:
        {value.passive_policy}. Passive context use does not mean work was queued.</p>
      <h3>Linked asynchronous tool</h3><p>{dependencyLabel(dependency)}</p>
      {dependency&&<dl><dt>Tool call</dt><dd>{dependency.tool_call_id}</dd>
        <dt>Operation</dt><dd>{metadata(dependency.operation_id)}</dd>
        <dt>Admission / policy</dt><dd>{dependency.admission_state} · {metadata(dependency.execution_policy)}</dd>
        <dt>Current operation state</dt><dd>{metadata(dependency.operation_status)}</dd>
        <dt>Committed reply mode</dt><dd>{metadata(dependency.committed_reply_mode)}</dd>
        <dt>Reconciled reply / follow-up</dt><dd>{metadata(dependency.initial_reply_mode)} · {dependency.followup_state}</dd>
        <dt>Operation created</dt><dd>{stamp(dependency.operation_created_at)}</dd>
        <dt>Recorded eligibility</dt><dd>{stamp(dependency.eligible_at)}</dd>
        <dt>Recorded claim</dt><dd>{stamp(dependency.claimed_at)}</dd>
        <dt>Attempt / claim generation</dt><dd>{metadata(dependency.attempt_count)} · {metadata(dependency.claim_generation)}</dd>
        <dt>Last operation update</dt><dd>{stamp(dependency.operation_updated_at)}</dd></dl>}
      <p className="muted">Eligibility and claim are stored queue milestones, potentially from a retry; not a measured total
        queue duration. A deferred initial reply does not establish completion or future delivery.</p>
      {!awaitRows.length?<p>Measured await outcome: NOT_RECORDED</p>:<StageRows entries={awaitRows}/>}
      <h3>Associated cognitive ranges</h3>
      <p className="muted">These stored ranges overlap this turn's sequence. Overlap is association only,
        not evidence of causation, response-required work or later incorporation.</p>
      {!value.cognitive_ranges.length?<p>Range association: NOT_RECORDED</p>:
        <div className="table-wrap"><table><thead><tr><th>Operation</th><th>Sequence range</th><th>Created / committed</th></tr></thead>
          <tbody>{value.cognitive_ranges.map(c=><tr key={c.operation_id}><td className="identifier">{c.operation_id}</td>
            <td>{c.start_sequence}–{c.end_sequence}</td><td>{stamp(c.created_at)}<br/>{stamp(c.committed_at)}</td></tr>)}</tbody></table></div>}
      {value.cognitive_ranges_truncated&&<p className="notice">Cognitive ranges truncated to 32.</p>}
    </div>
    <div className="panel"><h2>Correlated execution timeline</h2>
      <p className="muted">Chronological recorded timestamps (ties sorted deterministically, not causal order).
        Diagnostic timestamps record the observation, dispatch admission is not transport start, and measured invocation
        duration is not first-token time. Separate attempts and trace IDs are never combined into a synthetic stage duration.
        Owner events, diagnostics and dispatch records can describe the same activity.</p>
      {!value.entries.some(e=>e.source==="DIAGNOSTIC")&&<p className="notice">Collected telemetry: NOT_RECORDED.
        Collection can be disabled, filtered, expired or dropped.</p>}
      {value.diagnostics_truncated&&<p className="notice">Diagnostic timeline bounded to 100 observations.</p>}
      {value.owner_event_limit_reached&&<p className="notice">Owner event-ID bound of 32 reached; additional events may exist.</p>}
      {value.dispatches_truncated&&<p className="notice">Dispatch timeline bounded to 32 records.</p>}
      <StageRows entries={value.entries}/>
    </div>
  </>;
}

export function TurnDiagnostics({session,initialTurn,onDenied}:Props){
  const [selected,setSelected]=useState<string|null>(initialTurn);
  const [input,setInput]=useState(initialTurn??"");
  const [cursor,setCursor]=useState<Cursor|null>(null);
  const [previous,setPrevious]=useState<(Cursor|null)[]>([]);
  const [page,setPage]=useState<TurnPage|null>(null);
  const [detail,setDetail]=useState<Timeline|null>(null);
  const [busy,setBusy]=useState(true);
  const [notice,setNotice]=useState("");
  const [revision,setRevision]=useState(0);
  useEffect(()=>{
    let live=true;
    const controller=new AbortController();
    let timer:ReturnType<typeof setTimeout>;
    const fail=(e:unknown)=>{
      if(!live)return;
      live=false;controller.abort();clearTimeout(timer);
      setPage(null);setDetail(null);setBusy(false);
      if(denied(e))onDenied();else setNotice("Inspection unavailable. Display cleared; refresh to reconnect.");
    };
    async function authorize(){
      try{
        const value=await request<{instance_id:string}>("/turns/access",{signal:controller.signal});
        if(!live)return;
        if(value.instance_id!==session.instance_id)throw new Error("scope mismatch");
        timer=setTimeout(authorize,5000);
      }catch(e){fail(e);}
    }
    async function read(){
      setPage(null);setDetail(null);setBusy(true);setNotice("");
      try{
        const result=await request<TurnPage>("/turns/page",{method:"POST",body:JSON.stringify({before:cursor}),signal:controller.signal});
        if(!live)return;
        if(result.instance_id!==session.instance_id)throw new Error("scope mismatch");
        setPage(result);
        if(selected){
          const value=await request<Timeline>("/turns/"+encodeURIComponent(selected)+"/timeline",{signal:controller.signal});
          if(!live)return;
          if(value.instance_id!==session.instance_id||value.turn_id!==selected)throw new Error("scope mismatch");
          setDetail(value);
        }
        if(live){setBusy(false);timer=setTimeout(authorize,5000);}
      }catch(e){fail(e);}
    }
    void read();
    return()=>{live=false;controller.abort();clearTimeout(timer);};
  },[session,selected,cursor,revision,onDenied]);
  function select(id:string){
    setDetail(null);setInput(id);setSelected(id);setRevision(n=>n+1);
  }
  return <section>
    <p className="eyebrow">AUTHORIZED INSPECTION</p><h1>Turn diagnostics</h1>
    <p className="muted">Inspect recorded per-turn processing and evidence links. No prompt, response text, model output,
      hidden reasoning, provider secrets or new inference. Candidate content requires a separate explicit consent-gated read. Only the authenticated persona instance is visible.</p>
    <div className="actions"><button disabled={busy} className="secondary" onClick={()=>setRevision(n=>n+1)}>Refresh observation</button>
      {selected&&<button disabled={busy} className="secondary" onClick={()=>{setSelected(null);setInput("");setDetail(null);}}>Clear selected turn</button>}</div>
    <form onSubmit={e=>{e.preventDefault();if(!busy&&UUID_PATTERN.test(input.trim()))select(input.trim().toLowerCase());}}>
      <label>Turn UUID<input value={input} disabled={busy} maxLength={36} spellCheck={false} autoComplete="off"
        onChange={e=>setInput(e.target.value)}/></label>
      <button disabled={busy||!UUID_PATTERN.test(input.trim())} type="submit">Inspect turn</button>
    </form>
    {busy&&<p role="status">Reading scoped records…</p>}
    {notice&&<p className="notice" role="status">{notice}</p>}
    {page&&<div className="panel"><h2>Recent turns</h2>
      {!page.records.length?<p>No retained turns on this page.</p>:<div className="table-wrap"><table>
        <thead><tr><th>Sequence</th><th>Status</th><th>Input time / turn</th><th></th></tr></thead>
        <tbody>{page.records.map(t=><tr key={t.turn_id}><td>{t.sequence}</td><td>{t.status}</td>
          <td><small>{t.created_at}<br/>{t.turn_id}</small></td>
          <td><button disabled={busy} className="secondary" onClick={()=>select(t.turn_id)}>{selected===t.turn_id?"Selected":"Inspect"}</button></td></tr>)}</tbody>
      </table></div>}
      <div className="actions"><button className="secondary" disabled={busy||!previous.length} onClick={()=>{
        setCursor(previous[previous.length-1]);setPrevious(p=>p.slice(0,-1));}}>Previous page</button>
        <button className="secondary" disabled={busy||!page.next_before} onClick={()=>{
          if(page.next_before){setPrevious(p=>[...p,cursor].slice(-32));setCursor(page.next_before);}
        }}>Older turns</button></div>
      <p className="muted">32 turns per page, ordered by stored input timestamp and ID. Results can change between reads.</p>
    </div>}
    {detail&&<><Details value={detail}/><ContextDiagnostics key={detail.turn_id+":"+detail.response_id} instanceId={session.instance_id} turnId={detail.turn_id} responseId={detail.response_id} onDenied={onDenied}/></>}
  </section>;
}
