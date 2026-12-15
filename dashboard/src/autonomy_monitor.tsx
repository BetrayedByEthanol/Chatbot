import type { Monitor } from "./execution_actions";

const shown=(v:string|number|null)=>v===null?"NOT_RECORDED":String(v);
const truncated=(v:boolean)=>v?<p className="notice">Bounded records; additional evidence may exist.</p>:null;
export function AutonomyMonitor({value,onInspect}:{value:Monitor;onInspect:(id:string)=>void}){
  return <section><div className="panel"><h2>Autonomous selection evidence</h2><p>Observed {value.observed_at}</p>
    <p className="muted">A task admission is a recorded P0 queue event from the Background producer. A staged Goal job is the Goal owner's selected assessment, not necessarily a dispatched operation. No new evaluation or eligibility check occurs here.</p>
    {!value.selections.length?<p>No retained selection evidence.</p>:<div className="table-wrap"><table><thead><tr><th>Selected work / epoch</th><th>Actual selection record</th><th>Current owner statuses / references</th><th></th></tr></thead>
      <tbody>{value.selections.map(s=><tr key={s.selection+":"+s.operation_id}><td className="identifier">Goal {s.goal_id}<br/>Task {shown(s.task_id)}<br/>Epoch {s.background_epoch}</td>
        <td>{s.selection}<br/>{s.recorded_at}<br/>{s.selection==="GOAL_STAGED"?(s.plan_review_id?"Reviewed gap selection":"Legacy leaf selection"):"Recorded autonomous admission"}<br/>
        {s.selection==="TASK_ADMITTED"&&<small>Individual ordering reason: NOT_RECORDED unless a claim proof below exists.</small>}</td>
        <td>{shown(s.job_status)} / {shown(s.operation_status)}<br/>Operation {s.operation_id}<br/>Event {shown(s.event_id)}<br/>Review {shown(s.plan_review_id)}</td>
        <td>{s.operation_status!==null&&<button className="secondary" onClick={()=>onInspect(s.operation_id)}>Inspect operation</button>}</td></tr>)}</tbody></table></div>}
    {truncated(value.selections_truncated)}
    <h3>Recorded ALIGN-01 rejection / review findings</h3>
    {!value.alignment_rejections.length?<p>No retained blocked or review findings.</p>:<div className="table-wrap"><table><thead><tr><th>Task / goal</th><th>Epoch / finding</th><th>Recorded reason</th></tr></thead>
      <tbody>{value.alignment_rejections.map(r=><tr key={r.background_epoch+":"+r.task_id}><td>{r.task_id}<br/>{r.goal_id}</td>
        <td>{r.background_epoch} · {r.decision}</td><td>{r.reason}<br/>{r.verified_at}</td></tr>)}</tbody></table></div>}
    {truncated(value.alignment_truncated)}
    <p className="muted">These are alignment findings, not claims that a later scan considered or rejected a specific candidate.</p>
    <h3>Actual claim priority arbitration</h3>
    {!value.arbitration.length?<p>NOT_RECORDED</p>:value.arbitration.map(a=><article key={a.event_id} className="panel"><p>{a.kind} · {a.recorded_at}</p>
      <dl><dt>Claimed operation</dt><dd>{a.operation_id}</dd><dt>Displaced candidate</dt><dd>{a.displaced_operation_id}</dd>
        <dt>Preference / claim event</dt><dd>{a.preference_event_id}<br/>{a.event_id}</dd></dl>
      <button className="secondary" onClick={()=>onInspect(a.operation_id)}>Inspect claim</button>{" "}
      <button className="secondary" onClick={()=>onInspect(a.displaced_operation_id)}>Inspect displaced candidate</button></article>)}
    {truncated(value.arbitration_truncated)}
    <h3>Producer polling timestamps</h3>
    {!value.polls.length?<p>NOT_RECORDED</p>:value.polls.map(p=><p key={p.background_epoch}>Epoch {p.background_epoch} · Task scan {shown(p.autonomous_polled_at)} · Goal scan {shown(p.goal_autonomy_polled_at)}</p>)}
    {truncated(value.polls_truncated)}
    <p className="muted">Polling is not evidence of a candidate, rejection or worker liveness. Other skip reasons remain NOT_RECORDED.</p></div>
    <div className="panel"><h2>Recovery and unresolved operation state</h2>
      <p className="muted">Current owner status and retained reservations. Expired lease observations are not proof that recovery has run. Unknown external outcomes remain quarantined.</p>
      {!value.unresolved.length?<p>No unresolved records on this page.</p>:<div className="table-wrap"><table><thead><tr><th>Operation / status</th><th>Effect / attempt</th><th>Recorded lease / eligible time</th><th>Reservation / checkpoint</th><th></th></tr></thead>
        <tbody>{value.unresolved.map(o=><tr key={o.operation_id}><td className="identifier">{o.operation_id}<br/>{o.status}
          {o.status==="OUTCOME_UNKNOWN"&&<><br/>QUARANTINED — no retry</>}
          {(o.status==="CANCEL_REQUESTED"||o.status==="SUSPEND_REQUESTED")&&<><br/>Request, not confirmed stop</>}</td>
          <td>{o.effect_class} / {o.effect_status}<br/>{o.attempt_count}/{o.max_attempts} · claim {o.claim_generation}</td>
          <td>{shown(o.lease_until)}<br/>{o.eligible_at}</td><td>{o.reserved_units} units<br/>Checkpoint {String(o.has_checkpoint)}</td>
          <td><button className="secondary" onClick={()=>onInspect(o.operation_id)}>Inspect</button></td></tr>)}</tbody></table></div>}
      {truncated(value.unresolved_truncated)}
      <h3>Actual recovery, cancellation and suspension events</h3>
      {!value.recovery.length?<p>NOT_RECORDED</p>:<div className="table-wrap"><table><thead><tr><th>Operation</th><th>Recorded event</th><th>Recorded outcome</th><th>Time / event ID</th></tr></thead>
        <tbody>{value.recovery.map(e=><tr key={e.event_id}><td><button className="secondary" onClick={()=>onInspect(e.operation_id)}>Inspect</button><br/><small>{e.operation_id}</small></td>
          <td>{e.event_type}<br/>Stream {e.stream_sequence}</td><td>{shown(e.recorded_status)}</td><td>{e.recorded_at}<br/><small>{e.event_id}</small></td></tr>)}</tbody></table></div>}
      {truncated(value.recovery_truncated)}
      <p className="muted">Operation events are recorded owner transitions. Free-text errors and external result content are not shown. To request an exact authorized cancellation or safe re-admission, disconnect and use an authenticated application session in Operational controls.</p></div></section>;
}
