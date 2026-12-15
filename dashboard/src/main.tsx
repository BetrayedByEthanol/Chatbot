import { useEffect, useRef, useState } from "react";
import type { FormEvent, MutableRefObject } from "react";
import { createRoot } from "react-dom/client";
import { appendFrame, initialFeed, parseFrame } from "./stream";
import type { Feed } from "./stream";
import "./style.css";

const API = "/api/v1/admin";
type Session = { kind: "inspection"; instance_id: string };
type Instance = {
  instance_id: string; user_id: string; persona_id: string; version: number;
  mode: string; generation: number | null; background_epoch: number | null;
  presence_revision: number | null;
};
class RequestError extends Error {
  constructor(readonly status: number) { super("Request unavailable"); }
}
async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(API + path, { ...options, credentials: "same-origin", cache: "no-store",
    headers: options.method === "POST" ? {"Content-Type": "application/json"} : undefined });
  if (!response.ok) throw new RequestError(response.status);
  return response.status === 204 ? undefined as T : await response.json() as T;
}
const denied = (error: unknown) => error instanceof RequestError && [401, 403].includes(error.status);
const instancePath = (s: Session) => "/instances/" + encodeURIComponent(s.instance_id);
function Login({ onLogin, busy, onBusy }: {
  onLogin: (s: Session) => void; busy: boolean; onBusy: (b: boolean) => void;
}) {
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !input.current) return;
    const credential = input.current.value.trim();
    input.current.value = "";
    setError(""); onBusy(true);
    try {
      const session = await request<Session>("/session", {method: "POST",
        body: JSON.stringify({kind: "inspection", credential})});
      if (session.kind !== "inspection" || typeof session.instance_id !== "string")
        throw new Error("Unexpected session");
      onLogin(session);
    } catch (e) {
      setError(denied(e) ? "Credential rejected or no longer authorized." : "Administration service unavailable.");
    } finally { onBusy(false); }
  }
  return <main className="login">
    <p className="eyebrow">PERSONA / LOCAL ADMINISTRATION</p>
    <h1>Connect to inspection</h1>
    <p className="muted">Use an existing, operator-issued inspection credential for this configured instance.
      The credential is not saved by this dashboard.</p>
    <form onSubmit={submit}>
      <label htmlFor="credential">Inspection credential</label>
      <input id="credential" ref={input} type="password" autoComplete="off" required
        minLength={47} maxLength={47} spellCheck={false} disabled={busy}/>
      <button type="submit" disabled={busy}>{busy ? "Connecting…" : "Connect"}</button>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
  </main>;
}
function Overview({session, onDenied}: {session: Session; onDenied: () => void}) {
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
function Diagnostics({session, feedRef, onDenied}: {
  session: Session; feedRef: FeedRef; onDenied: () => void;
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
        <td className="identifier">{row.trace_id}</td>
      </tr>)}
      </tbody></table></div>}
  </section>;
}
function Dashboard({session, logout, onDenied}: {
  session: Session; logout: () => void; onDenied: () => void;
}) {
  const [page, setPage] = useState<"overview" | "diagnostics">("overview");
  const feed = useRef(initialFeed());
  return <div className="shell">
    <aside><div className="brand"><span className="mark">P</span><div>Persona<small>Local administration</small></div></div>
      <nav aria-label="Dashboard pages">
        <button aria-current={page === "overview" ? "page" : undefined} onClick={() => setPage("overview")}>Instance overview</button>
        <button aria-current={page === "diagnostics" ? "page" : undefined} onClick={() => setPage("diagnostics")}>Live diagnostics</button>
      </nav><div className="scope"><span>Inspection session</span><code>{session.instance_id}</code>
        <button className="secondary" onClick={logout}>Disconnect</button></div>
    </aside>
    <main className="workspace">{page === "overview" ?
      <Overview session={session} onDenied={onDenied}/> :
      <Diagnostics session={session} feedRef={feed} onDenied={onDenied}/>}</main>
  </div>;
}
function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  // Stable callbacks avoid recreating the stream on every incoming page.
  const onDenied = useRef(() => {
    setSession(null); setNotice("Inspection authorization ended. Display cleared.");
  }).current;
  async function logout() {
    setSession(null); setBusy(true); setNotice("");
    try { await request<void>("/logout", {method: "POST", body: "{}"}); }
    catch { setNotice("Local display cleared; server logout could not be confirmed."); }
    finally { setBusy(false); }
  }
  return session ? <Dashboard session={session} logout={logout} onDenied={onDenied}/> :
    <>{notice && <p className="global-notice" role="alert">{notice}</p>}
      <Login onLogin={s => {setNotice(""); setSession(s);}} busy={busy} onBusy={setBusy}/></>;
}
createRoot(document.getElementById("root")!).render(<App/>);
