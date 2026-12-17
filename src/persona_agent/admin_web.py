"""Local dashboard launcher. Its process lifetime is independent of persona runtime."""
import argparse
import hashlib
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time
from uuid import UUID
import webbrowser

from .local_transport import LocalUnavailable


def launch(*, directory, dashboard_dir, port, start_runtime, open_browser, env, terminal,
           enable_credentials=False, enable_evaluation=False, enable_local_models=False,
           unified_issuer=None, deployment=None, environment_loader=None, unified_application_issuer=None):
    """Trusted local terminal only; no secrets in argv, browser URL or child env."""
    if not terminal.isatty():
        raise LocalUnavailable("dashboard launcher requires an interactive trusted terminal")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("invalid dashboard port")
    import uvicorn
    from .admin_http import create_admin_api
    from .admin_runtime import RuntimeController

    controller = RuntimeController(directory, env=env, **({"environment_loader":environment_loader} if environment_loader is not None else {}))
    instance = env.get("PERSONA_INSPECTION_INSTANCE_ID")
    instance_id = UUID(instance) if instance else None
    dsn = env.get("PERSONA_INSPECTION_DSN") or env.get("PERSONA_APPLICATION_DSN") or ""
    bootstrap = secrets.token_urlsafe(32)
    digest = hashlib.sha256(bootstrap.encode("ascii")).digest()
    credential_admin = None
    configuration_bootstrap = None
    configuration_digest = None
    if enable_credentials and enable_local_models:
        raise ValueError("choose one configuration mode")
    if enable_credentials or enable_local_models:
        from .admin_credentials import CredentialAdmin
        from .credential_backend import CredentialUnavailable
        try:
            credential_admin = (CredentialAdmin.from_env(env,local_models_only=True)
                                if enable_local_models else CredentialAdmin.from_env(env))
        except (ValueError, KeyError, CredentialUnavailable):
            raise LocalUnavailable("trusted credential administration is not configured") from None
        configuration_bootstrap = secrets.token_urlsafe(32)
        configuration_digest = hashlib.sha256(configuration_bootstrap.encode("ascii")).digest()
    evaluation_controller = None
    if enable_evaluation:
        from .admin_evaluation import EvaluationController
        evaluation_controller = EvaluationController(controller.directory, env=env)
    app = create_admin_api(dsn=dsn, directory=controller.directory,
        instance_id=instance_id, port=port, dashboard_dir=dashboard_dir,
        runtime_controller=controller, operator_digest=digest,
        credential_admin=credential_admin, configuration_digest=configuration_digest,
        **({"evaluation_controller": evaluation_controller} if enable_evaluation else {}),
        **({"unified_issuer":unified_issuer,"deployment":deployment} if unified_issuer is not None else {}),
        **({"unified_application_issuer":unified_application_issuer} if unified_application_issuer is not None else {}))
    url = f"http://127.0.0.1:{port}/"
    # Bind before any runtime start or printing a credential. Never open an
    # already occupied local port as though it belonged to this launcher.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen(32)
        config = uvicorn.Config(app, host="127.0.0.1", port=port, workers=1,
            proxy_headers=False, access_log=False, log_level="warning",
            ws="websockets", ws_max_size=1024, ws_max_queue=1,
            timeout_graceful_shutdown=5)
        server = uvicorn.Server(config)
        print(f"Dashboard: {url}", file=terminal, flush=True)
        print("Local administrator credential (all configured dashboard pages):" if unified_issuer is not None
              else "Local operator credential (runtime controls only):", file=terminal)
        print(bootstrap, file=terminal, flush=True)
        del bootstrap
        if configuration_bootstrap is not None and unified_issuer is None:
            print("Local configuration credential (model registry, credentials and budgets):", file=terminal)
            print(configuration_bootstrap, file=terminal, flush=True)
            if enable_local_models:
                print("Local model configuration only; API key storage and cloud resolution disabled.",file=terminal,flush=True)
        del configuration_bootstrap
        if unified_issuer is not None and enable_local_models:
            print("Local model configuration enabled; protected API key storage disabled.",file=terminal,flush=True)
        if start_runtime:
            result = controller.execute("start")
            print(f"Runtime start/connect: {result.outcome} ({result.runtime.state})",
                  file=terminal, flush=True)
        # Failed startup does not prevent the dashboard from serving health.
        # Closing browser or server never invokes the runtime stop action.
        cancelled = threading.Event()
        if open_browser:
            def open_when_ready():
                while not cancelled.wait(.1):
                    if server.started:
                        try:
                            webbrowser.open(url)
                        except Exception:
                            pass
                        return
            threading.Thread(target=open_when_ready, daemon=True).start()
        try:
            server.run(sockets=[listener])
        finally:
            cancelled.set()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Independent loopback persona dashboard")
    parser.add_argument("--runtime-dir")
    parser.add_argument("--dashboard-dir", type=Path,
        default=Path(__file__).resolve().parents[2] / "dashboard" / "dist")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--start-runtime", action="store_true",
        help="explicitly start or connect to the existing supervisor before serving")
    parser.add_argument("--enable-credentials", action="store_true",
        help="enable separate model configuration authority using trusted PERSONA_ADMIN_* settings")
    parser.add_argument("--enable-local-models",action="store_true",
        help="enable separate model configuration without protected credential backend")
    parser.add_argument("--enable-evaluation", action="store_true",
        help="enable explicit offline synthetic tests using local Docker and Ollama; runtime must be stopped")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    try:
        return launch(directory=args.runtime_dir, dashboard_dir=args.dashboard_dir,
            port=args.port, start_runtime=args.start_runtime, open_browser=not args.no_browser,
            env=os.environ, terminal=sys.stderr, enable_credentials=args.enable_credentials,
            **({"enable_evaluation": True} if args.enable_evaluation else {}),
            **({"enable_local_models": True} if args.enable_local_models else {}))
    except (OSError, ValueError, LocalUnavailable, ImportError):
        print("Dashboard unavailable. Check Linux runtime directory, local port, "
              "trusted configuration, built assets and admin-web dependency.", file=sys.stderr)
        return 4
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
