"""Trusted local OS/operator provisioning, separate from read-only persona CLI.

The OS owner of the runtime DSN and environment is the provisioning trust
boundary. This is not a remote endpoint or user/inspection bearer upgrade.
No raw key in argv, JSON configuration, output, or exception messages.
"""
import json
import os
import sys

from .developer_cli import Parser,UsageError,_uuid,_bounded_int
from .model_registry_contracts import (
    ReplaceRegistry,RouteRequest,Workload,DataClass,ModelCapability,
)


def build_parser():
    parser=Parser(prog="persona-model-admin",description="Trusted local model registry provisioning")
    sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("show",help="show current config and opaque credential references")
    sub.add_parser("replace",help="read a validated replacement command on stdin")
    plan=sub.add_parser("plan",help="inspect eligibility without inference")
    plan.add_argument("--workload",choices=tuple(w.value for w in Workload),required=True)
    plan.add_argument("--capability",choices=tuple(c.value for c in ModelCapability),default="TEXT")
    plan.add_argument("--data-class",choices=tuple(c.value for c in DataClass),default="PRIVATE")
    plan.add_argument("--context-chars",type=_bounded_int(1,1_000_000),required=True)
    plan.add_argument("--output-tokens",type=_bounded_int(1,8192),required=True)
    probe=sub.add_parser("probe",help="explicit constant synthetic provider check; may incur cost")
    target=probe.add_mutually_exclusive_group(required=True)
    target.add_argument("--profile",type=_uuid)
    target.add_argument("--workload",choices=tuple(w.value for w in Workload))
    probe.add_argument("--structured",action="store_true")
    release=sub.add_parser("release-stopped",help="reconcile an interrupted request after verifying it stopped")
    release.add_argument("--dispatch",type=_uuid,required=True)
    release.add_argument("--confirmed-stopped",action="store_true",required=True,
                         help="explicitly confirm original host and provider request have stopped")
    return parser


def main(argv=None,*,env=None,stdin=None,stdout=None,stderr=None):
    env=os.environ if env is None else env
    source=sys.stdin if stdin is None else stdin
    output=sys.stdout if stdout is None else stdout
    errors=sys.stderr if stderr is None else stderr
    try:
        args=build_parser().parse_args(argv)
        uid=_uuid(env.get("PERSONA_MODEL_ADMIN_USER_ID"))
        iid=_uuid(env.get("PERSONA_MODEL_ADMIN_INSTANCE_ID"))
        dsn=env.get("PERSONA_MODEL_ADMIN_DSN")
        if not dsn:
            raise UsageError("missing trusted local configuration")
        import psycopg
        from .lifecycle import TrustedPlatformActor
        from .model_registry import REGISTRY_OPERATOR,read_registry,replace_registry,plan_current_route
        from .model_probe import probe_model
        from .model_admission import release_stopped_dispatch
        from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict
        actor=TrustedPlatformActor(user_id=uid,source_id=REGISTRY_OPERATOR)
    except ImportError:
        errors.write("Model administration unavailable; install runtime dependencies.\n")
        return 4
    except (ValueError,UsageError,TypeError):
        errors.write("Invalid or missing local model administration configuration.\n")
        return 2
    except Exception:
        errors.write("Invalid or missing local model administration configuration.\n")
        return 2
    try:
        with psycopg.connect(dsn,autocommit=True,connect_timeout=3,
                             options="-c statement_timeout=5000 -c lock_timeout=2000") as conn:
            from .restore_startup import startup_blockers
            if startup_blockers(conn,env=env):
                errors.write("Restore startup blocked; model administration unavailable.\n")
                return 4
            if args.action=="show":
                result=read_registry(conn,actor,iid)
            elif args.action=="replace":
                raw=source.read(262145)
                if len(raw.encode("utf-8"))>262144:
                    raise ValueError("configuration exceeds bound")
                cmd=ReplaceRegistry.model_validate_json(raw)
                if cmd.instance_id!=iid:
                    raise PermissionDenied("registry scope unavailable")
                result=replace_registry(conn,actor,cmd)
            elif args.action=="plan":
                result=plan_current_route(conn,actor,RouteRequest(
                    instance_id=iid,workload=Workload(args.workload),capability=ModelCapability(args.capability),
                    data_class=DataClass(args.data_class),context_chars=args.context_chars,output_tokens=args.output_tokens))
            elif args.action=="release-stopped":
                released=release_stopped_dispatch(conn,actor,iid,args.dispatch)
                output.write(json.dumps({"dispatch_id":str(args.dispatch),"released":released})+"\n")
                return 0 if released else 5
            else:
                result=probe_model(conn,actor,iid,profile_id=args.profile,
                    workload=Workload(args.workload) if args.workload else None,
                    structured=args.structured,env=env)
        output.write(result.model_dump_json(indent=2)+"\n")
        if args.action=="probe" and result.outcome!="SUCCESS":
            return 5
        if args.action=="plan" and not result.eligible:
            return 5
        return 0
    except PermissionDenied:
        errors.write("Model administration denied or scope unavailable.\n")
        return 3
    except (VersionConflict,IdempotencyConflict):
        errors.write("Registry revision or request conflict; reload before retrying.\n")
        return 3
    except (ValueError,TypeError,UsageError):
        errors.write("Invalid model configuration or request.\n")
        return 2
    except (KeyboardInterrupt,BrokenPipeError):
        return 130
    except Exception:
        errors.write("Model administration unavailable. Check runtime and migrations.\n")
        return 4


if __name__=="__main__":
    raise SystemExit(main())
