"""Operator-only F7b synthetic OpenAI verification or explicit local-only scope.

No live request from CI, user message, production registry, or ambient key.
The existing registry/probe/Execution owners retain their authority.
"""
import argparse
from contextlib import ExitStack
from datetime import datetime,timezone
import getpass
import json
import os
from pathlib import Path
import sys
import warnings
from uuid import UUID,uuid4

# Support direct script invocation and importing by regression tests.
if __package__:
    from .p35_f7a_target_host import ROOT,SHA,MODEL,Rejected,read_bytes,parse_json,digest,git_identity,check_database,save
else:
    from p35_f7a_target_host import ROOT,SHA,MODEL,Rejected,read_bytes,parse_json,digest,git_identity,check_database,save

SCHEMA="p35-f7b-protocol-v1"
LIVE="VERIFY_OPENAI_SYNTHETIC"
LOCAL="ACCEPT_LOCAL_ONLY"
OUTPUT_LIMIT=128


def protocol(value):
    fields={"schema","checkout_sha","run_id","decision","model","max_requests","max_output_tokens_per_request"}
    if type(value) is not dict or set(value)!=fields or value["schema"]!=SCHEMA:
        raise Rejected("Invalid F7b protocol fields.")
    if not isinstance(value["checkout_sha"],str) or not SHA.fullmatch(value["checkout_sha"]):
        raise Rejected("Use the exact reviewed checkout SHA.")
    try:
        if str(UUID(value["run_id"]))!=value["run_id"] or UUID(value["run_id"]).version!=4:
            raise ValueError()
    except (ValueError,TypeError,AttributeError):
        raise Rejected("Use a new UUID4 run identity.") from None
    if type(value["max_requests"]) is not int or type(value["max_output_tokens_per_request"]) is not int:
        raise Rejected("Specify exact integer request and output bounds.")
    if value["decision"]==LIVE:
        if (not isinstance(value["model"],str) or not MODEL.fullmatch(value["model"])
            or value["model"].lower().startswith(("sk-","sk_"))
            or value["max_requests"]!=2 or value["max_output_tokens_per_request"]!=OUTPUT_LIMIT):
            raise Rejected("Live verification requires one exact model, two requests and 128 output tokens each.")
    elif value["decision"]==LOCAL:
        if value["model"] is not None or value["max_requests"]!=0 or value["max_output_tokens_per_request"]!=0:
            raise Rejected("Local-only scope cannot authorize any cloud request.")
    else:
        raise Rejected("Choose explicit synthetic verification or local-only acceptance.")
    return value


def new_protocol(sha,decision,model=None):
    return protocol({"schema":SCHEMA,"checkout_sha":sha,"run_id":str(uuid4()),"decision":decision,
                     "model":model,"max_requests":2 if decision==LIVE else 0,
                     "max_output_tokens_per_request":OUTPUT_LIMIT if decision==LIVE else 0})


def prompt_key():
    # getpass fallback can echo secrets. Fail closed, no ambient key fallback.
    if not sys.stdin.isatty():
        raise Rejected("An interactive private terminal is required for the authorized test key.")
    with warnings.catch_warnings():
        warnings.simplefilter("error",getpass.GetPassWarning)
        key=getpass.getpass("Authorized synthetic-test OpenAI API key (not stored): ")
    if not valid_key(key):
        raise Rejected("Missing or invalid test credential.")
    return key


def valid_key(key):
    return type(key) is str and 1<=len(key)<=512 and key.isascii() and all(33<=ord(ch)<=126 for ch in key)


def fixture_scope(conn):
    uid,persona,iid=uuid4(),uuid4(),uuid4()
    with conn.transaction():
        conn.execute("INSERT INTO users(id) VALUES (%s)",(uid,))
        conn.execute("INSERT INTO persona_definitions(id,stable_key) VALUES (%s,%s)",(persona,f"f7b-{persona}"))
        conn.execute("INSERT INTO persona_instances(id,user_id,persona_id,label) VALUES (%s,%s,%s,'Synthetic verification')",
                     (iid,uid,persona))
    # No selected persona, conversation, application credential or worker.
    return uid,iid


