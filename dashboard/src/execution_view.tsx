import { useEffect, useState } from "react";
import { denied, request } from "./api";
import type { InspectionSession } from "./api";
import { AutonomyMonitor } from "./autonomy_monitor";
import { DispatchMetadata } from "./dispatch_metadata";
import type { Monitor } from "./execution_actions";
import { duration, UUID_PATTERN } from "./turns";
import { budgetPercent, budgetRemaining, lifecycleLabel, queueState, reservationLabel } from "./execution";
import type { Alignment, Budgets, Cursor, Epoch, OperationDetail, Overview, QueuePage } from "./execution";

const show=(v:string|number|boolean|null|undefined)=>v==null?"NOT_RECORDED":String(v);
const bound=(yes:boolean)=>yes?<p className="notice">Bounded records; additional evidence may exist.</p>:null;
function OperationView({value,onInspect}:{value:OperationDetail;onInspect:(id:string)=>void}){
  const o=value.operation;
  return <div className="panel"><h2>Operation {o.status} · {o.priority_class}</h2><p>{o.operation_id}</p><p>{queueState(o)}</p>
    <dl><dt>Observed</dt><dd>{value.observed_at}</dd><dt>Task / origin / policy</dt><dd>{show(o.task_id)} · {o.origin} · {o.execution_policy}</dd>
      <dt>Operation version / selection / Background epoch</dt><dd>{o.version} / {o.selection_generation} / {show(o.background_epoch)}</dd>
      <dt>Attempt / claim generation</dt><dd>{o.attempt_count}/{o.max_attempts} · {o.claim_generation}</dd>
      <dt>Created / updated</dt><dd>{o.created_at}<br/>{o.updated_at}</dd>
      <dt>Eligible at / deadline</dt><dd>{o.eligible_at}<br/>{show(o.deadline)}</dd>
      <dt>Current recorded claim / lease until</dt><dd>{show(o.claimed_at)}<br/>{show(o.lease_until)}</dd>
      <dt>Effect class / outcome</dt><dd>{o.effect_class} · {o.effect_status}</dd>
      <dt>Checkpoint / result / error reference present</dt><dd>{show(o.has_checkpoint)} / {show(o.has_result)} / {show(o.has_error)}</dd>
      <dt>Sanitized owner failure category</dt><dd>{show(value.failure_category)}</dd></dl>
    <h3>Recorded operation dependencies</h3>
    <p className="muted">An edge is an actual prerequisite. Status is observed now, not at the earlier claim. Completed dependencies do not prove admission.</p>
    {value.dependencies.length===0?<p>No retained scoped dependency rows.</p>:<div className="table-wrap"><table><thead><tr><th>Prerequisite</th><th>Status / version</th><th></th></tr></thead>
      <tbody>{value.dependencies.map(d=><tr key={d.depends_on_id}><td className="identifier">{d.depends_on_id}</td><td>{d.status} / {d.version}</td>
        <td><button className="secondary" onClick={()=>onInspect(d.depends_on_id)}>Inspect</button></td></tr>)}</tbody></table></div>}
    {bound(value.dependencies_truncated)}
    <h3>Resource requests and retained reservations</h3>
    {value.resources.length===0?<p>NOT_RECORDED</p>:<div className="table-wrap"><table><thead><tr><th>Pool</th><th>Requested units</th><th>Reservation</th><th>Configured capacity / P0 reserve</th></tr></thead>
      <tbody>{value.resources.map(r=><tr key={r.resource_key}><td>{r.resource_key}</td><td>{show(r.requested_units)}</td>
        <td>{reservationLabel(r)}</td><td>{r.capacity_units} / {r.p0_reserved_units}</td></tr>)}</tbody></table></div>}
    {bound(value.resources_truncated)}
    <p className="muted">These are accounting units, not measured CPU/GPU usage. No global pool occupancy or free capacity is disclosed. A reservation can persist with an unknown external outcome.</p>
    <h3>Procedure admission and checkpoints</h3>
    {value.authorization?<dl><dt>Stored authorization state</dt><dd>{value.authorization.state}</dd>
      <dt>Task / run</dt><dd>{value.authorization.task_id}<br/>{value.authorization.run_id}</dd>
      <dt>Approved generation / epoch</dt><dd>{value.authorization.selection_generation} / {show(value.authorization.approved_background_epoch)}</dd>
      <dt>Authorization / result event</dt><dd>{value.authorization.authorization_event_id}<br/>{show(value.authorization.result_event_id)}</dd></dl>:<p>Procedure authorization: NOT_RECORDED</p>}
    {value.checkpoints.map(c=><p key={c.claim_generation}>{c.boundary} · claim {c.claim_generation} · epoch {show(c.background_epoch)} ·
      task/run/step versions {c.task_version}/{c.run_version}/{c.step_version} · {c.created_at}</p>)}
    {!value.checkpoints.length&&<p>Checkpoint records: NOT_RECORDED</p>}{bound(value.checkpoints_truncated)}
    <p className="muted">Historical authorization and checkpoint evidence do not renew execution authority.</p>
    <h3>Durable operation event history</h3>
    {!value.events.length?<p>NOT_RECORDED</p>:<div className="table-wrap"><table><thead><tr><th>Stream sequence / event</th><th>Recorded time</th><th>Claim / attempt</th><th>Outbox dispatch</th></tr></thead>
      <tbody>{value.events.map(e=><tr key={e.event_id}><td>{e.stream_sequence} · {e.event_type}<br/><small>{e.event_id}</small>
        {e.failure_category&&<><br/>{e.failure_category}</>}</td>
        <td>{e.recorded_at}</td><td>{show(e.claim_generation)} / {show(e.attempt_count)}</td><td>{show(e.dispatched_at)}</td></tr>)}</tbody></table></div>}
    {bound(value.events_truncated)}
    <h3>Recorded model dispatches</h3>
    {!value.model_dispatches?.length?<p>NOT_RECORDED</p>:<div className="table-wrap"><table>
      <thead><tr><th>Dispatch / claim</th><th>Historical model attribution</th><th>Outcome / duration</th></tr></thead>
      <tbody>{value.model_dispatches.map(d=><tr key={d.dispatch_id}>
        <td className="identifier">{d.dispatch_id}<br/>Claim {show(d.claim_generation)}<br/>{d.created_at}<br/>{show(d.finished_at)}</td>
        <td><DispatchMetadata value={d.attribution}/></td>
        <td>{d.status} · {d.reason}<br/>{duration(d.invocation_duration_ms)}</td>
      </tr>)}</tbody></table></div>}
    {bound(value.model_dispatches_truncated)}
    <p className="muted">Recorded selection is not proof of provider receipt. Unrecorded or legacy dispatch attribution remains unknown.</p>
    <h3>Retained execution observations</h3>
    {!value.diagnostics.length?<p>NOT_RECORDED</p>:<div className="table-wrap"><table><thead><tr><th>Observation</th><th>Outcome / reason</th><th>Attempt / measured duration</th><th>Trace</th></tr></thead>
      <tbody>{value.diagnostics.map(d=><tr key={d.record_id}><td>{d.domain} · {d.code}<br/>{d.recorded_at}</td><td>{d.outcome} · {d.reason}</td>
        <td>{show(d.attempt)} / {duration(d.duration_ms)}</td><td className="identifier">{d.trace_id}</td></tr>)}</tbody></table></div>}
    {bound(value.diagnostics_truncated)}
    <p className="muted">Event stream order is recorded, not inferred from overlapping work. Missing telemetry is not a skipped attempt. No scheduler skip reason is invented from current resource or dependency state.</p>
  </div>;
}

