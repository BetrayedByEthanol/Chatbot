"""Local operator developer CLI, read-only except F1 access-decision audit.

The operator owns the process and supplies the database DSN confidentially.
This is NOT a sandbox for an untrusted user with DB credentials. Every
displayed projection goes through the guarded inspection service; CLI never
executes SQL or constructs TrustedActor. Remote/client separation is F6.
"""
import argparse
from dataclasses import asdict,is_dataclass
from datetime import datetime
import getpass
import json
import os
import sys
import time
import warnings
from uuid import UUID


# Static surface so --help works without a database driver. Tests check it
# against actual projection names; adding views requires an explicit CLI entry.
STATE_VIEWS=(
    "conversation","turns","dialogue","dialogue-acts","summaries","memory",
    "episodes","thoughts","intentions","predictions","goals","goal-relationships",
    "strategies","strategy-selections","goal-evidence","tasks","task-outcomes",
    "procedures","runs","operations","tools","notifications",
)
SPECIAL_VIEWS=("instance","events","context","emotions","relationship","background",
               "run-steps","task-dependencies","models","budgets",
               "prediction","task-status","goal-status","procedure-status","alignment","retrieval")
PRIVATE_VIEWS=("memory","episodes","summaries","dialogue","dialogue-acts","thoughts",
               "tasks","strategies","turns","intentions","prediction","emotions",
               "relationship","goals","run-steps")
PRIVATE_PAGED=tuple(v for v in PRIVATE_VIEWS if v not in
                    ("prediction","emotions","relationship","run-steps"))


class UsageError(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self,message):
        # argparse's default error echoes arbitrary arguments. An operator
        # may accidentally put a credential in argv; do not repeat it.
        raise UsageError("Invalid arguments. Use --help for syntax.")


def _uuid(value):
    try:
        return UUID(value)
    except (ValueError,TypeError,AttributeError):
        raise argparse.ArgumentTypeError("expected UUID") from None


def _timestamp(value):
    try:
        result=datetime.fromisoformat(value)
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError()
        return result
    except (ValueError,TypeError,OverflowError):
        raise argparse.ArgumentTypeError("expected timezone-aware ISO timestamp") from None


def _before(value):
    try:
        at,id=value.rsplit("|",1)
        return _timestamp(at),_uuid(id)
    except (ValueError,argparse.ArgumentTypeError):
        raise argparse.ArgumentTypeError("expected TIMESTAMP|UUID page cursor") from None


def _bounded_int(low,high):
    def parse(value):
        try:
            n=int(value)
            if not low<=n<=high:
                raise ValueError()
            return n
        except (ValueError,TypeError):
            raise argparse.ArgumentTypeError("integer outside permitted range") from None
    return parse


def _interval(value):
    try:
        n=float(value)
        if not 0.25<=n<=60:
            raise ValueError()
        return n
    except (ValueError,TypeError):
        raise argparse.ArgumentTypeError("interval must be 0.25..60 seconds") from None