def audit_rows(conn,uid,iid):
    """Fixed metadata projection, never read provider replies or arbitrary payloads."""
    from psycopg.rows import dict_row
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("""SELECT dispatch_id,registry_revision,profile_id,provider_id,workload,capability,
                       data_class,source_kind,source_id,priority_class,budget_policy_revision,
                       status,reason,output_tokens,usage_version,input_tokens_reported,output_tokens_reported,
                       invocation_duration_ms,owner_result_id
                       FROM model_dispatches WHERE user_id=%s AND instance_id=%s
                       ORDER BY created_at,dispatch_id LIMIT 4""",(uid,iid))
        rows=cur.fetchall()
        for row in rows:
            cur.execute("""SELECT e.event_id,e.event_type,e.payload->>'outcome' AS outcome,
                           e.payload->>'capability' AS capability,
                           e.payload->>'profile_id' AS profile_id,
                           e.payload->>'registry_revision' AS registry_revision,
                           EXISTS(SELECT 1 FROM outbox o WHERE o.event_id=e.event_id) AS outbox_recorded
                           FROM events e WHERE user_id=%s AND instance_id=%s AND correlation_id=%s
                           AND event_type IN ('model.probe.started.v1','model.probe.finished.v1')
                           ORDER BY stream_sequence LIMIT 4""",(uid,iid,row["dispatch_id"]))
            row["events"]=cur.fetchall()
        def plain(value):
            if isinstance(value,UUID):
                return str(value)
            if isinstance(value,dict):
                return {k:plain(v) for k,v in value.items()}
            if isinstance(value,list):
                return [plain(v) for v in value]
            return value
        return plain(rows)


def evaluate(report):
    """Require actual registered probe results and matching durable evidence.

    Unknown usage or incomplete audit cannot be called a verified provider.
    A report from this function is not independent remote attestation.
    """
    rows=report.get("dispatches",[])
    results=report.get("probes",[])
    profile=report.get("profile_id")
    provider=report.get("provider_id")
    if (len(rows)!=2 or len(results)!=2 or not profile or not provider
        or report.get("probe_calls_started")!=2 or report.get("budget_reservation_count")!=2):
        return False
    if (report.get("private_route_denied") is not True or report.get("synthetic_route_exact") is not True
        or report.get("reference_revoked") is not True or report.get("scope_unchanged") is not True):
        return False
    ids=set()
    for capability,result,row in zip(("TEXT","STRUCTURED"),results,rows):
        probe_id=result.get("probe_id")
        if (not probe_id or probe_id in ids or row.get("dispatch_id")!=probe_id
            or row.get("source_id")!=probe_id or result.get("profile_id")!=profile
            or row.get("profile_id")!=profile or row.get("provider_id")!=provider
            or result.get("registry_revision")!=1 or row.get("registry_revision")!=1
            or result.get("workload") is not None or row.get("workload") is not None
            or result.get("capability")!=capability or row.get("capability")!=capability
            or result.get("outcome")!="SUCCESS" or row.get("status")!="SUCCEEDED"
            or row.get("reason")!="COMPLETED" or row.get("source_kind")!="PROBE"
            or row.get("data_class")!="SYNTHETIC" or row.get("priority_class")!="P1"
            or row.get("budget_policy_revision")!=1 or row.get("output_tokens")!=OUTPUT_LIMIT
            or row.get("owner_result_id") is not None or row.get("usage_version")!=1):
            return False
        ids.add(probe_id)
        for key in ("input_tokens_reported","output_tokens_reported","invocation_duration_ms"):
            if type(row.get(key)) is not int or row[key]<0:
                return False
        if not 0<row["output_tokens_reported"]<=OUTPUT_LIMIT or row["input_tokens_reported"]<=0:
            return False
        if row["invocation_duration_ms"]!=result.get("duration_ms"):
            return False
        events=row.get("events",[])
        if len(events)!=2:
            return False
        for event,kind,outcome in zip(events,("model.probe.started.v1","model.probe.finished.v1"),("ADMITTED","SUCCESS")):
            if (event.get("event_type")!=kind or event.get("outcome")!=outcome
                or event.get("capability")!=capability or event.get("profile_id")!=profile
                or event.get("registry_revision")!="1" or event.get("outbox_recorded") is not True
                or not event.get("event_id")):
                return False
        if events[0]["event_id"]==events[1]["event_id"]:
            return False
    return True


