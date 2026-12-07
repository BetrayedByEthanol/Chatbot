-- F9.2: extend the existing delivered-response association, not execution
-- state. The existing run row lock serializes independent navigation CAS.
-- Existing rows remain historical without an invented navigation revision.
ALTER TABLE procedure_guidance_responses
    ADD COLUMN navigation_action text CHECK(navigation_action IN
        ('NEXT','BACK','REPEAT','CLARIFY','SKIP','CONTINUE_REVIEW','RESUME')),
    ADD COLUMN navigation_expected_revision bigint CHECK(navigation_expected_revision>=0),
    ADD COLUMN navigation_revision bigint CHECK(navigation_revision>=1),
    ADD COLUMN navigation_reference_response_id uuid REFERENCES procedure_guidance_responses(response_id),
    ADD COLUMN navigation_anchor_response_id uuid REFERENCES procedure_guidance_responses(response_id),
    ADD COLUMN navigation_link_event_id uuid,
    ADD CONSTRAINT procedure_navigation_link_event_fk
        FOREIGN KEY(navigation_link_event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id),
    ADD CONSTRAINT procedure_navigation_expected_check CHECK(
        (navigation_action IS NULL)=(navigation_expected_revision IS NULL)),
    ADD CONSTRAINT procedure_navigation_delivered_check CHECK(
        navigation_revision IS NULL OR (bound_at IS NOT NULL AND navigation_action IS NOT NULL
            AND navigation_revision=navigation_expected_revision+1)),
    ADD CONSTRAINT procedure_navigation_reference_check CHECK(
        navigation_reference_response_id IS NULL OR navigation_link_event_id IS NULL);
CREATE UNIQUE INDEX procedure_navigation_revision_idx
    ON procedure_guidance_responses(user_id,instance_id,run_id,navigation_revision DESC)
    WHERE navigation_revision IS NOT NULL;