def build_parser():
    parser=Parser(prog="persona",description="Scoped local developer inspection (read-only)")
    common=Parser(add_help=False)
    common.add_argument("--instance",type=_uuid,help="authorized instance UUID; default PERSONA_INSPECTION_INSTANCE_ID")
    common.add_argument("--format",choices=("text","json"),default="text")
    sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("doctor",parents=[common],help="check authenticated database/schema health")
    debug=sub.add_parser("debug",parents=[common],help="read collected diagnostics in resumable scope order")
    debug.add_argument("--follow",action="store_true",help="poll until interrupted")
    debug.add_argument("--after",type=_bounded_int(0,2**63-1),default=0,help="resume scoped collection cursor")
    debug.add_argument("--limit",type=_bounded_int(1,200),default=100)
    debug.add_argument("--interval",type=_interval,default=1.0)
    debug.add_argument("--level",type=str.upper,choices=("TRACE","DEBUG","INFO","WARNING","ERROR"),default="TRACE")
    debug.add_argument("--domain",type=str.upper,choices=("APPLICATION","CONVERSATION","MEMORY",
        "COGNITION","EMOTION","RELATIONSHIP","GOAL","PROCEDURE","EXECUTION","MODEL",
        "TOOL","RUNTIME","COMMUNICATION"))
    debug.add_argument("--trace",type=_uuid)
    debug.add_argument("--since",type=_timestamp)
    trace=sub.add_parser("trace",parents=[common],help="inspect recorded turn or operation causality")
    target=trace.add_mutually_exclusive_group(required=True)
    target.add_argument("--turn",type=_uuid)
    target.add_argument("--operation",type=_uuid)
    inspect=sub.add_parser("inspect",parents=[common],help="bounded state/lineage projections")
    inspect.add_argument("view",choices=STATE_VIEWS+SPECIAL_VIEWS)
    inspect.add_argument("--limit",type=_bounded_int(1,200))
    inspect.add_argument("--before",type=_before,help="next_before cursor: TIMESTAMP|UUID")
    inspect.add_argument("--tree",action="store_true",help="goals only; bounded parent hierarchy")
    inspect.add_argument("--turn",type=_uuid)
    inspect.add_argument("--run",type=_uuid)
    inspect.add_argument("--task",type=_uuid)
    inspect.add_argument("--correlation",type=_uuid)
    inspect.add_argument("--private",action="store_true",help="explicit consent-gated private projection")
    inspect.add_argument("--export",action="store_true",help="explicit separately authorized private export")
    inspect.add_argument("--prediction",type=_uuid)
    inspect.add_argument("--goal",type=_uuid)
    inspect.add_argument("--epoch",type=_bounded_int(1,2**63-1))
    inspect.add_argument("--after-task",type=_uuid,help="resume an alignment ledger page")
    return parser


def _validate(args):
    if args.command!="inspect":
        return
    v=args.view
    if (args.tree and v!="goals"
        or args.export and not args.private
        or args.private and v not in PRIVATE_VIEWS
        or v=="prediction" and not args.private
        or args.private and args.limit is not None and args.limit>50
        or args.before is not None and v not in (PRIVATE_PAGED if args.private else STATE_VIEWS)
        or args.limit is not None and v not in (PRIVATE_PAGED+("relationship",) if args.private
                                               else STATE_VIEWS+("events","background","alignment"))
        or (args.turn is not None)!=(v in ("context","retrieval"))
        or (args.run is not None)!=(v in ("run-steps","procedure-status"))
        or (args.task is not None)!=(v in ("task-dependencies","task-status"))
        or (args.prediction is not None)!=(v=="prediction")
        or (args.goal is not None)!=(v=="goal-status")
        or (args.epoch is not None)!=(v=="alignment")
        or args.after_task is not None and v!="alignment"
        or args.correlation is not None and v!="events"):
        raise UsageError("Inspection options do not match this view. Use --help.")


def _plain(value):
    """One canonical safe data mapping for both JSON and terminal output."""
    if is_dataclass(value):
        return _plain(asdict(value))
    if isinstance(value,dict):
        return {key:_plain(v) for key,v in value.items()}
    if isinstance(value,(list,tuple)):
        return [_plain(v) for v in value]
    if isinstance(value,UUID):
        return str(value)
    if isinstance(value,datetime):
        return value.isoformat()
    if value is None or type(value) in (str,int,float,bool):
        return value
    raise TypeError("unsupported diagnostic output value")


def _text_lines(value,indent=0):
    """Render the exact canonical data; escape controls, no raw repr/ANSI."""
    prefix=" "*indent
    if isinstance(value,dict):
        if not value:
            yield prefix+"{}"
        for key,item in value.items():
            label=json.dumps(key,ensure_ascii=True)[1:-1]
            if isinstance(item,(dict,list)):
                yield prefix+label+":"
                yield from _text_lines(item,indent+2)
            else:
                yield prefix+label+": "+json.dumps(item,ensure_ascii=True,allow_nan=False)
    elif isinstance(value,list):
        if not value:
            yield prefix+"[]"
        for item in value:
            if isinstance(item,(dict,list)):
                yield prefix+"-"
                yield from _text_lines(item,indent+2)
            else:
                yield prefix+"- "+json.dumps(item,ensure_ascii=True,allow_nan=False)
    else:
        yield prefix+json.dumps(value,ensure_ascii=True,allow_nan=False)