def verify(conn,model,key,report):
    """Run bounded verification in the previously validated disposable DB.

    Test callers may substitute the existing transport in integration tests;
    operator entrypoint never accepts a transport override.
    """
    from persona_agent.lifecycle import TrustedPlatformActor
    from persona_agent.model_registry import REGISTRY_OPERATOR,replace_registry,read_registry
    from persona_agent.model_registry_contracts import (
        OPENAI_ENDPOINT,CredentialRef,ProviderConfig,ModelProfile,RegistrySpec,
        RoutingPolicy,ReplaceRegistry,RouteRequest,plan_route,ModelCapability,
    )
    from persona_agent.budget_contracts import BudgetSpec,BudgetRule,ReplaceBudgets
    from persona_agent.execution_budgets import BUDGET_OPERATOR,replace_budgets
    from persona_agent.model_probe import probe_model
    from persona_agent.credential_backend import CredentialUnavailable
    if not valid_key(key):
        raise Rejected("Missing or invalid test credential.")
    uid,iid=fixture_scope(conn)
    ref=CredentialRef(credential_id=uuid4())
    provider=ProviderConfig(provider_id=uuid4(),kind="OPENAI",endpoint=OPENAI_ENDPOINT,credential=ref)
    profile=ModelProfile(profile_id=uuid4(),provider_id=provider.provider_id,model=model,
        capabilities=("TEXT","STRUCTURED"),allowed_workloads=("TOOL_DEVELOPMENT",),
        allowed_data=("SYNTHETIC",),max_context_chars=512,max_output_tokens=OUTPUT_LIMIT,
        max_response_chars=1024,max_concurrent=1)
    policy=RoutingPolicy(workload="TOOL_DEVELOPMENT",mode="FIXED",profile_ids=(profile.profile_id,))
    spec=RegistrySpec(providers=(provider,),profiles=(profile,),policies=(policy,))
    actor=TrustedPlatformActor(user_id=uid,source_id=REGISTRY_OPERATOR)
    report.update(user_id=str(uid),instance_id=str(iid),profile_id=str(profile.profile_id),
        provider_id=str(provider.provider_id),credential_ref_id=str(ref.credential_id),probes=[],
        probe_calls_started=0,reference_revoked=False)
    registered=False
    # Explicit, separately authorized synthetic verification only. This
    # one-use in-process adapter is not a selectable runtime backend.
    class VerificationCredential:
        def resolve(self, user_id, reference):
            if user_id != uid or reference != ref or self.value is None:
                raise CredentialUnavailable("verification credential unavailable")
            return self.value

    scoped = VerificationCredential()
    scoped.value = key
    try:
        report["stage"]="registry"
        snapshot=replace_registry(conn,actor,ReplaceRegistry(instance_id=iid,request_id=uuid4(),
            expected_revision=0,spec=spec))
        registered=True
        report["stage"]="budget"
        budget=replace_budgets(conn,TrustedPlatformActor(user_id=uid,source_id=BUDGET_OPERATOR),
            ReplaceBudgets(instance_id=iid,request_id=uuid4(),expected_revision=0,
                spec=BudgetSpec(rules=(BudgetRule(scope="GLOBAL",metric="REQUESTS",
                    window_seconds=2678400,hard_limit=2),))))
        if snapshot.revision!=1 or budget.revision!=1:
            raise Rejected("Unexpected verification registry or budget revision.")
        report["stage"]="eligibility"
        def plan(snapshot,cap,data):
            return plan_route(snapshot,RouteRequest(instance_id=iid,workload="TOOL_DEVELOPMENT",
                capability=cap,data_class=data,context_chars=64,output_tokens=OUTPUT_LIMIT))
        report["private_route_denied"]=all(not plan(snapshot,cap,"PRIVATE").eligible for cap in ModelCapability
                                            if cap in (ModelCapability.TEXT,ModelCapability.STRUCTURED))
        report["synthetic_route_exact"]=all(plan(snapshot,cap,"SYNTHETIC").eligible==(profile.profile_id,)
                                            for cap in (ModelCapability.TEXT,ModelCapability.STRUCTURED))
        if not report["private_route_denied"] or not report["synthetic_route_exact"]:
            raise Rejected("Synthetic-only exact profile eligibility failed.")
        for structured in (False,True):
            report["stage"]="structured_probe" if structured else "text_probe"
            # Increment before calling; an uncertain result never triggers an
            # automatic retry, fallback or another request after a failure.
            report["probe_calls_started"]+=1
            result=probe_model(conn,actor,iid,profile_id=profile.profile_id,structured=structured,backend=scoped)
            report["probes"].append(result.model_dump(mode="json"))
            if result.outcome!="SUCCESS":
                raise Rejected("Provider probe unsuccessful; no automatic retry.")
        report["stage"]="audit"
    finally:
        scoped.value=None
        if registered:
            # Disable the disposable registry reference even on timeout,
            # exception or interruption. Does not revoke the actual API key
            # or claim that an uncertain remote request has stopped.
            try:
                changed=spec.model_dump(mode="json")
                changed["providers"][0]["enabled"]=False
                changed["revoked_credentials"]=[str(ref.credential_id)]
                revoked=replace_registry(conn,actor,ReplaceRegistry(instance_id=iid,request_id=uuid4(),
                    expected_revision=1,spec=RegistrySpec.model_validate(changed)))
                current=read_registry(conn,actor,iid)
                report["reference_revoked"]=(revoked.revision==current.revision==2 and
                    not current.spec.providers[0].enabled and ref.credential_id in current.spec.revoked_credentials)
            finally:
                report["dispatches"]=audit_rows(conn,uid,iid)
                report["budget_reservation_count"]=conn.execute("""SELECT count(*) FROM model_budget_reservations r
                    JOIN model_dispatches d ON d.dispatch_id=r.dispatch_id
                    WHERE d.user_id=%s AND d.instance_id=%s""",(uid,iid)).fetchone()[0]
                report["scope_unchanged"]=conn.execute("""SELECT
                    NOT EXISTS(SELECT 1 FROM persona_selection WHERE user_id=%s)
                    AND NOT EXISTS(SELECT 1 FROM conversations WHERE user_id=%s)
                    AND NOT EXISTS(SELECT 1 FROM operations WHERE user_id=%s)
                    AND NOT EXISTS(SELECT 1 FROM application_sessions WHERE user_id=%s)""",(uid,uid,uid,uid)).fetchone()[0]
    report["stage"]="completed"
    return evaluate(report)


