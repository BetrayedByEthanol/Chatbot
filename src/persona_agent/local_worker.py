"""Explicit local worker entry point: reuse existing P0/domain worker loops."""
import os
import signal
import threading
import sys
import ctypes

CORE_WORKERS=("text","memory","affect","summary-schedule","summary","cognition","preparation","notifications")
OPTIONAL_WORKERS=("procedure","goal-evaluation")
WORKERS=CORE_WORKERS+OPTIONAL_WORKERS


def run(role,dsn,stop,*,model):
    from .restore_startup import require_service_startup
    require_service_startup(dsn)
    if role=="text":
        import psycopg
        from .operation_control import reap_stale_operations,reap_invalid_background_queue
        from .tool_gateway import run_one_text_tool
        from time import monotonic
        last=float("-inf")
        while not stop.is_set():
            with psycopg.connect(dsn,autocommit=True,connect_timeout=3) as conn:
                if monotonic()-last>=2:
                    reap_invalid_background_queue(conn,limit=32)
                    reap_stale_operations(conn,limit=100)
                    last=monotonic()
                result=run_one_text_tool(conn,worker_id=f"local-text-{os.getpid()}")
            if result is None:
                stop.wait(.25)
    elif role=="memory":
        from .memory_extraction import run_extraction_worker
        run_extraction_worker(dsn,stop=stop)
    elif role=="affect":
        from .affect_observers import run_affect_worker
        run_affect_worker(dsn,stop=stop)
    elif role=="summary-schedule":
        from .automatic_summaries import run_auto_summary_worker
        run_auto_summary_worker(dsn,stop=stop)
    elif role=="summary":
        from .summary_inference_worker import run_summary_inference_worker
        run_summary_inference_worker(dsn,stop=stop,model=os.environ.get("SUMMARY_MODEL") or model)
    elif role=="cognition":
        from .automatic_cognition import run_cognitive_worker
        run_cognitive_worker(dsn,stop=stop,model=os.environ.get("COGNITIVE_MODEL") or model)
    elif role=="preparation":
        from .background_preparation_worker import run_preparation_worker
        run_preparation_worker(dsn,stop=stop)
    elif role=="notifications":
        from .notification_worker import run_notification_worker
        run_notification_worker(dsn,stop=stop)
    elif role=="procedure":
        from .background_autonomous_worker import run_autonomous_worker
        run_autonomous_worker(dsn,stop=stop)
    elif role=="goal-evaluation":
        from .goal_autonomy_worker import run_goal_evaluation_worker
        from .runtime_model_routing import configured_gateway
        run_goal_evaluation_worker(dsn,configured_gateway(os.environ.get("OLLAMA_MODEL") or model,legacy_workload="GOAL_EVALUATION"),stop=stop)
    else:
        raise ValueError("unknown local worker")


def main():
    # The supervisor passes its actual parent PID, not an arbitrary target
    # to signal. A parent crash cooperatively stops its worker; retaining the
    # inherited lock FD prevents a replacement supervisor until workers exit.
    stop=threading.Event()
    signal.signal(signal.SIGTERM,lambda *_:stop.set())
    signal.signal(signal.SIGINT,lambda *_:stop.set())
    try:
        if len(sys.argv)!=3 or sys.argv[1] not in WORKERS:
            return 2
        parent=int(sys.argv[2])
        if ctypes.CDLL(None,use_errno=True).prctl(1,signal.SIGTERM,0,0,0)!=0:
            return 2
        if os.getppid()!=parent or stop.is_set():
            return 0
        run(sys.argv[1],os.environ["PERSONA_APPLICATION_DSN"],stop,
            model=os.environ.get("PERSONA_APPLICATION_MODEL"))
        return 0
    except Exception:
        # Never echo credential-bearing config, SQL, provider errors or text.
        return 1


if __name__=="__main__":
    raise SystemExit(main())
