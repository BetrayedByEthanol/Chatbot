"""Fail-closed service startup gate; external restore hold is deployment-owned.

Ordinary startup is supported only with all original activation CHECKs.
Matching offline metadata is never a post-activation startup permit.
"""
import os

QUARANTINE_ENV="PERSONA_RESTORE_QUARANTINE"


class RestoreStartupBlocked(RuntimeError):
    pass


def external_startup_blockers(env=None):
    value=(os.environ if env is None else env).get(QUARANTINE_ENV,"0")
    if value=="1":
        return ["RESTORE_QUARANTINE_ACTIVE"]
    if value!="0":
        return ["RESTORE_QUARANTINE_CONFIGURATION_INVALID"]
    return []


def database_startup_blockers(cur):
    from .memory_removal import _activation_guards,_audit_activation_guards
    blockers=[]
    if not _activation_guards(cur):
        blockers.append("TOMBSTONE_ACTIVATION_GUARDS_NOT_VERIFIED")
    if not _audit_activation_guards(cur):
        blockers.append("AUDIT_ACTIVATION_GUARDS_NOT_VERIFIED")
    cur.execute("""SELECT to_regclass('memory_candidate_identities') IS NOT NULL AS registry_present,
                          (to_regclass('memory_retention_governance_scopes') IS NOT NULL
                           AND to_regclass('memory_retention_governance_revisions') IS NOT NULL
                           AND to_regclass('memory_owner_disposition_authorizations') IS NOT NULL
                           AND to_regclass('memory_cross_owner_reviews') IS NOT NULL
                           AND to_regclass('memory_owner_remediation_receipts') IS NOT NULL) AS governance_present,
                          current_setting('session_replication_role')='origin' AS origin_role""")
    row=cur.fetchone()
    if not row["registry_present"] or not row["governance_present"] or not row["origin_role"]:
        blockers.append("RETENTION_SCHEMA_NOT_VERIFIED")
    from .memory_disposition_bundle_restore import bundle_activation_guard
    if not bundle_activation_guard(cur):
        blockers.append("BUNDLE_CONSUMPTION_ACTIVATION_GUARD_NOT_VERIFIED")
    from .memory_owner_effect_restore import effect_activation_guard
    if not effect_activation_guard(cur):
        blockers.append("OWNER_EFFECT_ACTIVATION_GUARD_NOT_VERIFIED")
    return blockers


def startup_blockers(connection,*,env=None,full=False):
    """Bounded read-only check on an idle autocommit connection.

    The external hold must be configured outside the restored database before
    attaching it. Never try to infer backup freshness from database state.
    """
    blockers=external_startup_blockers(env)
    if blockers:
        return blockers
    try:
        from psycopg.rows import dict_row
        from .operation_contracts import require_idle
        require_idle(connection)
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            cur.execute("SET LOCAL statement_timeout='3s'")
            cur.execute("SET LOCAL lock_timeout='1s'")
            blockers=database_startup_blockers(cur)
            if full and not blockers:
                from .memory_restore_schema import retention_schema_evidence
                _,blockers=retention_schema_evidence(cur)
                from .retention_governance_restore import governance_schema_evidence
                from .runtime import VersionConflict
                try:
                    governance_schema_evidence(cur)
                except VersionConflict:
                    blockers.append("RETENTION_GOVERNANCE_SCHEMA_NOT_VERIFIED")
                from .memory_disposition_bundle_restore import bundle_schema_evidence
                try:
                    bundle_schema_evidence(cur)
                except VersionConflict:
                    blockers.append("RETENTION_BUNDLE_SCHEMA_NOT_VERIFIED")
                from .memory_owner_effect_restore import effect_schema_evidence
                try:
                    effect_schema_evidence(cur)
                except VersionConflict:
                    blockers.append("RETENTION_OWNER_EFFECT_SCHEMA_NOT_VERIFIED")
                from .memory_cross_owner_restore import cross_owner_schema_evidence
                try:
                    cross_owner_schema_evidence(cur)
                except VersionConflict:
                    blockers.append("RETENTION_CROSS_OWNER_SCHEMA_NOT_VERIFIED")
                from .memory_owner_remediation_restore import remediation_schema_evidence
                try:
                    remediation_schema_evidence(cur)
                except VersionConflict:
                    blockers.append("RETENTION_OWNER_REMEDIATION_SCHEMA_NOT_VERIFIED")
            return blockers
    except Exception:
        # Never disclose SQL, connection strings or private restored data.
        return ["RETENTION_STARTUP_CHECK_UNAVAILABLE"]


def require_service_startup(dsn,*,env=None):
    """Check before binding listeners, model setup or first worker claim."""
    if external_startup_blockers(env):
        raise RestoreStartupBlocked("restore startup blocked")
    try:
        import psycopg
        with psycopg.connect(dsn,autocommit=True,connect_timeout=3,
                             options="-c statement_timeout=3000 -c lock_timeout=1000") as conn:
            blockers=startup_blockers(conn,env=env,full=True)
    except Exception as exc:
        raise RestoreStartupBlocked("restore startup blocked") from None
    if blockers:
        raise RestoreStartupBlocked("restore startup blocked")


def worker_startup_allowed(dsn):
    """Sanitized executable worker entrypoint result; no partial start."""
    try:
        require_service_startup(dsn)
    except RestoreStartupBlocked:
        return False
    return True
