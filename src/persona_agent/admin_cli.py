"""Trusted local configuration CLI, separate from inspection and user chat."""
import os
import sys

from .developer_cli import Parser, UsageError, _uuid, _write


def build_parser():
    parser=Parser(prog="persona-admin",description="Trusted local configuration administration")
    sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("scopes",help="list owned instance metadata; never select a persona")
    sub.add_parser("show",help="read user-wide model and budget configuration")
    sub.add_parser("preview",help="read exact typed configuration change on stdin")
    apply=sub.add_parser("apply",help="apply the same stdin change with explicit digest confirmation")
    apply.add_argument("--confirm",required=True,help="SHA-256 from the exact preview")
    receipt=sub.add_parser("receipt",help="read back one committed administrative request")
    receipt.add_argument("--request",required=True,type=_uuid)
    return parser


def main(argv=None,*,env=None,stdin=None,stdout=None,stderr=None):
    env=os.environ if env is None else env
    source=sys.stdin if stdin is None else stdin
    output=sys.stdout if stdout is None else stdout
    errors=sys.stderr if stderr is None else stderr
    try:
        args=build_parser().parse_args(argv)
        uid=_uuid(env.get("PERSONA_ADMIN_USER_ID"))
        iid=_uuid(env.get("PERSONA_ADMIN_INSTANCE_ID"))
        principal=_uuid(env.get("PERSONA_ADMIN_PRINCIPAL_ID"))
        dsn=env.get("PERSONA_ADMIN_DSN")
        if not dsn:
            raise UsageError("missing trusted local configuration")
        import psycopg
        from .admin_configuration import (CHANGE,LocalConfigurationAuthority,
            list_configuration_scopes,read_configuration,preview_configuration,
            apply_configuration,configuration_receipt)
        from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict
        authority=LocalConfigurationAuthority(uid,iid,principal)
    except ImportError:
        errors.write("Administration unavailable; install runtime dependencies.\n")
        return 4
    except (ValueError,TypeError,UsageError):
        errors.write("Invalid or missing local administration configuration.\n")
        return 2
    except Exception:
        errors.write("Invalid or missing local administration configuration.\n")
        return 2
    try:
        change=None
        if args.action in ("preview","apply"):
            raw=source.read(262145)
            if len(raw.encode("utf-8"))>262144:
                raise ValueError("configuration exceeds bound")
            change=CHANGE.validate_json(raw)
        with psycopg.connect(dsn,autocommit=True,connect_timeout=3,
                             options="-c statement_timeout=5000 -c lock_timeout=2000") as conn:
            if args.action=="scopes":
                result=list_configuration_scopes(conn,authority)
            elif args.action=="show":
                result=read_configuration(conn,authority)
            elif args.action=="preview":
                result=preview_configuration(conn,authority,change)
            elif args.action=="apply":
                result=apply_configuration(conn,authority,change,
                                           confirmed_sha256=args.confirm).model_dump(mode="json")
            else:
                result=configuration_receipt(conn,authority,args.request).model_dump(mode="json")
        _write(result,"json",output)
        return 0
    except PermissionDenied:
        errors.write("Administration denied or approval/scope unavailable.\n")
        return 3
    except (VersionConflict,IdempotencyConflict):
        errors.write("Configuration revision or request conflict; reload before retrying.\n")
        return 3
    except (ValueError,TypeError,UsageError):
        errors.write("Invalid administrative action or configuration.\n")
        return 2
    except (KeyboardInterrupt,BrokenPipeError):
        return 130
    except Exception:
        errors.write("Administration unavailable. Check runtime and migrations.\n")
        return 4


if __name__=="__main__":
    raise SystemExit(main())
