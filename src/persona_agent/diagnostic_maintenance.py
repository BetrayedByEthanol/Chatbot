"""Optional application-owned off-path collector, not a persona scheduler.

One explicitly configured trusted user/instance scope. No automatic discovery,
no changes to persona state, no model/tool calls. A bounded worker may lose
telemetry on process death; it cannot delay interactive inference. Production
launch integration and representative performance evidence remain separate.
"""
from threading import Event,Thread
from uuid import UUID

from .diagnostics import DiagnosticBuffer


class DiagnosticMaintenance:
    def __init__(self,dsn,buffer,user_id,instance_id,*,interval=1.0,report=None):
        if (type(buffer) is not DiagnosticBuffer or type(user_id) is not UUID
            or type(instance_id) is not UUID or type(interval) not in (float,int)
            or not 0.25<=interval<=60):
            raise ValueError("invalid diagnostic maintenance configuration")
        self._dsn=dsn
        self._buffer=buffer
        self._user_id=user_id
        self._instance_id=instance_id
        self._interval=interval
        self._report=report
        self._stop=Event()
        self._thread=None

    def _run(self):
        import psycopg
        from time import monotonic
        from .diagnostic_collection import collect_diagnostics,prune_collected_diagnostics
        from .inspection import prune_inspection_state
        from .lifecycle import TrustedPlatformActor
        actor=TrustedPlatformActor(user_id=self._user_id,source_id="local-diagnostic-maintenance")
        last_prune=None
        last_error=None
        while not self._stop.is_set():
            try:
                # No connection reused across model/owner work. Timeout is
                # on this maintenance connection only, never the chat path.
                with psycopg.connect(self._dsn,autocommit=True,connect_timeout=3,
                        options="-c statement_timeout=5000 -c lock_timeout=2000") as conn:
                    collect_diagnostics(conn,actor,self._instance_id,self._buffer,limit=200)
                    now=monotonic()
                    if last_prune is None or now-last_prune>=60:
                        prune_collected_diagnostics(conn,actor,limit=200)
                        prune_inspection_state(conn,actor,limit=200)
                        last_prune=now
            except Exception:
                now=monotonic()
                # No raw DB error, DSN, scope or private data in stderr.
                if self._report is not None and (last_error is None or now-last_error>=60):
                    try:
                        self._report("Diagnostic maintenance unavailable; local retention still bounded.")
                    except Exception:
                        pass
                    last_error=now
            self._stop.wait(self._interval)

    def __enter__(self):
        if self._thread is not None:
            raise RuntimeError("maintenance is single-use")
        # A slow/unreachable database must not keep the application alive
        # indefinitely at shutdown. Buffered diagnostic delivery is best effort.
        self._thread=Thread(target=self._run,name="persona-diagnostics",daemon=True)
        self._thread.start()
        return self

    def __exit__(self,*args):
        self._stop.set()
        self._thread.join(timeout=0.25)
