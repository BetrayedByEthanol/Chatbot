import { useEffect, useRef, useState } from "react";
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
function Login({ onLogin, busy, onBusy }: {
  onLogin: (s: Session) => void; busy: boolean; onBusy: (b: boolean) => void;
}) {
  const [error, setError] = useState("");
  const [kind, setKind] = useState<Session["kind"]>("operator");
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
    <p className="muted">Choose an existing authority. Credentials are not saved by this dashboard.
      Runtime operator access does not confer persona inspection or user-command rights.</p>
    <form onSubmit={submit}>
      <label htmlFor="authority">Authority</label>
      <select id="authority" value={kind} disabled={busy} onChange={event => {
        setKind(event.target.value as Session["kind"]); setError(""); if (input.current) input.current.value = "";
      }}>
        <option value="operator">Local operator · runtime controls</option>
        <option value="configuration">Local configuration · models, credentials and budgets</option>
        <option value="inspection">Inspection · metadata & diagnostics</option>
        <option value="lifecycle">Application · persona selection & presence</option>
        <option value="application">Application · operational controls</option>
      </select>
      <p className="muted">{kind === "operator" ? "Use the credential displayed in the dashboard launcher terminal." :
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
  const [page, setPage] = useState<"overview" | "diagnostics" | "turns" | "execution" | "persona" | "memory-workflow" | "logs">("overview");
  const [operatorPage,setOperatorPage]=useState<"runtime"|"diagnostics"|"evaluation">("runtime");
  const [selectedTurn,setSelectedTurn]=useState<string|null>(null);
  const [configurationPage, setConfigurationPage] = useState<"credentials" | "models" | "budgets">("models");
  const feed = useRef(initialFeed());
  return <div className="shell">
    <aside><div className="brand"><span className="mark">P</span><div>Persona<small>Local administration</small></div></div>
      <nav aria-label="Dashboard pages">
        {session.kind === "inspection" && <>
          <button aria-current={page === "overview" ? "page" : undefined} onClick={() => setPage("overview")}>Instance overview</button>
          <button aria-current={page === "diagnostics" ? "page" : undefined} onClick={() => setPage("diagnostics")}>Live diagnostics</button>
          <button aria-current={page === "logs" ? "page" : undefined} onClick={()=>setPage("logs")}>Logs &amp; failures</button>
          <button aria-current={page === "turns" ? "page" : undefined} onClick={() => {setSelectedTurn(null);setPage("turns");}}>Turn diagnostics</button>
          <button aria-current={page === "execution" ? "page" : undefined} onClick={()=>setPage("execution")}>Execution diagnostics</button>
          <button aria-current={page === "persona" ? "page" : undefined} onClick={()=>setPage("persona")}>Persona state</button>
          <button aria-current={page === "memory-workflow" ? "page" : undefined} onClick={()=>setPage("memory-workflow")}>Memory &amp; workflow</button>
        </>}
        {session.kind === "operator" && <><button aria-current={operatorPage==="runtime"?"page":undefined} onClick={()=>setOperatorPage("runtime")}>Runtime management</button>
          <button aria-current={operatorPage==="diagnostics"?"page":undefined} onClick={()=>setOperatorPage("diagnostics")}>Diagnostic configuration</button>
          <button aria-current={operatorPage==="evaluation"?"page":undefined} onClick={()=>setOperatorPage("evaluation")}>Behavioral testing</button></>}
        {session.kind === "lifecycle" && <button aria-current="page">Persona selection</button>}
        {session.kind === "application" && <button aria-current="page">Operational controls</button>}
        {session.kind === "configuration" && <>
          <button aria-current={configurationPage === "models" ? "page" : undefined} onClick={() => setConfigurationPage("models")}>Model registry</button>
          <button aria-current={configurationPage === "credentials" ? "page" : undefined} onClick={() => setConfigurationPage("credentials")}>Model credentials</button>
          <button aria-current={configurationPage === "budgets" ? "page" : undefined} onClick={() => setConfigurationPage("budgets")}>Budgets & usage</button>
        </>}
      </nav><div className="scope"><span>{session.kind === "operator" ? "Local operator" :
          session.kind === "lifecycle" ? "Application lifecycle" : session.kind === "application" ? "Application controls" : session.kind === "configuration" ? "Local configuration" : "Inspection"} session</span>
        <code>{session.instance_id ?? "Configured local deployment"}</code>
        <button className="secondary" onClick={logout}>Disconnect / change authority</button></div>
    </aside>
    <main className="workspace">{session.kind === "operator" ? (operatorPage==="diagnostics"?<DiagnosticLevels onDenied={onDenied}/>:operatorPage==="evaluation"?<BehavioralTesting onDenied={onDenied}/>:<RuntimeManagement onDenied={onDenied}/>) :
      session.kind === "configuration" ? (configurationPage === "models" ? <ModelConfiguration instanceId={session.instance_id} onDenied={onDenied}/> : configurationPage === "budgets" ? <BudgetConfiguration instanceId={session.instance_id} onDenied={onDenied}/> : <CredentialManagement instanceId={session.instance_id} onDenied={onDenied}/>) :
      session.kind === "lifecycle" ? <LifecycleManagement session={session} onSession={onSession} onDenied={onDenied}/> :
      session.kind === "application" ? <OperationalControls session={session} onDenied={onDenied}/> :
      page === "overview" ? <Overview session={session} onDenied={onDenied}/> :
      page === "turns" ? <TurnDiagnostics session={session} initialTurn={selectedTurn} onDenied={onDenied}/> :
      page === "execution" ? <ExecutionDiagnostics session={session} onDenied={onDenied}/> :
      page === "persona" ? <PersonaState session={session} onDenied={onDenied}/> :
      page === "memory-workflow" ? <MemoryWorkflow session={session} onDenied={onDenied}/> :
      page === "logs" ? <DiagnosticTools session={session} onDenied={onDenied} onTurn={id=>{setSelectedTurn(id);setPage("turns");}}/> :
      <Diagnostics session={session} feedRef={feed} onDenied={onDenied} onTurn={id=>{setSelectedTurn(id);setPage("turns");}}/>}</main>
  </div>;
}
function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [busy, setBusy] = useState(true);
  const [notice, setNotice] = useState("");
  // Stable callbacks avoid recreating the stream on every incoming page.
  const onDenied = useRef(() => {
    setSession(null); setNotice("Authorization ended. Display cleared.");
  }).current;
  useEffect(() => {
    let alive = true;
    const controller = new AbortController();
    request<unknown>("/session", {signal: controller.signal}).then(value => {
      if (alive && isSession(value)) setSession(value);
    }).catch(() => { /* Reauthenticate without making an owner change. */ })
      .finally(() => { if (alive) setBusy(false); });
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
      <Login onLogin={s => {setNotice(""); setSession(s);}} busy={busy} onBusy={setBusy}/></>;
}
createRoot(document.getElementById("root")!).render(<App/>);
