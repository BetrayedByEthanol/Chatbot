"""Explicit local operator aggregate health, not an application action."""
import os
import sys
from .developer_cli import Parser,UsageError,_write

def main(argv=None,*,env=None,stdout=None,stderr=None):
    env=os.environ if env is None else env
    out=sys.stdout if stdout is None else stdout
    err=sys.stderr if stderr is None else stderr
    parser=Parser(prog="persona-global-health")
    parser.add_argument("--after")
    parser.add_argument("--limit",type=int,default=50)
    try:
        args=parser.parse_args(argv)
        from .local_admin_core import GlobalHealthAdmin
        result=GlobalHealthAdmin(env).read(after=args.after,limit=args.limit)
        _write(result,"json",out)
        return 0
    except (ValueError,TypeError,UsageError):
        err.write("Invalid global health request.\n")
        return 2
    except (KeyboardInterrupt,BrokenPipeError):
        return 130
    except Exception:
        err.write("Global health unavailable; verify explicit trusted operator configuration.\n")
        return 4

if __name__=="__main__":
    raise SystemExit(main())
