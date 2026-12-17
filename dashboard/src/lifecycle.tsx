import { useEffect, useRef, useState } from "react";
import type { LifecycleSession } from "./api";
import { denied, post, RequestError } from "./api";

type Action = "SWITCH" | "DEPART" | "RETURN";
type Mode = "FOREGROUND" | "BACKGROUND";
type Row = {instance_id: string; label: string | null; mode: Mode | "INACTIVE"};
type Snapshot = {type: "lifecycle_list"; instance_id: string; generation: number; mode: Mode;
  presence_revision: number; background_epoch: number; records: Row[]; next_after_instance: string | null};
type Change = {action: Action; target_instance_id: string; expected_generation: number;
  expected_presence_revision: number; expected_mode: Mode; target_conversation_id: null};
type Preview = {type: "lifecycle_preview"; request_id: string; change: Change; target_label: string | null;
  expires_at: string; approval_sha256: string; preview_binding: string; credential_delivery: string};
type Receipt = {type: "lifecycle_receipt"; request_id: string; change: Change;
  status: "PENDING" | "COMMITTED" | "EXPIRED"; instance_id: string | null; generation: number | null;
  mode: Mode | null; event_id: string | null; reconnect_required: boolean | null};
type Approval = {receipt: Receipt; session_instance_id: string | null; successor_adopted: boolean};
const exact = (p: Preview) => ({request_id: p.request_id, approval_sha256: p.approval_sha256, preview_binding: p.preview_binding});
const safeRevision = (value: number) => Number.isSafeInteger(value) && value >= 0;