function LifecycleView({value,inspectEpoch}:{value:Overview;inspectEpoch:(epoch:string)=>void}){
  const s=value.selection;
  return <><div className="panel"><h2>Selected state: {s.mode}</h2><dl><dt>Observed</dt><dd>{value.observed_at}</dd>
    <dt>Selection generation</dt><dd>{show(s.generation)}</dd><dt>Background epoch</dt><dd>{show(s.background_epoch)}</dd>
    <dt>Presence revision</dt><dd>{show(s.presence_revision)}</dd></dl>
    <p className="muted">Inactive means this instance is not selected. No read changes presence or selects a persona.</p>
    <h3>Recorded lifecycle transitions</h3>
    {!value.transitions.length?<p>NOT_RECORDED</p>:<div className="table-wrap"><table><thead><tr><th>Recorded time / event</th><th>Mode change</th><th>Generation / epoch</th><th>Reason</th></tr></thead>
      <tbody>{value.transitions.map(t=><tr key={t.event_id}><td>{t.recorded_at}<br/>{t.event_type}<br/><small>{t.event_id}</small></td>
        <td>{show(t.previous_mode)} → {show(t.mode)}</td><td>{show(t.generation)} / {show(t.background_epoch)}</td><td>{show(t.reason)}</td></tr>)}</tbody></table></div>}
    {bound(value.transitions_truncated)}
    <p className="muted">Outgoing switch events show only this instance's deactivation and previous generation, never the sibling target.</p></div>
    <div className="panel"><h2>Background preparation and ALIGN-01</h2>
      {!value.epochs.length?<p>No retained preparation epochs.</p>:value.epochs.map(e=><EpochView key={e.background_epoch} value={e} onInspect={inspectEpoch}/>)}
      {bound(value.epochs_truncated)}</div></>;
}
function EpochView({value:e,onInspect}:{value:Epoch;onInspect:(epoch:string)=>void}){
  return <article className="panel"><h3>Epoch {e.background_epoch} · {e.status} · {e.preparation_stage}</h3>
    <p>{lifecycleLabel(e)}</p><dl><dt>Selection generation / presence revision</dt><dd>{e.selection_generation} / {e.presence_revision}</dd>
      <dt>Created / stage updated / superseded</dt><dd>{e.created_at}<br/>{e.preparation_updated_at}<br/>{show(e.superseded_at)}</dd>
      <dt>Captured conversations / scanned tasks</dt><dd>{e.captured_conversation_count} / {e.alignment_scanned_count}</dd>
      <dt>Certificate / scheduler ready record</dt><dd>{show(e.certified_at)}<br/>{show(e.ready_at)}</dd>
      <dt>Checked / eligible / blocked / review</dt><dd>{show(e.checked_tasks)} / {show(e.eligible_tasks)} / {show(e.blocked_tasks)} / {show(e.review_tasks)}</dd></dl>
    <button className="secondary" onClick={()=>onInspect(e.background_epoch)}>Inspect recorded alignment</button></article>;
}
function AlignmentView({value,next}:{value:Alignment;next:()=>void}){
  return <div className="panel"><h2>Epoch {value.background_epoch} evidence</h2><p>Observed {value.observed_at}. No execution authorization.</p>
    <h3>Frozen conversation boundaries and current owner watermarks</h3>
    {!value.conversations.length?<p>No retained captured conversations.</p>:<div className="table-wrap"><table><thead><tr><th>Conversation</th><th>Target</th><th>Summary / cognition</th><th>Critical committed / scan</th></tr></thead>
      <tbody>{value.conversations.map(c=><tr key={c.conversation_id}><td className="identifier">{c.conversation_id}</td><td>{c.target_sequence}</td>
        <td>{c.summary_watermark} / {c.cognitive_watermark}</td><td>{c.critical_committed_watermark} / {c.critical_scan_sequence}</td></tr>)}</tbody></table></div>}
    {bound(value.conversations_truncated)}
    <h3>Recorded stage transitions</h3>
    {!value.stages.length?<p>NOT_RECORDED</p>:value.stages.map(s=><p key={s.event_id}>Stream {s.stream_sequence} · {s.recorded_at} · {show(s.previous_stage)} → {show(s.stage)} · {show(s.reason)}</p>)}
    {bound(value.stages_truncated)}
    <h3>Critical updates</h3>
    {!value.critical.length?<p>No retained critical updates.</p>:value.critical.map((c,i)=><p key={c.source_turn_id+":"+c.domain+":"+i}>{c.domain} · {c.status} · source {c.source_turn_id} (sequence {c.source_sequence}) · decided {show(c.decided_at)}</p>)}
    {bound(value.critical_truncated)}
    <h3>Stored alignment task findings</h3>
    {!value.checks.length?<p>No retained findings on this page.</p>:<div className="table-wrap"><table><thead><tr><th>Task / goal / run</th><th>Decision / recorded reason / rank</th><th>Stored vs observed versions</th><th>Recorded pins</th></tr></thead>
      <tbody>{value.checks.map(c=><tr key={c.task_id}><td className="identifier">{c.task_id}<br/>{c.goal_id}<br/>{show(c.procedure_run_id)}</td>
        <td>{c.decision} · {c.reason} · {c.priority_rank}<br/>{c.verified_at}</td>
        <td>Task {c.task_version} / {show(c.observed_task_version)} ({show(c.task_version_matches)})<br/>Run {show(c.procedure_run_version)} / {show(c.observed_run_version)} ({show(c.run_version_matches)})</td>
        <td>Goal versions match: {show(c.recorded_goal_versions_match)}<br/>Dependency pins recorded: {show(c.dependency_pins_recorded)}</td></tr>)}</tbody></table></div>}
    <button className="secondary" disabled={!value.next_after_task} onClick={next}>Next alignment page</button>{bound(value.truncated)}
    <p className="muted">Partial version comparisons are not a fresh alignment evaluation or dependency/lease reauthorization. No override is available.</p>
  </div>;
}

