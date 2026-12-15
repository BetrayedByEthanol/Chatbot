"""CI-only diagnostic: actual adaptation tests, PostgreSQL waits and query plans.

Run only against the dedicated disposable PostgreSQL service. No application
data, production SQL rewrite, or regression acceptance decision.
"""
import ast
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
MODULE = "tests/test_p2f25_reversible_adaptation.py"
OUT = ROOT / "artifacts" / "suitability-profile"
PROFILE_SECONDS = 12 * 60
SAMPLE_SECONDS = 3
STATEMENT_MS = 90000

# The diagnostic alternative changes only this relation, retaining the exact
# candidate window, ordering, correlated scope and Boolean predicates.
OLD = "FROM current_relationship_approach_feedback valid"
NEW = ("FROM approach_feedback_point_current("
       "f.user_id, f.instance_id, f.feedback_turn_id) valid")
ACTIVITY = """SELECT pid, state, wait_event_type, wait_event, query_start,
                     xact_start, pg_blocking_pids(pid) AS blockers,
                     left(query,4000) AS query
              FROM pg_stat_activity
              WHERE datname=current_database() AND pid<>pg_backend_pid()
              ORDER BY pid"""
TABLES = """SELECT relname,n_live_tup,n_dead_tup,seq_scan,idx_scan,
                   n_tup_ins,n_tup_upd,last_analyze,last_autoanalyze
            FROM pg_stat_user_tables
            WHERE relname IN ('relationship_approach_feedback',
                'relationship_approach_suitability_revisions',
                'conversation_approach_observations','conversation_turns',
                'conversation_responses','events','outbox','event_deliveries',
                'predictive_input_admissions','predictive_learning_controls')
            ORDER BY relname"""
SETTINGS = ("server_version", "jit", "geqo", "geqo_threshold",
            "join_collapse_limit", "from_collapse_limit", "work_mem",
            "shared_buffers", "plan_cache_mode", "random_page_cost",
            "effective_cache_size", "max_parallel_workers_per_gather")


def write(name, data):
    path = OUT / name
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
    temp.replace(path)


def rows(conn, sql, args=None):
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, args, prepare=False)
        return cur.fetchall()


def runtime_candidate_query():
    """Extract the actual constant query from the pinned runtime source."""
    tree = ast.parse((ROOT / "src/persona_agent/approach_suitability.py").read_text())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
              and n.name == "stage_suitability_revision")
    matches = [n.value for n in ast.walk(fn) if isinstance(n, ast.Constant)
               and isinstance(n.value, str) and "WITH candidates AS MATERIALIZED" in n.value]
    if len(matches) != 1:
        raise ValueError("candidate query shape changed; review diagnostic")
    return matches[0]


def query_pair():
    """Compare the same query before or after the production substitution."""
    sql = runtime_candidate_query()
    if sql.count(OLD) == 1 and sql.count(NEW) == 0:
        return {"canonical": sql, "point": sql.replace(OLD, NEW, 1)}
    if sql.count(NEW) == 1 and sql.count(OLD) == 0:
        return {"canonical": sql.replace(NEW, OLD, 1), "point": sql}
    raise ValueError("candidate query shape changed; review diagnostic")


def run_tests(dsn, report):
    env = dict(os.environ)
    env["TEST_DATABASE_URL"] = dsn
    # Fresh service DB contains only this module; keep it available for
    # post-test comparisons instead of dropping a module-local database.
    env["CI_OPT_ISOLATE_DB"] = "0"
    env["PGOPTIONS"] = (
        "-c session_preload_libraries=auto_explain "
        "-c auto_explain.log_min_duration=500ms "
        "-c auto_explain.log_analyze=on -c auto_explain.log_buffers=on "
        "-c auto_explain.log_timing=off -c auto_explain.log_format=json "
        "-c auto_explain.log_nested_statements=off -c log_lock_waits=on"
    )
    command = [sys.executable, "-m", "pytest", "-x", "-v", "-rs", "--durations=30",
               "-o", "faulthandler_timeout=120",
               "--junitxml=" + str(OUT / "focused-junit.xml"), MODULE]
    report["focused_tests"] = {"status": "running", "budget_seconds": PROFILE_SECONDS}
    write("summary.json", report)
    start = time.monotonic()
    with (OUT / "pytest.log").open("w", encoding="utf-8") as log, \
         (OUT / "activity.jsonl").open("w", encoding="utf-8") as samples:
        child = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log,
                                 stderr=subprocess.STDOUT, start_new_session=True)
        timed_out = False
        try:
            with psycopg.connect(dsn, autocommit=True, connect_timeout=5,
                                 options="-c statement_timeout=2000") as conn:
                while child.poll() is None:
                    elapsed = time.monotonic() - start
                    if elapsed >= PROFILE_SECONDS:
                        timed_out = True
                        break
                    try:
                        data = {"elapsed_s": round(elapsed, 3),
                                "sessions": rows(conn, ACTIVITY)}
                    except psycopg.Error as exc:
                        data = {"elapsed_s": round(elapsed, 3),
                                "sample_error": type(exc).__name__}
                    samples.write(json.dumps(data, default=str) + "\n")
                    samples.flush()
                    time.sleep(SAMPLE_SECONDS)
        finally:
            if child.poll() is None:
                # The synthetic test process is ours; terminate its group,
                # allowing PostgreSQL to roll back abandoned transactions.
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=5)
            report["focused_tests"] = {
                "status": "timed_out" if timed_out else
                          ("passed" if child.returncode == 0 else "failed"),
                "returncode": child.returncode,
                "elapsed_s": round(time.monotonic() - start, 3),
                "budget_seconds": PROFILE_SECONDS,
            }
            write("summary.json", report)