export function LifecycleManagement({session, onSession, onDenied,allowSwitch=true}: {
  session: LifecycleSession; onSession: (s: LifecycleSession) => void; onDenied: () => void;allowSwitch?:boolean;
}) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [message, setMessage] = useState("");
  const [target, setTarget] = useState("");
  const mounted = useRef(true);
  const current = useRef(session.instance_id);
  current.current = session.instance_id;

  async function read(after: string | null = null, expected = current.current) {
    setBusy(true); setSnapshot(null); setTarget("");
    try {
      const value = await post<Snapshot>("/lifecycle/list", {after_instance: after});
      if (!mounted.current || expected !== current.current) return;
      if (value.instance_id !== expected || !safeRevision(value.generation) ||
          !safeRevision(value.presence_revision) || !safeRevision(value.background_epoch))
        throw new Error("Unusable owner snapshot");
      setSnapshot(value); setCursor(after); setMessage("");
    } catch (e) {
      if (!mounted.current || expected !== current.current) return;
      if (denied(e)) onDenied();
      else setMessage("Selected lifecycle state unavailable or revision cannot be represented safely.");
    } finally { if (mounted.current && expected === current.current) setBusy(false); }
  }
  useEffect(() => {
    mounted.current = true;
    void read();
    return () => { mounted.current = false; };
  }, [session.instance_id]);

  async function prepare(action: Action) {
    if (!snapshot || busy || preview || (action === "SWITCH" && (!allowSwitch||!target))) return;
    setBusy(true); setReceipt(null); setMessage(""); setUncertain(false);
    const change: Change = {action, target_instance_id: action === "SWITCH" ? target : snapshot.instance_id,
      expected_generation: snapshot.generation, expected_presence_revision: snapshot.presence_revision,
      expected_mode: snapshot.mode, target_conversation_id: null};
    try {
      const request_id = crypto.randomUUID();
      const p = await post<Preview | Receipt>("/lifecycle/preview", {request_id, change});
      if (!mounted.current) return;
      if (p.type === "lifecycle_receipt") { setReceipt(p); return; }
      if (p.request_id !== request_id || p.change.action !== change.action ||
          p.change.target_instance_id !== change.target_instance_id ||
          p.change.expected_generation !== change.expected_generation ||
          p.change.expected_presence_revision !== change.expected_presence_revision ||
          p.change.expected_mode !== change.expected_mode ||
          p.change.target_conversation_id !== change.target_conversation_id)
        throw new Error("Unexpected preview");
      setPreview(p);
    } catch (e) {
      if (!mounted.current) return;
      if (denied(e)) setMessage("Preview denied. Refresh selection or reconnect with a valid application credential.");
      else setMessage("Preview unavailable or stale. Refresh selection; no action was approved.");
    } finally { if (mounted.current) setBusy(false); }
  }
  async function approve() {
    if (!preview || busy || uncertain) return;
    setBusy(true); setMessage("");
    try {
      const result = await post<Approval>("/lifecycle/approve", {...exact(preview), confirmed: true});
      if (!mounted.current) return;
      setReceipt(result.receipt); setPreview(null); setSnapshot(null);
      if (result.receipt.change.action === "SWITCH") {
        if (result.successor_adopted && result.session_instance_id) {
          onSession({kind: "lifecycle", instance_id: result.session_instance_id});
        } else setMessage("Switch committed, but successor connection is not available. Trusted re-provisioning required.");
      } else await read();
    } catch (e) {
      if (!mounted.current) return;
      setUncertain(true);
      setMessage(e instanceof RequestError && e.status === 409 ?
        "Owner rejected a stale revision. Read the receipt or discard the preview and refresh." :
        "Approval result unavailable or denied. Read the exact receipt; do not automatically repeat.");
    } finally { if (mounted.current) setBusy(false); }
  }
  async function readReceipt() {
    if (!preview || busy) return;
    setBusy(true);
    try {
      const result = await post<Receipt>("/lifecycle/receipt", exact(preview));
      if (!mounted.current) return;
      setReceipt(result);
      if (result.status === "EXPIRED") {
        setUncertain(true); setMessage("Owner approval expired. Discard and refresh before preparing another.");
      }
      if (result.status === "COMMITTED") {
        setPreview(null); setSnapshot(null);
        setMessage("Historical committed receipt. Refresh selection or reconnect; receipt is not renewed authority.");
      }
    } catch {
      if (mounted.current) setMessage("Receipt unavailable. Refresh session or use trusted local receipt recovery.");
    } finally { if (mounted.current) setBusy(false); }
  }

  return <section>
    <p className="eyebrow">AUTHENTICATED APPLICATION / LIFECYCLE</p><h1>Persona selection & presence</h1>
    <p className="muted">These are explicit user-authorized owner commands, not process controls.
      Inspection and closing the dashboard never imply a presence transition.</p>
    {message && <p className="notice" role="status">{message}</p>}
    <div className="actions"><button className="secondary" disabled={busy || !!preview} onClick={() => void read()}>Refresh selection</button></div>
    {snapshot && <>
      <div className="metrics">
        <article><span>Selected lifecycle</span><strong>{snapshot.mode}</strong></article>
        <article><span>Generation</span><strong>{snapshot.generation}</strong></article>
        <article><span>Presence revision</span><strong>{snapshot.presence_revision}</strong></article>
        <article><span>Background epoch</span><strong>{snapshot.background_epoch}</strong></article>
      </div>
      <div className="panel"><h2>Selected instance</h2><code>{snapshot.instance_id}</code>
        <div className="actions">
          <button disabled={busy || !!preview || snapshot.mode !== "FOREGROUND"} onClick={() => prepare("DEPART")}>Preview departure</button>
          <button disabled={busy || !!preview || snapshot.mode !== "BACKGROUND"} onClick={() => prepare("RETURN")}>Preview return</button>
        </div></div>
      <div className="panel"><h2>Available instances</h2>
        <table><thead><tr><th>Target</th><th>Label / instance</th><th>Lifecycle</th></tr></thead><tbody>
          {snapshot.records.map(row => <tr key={row.instance_id}>
            <td><input type="radio" name="target" aria-label={"Select " + (row.label ?? row.instance_id)}
              checked={target === row.instance_id} disabled={busy || !!preview || row.instance_id === snapshot.instance_id}
              onChange={() => setTarget(row.instance_id)}/></td>
            <td>{row.label ?? "No label"}<br/><code>{row.instance_id}</code></td><td>{row.mode}</td>
          </tr>)}
        </tbody></table>
        <div className="actions">
          {allowSwitch?<button disabled={busy || !!preview || !target} onClick={() => prepare("SWITCH")}>Preview switch</button>:
            <p className="muted">Unified development administration is pinned to the configured persona; use explicit lifecycle tooling to switch scope.</p>}
          <button className="secondary" disabled={busy || !!preview || cursor === null} onClick={() => void read()}>First page</button>
          <button className="secondary" disabled={busy || !!preview || !snapshot.next_after_instance}
            onClick={() => void read(snapshot.next_after_instance)}>Next page</button>
        </div></div>
    </>}
    {preview && <div className="panel confirmation"><h2>Exact owner preview</h2><dl>
      <dt>Action</dt><dd>{preview.change.action}</dd><dt>Target</dt><dd>{preview.target_label ?? preview.change.target_instance_id}</dd>
      <dt>Target instance</dt><dd>{preview.change.target_instance_id}</dd>
      <dt>Expected mode</dt><dd>{preview.change.expected_mode}</dd><dt>Expected generation</dt><dd>{preview.change.expected_generation}</dd>
      <dt>Expected presence revision</dt><dd>{preview.change.expected_presence_revision}</dd>
      <dt>Expires</dt><dd>{new Date(preview.expires_at).toLocaleString()}</dd>
      <dt>Credential handoff</dt><dd>{preview.credential_delivery}</dd>
    </dl><div className="actions">
      <button disabled={busy || uncertain} onClick={approve}>Confirm {preview.change.action.toLowerCase()}</button>
      <button className="secondary" disabled={busy} onClick={readReceipt}>Read receipt</button>
      <button className="secondary" disabled={busy} onClick={() => {setPreview(null); setUncertain(false); void read();}}>Discard preview</button>
    </div></div>}
    {receipt && <div className="panel"><h2>Owner receipt</h2><dl>
      <dt>Request</dt><dd>{receipt.request_id}</dd><dt>Status</dt><dd>{receipt.status}</dd>
      <dt>Result instance</dt><dd>{receipt.instance_id ?? "Not committed"}</dd>
      <dt>Result generation</dt><dd>{receipt.generation ?? "Not committed"}</dd>
      <dt>Result lifecycle</dt><dd>{receipt.mode ?? "Not committed"}</dd>
      <dt>Event</dt><dd>{receipt.event_id ?? "Not committed"}</dd>
    </dl></div>}
  </section>;
}