def _write(value,format,output,*,stream=False):
    data=_plain(value)
    # Convert the page cursor to exactly the argument accepted by --before.
    if isinstance(data,dict) and isinstance(data.get("next_before"),dict):
        cursor=data["next_before"]
        data["next_before"]=cursor["at"]+"|"+cursor["id"]
    if format=="json":
        text=json.dumps(data,ensure_ascii=True,allow_nan=False,
                        indent=None if stream else 2)
    else:
        text="\n".join(_text_lines(data))
    output.write(text+"\n")
    output.flush()


def _goal_tree(page):
    # Preserve all bounded page nodes, including a parent outside the page.
    # A missing parent is not a new root. No unbounded recursive DB query.
    rows=page["records"]
    by_id={r["goal_id"]:r for r in rows}
    children={}
    for row in rows:
        children.setdefault(row["parent_goal_id"],[]).append(row)
    result=[]
    seen=set()
    def visit(row,depth):
        key=row["goal_id"]
        if key in seen:
            return
        seen.add(key)
        result.append(dict(row,page_depth=depth,
            parent_outside_page=row["parent_goal_id"] is not None and row["parent_goal_id"] not in by_id))
        for child in children.get(key,()):
            visit(child,depth+1)
    for row in rows:
        if row["parent_goal_id"] not in by_id:
            visit(row,0)
    # Corrupt/cyclic data is still visible, without a recursive loop.
    for row in rows:
        if row["goal_id"] not in seen:
            visit(row,0)
    return dict(page,records=result,tree_is_page_only=True)


def _execute(conn,token,instance,args,output):
    from . import inspection_views as views
    from .inspection import inspect_events,inspect_instance
    from .diagnostic_collection import tail_collected_diagnostics
    from .diagnostics import DiagnosticDomain,Severity
    if args.command=="doctor":
        report=views.inspect_doctor(conn,token,instance)
        _write(report,args.format,output)
        return 0 if all(report["schema"].values()) else 4
    if args.command=="trace":
        value=(views.trace_turn(conn,token,instance,args.turn) if args.turn
               else views.trace_operation(conn,token,instance,args.operation))
        _write(value,args.format,output)
        return 0
    if args.command=="debug":
        after=args.after
        first=True
        while True:
            page=tail_collected_diagnostics(conn,token,instance,after=after,limit=args.limit,
                minimum_level=Severity[args.level],domain=DiagnosticDomain(args.domain) if args.domain else None,
                trace_id=args.trace,since=args.since)
            if first or page.next_after!=after or not args.follow:
                _write(page,args.format,output,stream=args.follow)
            first=False
            after=page.next_after
            if not args.follow:
                return 0
            # Bound audit/read rate even while draining a backlog.
            time.sleep(args.interval)
    name=args.view
    limit=args.limit or 100
    if args.private:
        # A redirect, pipe or structured output is an export in the local
        # CLI contract. Do not silently upgrade a read-only consent.
        if not args.export and (args.format=="json" or not output.isatty()):
            raise UsageError("private output requires an interactive text terminal or explicit export")
        from .private_inspection import inspect_private_state
        before=views.PageCursor(*args.before) if args.before is not None else None
        value=inspect_private_state(conn,token,instance,name,limit=args.limit or 20,
                    before=before,target_id=args.prediction or args.run,export=args.export)
        if args.tree:
            value=_goal_tree(value)
    elif name in ("task-status","goal-status","procedure-status","alignment","retrieval"):
        from . import subsystem_inspection as sub
        if name=="task-status":
            value=sub.inspect_task_status(conn,token,instance,args.task)
        elif name=="goal-status":
            value=sub.inspect_goal_status(conn,token,instance,args.goal)
        elif name=="procedure-status":
            value=sub.inspect_procedure_status(conn,token,instance,args.run)
        elif name=="alignment":
            value=sub.inspect_alignment(conn,token,instance,args.epoch,limit=limit,after_task=args.after_task)
        else:
            value=sub.inspect_retrieval(conn,token,instance,args.turn)
    elif name in views.VIEW_NAMES:
        before=views.PageCursor(*args.before) if args.before is not None else None
        value=views.inspect_state(conn,token,instance,name,limit=limit,before=before)
        if args.tree:
            value=_goal_tree(value)
    elif name=="instance":
        value=inspect_instance(conn,token,instance)
    elif name=="events":
        value=inspect_events(conn,token,instance,limit=limit,correlation_id=args.correlation)
    elif name=="context":
        value=views.inspect_context(conn,token,instance,args.turn)
    elif name=="run-steps":
        value=views.inspect_run_steps(conn,token,instance,args.run)
    elif name=="task-dependencies":
        value=views.inspect_task_dependencies(conn,token,instance,args.task)
    elif name=="background":
        value=views.inspect_background(conn,token,instance,limit=limit)
    elif name in ("emotions","relationship"):
        value=views.inspect_state_heads(conn,token,instance,name)
    elif name=="models":
        from .model_registry import inspect_models
        value=inspect_models(conn,token,instance)
        _write(value,args.format,output)
        return 0 if value["available"] else 5
    elif name=="budgets":
        from .execution_budgets import inspect_budgets
        value=inspect_budgets(conn,token,instance)
        _write(value,args.format,output)
        return 0 if value["available"] else 5
    else:
        value=views.inspect_unavailable(conn,token,instance,name)
        _write(value,args.format,output)
        return 5
    _write(value,args.format,output)
    return 0