def run(args):
    if os.environ.get("GITHUB_ACTIONS")=="true" or os.environ.get("CI","").lower() in ("1","true","yes"):
        raise Rejected("F7b decisions and live verification require the trusted operator, not CI.")
    raw=read_bytes(args.protocol)
    p=protocol(parse_json(raw))
    approved=digest(raw)
    if approved!=args.approve_sha256:
        raise Rejected("Approval hash differs from the exact protocol bytes.")
    sha,clean=git_identity()
    if not clean or sha!=p["checkout_sha"]:
        raise Rejected("Use the approved clean reviewed checkout.")
    out=args.out_dir
    if not out.is_absolute() or out.resolve().is_relative_to(ROOT.resolve()):
        raise Rejected("Use a new absolute evidence directory outside the repository.")
    out.mkdir(mode=0o700,parents=False,exist_ok=False)
    with os.fdopen(os.open(out/"approved-protocol.json",os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"wb") as saved:
        saved.write(raw)
    report={"schema":"p35-f7b-evidence-v1","evidence_kind":"OPERATOR_RUN","protocol_sha256":approved,
        "checkout_sha":sha,"run_id":p["run_id"],"decision":p["decision"],"model":p["model"],
        "created_at":datetime.now(timezone.utc).isoformat(),"cloud_live":"NOT_RUN",
        "scope_decision":"PENDING","status":"BLOCKED","full_phase_acceptance":False,
        "private_cloud_authorized":False,"tool_execution_authorized":False,"probe_calls_started":0}
    try:
        if p["decision"]==LOCAL:
            report.update(status="RECORDED",scope_decision="LOCAL_ONLY_OPERATOR_DECLARED",
                cloud_live="NOT_RUN",runtime_configuration_changed=False)
            return 0
        report["stage"]="database_preflight"
        dsn=os.environ.get("P35_F7B_DB")
        with ExitStack() as stack:
            report["postgres_version"]=check_database(stack,dsn,"phase35_f7b_")
            report["stage"]="credential"
            key=prompt_key()
            try:
                import psycopg
                with psycopg.connect(dsn,autocommit=True,connect_timeout=3,
                     options="-c statement_timeout=5000 -c lock_timeout=1000") as conn:
                    report["stage"]="migrations"
                    for path in sorted((ROOT/"migrations").glob("*.sql")):
                        with conn.transaction():
                            conn.execute(path.read_text())
                    ok=verify(conn,p["model"],key,report)
            finally:
                del key
            final_sha,final_clean=git_identity()
            if ok and final_clean and final_sha==sha:
                report.update(status="PASS",cloud_live="VERIFIED_SYNTHETIC",scope_decision="LIVE_EVIDENCE_READY")
                return 0
            report.update(status="FAIL",cloud_live="INCOMPLETE")
            return 1
    except (Exception,KeyboardInterrupt):
        # Do not log exceptions, provider bodies, keys or DSN. Unknown cost
        # and active rows require operator review, never automatic retry.
        if report["probe_calls_started"]:
            report.update(status="FAIL",cloud_live="INCOMPLETE")
        return 1 if report["status"]=="FAIL" else 2
    finally:
        report["finished_at"]=datetime.now(timezone.utc).isoformat()
        save(out/"provider-report.json",report)
        print("F7b evidence: "+report["status"]+"; cloud-live: "+report["cloud_live"])
        if report.get("stage"):
            print("Last stage: "+report["stage"])


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    prepare=sub.add_parser("prepare")
    prepare.add_argument("--decision",choices=(LIVE,LOCAL),required=True)
    prepare.add_argument("--model")
    review=sub.add_parser("validate-protocol")
    review.add_argument("protocol",type=Path)
    execute=sub.add_parser("run")
    execute.add_argument("--protocol",type=Path,required=True)
    execute.add_argument("--approve-sha256",required=True)
    execute.add_argument("--out-dir",type=Path,required=True)
    args=parser.parse_args(argv)
    try:
        if args.action=="prepare":
            sha,clean=git_identity()
            if not clean:
                raise Rejected("Use a clean reviewed checkout.")
            print(json.dumps(new_protocol(sha,args.decision,args.model),indent=2))
            return 0
        if args.action=="validate-protocol":
            raw=read_bytes(args.protocol)
            print(json.dumps(protocol(parse_json(raw)),indent=2))
            print("Approval SHA256: "+digest(raw))
            return 0
        return run(args)
    except Rejected as exc:
        print(str(exc),file=sys.stderr)
        return 2
    except (Exception,KeyboardInterrupt):
        print("Provider verification unavailable; inspect local setup and private evidence path.",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
