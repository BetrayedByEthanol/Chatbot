-- Immutable optional local civil calendar binding. NULL is the original
-- canonical UTC contract; old task approvals and slot history are unchanged.
ALTER TABLE goal_recurring_task_slots
    ADD COLUMN calendar_timezone text,
    ADD COLUMN window_start_at timestamptz,
    ADD COLUMN window_end_at timestamptz,
    ADD CONSTRAINT recurring_local_calendar_bound CHECK (
        (calendar_timezone IS NULL AND window_start_at IS NULL AND window_end_at IS NULL)
        OR (calendar_timezone IS NOT NULL AND calendar_timezone='Europe/Berlin'
            AND window_start_at IS NOT NULL AND window_end_at IS NOT NULL
            AND window_end_at>window_start_at
            AND window_start_at AT TIME ZONE calendar_timezone=window_start::timestamp
            AND window_end_at AT TIME ZONE calendar_timezone=window_end::timestamp)
    );
-- Existing whole-row immutability trigger protects the added columns too.
