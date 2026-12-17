import { useEffect, useRef, useState } from "react";
import { denied, request, RequestError } from "./api";
import type { ApplicationSession, Session } from "./api";
import { UUID_PATTERN } from "./turns";
import { actionHint, canConfirm, matchesReceipt, previewMatches, receiptLabel, receiptRequest } from "./execution_actions";
import type { Action, Change, Pending, Preview, Receipt, ReceiptRequest, Target } from "./execution_actions";

const shown=(v:string|number|boolean|null)=>v===null?"NOT_RECORDED":String(v);
const path="/execution/actions";
const labels:Record<Action,string>={CANCEL_TASK:"Cancel Task",CANCEL_OPERATION:"Cancel Operation",RESUME_OPERATION:"Safe re-admission (resume)"};

export function OperationalControls({session,onDenied}:{session:ApplicationSession;onDenied:()=>void}){
  const [action,setAction]=useState<Action>("CANCEL_OPERATION");
  const [id,setId]=useState("");
  const [target,setTarget]=useState<Target|null>(null);
  const [preview,setPreview]=useState<Preview|null>(null);
  const [result,setResult]=useState<Receipt|null>(null);
  const [receiptKey,setReceiptKey]=useState<ReceiptRequest|null>(null);
  const [uncertain,setUncertain]=useState(false);
  const [confirmed,setConfirmed]=useState(false);
  const [notice,setNotice]=useState("");
  const [busy,setBusy]=useState(false);
  const [now,setNow]=useState(Date.now());
  const live=useRef(false), pending=useRef(false), controller=useRef<AbortController|null>(null);
  useEffect(()=>{
    live.current=true;
    const c=new AbortController();
    let timer:ReturnType<typeof setTimeout>;
    async function check(){
      try{
        const s=await request<Session>("/session",{signal:c.signal});
        if(c.signal.aborted)return;
        if((s.kind!=="application"&&s.kind!=="admin")||s.instance_id!==session.instance_id)throw new Error("scope mismatch");
        setNow(Date.now());timer=setTimeout(check,5000);
      }catch{
        if(c.signal.aborted)return;
        live.current=false;controller.current?.abort();onDenied();
      }
    }
    void check();
    return()=>{live.current=false;c.abort();clearTimeout(timer);controller.current?.abort();};
  },[session,onDenied]);
  function clear(){
    setTarget(null);setPreview(null);setResult(null);setReceiptKey(null);setConfirmed(false);setUncertain(false);setNotice("");
  }
  async function perform<T>(endpoint:string,body:unknown,accept:(value:T)=>void,mutation=false){
    if(pending.current||!live.current)return;
    pending.current=true;setBusy(true);setNotice("");
    const c=new AbortController();controller.current=c;
    if(mutation){setUncertain(true);setConfirmed(false);}
    try{
      const data=await request<T>(path+endpoint,{method:"POST",body:JSON.stringify(body),signal:c.signal});
      if(!c.signal.aborted&&live.current)accept(data);
    }catch(e){
      if(c.signal.aborted||!live.current)return;
      if(e instanceof RequestError&&e.status===401){onDenied();return;}
      if(mutation&&e instanceof RequestError&&[403,409,422,429].includes(e.status)){
        setUncertain(false);setPreview(null);setTarget(null);
        setNotice("Owner or browser boundary denied this request. Read current state before any new preview.");
      }else if(mutation){
        // No success claim on an interrupted or denied response. Keep
        // the exact receipt lookup binding; never issue a new approval.
        setNotice("Approval outcome unconfirmed. Read the exact receipt before starting another action.");
      }else if(denied(e)){setNotice("Target or approval not authorized for this session.");}
      else if(e instanceof RequestError&&e.status===409){setNotice("Owner rejected stale or ineligible work, or application authority is unavailable. If the persona is Background, return through Persona selection before retrying.");}
      else setNotice("Request unavailable. No new authority inferred.");
    }finally{
      pending.current=false;
      if(live.current&&!c.signal.aborted)setBusy(false);
    }
  }
  function lookup(){
    clear();
    const target_id=id.trim().toLowerCase(),kind=action==="CANCEL_TASK"?"TASK":"OPERATION";
    void perform<Target>("/target",{kind,target_id},value=>{
      if(value.kind!==kind||value.target_id!==target_id)throw new Error("target mismatch");
      setTarget(value);
    });
  }
  function prepare(){
    if(!target)return;
    const change:Change={action,target_id:target.target_id,expected_version:target.version};
    const request_id=crypto.randomUUID();
    setResult(null);setReceiptKey(null);setConfirmed(false);setUncertain(false);setPreview(null);
    void perform<Preview|Receipt>("/preview",{request_id,change},value=>{
      if(value.type!=="operational_admin_preview"||!previewMatches(value,session.instance_id,request_id,change))
        throw new Error("preview mismatch");
      setTarget(value.target);setPreview(value);setNow(Date.now());
    });
  }
  function acceptReceipt(r:Receipt,p:ReceiptRequest){
    if(!matchesReceipt(r,p))throw new Error("receipt mismatch");
    setResult(r);setReceiptKey(p);setPreview(null);setTarget(null);setConfirmed(false);setUncertain(false);
  }
  function approve(){
    if(!preview||!confirmed||!canConfirm(preview,Date.now(),uncertain))return;
    const p=preview;
    void perform<Receipt>("/approve",{...receiptRequest(p),confirmed:true},r=>acceptReceipt(r,receiptRequest(p)),true);
  }
  function readReceipt(){
    const p=preview?receiptRequest(preview):receiptKey;
    if(!p)return;
    void perform<Receipt|Pending>("/receipt",p,r=>{
      if(r.request_id!==p.request_id||r.execution_authorized!==false)throw new Error("receipt mismatch");
      if("status" in r){
        if(result)throw new Error("committed receipt disappeared");
        setNotice("Owner reports "+r.status+". No committed result is confirmed; this is not a new approval.");
        if(r.status==="EXPIRED"){setPreview(null);setTarget(null);setUncertain(false);}
        // Pending does not rule out an approval currently in flight.
      }else acceptReceipt(r,p);
    });
  }
  return <section><p className="eyebrow">AUTHENTICATED APPLICATION</p><h1>Operational controls</h1>
    <p className="muted">Selected instance {session.instance_id}. Exact owner preview, explicit confirmation and durable receipt.
      Inspection credentials cannot invoke these commands. No arbitrary retry, external reconciliation or task execution grant.</p>
    <form onSubmit={e=>{e.preventDefault();if(!busy&&!preview&&UUID_PATTERN.test(id.trim()))lookup();}}>
      <label>Action<select value={action} disabled={busy||preview!==null} onChange={e=>{clear();setAction(e.target.value as Action);}}>
        {Object.entries(labels).map(([a,label])=><option key={a} value={a}>{label}</option>)}</select></label>
      <label>Task or operation UUID<input value={id} disabled={busy||preview!==null} maxLength={36} autoComplete="off"
        spellCheck={false} onChange={e=>{clear();setId(e.target.value);}}/></label>
      <button type="submit" disabled={busy||preview!==null||!UUID_PATTERN.test(id.trim())}>Read exact target</button>
    </form>
    {busy&&<p role="status">Waiting for owner response…</p>}{notice&&<p className="notice" role="status">{notice}</p>}
    {target&&<div className="panel"><h2>Observed target</h2><dl><dt>Identity / version</dt><dd>{target.target_id} / {target.version}</dd>
      <dt>Stored status</dt><dd>{target.status}</dd><dt>Origin / policy</dt><dd>{shown(target.origin)} / {shown(target.execution_policy)}</dd>
      <dt>Effect class / status</dt><dd>{shown(target.effect_class)} / {shown(target.effect_status)}</dd>
      <dt>Attempts / maximum</dt><dd>{shown(target.attempt_count)} / {shown(target.max_attempts)}</dd>
      <dt>Deadline / checkpoint / result</dt><dd>{shown(target.deadline)} / {shown(target.has_checkpoint)} / {shown(target.has_result)}</dd></dl>
      <p>{actionHint(target,action)}</p>
      {!preview&&<button disabled={busy} onClick={prepare}>Preview exact {labels[action]}</button>}</div>}
    {preview&&<div className="panel"><h2>Pending owner approval</h2><p>{labels[preview.change.action]} · {preview.change.target_id} · version {preview.change.expected_version}</p>
      <p>{preview.semantics}</p><p>Request {preview.request_id} · expires {preview.expires_at}</p>
      <p>{preview.expected_version_matches?"Version matched at preview; owner validation still pending.":"Version stale. Approval disabled."}</p>
      {Date.parse(preview.expires_at)<=now&&<p>Preview expired. No new approval allowed.</p>}
      <label><input type="checkbox" checked={confirmed} disabled={busy||!canConfirm(preview,now,uncertain)}
        onChange={e=>setConfirmed(e.target.checked)}/> Confirm this exact action; I understand the owner may reject it.</label>
      <div className="actions"><button disabled={busy||!confirmed||!canConfirm(preview,now,uncertain)} onClick={approve}>Confirm and submit</button>
        <button className="secondary" disabled={busy} onClick={readReceipt}>Read exact receipt</button>
        <button className="secondary" disabled={busy||uncertain} onClick={clear}>Discard preview</button></div>
      {uncertain&&<p>Submission outcome unresolved. Receipt lookup only; no automatic retry.</p>}</div>}
    {result&&<div className="panel"><h2>Owner receipt {result.replayed?"(historical replay)":""}</h2><p>{receiptLabel(result)}</p>
      <dl><dt>Committed status / version</dt><dd>{result.result_status} / {result.result_version}</dd>
        <dt>Current observed status / version</dt><dd>{result.current_status} / {result.current_version}</dd>
        <dt>Event / approved time</dt><dd>{result.event_id}<br/>{result.approved_at}</dd>
        <dt>Request</dt><dd>{result.request_id}</dd></dl><p>No renewed execution authority.</p>
      <button className="secondary" disabled={busy||!receiptKey} onClick={readReceipt}>Refresh exact receipt</button>{" "}
      <button className="secondary" disabled={busy} onClick={clear}>Clear receipt</button></div>}
  </section>;
}
