import { useEffect, useRef, useState } from "react";
import { denied, post, request } from "./api";

type Action = "start" | "stop" | "restart";
type Dependencies = {
  database: string; schema: string; provider: string; restore_startup: string;
  missing_features: string[]; restore_blockers: string[];
};
type Runtime = {
  state: "RUNNING" | "DRAINING" | "STOPPED" | "UNAVAILABLE";
  application: string; control_socket: string; owner_lock: string; observed_at: string;
  active_requests: number | null; uptime_seconds: number | null;
  workers: Record<string, string>; configured_workers: string[]; configuration: "VALID" | "INVALID";
  startup_dependencies: Dependencies | null;
};
type Health = {
  configuration: string; dependencies: Dependencies; observed_at: string; inference_probe: "NOT_RUN";
};
type Result = {action: Action; outcome: "COMPLETED" | "NOT_COMPLETED" | "UNKNOWN" | "BUSY" | "BLOCKED"; runtime: Runtime};
const when = (value: string) => new Date(value).toLocaleString();

function DependencyView({title, value}: {title: string; value: Dependencies}) {
  return <div className="panel"><h2>{title}</h2><dl>
    <dt>Database connectivity</dt><dd>{value.database}</dd>
    <dt>Schema sentinels</dt><dd>{value.schema}</dd>
    <dt>Provider inventory / eligibility</dt><dd>{value.provider}</dd>
    <dt>Restore startup guard</dt><dd>{value.restore_startup}</dd>
    <dt>Missing features</dt><dd>{value.missing_features.join(", ") || "None reported"}</dd>
    <dt>Restore blockers</dt><dd>{value.restore_blockers.join(", ") || "None reported"}</dd>
  </dl></div>;
}

