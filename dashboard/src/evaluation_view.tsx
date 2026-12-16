import { useEffect, useRef, useState } from "react";
import { denied, request } from "./api";
import { parseModelIds, canStart, statusLabel, metric } from "./evaluation";
import type { EvaluationView, Mode, Suite, Thinking } from "./evaluation";

export function BehavioralTesting({onDenied}: {onDenied:()=>void}) {
  const [snapshot, setSnapshot] = useState<EvaluationView|null>(null);
  const [suite, setSuite] = useState<Suite>("dialogue");
  const [modelInput, setModelInput] = useState("qwen2.5:7b");
  const [mode, setMode] = useState<Mode>("full");
  const [thinking, setThinking] = useState<Thinking>("default");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const active = useRef<AbortController|null>(null);
  const pending = useRef(false);
  const revision = useRef(0);

  useEffect(()=>{
    const c = new AbortController();
    active.current=c;
    let timer: ReturnType<typeof setTimeout>;
    async function read(){
      const generation=revision.current;
      if(!pending.current){
        try {
          const value=await request<EvaluationView>("/evaluation/status",{signal:c.signal});
          if(!c.signal.aborted&&generation===revision.current) setSnapshot(value);
        } catch(e) {
          if(!c.signal.aborted&&generation===revision.current){
            setSnapshot(null);
            if(denied(e)){onDenied();return;}
            setNotice("Evaluation status unavailable.");
          }
        }
      }
      if(!c.signal.aborted)timer=setTimeout(read,2000);
    }
    void read();
    return ()=>{c.abort();clearTimeout(timer);active.current=null;};
  },[onDenied]);

  const models=parseModelIds(modelInput);
  const running=snapshot?.state==="RUNNING"||snapshot?.state==="CANCEL_REQUESTED";
  async function mutate(path:string,body:unknown){
    const c=active.current;
    if(!c||pending.current)return;
    pending.current=true;revision.current++;setBusy(true);setNotice("");
    try{
      const value=await request<EvaluationView>(path,{
        method:"POST",body:JSON.stringify(body),signal:c.signal,
      });
      if(!c.signal.aborted)setSnapshot(value);
    }catch(e){
      if(!c.signal.aborted){
        if(denied(e)){onDenied();return;}
        setNotice("Request not confirmed. Inspect current status before any retry; the runtime ownership lock or a prior test may be active.");
        setSnapshot(null);
      }
    }finally{
      pending.current=false;
      if(!c.signal.aborted)setBusy(false);
    }
  }
  async function start(){
    if(!snapshot?.enabled||!models||!confirmed||!canStart(snapshot.state,models,mode)||pending.current)return;
    setConfirmed(false);
    await mutate("/evaluation/start",{request_id:crypto.randomUUID(),suite,models,mode,thinking,confirmed:true});
  }
  async function cancel(){
    if(snapshot?.state!=="RUNNING"||!snapshot.run_id||pending.current)return;
    if(!window.confirm("Request cancellation after the current scenario step? The active model call is not forcibly interrupted."))return;
    await mutate("/evaluation/cancel",{run_id:snapshot.run_id,confirmed:true});
  }

  return <section>
    <p className="eyebrow">LOCAL OPERATOR · OFFLINE SYNTHETIC TESTS</p>
    <h1>Behavioral testing &amp; model comparisons</h1>
    <p>Run a fixed scenario against one model, or compare 2–5 models sequentially. Every model/mode case uses a fresh database on an invocation-owned local PostgreSQL container. No production persona data or routing changes.</p>
    <p className="warning">Requires the dashboard's trusted <code>--enable-evaluation</code> option, a stopped managed runtime, local Docker and Ollama on 127.0.0.1:11434. Tests hold the managed runtime ownership lock. Do not run competing model workloads on this host.</p>
    <p aria-live="polite">Status: <strong>{snapshot ? snapshot.enabled ? statusLabel(snapshot.state) : "Disabled by launcher" : "Unavailable"}</strong>{snapshot?.reason==="INFRASTRUCTURE_OR_EVIDENCE_UNCONFIRMED" ? " · Evidence or cleanup unconfirmed; inspect retained local files." : ""}</p>
    {notice&&<p role="alert">{notice}</p>}
    <fieldset disabled={!snapshot?.enabled||running||busy}>
      <legend>Configure repeatable workload</legend>
      <label>Scenario <select value={suite} onChange={e=>{setSuite(e.target.value as Suite);setConfirmed(false);}}>
        <option value="dialogue">Natural dialogue — 25-turn comparison</option>
        <option value="preference">Preference recall and correction</option>
      </select></label>
      <label>Local Ollama model IDs (comma separated)<input value={modelInput} maxLength={650} onChange={e=>{setModelInput(e.target.value);setConfirmed(false);}}/></label>
      {!models&&<p role="alert">Enter 1–5 distinct model IDs using supported characters.</p>}
      <label>Processing mode <select value={mode} onChange={e=>{setMode(e.target.value as Mode);setConfirmed(false);}}>
        <option value="full">Full adaptive path</option><option value="model-only">Model-only</option><option value="both">Both paths (2–5 models)</option>
      </select></label>
      {models?.length===1&&mode==="both"&&<p>Select one processing mode for a single model.</p>}
      <label>Thinking <select value={thinking} onChange={e=>{setThinking(e.target.value as Thinking);setConfirmed(false);}}>
        <option value="default">Model default</option><option value="off">Off</option><option value="on">On</option>
      </select></label>
      <p>Planned cases: {models ? models.length*(mode==="both"?2:1) : "—"}. Model IDs must already be available locally; no automatic download.</p>
      <label><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/> I authorize this offline synthetic test workload and have checked host capacity.</label>
      <button disabled={!models||!confirmed||!snapshot||!canStart(snapshot.state,models,mode)} onClick={()=>void start()}>Start test</button>
    </fieldset>
    {running&&<p><button disabled={busy||snapshot?.state!=="RUNNING"} onClick={()=>void cancel()}>Request cancellation</button> Cancellation is cooperative at scenario boundaries. Closing the dashboard does not cancel a run.</p>}
    {snapshot?.run_id&&<>
      <h2>Run {snapshot.run_id}</h2>
      <p>Evidence directory: <code>artifacts/adm-evaluation/{snapshot.run_id}</code> in the trusted checkout. Raw logs, prompts and transcripts are not served through the dashboard.</p>
      {snapshot.request&&<p>Suite: {snapshot.request.suite} · Mode: {snapshot.request.mode} · Thinking: {snapshot.request.thinking}</p>}
      {snapshot.cases.length>0&&<div className="table-scroll"><table>
        <thead><tr><th>Case / model</th><th>Mode</th><th>Evidence</th><th>Contracts</th><th>Behavior checks</th><th>Delivered / timed</th><th>Median ms</th><th>p95 ms</th><th>Mean words</th><th>Review status</th></tr></thead>
        <tbody>{snapshot.cases.map(row=><tr key={row.case_id}>
          <td>{row.case_id}<br/>{row.model}</td><td>{row.mode}</td><td>{row.evidence}</td>
          <td>{row.contract_passed===null?"—":row.contract_passed?"PASS":"FAIL"}</td>
          <td>{row.behavioral_checks_passed===null?"—":row.behavioral_checks_passed?"PASS":"FAIL"}</td>
          <td>{metric(row.delivered)} / {metric(row.timed)}</td><td>{metric(row.median_ms)}</td>
          <td>{metric(row.p95_ms)}</td><td>{metric(row.mean_words)}</td><td>{row.review_status}</td>
        </tr>)}</tbody>
      </table></div>}
      <p>Contract and scripted behavioral checks are not independent conversational-quality acceptance. Review packets and two reviewer scorecards remain in the private evidence directory. Never distribute the unblinded model map to blind reviewers.</p>
      <p>For comparison review completion, run the existing <code>scripts/review_natural_dialogue.py status</code> workflow against the comparison directory from a trusted terminal. This display reports initial review-packet status only, not subsequent adjudication.</p>
    </>}
    <h2>Interactive testing (terminal)</h2>
    <p>Use the existing interactive review or goal-creation harness via the offline runner. It takes the same managed runtime lock, creates an isolated database, and keeps the transcript on the host. Do not enter real private user data.</p>
    <code>python scripts/adm_behavioral_run.py --terminal-mode human --model {models?.[0]??"MODEL"}</code>
    <p><code>python scripts/adm_behavioral_run.py --terminal-mode goal-creation --model {models?.[0]??"MODEL"}</code></p>
    <p>Run from the checkout. If the dashboard uses a non-default runtime directory, pass the same trusted <code>--runtime-dir</code> in the terminal. After a dashboard restart, an existing test still holds the lock; recover evidence from the local run directory rather than relaunching blindly.</p>
  </section>;
}