def compare(dsn, report):
    from persona_agent.approach_suitability import CANDIDATE_LIMIT
    queries = query_pair()
    write("candidate-queries.json", queries)
    # Choose one actual committed synthetic scope with attributed evidence.
    # No fake feedback rows, changes to statistics, or runtime substitutions.
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5,
                         options="-c statement_timeout=10000") as conn:
        report["table_stats_after"] = rows(conn, TABLES)
        scopes = rows(conn, """SELECT f.user_id,f.instance_id,f.reset_generation,
                                   f.reported_target,o.request_kind,t.input_text,
                                   count(*) AS matching_rows
                            FROM relationship_approach_feedback f
                            JOIN conversation_approach_observations o
                              ON o.response_id=f.response_id AND o.user_id=f.user_id
                             AND o.instance_id=f.instance_id
                            JOIN conversation_turns t ON t.turn_id=o.source_turn_id
                             AND t.user_id=f.user_id AND t.instance_id=f.instance_id
                            WHERE f.attribution_status IN ('ATTRIBUTED','CONTRADICTORY')
                              AND f.reported_target IN ('RESPONSE_LENGTH','RESPONSE_STRUCTURE')
                              AND o.origin='MODEL_FINAL' AND o.request_kind<>'UNKNOWN'
                            GROUP BY f.user_id,f.instance_id,f.reset_generation,
                                     f.reported_target,o.request_kind,t.input_text
                            ORDER BY count(*) DESC,f.user_id,f.instance_id,
                                     f.reset_generation,f.reported_target,o.request_kind,t.input_text
                            LIMIT 1""")
        if not scopes:
            report["comparison"] = {"status": "no_committed_candidate_scope"}
            write("summary.json", report)
            return
        scope = scopes[0]
        binds = (scope["user_id"], scope["instance_id"], scope["reset_generation"],
                 scope["reported_target"], CANDIDATE_LIMIT+1, scope["request_kind"],
                 scope["input_text"])
        record = {"status": "running", "candidate_scope": scope,
                  "statement_timeout_ms": STATEMENT_MS, "variants": {}}
        report["comparison"] = record
        write("summary.json", report)
        # Each probe has its own savepoint, so a timeout does not abort the
        # shared read-only snapshot. The application never uses either result.
        with conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            conn.execute(f"SET LOCAL statement_timeout='{STATEMENT_MS}ms'")
            actual_rows = {}
            for mode, query in queries.items():
                entry = record["variants"][mode] = {}
                for label, prefix in (
                    ("estimated", "EXPLAIN (SETTINGS, FORMAT JSON) "),
                    ("actual", "EXPLAIN (ANALYZE, BUFFERS, SETTINGS, TIMING OFF, FORMAT JSON) "),
                    ("rows", ""),
                ):
                    started = time.monotonic()
                    try:
                        with conn.transaction():
                            result = conn.execute(prefix+query, binds, prepare=False).fetchall()
                        entry[label] = {"status": "ok",
                                        "elapsed_ms": round((time.monotonic()-started)*1000,3)}
                        if label == "rows":
                            actual_rows[mode] = result
                            entry[label]["count"] = len(result)
                        else:
                            write(f"{mode}-{label}-plan.json", result[0][0])
                    except psycopg.Error as exc:
                        entry[label] = {"status": "error", "sqlstate": exc.sqlstate,
                                        "error_type": type(exc).__name__,
                                        "elapsed_ms": round((time.monotonic()-started)*1000,3)}
                    write("summary.json", report)
            record["rows_equal"] = (actual_rows["canonical"] == actual_rows["point"]
                                    if len(actual_rows) == 2 else None)
            record["status"] = "complete" if len(actual_rows) == 2 else "incomplete"
        write("summary.json", report)


def main():
    if os.environ.get("CI_SUITABILITY_PROFILE") != "1" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("only run on the dedicated synthetic CI service")
    dsn = os.environ["TEST_DATABASE_URL"]
    info = conninfo_to_dict(dsn)
    if info.get("host") != "localhost" or info.get("dbname") != "suitability_profile":
        raise SystemExit("refusing non-diagnostic database")
    OUT.mkdir(parents=True, exist_ok=True)
    report = {"schema": 1, "sha": os.environ.get("GITHUB_SHA"),
              "run_id": os.environ.get("GITHUB_RUN_ID"),
              "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
              "synthetic_only": True, "status": "running"}
    write("summary.json", report)
    try:
        with psycopg.connect(dsn, autocommit=True, connect_timeout=5,
                             options="-c statement_timeout=5000") as conn:
            report["settings"] = {name: conn.execute("SHOW "+name).fetchone()[0]
                                  for name in SETTINGS}
            report["table_stats_before"] = rows(conn, TABLES)
            # Fail closed if this is not the empty disposable service.
            if conn.execute("SELECT to_regclass('public.events')").fetchone()[0] is not None:
                raise RuntimeError("diagnostic database is not empty")
        write("summary.json", report)
        run_tests(dsn, report)
        compare(dsn, report)
        report["status"] = "captured"
    except Exception as exc:
        report["status"] = "capture_error"
        report["error_type"] = type(exc).__name__
        report["sqlstate"] = getattr(exc, "sqlstate", None)
        raise
    finally:
        write("summary.json", report)
        print(json.dumps(report, indent=2, default=str), flush=True)


if __name__ == "__main__":
    main()