def main(argv=None,*,env=None,stdout=None,stderr=None):
    """Stable exit codes: 0 success, 2 usage/config, 3 denied, 4 unavailable,
    5 feature not implemented, 130 interrupted. Never print raw exceptions.
    """
    env=os.environ if env is None else env
    output=sys.stdout if stdout is None else stdout
    errors=sys.stderr if stderr is None else stderr
    try:
        args=build_parser().parse_args(argv)
        _validate(args)
        instance=args.instance or _uuid(env.get("PERSONA_INSPECTION_INSTANCE_ID"))
        dsn=env.get("PERSONA_INSPECTION_DSN")
        if not dsn:
            raise UsageError("Set the operator-owned PERSONA_INSPECTION_DSN.")
        token=env.get("PERSONA_INSPECTION_TOKEN")
        if not token:
            if not sys.stdin.isatty():
                raise UsageError("Supply the inspection credential through a confidential environment or terminal.")
            with warnings.catch_warnings():
                warnings.simplefilter("error",getpass.GetPassWarning)
                token=getpass.getpass("Inspection credential: ")
    except (UsageError,argparse.ArgumentTypeError,getpass.GetPassWarning):
        errors.write("Invalid or missing inspection configuration. Use persona --help.\n")
        return 2
    except (KeyboardInterrupt,EOFError):
        return 130
    try:
        import psycopg
        from .runtime import PermissionDenied
    except ImportError:
        errors.write("Database driver unavailable; install the runtime dependencies.\n")
        return 4
    try:
        with psycopg.connect(dsn,autocommit=True,connect_timeout=3,
                options="-c statement_timeout=5000 -c lock_timeout=2000") as conn:
            from .restore_startup import startup_blockers
            if startup_blockers(conn,env=env):
                errors.write("Restore startup blocked; inspection unavailable.\n")
                return 4
            return _execute(conn,token,instance,args,output)
    except PermissionDenied:
        errors.write("Inspection denied or target unavailable. Check credential, scope and expiry.\n")
        return 3
    except (ValueError,UsageError):
        errors.write("Invalid inspection cursor or query option.\n")
        return 2
    except (KeyboardInterrupt,BrokenPipeError):
        return 130
    except Exception:
        errors.write("Inspection unavailable. Check database connectivity and applied migrations.\n")
        return 4


if __name__=="__main__":
    raise SystemExit(main())
