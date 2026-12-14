"""Background reviewed-gap job pin, scoped to existing Goal/P0 contracts."""
from .goal_planning import _prepare,require_reviewed_gap
from .workflow_evidence import lock_scope
from .runtime import VersionConflict


def prepare_gap(cur,actor,instance_id,goal_id,review_id,*,write):
    if review_id is None:
        return None
    return _prepare(cur,actor,instance_id,goal_id,write=write,authoritative_workload=True)


def check_gap(cur,actor,instance_id,prepared,review_id,*,ignore_proposal_id=None):
    if review_id is None:
        return None
    lock_scope(cur,actor.user_id,instance_id)
    return require_reviewed_gap(cur,actor,prepared,review_id,
                                ignore_proposal_id=ignore_proposal_id)


def job_pin(cur,uid,iid,operation_id):
    cur.execute(
        """SELECT plan_review_id FROM goal_autonomy_jobs
           WHERE operation_id=%s AND user_id=%s AND instance_id=%s""",
        (operation_id,uid,iid))
    row=cur.fetchone()
    if row is None:
        raise VersionConflict("Goal evaluation job missing")
    return row["plan_review_id"]


def proposal_job(cur,uid,iid,proposal_id):
    cur.execute(
        """SELECT plan_review_id FROM goal_autonomy_jobs
           WHERE proposal_id=%s AND user_id=%s AND instance_id=%s""",
        (proposal_id,uid,iid))
    row=cur.fetchone()
    return row


def choose_gap(cur,connection,actor,instance_id,epoch):
    # Bounded probes; rollback rejected savepoints to release graph/Goal
    # locks before trying a different sorted lock set.
    cur.execute(
        """SELECT g.goal_id,g.version,g.created_event_id,r.review_id AS plan_review_id
           FROM goal_plan_reviews r JOIN goal_records g
             ON g.goal_id=r.goal_id AND g.user_id=r.user_id AND g.instance_id=r.instance_id
           WHERE g.user_id=%s AND g.instance_id=%s AND g.status='ACTIVE' AND g.depth<5
             AND r.goal_version=g.version AND r.decision='ADDITIONAL_BRANCH_NEEDED'
             AND NOT EXISTS(SELECT 1 FROM goal_plan_reviews n
                 WHERE n.goal_id=r.goal_id AND n.review_revision>r.review_revision)
             AND workflow_source_current(r.user_id,r.instance_id,r.source_conversation_id,
                                          r.source_turn_id,r.approval_turn_id)
             AND NOT workflow_retention_dependency(r.user_id,r.instance_id,r.review_id,NULL,'goal_plan')
             AND NOT EXISTS(SELECT 1 FROM goal_autonomy_jobs j
                 LEFT JOIN operations o ON o.operation_id=j.operation_id
                 WHERE j.user_id=g.user_id AND j.instance_id=g.instance_id
                   AND j.plan_review_id=r.review_id
                   AND (j.status IN ('PROPOSED','NO_PROPOSAL') OR o.status='FAILED'
                        OR j.background_epoch=%s))
           ORDER BY hashtextextended(r.review_id::text,%s),r.review_id LIMIT 8""",
        (actor.user_id,instance_id,epoch,epoch))
    for candidate in cur.fetchall():
        try:
            with connection.transaction():
                prepared=prepare_gap(cur,actor,instance_id,candidate["goal_id"],
                                     candidate["plan_review_id"],write=False)
                # Do not take Memory until the caller has inserted its job.
                require_reviewed_gap(cur,actor,prepared,candidate["plan_review_id"])
                return {**candidate,"gap_prepared":prepared}
        except VersionConflict:
            continue
    return None
