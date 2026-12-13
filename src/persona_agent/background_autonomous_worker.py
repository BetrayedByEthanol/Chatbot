"""P4-04 Background read-only AGENT step driver.

Runs the existing P0 worker and Procedure-owned result reconciliation. It
introduces neither a queue nor general autonomous model tool permission.
"""
import argparse
import os
import threading

import psycopg

from .background_autonomy import run_autonomous_scan
from psycopg.rows import dict_row
from .lifecycle import TrustedPlatformActor
from .operation_contracts import StaleOperation
from .operation_control import reap_stale_operations, reap_invalid_background_queue
from .procedure_agent_state import run_one_agent_step, reconcile_agent_step
from .runtime import PermissionDenied, StaleSelection, VersionConflict
from .tool_contracts import PROCEDURE_AGENT_OPERATION
from .worker_diagnostics import configured_worker_diagnostics
from .diagnostics import DiagnosticCode,DiagnosticDomain,DiagnosticOutcome,DiagnosticReason,ProcessingDecision,Severity,emit_diagnostic
from uuid import uuid4


def reconcile_pending_background_results(connection, *, limit: int=32) -> int:
    """Recover durable terminal P2 outcomes after worker/process restart."""
    if not 1<=limit<=128:
        raise ValueError("invalid reconciliation limit")
    with connection.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT o.operation_id,o.user_id FROM operations o
               JOIN procedure_agent_operation_authorizations stage
                 ON stage.operation_id=o.operation_id
               JOIN persona_selection selected
                 ON selected.user_id=o.user_id
                AND selected.instance_id=o.instance_id
               WHERE o.origin='GOAL' AND o.priority_class='P2'
                 AND o.operation_type=%s
                 AND stage.state='AUTHORIZED'
                 AND o.status IN ('COMPLETED','BLOCKED','FAILED',
                                  'CANCELLED','OUTCOME_UNKNOWN')
               ORDER BY o.updated_at,o.operation_id LIMIT %s""",(PROCEDURE_AGENT_OPERATION,limit),
        )
        pending=tuple(cur.fetchall())
    recovered=0
    for row in pending:
        try:
            reconcile_agent_step(
                connection,TrustedPlatformActor(
                    user_id=row["user_id"],source_id="background.autonomous.result",
                ),row["operation_id"],
            )
        except (PermissionDenied,StaleSelection,VersionConflict,StaleOperation):
            continue
        recovered+=1
    return recovered


def run_autonomous_tick(connection, *, worker_id: str="background-agent",diagnostics=None):
    """P0 queue hygiene, bounded dispatch, one claim and durable recovery."""
    # P4 queue fences must run before the generic reaper can SUSPEND
    # never-claimed stale P2. The P4 reaper also handles a historical
    # zero-attempt SUSPENDED record should another worker have won the race.
    reap_invalid_background_queue(connection,limit=32)
    reap_stale_operations(connection,limit=100)
    admitted=run_autonomous_scan(connection,limit=32)
    lease=run_one_agent_step(connection,worker_id=worker_id,
        **({"diagnostics":diagnostics} if diagnostics is not None else {}))
    if lease is not None:
        try:
            result=reconcile_agent_step(
                connection,
                TrustedPlatformActor(
                    user_id=lease.user_id,source_id="background.autonomous.result",
                ),lease.operation_id,
            )
        except (PermissionDenied,StaleSelection,VersionConflict,StaleOperation):
            # The attempt was stale, nonterminal or unselected. No fabricated
            # success: P0 recovery and the Procedure owner handle follow-up.
            pass
        else:
            if diagnostics is not None:
                emit_diagnostic(diagnostics,user_id=lease.user_id,instance_id=lease.instance_id,
                    operation_id=lease.operation_id,trace_id=uuid4(),domain=DiagnosticDomain.PROCEDURE,
                    severity=Severity.DEBUG,code=DiagnosticCode.PROCEDURE_RESULT_RECONCILED,
                    outcome=DiagnosticOutcome.SUCCESS,reason=DiagnosticReason.REPLAYED if result.replayed else DiagnosticReason.COMPLETED,
                    processing_decision=ProcessingDecision(result.resolution),event_id=result.step_event_id)
    reconcile_pending_background_results(connection,limit=32)
    return admitted,lease


def run_autonomous_worker(dsn: str, *, stop: threading.Event | None=None,
                          poll_seconds: float=1.0, worker_id: str="background-agent"):
    if not 0.1<=poll_seconds<=30:
        raise ValueError("poll_seconds must be 0.1..30")
    stopping=stop or threading.Event()
    with configured_worker_diagnostics(dsn) as diagnostics:
        while not stopping.is_set():
            with psycopg.connect(dsn,autocommit=True) as conn:
                result,lease=run_autonomous_tick(conn,worker_id=worker_id,
                    **({"diagnostics":diagnostics} if diagnostics is not None else {}))
            if not result and lease is None:
                stopping.wait(poll_seconds)


def main(argv=None)->int:
    parser=argparse.ArgumentParser(description="P4-04 approved read-only Background task worker")
    parser.add_argument("--dsn",default=os.getenv("DATABASE_URL"))
    parser.add_argument("--worker-id",default="background-agent")
    parser.add_argument("--poll-seconds",type=float,default=1.0)
    parser.add_argument("--once",action="store_true")
    args=parser.parse_args(argv)
    if not args.dsn:
        parser.error("DATABASE_URL or --dsn required")
    from .restore_startup import worker_startup_allowed
    if not worker_startup_allowed(args.dsn):
        return 4
    if args.once:
        with psycopg.connect(args.dsn,autocommit=True) as conn:
            run_autonomous_tick(conn,worker_id=args.worker_id)
    else:
        run_autonomous_worker(args.dsn,worker_id=args.worker_id,
                              poll_seconds=args.poll_seconds)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