function ResourceView({overview,budgets,next}:{overview:Overview;budgets:Budgets;next:()=>void}){
  return <><div className="panel"><h2>Scheduler resources</h2>
    <p>P0 has reserved headroom; P1/P2 share non-P0 capacity. Capacity is configured for shared pools; instance reservations are this scope only.</p>
    {!overview.pools.length?<p>No pools with retained requests or reservations in this instance.</p>:<div className="table-wrap"><table><thead><tr><th>Resource</th><th>Configured total / P0 reserve</th><th>Instance reservations / non-P0</th><th>Shared free capacity</th></tr></thead>
      <tbody>{overview.pools.map(p=><tr key={p.resource_key}><td>{p.resource_key}</td><td>{p.capacity_units} / {p.p0_reserved_units}</td>
        <td>{p.instance_reserved_units} / {p.instance_non_p0_reserved_units}</td><td>WITHHELD_SHARED_SCOPE</td></tr>)}</tbody></table></div>}
    {bound(overview.pools_truncated)}<p className="muted">Physical CPU, GPU and memory utilization: NOT_MEASURED. Resource skip/exhaustion reasons without retained evidence: NOT_RECORDED.</p></div>
    <div className="panel"><h2>Instance model budget windows</h2><p>Revision {budgets.budget_revision} · observed {budgets.observed_at}</p>
      {budgets.revision_changed&&<p className="notice">Budget revision changed; page reset to first window.</p>}
      {!budgets.windows.length?<p>No applicable configured budget rules on this page.</p>:budgets.windows.map((w,i)=><article className="panel" key={i}>
        <h3>{w.rule.scope} · {w.rule.metric}</h3><p>{show(w.rule.target_id)} {w.rule.workload??""}</p>
        <p>{w.window_start} – {w.window_end}</p>
        {budgetPercent(w)!==null&&<p><progress aria-label="Accounted budget against configured hard limit" max={100} value={budgetPercent(w)!}/>{" "}{budgetPercent(w)}% accounted against hard limit (capped display)</p>}
        <dl><dt>Hard / soft limit / P0 reserved</dt><dd>{show(w.rule.hard_limit)} / {show(w.rule.soft_limit)} / {w.rule.p0_reserved}</dd>
          <dt>Scope of totals</dt><dd>{w.scope_complete?"Complete for this rule":"Instance contribution only"}</dd>
          <dt>Accounted {w.rule.metric.toLowerCase()}</dt><dd>{show(w.totals[w.rule.metric==="TOKENS"?"tokens":"requests"])}{w.accounted_unknown?" · incomplete accounting":""}</dd>
          <dt>Hard remaining / non-P0 remaining</dt><dd>{budgetRemaining(w)} / {budgetRemaining(w,true)}</dd>
          <dt>Soft exceeded</dt><dd>{w.scope_complete?show(w.soft_exceeded):"WITHHELD_SHARED_SCOPE"}</dd>
          <dt>Reported input / output tokens</dt><dd>{show(w.totals.input_tokens_reported)} / {show(w.totals.output_tokens_reported)}</dd>
          <dt>Active input / output reservations</dt><dd>{show(w.totals.active_input_reserved)} / {show(w.totals.active_output_reserved)}</dd>
          <dt>Requests with incomplete provider report</dt><dd>{show(w.totals.incomplete_reported_requests)}</dd></dl>
        </article>)}
      <button className="secondary" disabled={budgets.next_offset===null} onClick={next}>Next budget page</button>
      <p className="muted">Accounted tokens combine reports and reservation bounds; not measured token consumption. Unknown is not zero. Shared exhaustion cannot be calculated from local totals.</p>
    </div><div className="panel"><h2>Recent recorded model usage and denials</h2>
      {!budgets.dispatches.length?<p>NOT_RECORDED</p>:<div className="table-wrap"><table><thead><tr><th>Dispatch / source / priority</th><th>Outcome / reason</th><th>Reserved input / output</th><th>Reported input / output</th><th>Duration / revision</th></tr></thead>
        <tbody>{budgets.dispatches.map(d=><tr key={d.dispatch_id}><td className="identifier">{d.dispatch_id}<br/>{d.source_kind} {d.source_id}<br/>{show(d.workload)} · {show(d.priority_class)}</td>
          <td>{d.status} · {d.reason}<br/>{d.soft_limit_findings} soft-limit findings<br/>{d.created_at}</td>
          <td>{show(d.input_tokens_reserved)} / {show(d.output_tokens_reserved)}<br/>{show(d.input_bound_kind)}</td>
          <td>{show(d.input_tokens_reported)} / {show(d.output_tokens_reported)}</td>
          <td>{duration(d.invocation_duration_ms)}<br/>Budget {show(d.budget_policy_revision)}<br/>{show(d.finished_at)}</td></tr>)}</tbody></table></div>}
      {bound(budgets.dispatches_truncated)}<p className="muted">Rejected attempts do not count as consumption. Admission, provider-reported usage and physical compute are distinct.</p></div></>;
}

