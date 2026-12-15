import type { Spec } from "./models";
import type { Window, Windows, Usage, UsageGroup } from "./budgets";
import { count, missingSamples } from "./budgets";
import { ruleLabel } from "./budget_editors";

function remaining(value:string|null,hasLimit:boolean,unknown:boolean){
  return !hasLimit?"No limit":unknown?"Unknown — incomplete accounting":count(value);
}
function displayWindow(row:Window,registry:Spec){
  const used=row.rule.metric==="REQUESTS"?row.totals.requests:row.totals.tokens;
  return <tr key={JSON.stringify([row.rule.scope,row.rule.target_id,row.rule.workload,row.rule.metric,row.rule.window_seconds])}>
    <td>{ruleLabel(row.rule,registry)}<br/><small>{row.rule.target_id??""}</small>
      <br/><small>{new Date(row.window_start).toISOString()} – {new Date(row.window_end).toISOString()}</small></td>
    <td>{row.rule.hard_limit===null?"None":row.rule.hard_limit.toLocaleString()} hard<br/>
      {row.rule.soft_limit===null?"None":row.rule.soft_limit.toLocaleString()} soft<br/>
      P0 reserve: {row.rule.p0_reserved.toLocaleString()}</td>
    <td>{count(used)} {row.rule.metric==="REQUESTS"?"requests":"tokens"}{row.accounted_unknown?" (partial)":""}
      <br/>{count(row.totals.active_requests)} active · {count(row.totals.stopped_requests)} stopped
      <br/>Unknown token accounting: {count(row.totals.unknown)} attempts</td>
    <td>{remaining(row.hard_remaining,row.rule.hard_limit!==null,row.accounted_unknown)}
      <br/>Non-P0: {remaining(row.non_p0_remaining,row.rule.hard_limit!==null,row.accounted_unknown)}
      <br/>Soft exceeded: {row.rule.soft_limit===null?"No soft limit":row.soft_exceeded===null?"Unknown":row.soft_exceeded?"Yes":"No"}</td>
    <td>Input {count(row.totals.input_tokens_reported)}<br/>Output {count(row.totals.output_tokens_reported)}
      <br/>{count(row.totals.incomplete_reported_requests)} incomplete reports</td>
    <td>Input {count(row.totals.active_input_reserved)}<br/>Output {count(row.totals.active_output_reserved)}</td>
  </tr>;
}
export function BudgetWindows({value,registry,offset,busy,page}:{
  value:Windows|null;registry:Spec;offset:number;busy:boolean;page:(offset:number)=>void;
}){
  return <div className="panel"><h2>Budget windows</h2>
    <p className="muted">Complete user-wide accounting for each rule, using the existing fixed UTC admission windows.
      Active reservation sums are limited to that rule's window. Accounted tokens combine reports and bounds;
      partial token totals are not actual measured usage or proof of remaining budget.</p>
    {!value?<p>Window observations unavailable. Refresh to read current limits and totals.</p>:<>
      <p>As of {new Date(value.as_of).toLocaleString()} · budget revision {value.revision} · registry {value.registry_revision}</p>
      {!value.records.length?<p>No rules on this page.</p>:<div className="table-wrap"><table>
        <thead><tr><th>Rule / UTC window</th><th>Limits</th><th>Accounted</th><th>Remaining / soft</th>
          <th>Reported tokens</th><th>Active reserved tokens</th></tr></thead>
        <tbody>{value.records.map(row=>displayWindow(row,registry))}</tbody></table></div>}
      <div className="actions">
        <button className="secondary" disabled={busy||offset===0} onClick={()=>page(Math.max(0,offset-16))}>Previous rules</button>
        <button className="secondary" disabled={busy||value.next_offset===null} onClick={()=>{if(value.next_offset!==null)page(value.next_offset);}}>Next rules</button>
      </div>
    </>}
    <p className="muted">Remaining is an observation, not a reservation or guarantee of admission. Unknown hard-token accounting fails closed.</p>
  </div>;
}
function measured(g:UsageGroup){
  return <><span>Input {count(g.input_tokens_reported)} · {count(g.input_known_attempts)} known</span>
    <br/>Output {count(g.output_tokens_reported)} · {count(g.output_known_attempts)} known
    <br/>Missing input/output samples {missingSamples(g.admitted_attempts,g.input_known_attempts)} / {missingSamples(g.admitted_attempts,g.output_known_attempts)}
    <br/>Cached input subset {count(g.cached_input_tokens_reported)} ({count(g.cache_known_attempts)} samples)
    <br/>Reasoning output subset {count(g.reasoning_output_tokens_reported)} ({count(g.reasoning_known_attempts)} samples)</>;
}
export function BudgetUsage({value,registry}:{value:Usage|null;registry:Spec}){
  const name=(id:string|null)=>id===null?"None":registry.profiles.find(p=>p.profile_id===id)?.model??id;
  return <div className="panel"><h2>Model usage and reservation observations</h2>
    {!value?<p>Usage unavailable. No measurements inferred.</p>:<>
      <p>As of {new Date(value.as_of).toLocaleString()} · budget revision {value.revision} · registry {value.registry_revision}</p>
      <h3>Recorded profile occupancy</h3>
      <p className="muted">All active dispatches for this user, across admission windows. Available slots do not prove model health, GPU capacity or admission.</p>
      {value.active_profiles_truncated&&<p className="notice">Occupancy list truncated; omitted profiles are not assumed idle.</p>}
      <div className="table-wrap"><table><thead><tr><th>Current / historical profile</th><th>Configured slots</th>
        <th>Active / non-P0</th><th>Available / non-P0</th></tr></thead><tbody>
        {value.active_profiles.map(p=><tr key={p.profile_id}><td>{name(p.profile_id)}<br/><small>{p.profile_id}</small></td>
          <td>{p.configured_limit??"Not configured"} · P0 reserve {p.configured_p0_reserved_slots??"Unknown"}</td>
          <td>{count(p.active_requests)} / {count(p.active_non_p0)}</td>
          <td>{count(p.available_slots)} / {count(p.non_p0_available_slots)}</td></tr>)}</tbody></table></div>
      <h3>Usage by workload</h3>
      <p className="muted">All retained admitted attempts, including failed, stopped and active attempts; rejected attempts are excluded.
        Groups separate source and data class (direct profile probes have no workload). Measured latency is invocation duration in milliseconds,
        not queue time or first-token latency. Reservation sums are historical admission bounds, not consumed tokens or currently held slots.</p>
      {value.groups_truncated&&<p className="notice">Usage groups truncated to 100. No combined total inferred.</p>}
      {!value.groups.length?<p>No retained admitted attempts.</p>:<div className="table-wrap"><table>
        <thead><tr><th>Workload / data / source</th><th>Attempts</th><th>Measured latency (ms)</th>
          <th>Provider-reported tokens</th><th>Reservation bounds (tokens)</th></tr></thead>
        <tbody>{value.groups.map(g=><tr key={JSON.stringify([g.workload,g.data_class,g.source_kind])}>
          <td>{g.workload??"Direct / unspecified"}<br/>{g.data_class} · {g.source_kind}</td>
          <td>{count(g.admitted_attempts)} total<br/>{count(g.succeeded)} succeeded · {count(g.failed)} failed
            <br/>{count(g.active)} active · {count(g.stopped)} stopped</td>
          <td>Mean {g.latency_mean_ms??"Unknown"}<br/>Min {count(g.latency_min_ms)} · max {count(g.latency_max_ms)}
            <br/>{count(g.latency_samples)} measured · {missingSamples(g.admitted_attempts,g.latency_samples)} missing</td>
          <td>{measured(g)}</td>
          <td>Configured input {count(g.configured_input_reserved)} ({count(g.configured_input_samples)} samples)
            <br/>Estimated input {count(g.estimated_input_reserved)} ({count(g.estimated_input_samples)} samples)
            <br/>Unclassified input {count(g.unclassified_input_reserved)} ({count(g.unclassified_input_samples)} samples)
            <br/>Output bound {count(g.output_tokens_reserved)} ({count(g.output_reserved_samples)} samples)</td>
        </tr>)}</tbody></table></div>}
      <p className="muted">Cached and reasoning token counts are subsets, not added to totals. Monetary cost, currency and rate revision:
        unavailable. No approved pricing data is recorded; no cost estimate or zero cost is assumed.</p>
      <h3>Recent dispatches and recorded bounds</h3>
      <p className="muted">Latest 32 dispatch records, including denials. Reservation records remain historical after completion;
        a stopped or failed invocation may have unknown consumption. Names are from the current registry, not historical identity.
        Use the shown IDs and revisions for reconciliation.</p>
      {value.dispatches_truncated&&<p className="notice">Older dispatches omitted.</p>}
      <div className="table-wrap"><table><thead><tr><th>Dispatch / instance</th><th>Workload / profile</th><th>Outcome</th>
        <th>Reserved input / output</th><th>Reported input / output</th><th>Measured ms / findings</th></tr></thead>
        <tbody>{value.dispatches.map(d=><tr key={d.dispatch_id}>
          <td><small>{d.dispatch_id}<br/>{d.instance_id}</small><br/>{new Date(d.created_at).toLocaleString()}</td>
          <td>{d.workload??"Direct / unspecified"} · {d.source_kind}<br/>{name(d.profile_id)}
            <br/><small>Registry {d.registry_revision??"None"} · budget {d.budget_policy_revision??"None"}</small></td>
          <td>{d.status} · {d.reason}<br/>{d.priority_class??"Unknown priority"} · {d.data_class}</td>
          <td>{count(d.input_tokens_reserved)} / {count(d.output_tokens_reserved)}<br/>{d.input_bound_kind??"Not classified"}</td>
          <td>{count(d.input_tokens_reported)} / {count(d.output_tokens_reported)}
            <br/>Cached {count(d.cached_input_tokens_reported)} · reasoning {count(d.reasoning_output_tokens_reported)}</td>
          <td>{count(d.invocation_duration_ms)} ms<br/>{count(d.soft_limit_findings)} recorded soft findings</td>
        </tr>)}</tbody></table></div>
    </>}
  </div>;
}