export function RuntimeManagement({onDenied}: {onDenied: () => void}) {
  const [runtime, setRuntime] = useState<Runtime | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [status, setStatus] = useState("Reading runtime…");
  const [message, setMessage] = useState("");
  const [confirm, setConfirm] = useState<Action | null>(null);
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const busyRef = useRef(false);
  const mounted = useRef(true);
  const epoch = useRef(0);

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      const current = epoch.current;
      if (!busyRef.current) {
        try {
          const value = await request<Runtime>("/runtime/status", {signal: controller.signal});
          if (!mounted.current || current !== epoch.current) return;
          setRuntime(value); setStatus("");
        } catch (e) {
          if (!mounted.current || current !== epoch.current) return;
          if (denied(e)) { onDenied(); return; }
          setRuntime(null); setStatus("Runtime status unavailable; no state inferred.");
        }
      }
      if (mounted.current) timer = setTimeout(read, 5000);
    }
    void read();
    return () => { mounted.current = false; controller.abort(); clearTimeout(timer); };
  }, [onDenied]);

  async function checkHealth() {
    if (checking || busyRef.current) return;
    setChecking(true); setHealth(null); setMessage("");
    try {
      const value = await request<Health>("/runtime/health");
      if (mounted.current) setHealth(value);
    } catch (e) {
      if (!mounted.current) return;
      if (denied(e)) onDenied(); else setMessage("Dependency check unavailable.");
    } finally { if (mounted.current) setChecking(false); }
  }
  async function execute() {
    if (!confirm || busyRef.current || checking) return;
    const action = confirm;
    busyRef.current = true; epoch.current++; setBusy(true); setConfirm(null); setMessage(""); setHealth(null);
    try {
      const value = await post<Result>("/runtime/action", {action, confirmed: true});
      if (!mounted.current) return;
      setRuntime(value.runtime);
      setMessage(value.outcome === "COMPLETED" ?
        "Action completed; observed runtime state: " + value.runtime.state :
        "Action " + value.outcome + ". Check observed status and dependencies before retrying.");
    } catch (e) {
      if (!mounted.current) return;
      if (denied(e)) onDenied();
      else { setRuntime(null); setMessage("Action result unavailable. It may have been accepted; inspect status before any retry."); }
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  return <section>
    <p className="eyebrow">LOCAL OPERATOR / PROCESS MANAGEMENT</p><h1>Runtime management</h1>
    <p className="muted">Manage the existing supervisor. Stopping the runtime or closing this dashboard
      does not reset data, change persona selection or stop unrelated services.</p>
    {status && <p className="notice" role="status">{status}</p>}
    {message && <p className="notice" role="status">{message}</p>}
    <div className="metrics">
      <article><span>Runtime</span><strong>{runtime?.state ?? "Not observed"}</strong></article>
      <article><span>Application listener</span><strong>{runtime?.application ?? "Unknown"}</strong></article>
      <article><span>Active requests</span><strong>{runtime?.active_requests ?? "Not observed"}</strong></article>
      <article><span>Uptime</span><strong>{runtime?.uptime_seconds == null ? "Not observed" : runtime.uptime_seconds + " s"}</strong></article>
    </div>
    <div className="panel"><h2>Supervisor controls</h2>
      <div className="actions">
        <button disabled={busy || checking || !runtime || runtime.state !== "STOPPED" || runtime.configuration !== "VALID"}
          onClick={() => setConfirm("start")}>Start</button>
        <button className="secondary" disabled={busy || checking || !runtime || !["RUNNING", "DRAINING"].includes(runtime.state)}
          onClick={() => setConfirm("stop")}>Graceful stop</button>
        <button className="secondary" disabled={busy || checking || !runtime || runtime.state !== "RUNNING" || runtime.configuration !== "VALID"}
          onClick={() => setConfirm("restart")}>Graceful restart</button>
      </div>
      {busy && <p role="status">Action in progress. Do not retry until its result is known.</p>}
      {confirm && <div className="confirmation" role="group" aria-label="Confirm runtime action">
        <p>Confirm <strong>{confirm}</strong> of this configured local runtime? {confirm !== "start" &&
          "New work is drained by the existing supervisor; an incomplete drain will not be force-stopped."}</p>
        <div className="actions"><button onClick={execute} disabled={checking}>Confirm {confirm}</button>
          <button className="secondary" onClick={() => setConfirm(null)}>Cancel</button></div>
      </div>}
      <p className="muted">Forced stop is not exposed here; the explicit local CLI path remains separate.</p>
    </div>
    <div className="panel"><h2>Observed deployment state</h2><dl>
      <dt>Control socket</dt><dd>{runtime?.control_socket ?? "Unknown"}</dd>
      <dt>Ownership lock</dt><dd>{runtime?.owner_lock ?? "Unknown"}</dd>
      <dt>Last observed</dt><dd>{runtime ? when(runtime.observed_at) : "Unavailable"}</dd>
      <dt>Launcher configuration</dt><dd>{runtime?.configuration ?? "Unknown"}</dd>
      <dt>CPU / RAM / GPU</dt><dd>Not measured</dd>
    </dl></div>
    <div className="panel"><h2>Registered workers</h2>
      <p className="muted">Process liveness only; not task progress, claim eligibility or model health.
        Worker-specific settings and controls are a later increment.</p>
      <table><thead><tr><th>Worker role</th><th>Observed process status</th></tr></thead><tbody>
        {Array.from(new Set([...(runtime?.configured_workers ?? []), ...Object.keys(runtime?.workers ?? {})])).map(role =>
          <tr key={role}><td>{role}</td><td>{runtime?.workers[role] ?? "Not observed"}</td></tr>)}
      </tbody></table>
      {!runtime?.configured_workers.length && !Object.keys(runtime?.workers ?? {}).length &&
        <p className="muted">No configured or observed workers available.</p>}
    </div>
    {runtime?.startup_dependencies && <DependencyView title="Recorded startup checks (not current health)"
      value={runtime.startup_dependencies}/>}
    <div className="panel"><h2>Dependency health</h2>
      <p className="muted">Explicit bounded database/schema/provider inventory checks. No inference is performed.</p>
      <button className="secondary" onClick={checkHealth} disabled={checking || busy}>{checking ? "Checking…" : "Check dependencies"}</button>
      {health && <p>Observed: {when(health.observed_at)} · Configuration: {health.configuration} · Inference probe: {health.inference_probe}</p>}
    </div>
    {health && <DependencyView title="Latest explicit dependency check" value={health.dependencies}/>}
  </section>;
}