type Mode="queue"|"lifecycle"|"resources"|"monitor";
type Props={session:InspectionSession;onDenied:()=>void};
export function ExecutionDiagnostics({session,onDenied}:Props){
  const [mode,setMode]=useState<Mode>("queue");
  const [kind,setKind]=useState<"OPERATIONS"|"TASKS">("OPERATIONS");
  const [history,setHistory]=useState(false);
  const [cursor,setCursor]=useState<Cursor|null>(null);
  const [selected,setSelected]=useState<string|null>(null);
  const [operationInput,setOperationInput]=useState("");
  const [epoch,setEpoch]=useState<string|null>(null);
  const [afterTask,setAfterTask]=useState<string|null>(null);
  const [budgetPage,setBudgetPage]=useState<{offset:number;expected_revision:string|null}>({offset:0,expected_revision:null});
  const [queue,setQueue]=useState<QueuePage|null>(null);
  const [detail,setDetail]=useState<OperationDetail|null>(null);
  const [overview,setOverview]=useState<Overview|null>(null);
  const [alignment,setAlignment]=useState<Alignment|null>(null);
  const [budgets,setBudgets]=useState<Budgets|null>(null);
  const [monitor,setMonitor]=useState<Monitor|null>(null);
  const [revision,setRevision]=useState(0);
  const [busy,setBusy]=useState(true);
  const [notice,setNotice]=useState("");
  useEffect(()=>{
    let live=true;
    const controller=new AbortController();
    let timer:ReturnType<typeof setTimeout>;
    const clear=()=>{setQueue(null);setDetail(null);setOverview(null);setAlignment(null);setBudgets(null);setMonitor(null);};
    clear();setBusy(true);setNotice("");
    async function read<T extends {instance_id:string}>(path:string,body?:unknown):Promise<T>{
      const value=await request<T>("/execution"+path,{signal:controller.signal,
        ...(body===undefined?{}:{method:"POST",body:JSON.stringify(body)})});
      if(value.instance_id!==session.instance_id)throw new Error("scope mismatch");
      return value;
    }
    async function tick(){
      try{
        if(mode==="queue"){
          const page=await read<QueuePage>("/queue",{kind,history,before:cursor});
          if(!live)return;
          if(page.kind!==kind||page.history!==history)throw new Error("queue mismatch");
          let op:OperationDetail|null=null;
          if(selected){op=await read<OperationDetail>("/operations/"+encodeURIComponent(selected));
            if(!live)return;
            if(op.operation.operation_id!==selected)throw new Error("operation mismatch");}
          setQueue(page);setDetail(op);
        }else if(mode==="monitor"){
          const value=await read<Monitor>("/monitor");
          if(!live)return;
          setMonitor(value);
        }else{
          const head=await read<Overview>("/overview");
          if(!live)return;
          if(mode==="lifecycle"){
            let checked:Alignment|null=null;
            if(epoch){checked=await read<Alignment>("/alignment",{epoch,after_task:afterTask});
              if(!live)return;
              if(checked.background_epoch!==epoch)throw new Error("epoch mismatch");}
            setOverview(head);setAlignment(checked);
          }else{
            const value=await read<Budgets>("/budgets",budgetPage);
            if(!live)return;
            setOverview(head);setBudgets(value);
          }
        }
        setBusy(false);timer=setTimeout(tick,5000);
      }catch(e){
        if(!live)return;
        clear();setBusy(false);live=false;controller.abort();clearTimeout(timer);
        if(denied(e))onDenied();else setNotice("Inspection unavailable. Display cleared; refresh to reconnect.");
      }
    }
    void tick();
    return()=>{live=false;controller.abort();clearTimeout(timer);};
  },[session,mode,kind,history,cursor,selected,epoch,afterTask,budgetPage,revision,onDenied]);
  function inspect(id:string){setDetail(null);setSelected(id);setOperationInput(id);setRevision(n=>n+1);}
  return <section><p className="eyebrow">AUTHORIZED INSPECTION</p><h1>Execution diagnostics</h1>
    <p className="muted">Read-only snapshots of actual scheduler and owner state. Refresh automatically every five seconds after each successful read; different reads may observe concurrent changes.</p>
    <div className="actions">
      {(["queue","lifecycle","resources","monitor"] as const).map(m=><button key={m} className="secondary"
        aria-pressed={mode===m} onClick={()=>{setMode(m);setRevision(n=>n+1);}}>{m==="queue"?"Queue & operations":m==="lifecycle"?"Lifecycle & alignment":m==="monitor"?"Autonomy & recovery":"Resources & budgets"}</button>)}
      <button className="secondary" onClick={()=>setRevision(n=>n+1)}>Refresh</button></div>
    {busy&&<p role="status">Reading scoped execution records…</p>}{notice&&<p className="notice" role="status">{notice}</p>}
    {mode==="queue"&&<>
      <div className="actions"><button className="secondary" aria-pressed={kind==="OPERATIONS"} onClick={()=>{setKind("OPERATIONS");setCursor(null);}}>Operations</button>
        <button className="secondary" aria-pressed={kind==="TASKS"} onClick={()=>{setKind("TASKS");setCursor(null);setSelected(null);}}>Tasks</button>
        <button className="secondary" aria-pressed={!history} onClick={()=>{setHistory(false);setCursor(null);}}>Active / unresolved</button>
        <button className="secondary" aria-pressed={history} onClick={()=>{setHistory(true);setCursor(null);}}>Historical</button></div>
      <form onSubmit={e=>{e.preventDefault();if(UUID_PATTERN.test(operationInput.trim()))inspect(operationInput.trim().toLowerCase());}}>
        <label>Operation UUID<input value={operationInput} maxLength={36} autoComplete="off" spellCheck={false} onChange={e=>setOperationInput(e.target.value)}/></label>
        <button type="submit" disabled={!UUID_PATTERN.test(operationInput.trim())}>Inspect operation</button>
        {selected&&<button type="button" className="secondary" onClick={()=>{setSelected(null);setDetail(null);setOperationInput("");}}>Clear detail</button>}</form>
      {queue&&<div className="panel"><h2>{history?"Historical":"Active / unresolved"} {kind.toLowerCase()}</h2>
        <p>Observed {queue.observed_at} · instance {queue.instance_id}</p>
        {!queue.operations.length&&!queue.tasks.length?<p>No retained records on this page.</p>:<div className="table-wrap"><table>
          {kind==="OPERATIONS"?<><thead><tr><th>Operation / task</th><th>Stored status / priority</th><th>Policy / attempts</th><th>Updated</th><th></th></tr></thead>
            <tbody>{queue.operations.map(o=><tr key={o.operation_id}><td className="identifier">{o.operation_id}<br/>{show(o.task_id)}</td>
              <td>{o.status} · {o.priority_class}<br/><small>{queueState(o)}</small></td><td>{o.execution_policy}<br/>{o.attempt_count}/{o.max_attempts}</td><td>{o.updated_at}</td>
              <td><button className="secondary" onClick={()=>inspect(o.operation_id)}>Inspect</button></td></tr>)}</tbody></>:
            <><thead><tr><th>Task / goal</th><th>Stored status / executor</th><th>Priority constraints</th><th>Deadline / version</th></tr></thead>
              <tbody>{queue.tasks.map(t=><tr key={t.task_id}><td className="identifier">{t.task_id}<br/>{t.goal_id}</td><td>{t.status} · {t.executor}</td>
                <td>Suspended {show(t.suspended)} · exclusive {show(t.exclusive_only)}<br/>Prefer over {show(t.preferred_over_task_id)}<br/>Run after {show(t.run_after_task_id)}</td>
                <td>{show(t.deadline)}<br/>Version {t.version}</td></tr>)}</tbody></>}
        </table></div>}
        <div className="actions"><button className="secondary" disabled={!cursor} onClick={()=>setCursor(null)}>Newest page</button>
          <button className="secondary" disabled={!queue.next_before} onClick={()=>setCursor(queue.next_before)}>Older records</button></div>
        <p className="muted">32 records per page ordered by updated time, not actual scheduler order. Tasks are owner workflow records, not P0/P1/P2 operations. Historical status is not proof of current evidence.</p></div>}
      {detail&&<OperationView value={detail} onInspect={inspect}/>}
    </>}
    {mode==="monitor"&&monitor&&<AutonomyMonitor value={monitor} onInspect={id=>{setKind("OPERATIONS");setMode("queue");setCursor(null);inspect(id);}}/>}
    {mode==="lifecycle"&&overview&&<><LifecycleView value={overview} inspectEpoch={e=>{setEpoch(e);setAfterTask(null);setRevision(n=>n+1);}}/>
      {alignment&&<AlignmentView value={alignment} next={()=>{if(alignment.next_after_task)setAfterTask(alignment.next_after_task);}}/>}</>}
    {mode==="resources"&&overview&&budgets&&<><ResourceView overview={overview} budgets={budgets}
      next={()=>{if(budgets.next_offset!==null)setBudgetPage({offset:budgets.next_offset,expected_revision:budgets.budget_revision});}}/>
      <button className="secondary" onClick={()=>setBudgetPage({offset:0,expected_revision:null})}>First budget page</button></>}
  </section>;
}
