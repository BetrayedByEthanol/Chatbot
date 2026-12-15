import { useEffect, useRef, useState } from "react";
import { denied, post, request, RequestError } from "./api";

type Row = {credential_id: string; provider_ids: string[]; enabled_provider_ids: string[]; revoked: boolean};
type Inventory = {user_id: string; audit_instance_id: string; revision: string; references: Row[]; retired: string[]};
type Action = "ROTATE" | "REVOKE";
type Plan = {action: Action; expected_revision: string; request_id: string; credential_id: string;
  replacement_id: string | null; provider_ids: string[]; approval_sha256: string};
type Preview = {plan: Plan; preview_binding: string};
type Receipt = {request_id: string; owner_revision: number; owner_event_id: string; replayed: boolean};
type Result = {request_id: string; replacement_id: string | null; outcome: string; receipt: Receipt | null;
  cleanup: string; staged_item_may_remain: boolean};

export function CredentialManagement({instanceId, onDenied}: {instanceId: string; onDenied: () => void}) {
  const [inventory, setInventory] = useState<Inventory | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [availability, setAvailability] = useState<Record<string, string>>({});
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [cleanupTarget, setCleanupTarget] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const secret = useRef<HTMLInputElement>(null);
  const mounted = useRef(true);
  const inFlight = useRef(false);

  function clearSecret() { if (secret.current) secret.current.value = ""; }
  function errorMessage(e: unknown, fallback: string) {
    if (e instanceof RequestError && e.status === 401) onDenied();
    else if (mounted.current) setMessage(fallback);
  }
  async function load() {
    try {
      const value = await request<Inventory>("/credentials");
      if (!mounted.current) return;
      if (value.audit_instance_id !== instanceId) throw new Error("Unexpected configuration scope");
      setInventory(value); setAvailability({});
    } catch (e) {
      if (!mounted.current) return;
      setInventory(null);
      if (denied(e)) onDenied(); else setMessage("Credential configuration unavailable.");
    }
  }
  useEffect(() => {
    mounted.current = true;
    inFlight.current = true; setBusy(true);
    void load().finally(() => { inFlight.current = false; if (mounted.current) setBusy(false); });
    return () => { mounted.current = false; clearSecret(); };
  }, [instanceId, onDenied]);

  async function run(callback: () => Promise<void>) {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true);
    try { await callback(); }
    finally { inFlight.current = false; if (mounted.current) setBusy(false); }
  }
  function refresh() { void run(async () => {setMessage(""); await load();}); }
  function check(id: string) {
    void run(async () => {
      try {
        const value = await post<{credential_id: string; availability: string}>("/credentials/check", {credential_id: id});
        if (mounted.current && value.credential_id === id)
          setAvailability(old => ({...old, [id]: value.availability}));
      } catch (e) { errorMessage(e, "Availability check failed; no secret availability inferred."); }
    });
  }
  function prepare(id: string, action: Action) {
    if (!inventory || preview) return;
    void run(async () => {
      clearSecret(); setMessage(""); setReceipt(null);
      try {
        const value = await post<Preview>("/credentials/preview", {
          credential_id: id, action, expected_revision: inventory.revision});
        if (!mounted.current) return;
        if (value.plan.credential_id !== id || value.plan.action !== action ||
            value.plan.expected_revision !== inventory.revision) throw new Error("Unexpected preview");
        setPreview(value);
      } catch (e) { errorMessage(e, "Preview denied or stale. Refresh configuration."); }
    });
  }
  function apply() {
    if (!preview || inFlight.current) return;
    const value = preview.plan.action === "ROTATE" ? secret.current?.value ?? "" : undefined;
    if (value !== undefined && !/^[!-~]{1,512}$/.test(value)) {
      clearSecret(); setMessage("Enter a nonempty printable ASCII provider credential (up to 512 characters).");
      return;
    }
    clearSecret();
    void run(async () => {
      setMessage("");
      try {
        const result = await post<Result>("/credentials/apply", {...preview, confirmed: true, secret: value});
        if (!mounted.current) return;
        if (result.request_id !== preview.plan.request_id || result.replacement_id !== preview.plan.replacement_id)
          throw new Error("Unexpected receipt");
        if (result.outcome === "COMMITTED" && result.receipt) {
          setReceipt(result.receipt); setPreview(null);
          setMessage("Registry change committed. Retired keyring item: " + result.cleanup + ".");
          await load();
        } else {
          setMessage(result.outcome + ". Check the exact receipt before repeating. " +
            (result.staged_item_may_remain ? "A staged item may remain: " + (result.replacement_id ?? "unknown") : ""));
        }
      } catch (e) { errorMessage(e, "Result unavailable or denied. Read the exact receipt before any new action."); }
    });
  }
  function readReceipt() {
    if (!preview) return;
    clearSecret();
    void run(async () => {
      try {
        const value = await post<Receipt>("/credentials/receipt", preview);
        if (!mounted.current) return;
        if (value.request_id !== preview.plan.request_id) throw new Error("Unexpected receipt");
        setReceipt(value); setPreview(null); setMessage("Committed historical receipt; no new action was performed.");
        await load();
      } catch (e) { errorMessage(e, "Receipt unavailable. No claim about commit or rollback can be made."); }
    });
  }
  function cleanup() {
    if (!cleanupTarget) return;
    void run(async () => {
      try {
        const value = await post<{credential_id: string; outcome: string}>("/credentials/cleanup",
          {credential_id: cleanupTarget, confirmed: true});
        if (!mounted.current) return;
        if (value.credential_id !== cleanupTarget) throw new Error("Unexpected cleanup result");
        setMessage("Retired keyring item: " + value.outcome);
        setCleanupTarget(""); await load();
      } catch (e) { errorMessage(e, "Cleanup denied or unavailable; local revocation remains in force."); }
    });
  }
  return <section>
    <p className="eyebrow">TRUSTED LOCAL CONFIGURATION</p><h1>Protected model credentials</h1>
    <p className="muted">User-wide registry scope. Credentials are write-only. Availability is a local keyring check,
      not provider authentication or a model probe. Rotation changes the reference for every listed provider sharing it.
      Provider enablement, routing and cloud permissions are unchanged by rotation.</p>
    {message && <p className="notice" role="status">{message}</p>}
    <div className="actions"><button className="secondary" disabled={busy || !!preview} onClick={refresh}>Refresh registry</button></div>
    {inventory && <>
      <div className="panel"><h2>Scope</h2><dl><dt>User</dt><dd>{inventory.user_id}</dd>
        <dt>Audit instance</dt><dd>{inventory.audit_instance_id}</dd>
        <dt>Registry revision</dt><dd>{inventory.revision}</dd></dl></div>
      <div className="panel"><h2>Current references</h2>
        {!inventory.references.length && <p>No registered cloud credential references. Provider creation is separate.</p>}
        {inventory.references.map(row => <div key={row.credential_id}>
          <h3><code>{row.credential_id}</code></h3>
          <p>{row.revoked ? "Locally revoked" : "Current reference"} · {availability[row.credential_id] ?? "Not checked"}</p>
          <p className="muted">Providers: {row.provider_ids.join(", ")} · Enabled: {row.enabled_provider_ids.length}</p>
          <div className="actions">
            <button className="secondary" disabled={busy || !!preview} onClick={() => check(row.credential_id)}>Check availability</button>
            <button disabled={busy || !!preview} onClick={() => prepare(row.credential_id, "ROTATE")}>Add / rotate credential</button>
            <button className="secondary" disabled={busy || !!preview || row.revoked}
              onClick={() => prepare(row.credential_id, "REVOKE")}>Preview local revocation</button>
          </div>
        </div>)}
      </div>
      <div className="panel"><h2>Retired references</h2>
        <p className="muted">Irreversible local revocation is independent of deleting the protected item.
          Retry cleanup only for a retired reference; historical registry entries remain.</p>
        <select aria-label="Retired credential reference" disabled={busy || !!preview}
          value={cleanupTarget} onChange={event => setCleanupTarget(event.target.value)}>
          <option value="">Select retired reference</option>
          {inventory.retired.map(id => <option key={id} value={id}>{id}</option>)}
        </select>
        <button className="secondary" disabled={busy || !!preview || !cleanupTarget} onClick={cleanup}>Confirm remove retired item</button>
      </div>
    </>}
    {preview && <div className="panel confirmation">
      <h2>Exact configuration preview</h2>
      <dl><dt>Action</dt><dd>{preview.plan.action}</dd><dt>Expected revision</dt><dd>{preview.plan.expected_revision}</dd>
        <dt>Old reference</dt><dd>{preview.plan.credential_id}</dd><dt>New reference</dt><dd>{preview.plan.replacement_id ?? "None"}</dd>
        <dt>Affected providers</dt><dd>{preview.plan.provider_ids.join(", ")}</dd><dt>Request</dt><dd>{preview.plan.request_id}</dd></dl>
      {preview.plan.action === "ROTATE" ? <>
        <label htmlFor="replacement-secret">Replacement API credential (write-only)</label>
        <input id="replacement-secret" ref={secret} type="password" autoComplete="off" maxLength={512}
          spellCheck={false} disabled={busy}/>
      </> : <p className="warning">This disables all providers sharing this reference and irreversibly revokes it locally.</p>}
      <p className="muted">No provider-side revocation or cancellation of already admitted requests.
        Do not repeat an uncertain result automatically.</p>
      <div className="actions">
        <button disabled={busy} onClick={apply}>Confirm {preview.plan.action.toLowerCase()}</button>
        <button className="secondary" disabled={busy} onClick={readReceipt}>Read exact receipt</button>
        <button className="secondary" disabled={busy} onClick={() => {clearSecret(); setPreview(null);}}>Discard preview</button>
      </div>
    </div>}
    {receipt && <div className="panel"><h2>Committed configuration receipt</h2>
      <dl><dt>Request</dt><dd>{receipt.request_id}</dd><dt>Owner revision</dt><dd>{Number.isSafeInteger(receipt.owner_revision) ? receipt.owner_revision : "Read current revision"}</dd>
      <dt>Owner event</dt><dd>{receipt.owner_event_id}</dd></dl></div>}
  </section>;
}
