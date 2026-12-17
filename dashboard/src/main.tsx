import { useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent, MutableRefObject } from "react";
import { createRoot } from "react-dom/client";
import { appendFrame, initialFeed, parseFrame } from "./stream";
import type { Feed } from "./stream";
import { API, denied, isSession, request } from "./api";
import type { Session, InspectionSession, LifecycleSession } from "./api";
import { RuntimeManagement } from "./runtime";
import { LifecycleManagement } from "./lifecycle";
import { CredentialManagement } from "./credentials";
import { ModelConfiguration } from "./model_configuration";
import { BudgetConfiguration } from "./budget_configuration";
import { TurnDiagnostics } from "./turn_diagnostics";
import { ExecutionDiagnostics } from "./execution_view";
import { PersonaState } from "./persona_state_view";
import { MemoryWorkflow } from "./memory_workflow_view";
import { OperationalControls } from "./operational_controls";
import { DiagnosticLevels, DiagnosticTools } from "./diagnostic_tools_view";
import { BehavioralTesting } from "./evaluation_view";
import "./style.css";

type Instance = {
  instance_id: string; user_id: string; persona_id: string; version: number;
  mode: string; generation: number | null; background_epoch: number | null;
  presence_revision: number | null;
};
const instancePath = (s: InspectionSession) => "/instances/" + encodeURIComponent(s.instance_id);
function Login({ onLogin, busy, onBusy, unified }: {
  onLogin: (s: Session) => void; busy: boolean; onBusy: (b: boolean) => void; unified:boolean;
}) {
  const [error, setError] = useState("");
  const [selectedKind, setKind] = useState<Session["kind"]>("operator");
  const kind=unified?"admin":selectedKind;
  const input = useRef<HTMLInputElement>(null);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !input.current) return;
    const credential = input.current.value.trim();
    input.current.value = "";
    setError(""); onBusy(true);
    try {
      const session = await request<Session>("/session", {method: "POST",
        body: JSON.stringify({kind, credential})});
      if (!isSession(session) || session.kind !== kind)
        throw new Error("Unexpected session");
      onLogin(session);
    } catch (e) {
      setError(denied(e) ? "Credential rejected or no longer authorized." : "Administration service unavailable.");
    } finally { onBusy(false); }
  }
  return <main className="login">
    <p className="eyebrow">PERSONA / LOCAL ADMINISTRATION</p>
    <h1>Connect to local administration</h1>
    <p className="muted">{unified?"Use the single local administrator credential displayed in the launcher. All configured pages share this session; owner checks still apply.":"Choose an existing authority. Credentials are not saved by this dashboard. Runtime operator access does not confer persona inspection or user-command rights."}</p>
    <form onSubmit={submit}>
      {!unified&&<><label htmlFor="authority">Authority</label>
      <select id="authority" value={kind} disabled={busy} onChange={event => {
        setKind(event.target.value as Session["kind"]); setError(""); if (input.current) input.current.value = "";
      }}>
        <option value="operator">Local operator · runtime controls</option>
        <option value="configuration">Local configuration · models, credentials and budgets</option>
        <option value="inspection">Inspection · metadata & diagnostics</option>
        <option value="lifecycle">Application · persona selection & presence</option>
        <option value="application">Application · operational controls</option>
      </select></>}
      <p className="muted">{kind === "admin" ? "One session for runtime, models, metadata, evaluation and scoped persona controls." : kind === "operator" ? "Use the credential displayed in the dashboard launcher terminal." :
        kind === "configuration" ? "Use the separate configuration credential from an explicitly enabled launcher." :
        kind === "inspection" ? "Use an operator-issued inspection credential for the configured instance." :
          "Use an authenticated application credential for the configured selected instance."}</p>
      <label htmlFor="credential">Credential</label>
      <input id="credential" ref={input} type="password" autoComplete="off" required
        minLength={kind === "inspection" ? 47 : 43} maxLength={kind === "inspection" ? 47 : 43} spellCheck={false} disabled={busy}/>
      <button type="submit" disabled={busy}>{busy ? "Connecting…" : "Connect"}</button>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
  </main>;
}
function Overview({session, onDenied}: {session: InspectionSession; onDenied: () => void}) {
  const [instance, setInstance] = useState<Instance | null>(null);
  const [state, setState] = useState("Loading instance metadata…");
  const [observed, setObserved] = useState("");
  useEffect(() => {
    let alive = true;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const value = await request<Instance>(instancePath(session), {signal: controller.signal});
        if (!alive) return;
        if (value.instance_id !== session.instance_id) throw new Error("Unexpected scope");
        setInstance(value); setState(""); setObserved(new Date().toLocaleTimeString());
      } catch (e) {
        if (!alive) return;
        setInstance(null);
        if (denied(e)) { onDenied(); return; }
        setState("Metadata unavailable. Retrying…");
      }
      if (alive) timer = setTimeout(read, 5000);
    }
    void read();
    return () => { alive = false; controller.abort(); clearTimeout(timer); };
  }, [session, onDenied]);
  return <section>
    <p className="eyebrow">AUTHORIZED INSPECTION</p><h1>Instance overview</h1>
    <p className="muted">Current owner projection. Inspection does not activate a persona.</p>
    {state && <p className="notice" role="status">{state}</p>}
    {instance && <>
      <div className="metrics">
        <article><span>Lifecycle</span><strong>{instance.mode}</strong></article>
        <article><span>State revision</span><strong>{instance.version}</strong></article>
        <article><span>Selection generation</span><strong>{instance.generation ?? "Unavailable"}</strong></article>
      </div>
      <div className="panel"><h2>Scope & lifecycle</h2><dl>
        <dt>Instance</dt><dd>{instance.instance_id}</dd><dt>User</dt><dd>{instance.user_id}</dd>
        <dt>Persona</dt><dd>{instance.persona_id}</dd><dt>Background epoch</dt><dd>{instance.background_epoch ?? "Unavailable"}</dd>
        <dt>Presence revision</dt><dd>{instance.presence_revision ?? "Unavailable"}</dd>
        <dt>Last observed</dt><dd>{observed}</dd>
      </dl></div>
    </>}
  </section>;
}
type FeedRef = MutableRefObject<Feed>;
function Diagnostics({session, feedRef, onDenied, onTurn}: {
  session: InspectionSession; feedRef: FeedRef; onDenied: () => void; onTurn: (id: string) => void;
}) {
  const [feed, setFeed] = useState(feedRef.current);
  const [status, setStatus] = useState("Connecting…");
  const [restart, setRestart] = useState(0);
  useEffect(() => {
    let alive = true, attempts = 0;
    let socket: WebSocket | null = null;
    let timer: ReturnType<typeof setTimeout>;
    const controller = new AbortController();
    const reset = () => {
      feedRef.current = initialFeed(); setFeed(feedRef.current);
    };
    function retry() {
      if (!alive) return;
      if (attempts >= 5) { setStatus("Connection unavailable. Reconnect manually."); return; }
      const delay = 1000 * 2 ** attempts++;
      setStatus("Disconnected · retrying from last cursor");
      timer = setTimeout(connect, delay);
    }
    async function connect() {
      if (!alive) return;
      // Recheck auth through the existing guarded metadata read before reconnect.
      try {
        const value = await request<Instance>(instancePath(session), {signal: controller.signal});
        if (value.instance_id !== session.instance_id) throw new Error("Unexpected scope");
      } catch (e) {
        if (!alive) return;
        if (denied(e)) { reset(); onDenied(); return; }
        retry(); return;
      }
      if (!alive) return;
      setStatus("Connecting…");
      const ws = new WebSocket("ws://" + window.location.host + API + "/diagnostics/live");
      socket = ws;
      ws.onopen = () => {
        if (alive) ws.send(JSON.stringify({type: "subscribe", after: feedRef.current.after}));
      };
      ws.onmessage = event => {
        if (!alive || socket !== ws) return;
        try {
          if (typeof event.data !== "string" || event.data.length > 65536) throw new Error("Invalid page");
          const frame = parseFrame(JSON.parse(event.data), session.instance_id, feedRef.current.after);
          feedRef.current = appendFrame(feedRef.current, frame);
          setFeed(feedRef.current);
          ws.send(JSON.stringify({type: "ack", after: frame.next_after}));
          attempts = 0;
          setStatus(frame.has_more ? "Live · catching up" : "Live · current");
        } catch {
          reset(); setStatus("Invalid stream data. Reconnect manually.");
          ws.onclose = null; ws.close();
        }
      };
      ws.onclose = event => {
        if (!alive || socket !== ws) return;
        if (event.code === 4403) { reset(); onDenied(); return; }
        if (event.code === 4409) {
          reset(); setStatus("Cursor no longer available. Reconnect from the beginning."); return;
        }
        if (event.code === 4400) { reset(); setStatus("Stream protocol rejected. Reconnect manually."); return; }
        retry();
      };
    }
    void connect();
    return () => {
      alive = false; controller.abort(); clearTimeout(timer);
      if (socket) { socket.onopen = null; socket.onmessage = null; socket.onclose = null; socket.close(); }
    };
  }, [session, feedRef, onDenied, restart]);
  return <section>
    <div className="page-title"><div><p className="eyebrow">COLLECTED METADATA</p><h1>Live diagnostics</h1></div>
      <button className="secondary" onClick={() => setRestart(x => x + 1)}>Reconnect</button></div>
    <p className="muted">Read-only collection stream. No prompts, private content or model reasoning.
      Only records collected by the existing runtime are displayed.</p>
    <p className="notice" role="status">{status}</p>
    <div className="metrics">
      <article><span>Cursor / watermark</span><strong>{feed.after} / {feed.watermark}</strong></article>
      <article><span>Unavailable collected records</span><strong>{String(feed.unavailable)}</strong></article>
      <article><span>Older rows removed from display</span><strong>{String(feed.displayDropped)}</strong></article>
    </div>
    {feed.unavailable > 0n && <p className="warning">Collection gap: retained records expired or were evicted.
      Producer-side losses are not measured by this count.</p>}
    {feed.rows.length === 0 ? <p className="panel muted">No collected records received. Collection may be idle
      or not enabled on the runtime; this is not evidence that no processing occurred.</p> :
      <div className="panel table-wrap"><table><thead><tr>
        <th>Sequence</th><th>Recorded at</th><th>Domain / code</th><th>Outcome / reason</th><th>Duration</th><th>Trace</th>
      </tr></thead><tbody>
      {[...feed.rows].reverse().map(row => <tr key={row.collection_sequence}>
        <td>{row.collection_sequence}</td><td>{new Date(row.recorded_at).toLocaleString()}</td>
        <td><strong>{row.domain}</strong><br/>{row.code}</td>
        <td>{row.outcome}<br/><span className="muted">{row.reason}</span></td>
        <td>{row.duration_ms === null ? "Not measured" : row.duration_ms + " ms"}</td>
        <td className="identifier">{row.trace_id}{row.turn_id&&<><br/><button className="secondary" onClick={()=>onTurn(row.turn_id!)}>Inspect turn</button></>}</td>
      </tr>)}
      </tbody></table></div>}
  </section>;
}
function Dashboard({session, logout, onDenied, onSession}: {
  session: Session; logout: () => void; onDenied: () => void; onSession: (s: LifecycleSession) => void;
}) {
  type Page = "overview"|"diagnostics"|"turns"|"execution"|"persona"|"memory-workflow"|"logs"|
    "runtime"|"diagnostic-levels"|"evaluation"|"models"|"credentials"|"budgets"|"lifecycle"|"application";
  const initial:Page=session.kind==="admin"||session.kind==="operator"?"runtime":session.kind==="configuration"?"models":
    session.kind==="application"?"application":session.kind==="lifecycle"?"lifecycle":"overview";
  const [page,setPage]=useState<Page>(initial);
  const [selectedTurn,setSelectedTurn]=useState<string|null>(null);
  const feed=useRef(initialFeed());
  const unified=session.kind==="admin";
  const scope=session.instance_id;
  // Stable UI projections select a page only; the server decides authority.
  const inspection=useMemo<InspectionSession>(()=>({kind:"inspection",instance_id:scope??""}),[scope]);
  const application=useMemo(()=>({kind:"application" as const,instance_id:scope??""}),[scope]);
  const lifecycle=useMemo<LifecycleSession>(()=>({kind:"lifecycle",instance_id:scope??""}),[scope]);
  const nav=(id:Page,label:string)=> <button key={id} aria-current={page===id?"page":undefined}
    onClick={()=>{if(id==="turns")setSelectedTurn(null);setPage(id);}}>{label}</button>;
  const onTurn=(id:string)=>{setSelectedTurn(id);setPage("turns");};
  return <div className="shell">
    <aside><div className="brand"><span className="mark">P</span><div>Persona<small>Local administration</small></div></div>
      <nav aria-label="Dashboard pages">
        {(unified||session.kind==="operator")&&<>
          {nav("runtime","Runtime management")}{nav("diagnostic-levels","Diagnostic configuration")}{nav("evaluation","Behavioral testing")}
        </>}
        {(unified||session.kind==="configuration")&&<>
          {nav("models","Model registry")}{nav("credentials","Model credentials")}{nav("budgets","Budgets & usage")}
        </>}
        {(unified||session.kind==="inspection")&&<>
          {nav("overview","Instance overview")}{nav("diagnostics","Live diagnostics")}{nav("logs","Logs & failures")}
          {nav("turns","Turn diagnostics")}{nav("execution","Execution diagnostics")}{nav("persona","Persona state")}
          {nav("memory-workflow","Memory & workflow")}
        </>}
        {(unified||session.kind==="lifecycle")&&nav("lifecycle","Persona selection")}
        {(unified||session.kind==="application")&&nav("application","Operational controls")}
      </nav><div className="scope"><span>{unified?"Local administrator":session.kind==="operator"?"Local operator":
        session.kind==="configuration"?"Local configuration":session.kind==="application"?"Application controls":
        session.kind==="lifecycle"?"Application lifecycle":"Inspection"} session</span>
        <code>{scope??"Configured local deployment"}</code>
        <button className="secondary" onClick={logout}>{unified?"Disconnect":"Disconnect / change authority"}</button></div>
    </aside>
    <main className="workspace">
      {page==="runtime"?<RuntimeManagement onDenied={onDenied}/>:page==="diagnostic-levels"?<DiagnosticLevels onDenied={onDenied}/>:
       page==="evaluation"?<BehavioralTesting onDenied={onDenied}/>:
       page==="models"?<ModelConfiguration instanceId={scope??""} onDenied={onDenied} unified={unified}/>:
       page==="credentials"?<CredentialManagement instanceId={scope??""} onDenied={onDenied}/>:
       page==="budgets"?<BudgetConfiguration instanceId={scope??""} onDenied={onDenied}/>:
       page==="lifecycle"?<LifecycleManagement session={lifecycle} onSession={onSession} onDenied={onDenied} allowSwitch={!unified}/>:
       page==="application"?<OperationalControls session={application} onDenied={onDenied}/>:
       page==="overview"?<Overview session={inspection} onDenied={onDenied}/>:
       page==="turns"?<TurnDiagnostics session={inspection} initialTurn={selectedTurn} onDenied={onDenied}/>:
       page==="execution"?<ExecutionDiagnostics session={inspection} onDenied={onDenied}/>:
       page==="persona"?<PersonaState session={inspection} onDenied={onDenied}/>:
       page==="memory-workflow"?<MemoryWorkflow session={inspection} onDenied={onDenied}/>:
       page==="logs"?<DiagnosticTools session={inspection} onDenied={onDenied} onTurn={onTurn}/>:
       <Diagnostics session={inspection} feedRef={feed} onDenied={onDenied} onTurn={onTurn}/>}
    </main>
  </div>;
}
function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [busy, setBusy] = useState(true);
  const [unified,setUnified]=useState(false);
  const [notice, setNotice] = useState("");
  // Stable callbacks avoid recreating the stream on every incoming page.
  const onDenied = useRef(() => {
    setSession(null); setNotice("Authorization ended. Display cleared.");
  }).current;
  useEffect(() => {
    let alive = true;
    const controller = new AbortController();
    Promise.all([
      request<{unified:boolean}>("/admin-mode",{signal:controller.signal}).catch(()=>({unified:false})),
      request<unknown>("/session",{signal:controller.signal}).catch(()=>null)
    ]).then(([mode,value])=>{
      if(alive){setUnified(mode.unified);if(isSession(value))setSession(value);}
    }).finally(()=>{if(alive)setBusy(false);});
    return () => { alive = false; controller.abort(); };
  }, []);
  async function logout() {
    setSession(null); setBusy(true); setNotice("");
    try { await request<void>("/logout", {method: "POST", body: "{}"}); }
    catch { setNotice("Local display cleared; server logout could not be confirmed."); }
    finally { setBusy(false); }
  }
  return session ? <Dashboard session={session} logout={logout} onDenied={onDenied} onSession={setSession}/> :
    <>{notice && <p className="global-notice" role="alert">{notice}</p>}
      <Login onLogin={s => {setNotice(""); setSession(s);}} busy={busy} onBusy={setBusy} unified={unified}/></>;
}
createRoot(document.getElementById("root")!).render(<App/>);
