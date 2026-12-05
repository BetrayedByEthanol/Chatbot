-- P3-F2.3b.3: separate dependency evidence pins from ACTIVE ancestry pins.
-- NULL means an older ALIGN check did not evaluate dependencies; only a
-- currently edge-free root may use that check, subject to all old fences.
ALTER TABLE background_alignment_task_checks
  ADD COLUMN goal_dependency_pins jsonb
    CHECK (goal_dependency_pins IS NULL OR jsonb_typeof(goal_dependency_pins)='object'),
  DROP CONSTRAINT background_alignment_task_checks_reason_check,
  ADD CONSTRAINT background_alignment_task_checks_reason_check CHECK (reason IN (
    'VALIDATED','NOT_AGENT_WORK','TASK_INACTIVE','GOAL_INACTIVE',
    'GOAL_LINEAGE_UNVERIFIED','GOAL_LINEAGE_INVALID',
    'PREREQUISITE_UNMET','PRIORITY_SUSPENDED','EXCLUSIVE_OTHER',
    'DEADLINE_EXPIRED','MISSING_APPROVED_RUN','RUN_INACTIVE',
    'PROCEDURE_SCOPE_INVALID','PROCEDURE_REVISION_CHANGED',
    'STRATEGY_CHANGED','STEP_CAPABILITY_MISMATCH','SOURCE_UNVERIFIED',
    'GOAL_PREREQUISITE_UNFINISHED','GOAL_DEPENDENCY_REASSESSMENT'
  ));
