-- P3-F3.2a: explicit competing root Goal assessments and nonexclusive
-- resource preference. Current head CAS; immutable owner events retain revisions.
CREATE TABLE goal_arbitrations (
    arbitration_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    goal_id uuid NOT NULL,
    other_goal_id uuid NOT NULL,
    conflict_kind text NOT NULL CHECK(conflict_kind IN ('RESOURCE','OUTCOME','DEADLINE','AUTHORIZATION')),
    decision text NOT NULL CHECK(decision IN ('REVIEW_REQUIRED','PREFER','RESOLVED')),
    preferred_goal_id uuid,
    expires_at timestamptz,
    revision bigint NOT NULL CHECK(revision>=1),
    goal_version bigint NOT NULL CHECK(goal_version>=1),
    other_goal_version bigint NOT NULL CHECK(other_goal_version>=1),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(user_id,instance_id,goal_id,other_goal_id,conflict_kind),
    CHECK(goal_id<other_goal_id),
    CHECK(source_turn_id<>approval_turn_id),
    CHECK((decision='PREFER' AND conflict_kind='RESOURCE' AND preferred_goal_id IS NOT NULL
           AND preferred_goal_id IN (goal_id,other_goal_id))
       OR (decision<>'PREFER' AND preferred_goal_id IS NULL AND expires_at IS NULL)),
    FOREIGN KEY(goal_id,user_id,instance_id) REFERENCES goal_records(goal_id,user_id,instance_id),
    FOREIGN KEY(other_goal_id,user_id,instance_id) REFERENCES goal_records(goal_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE INDEX goal_arbitrations_open_idx ON goal_arbitrations(user_id,instance_id,arbitration_id)
    WHERE decision<>'RESOLVED';
CREATE INDEX goal_arbitrations_history_idx ON goal_arbitrations(user_id,instance_id,updated_at DESC);
CREATE FUNCTION preserve_goal_arbitration_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'Goal arbitration must be resolved, not deleted';
    END IF;
    IF (NEW.arbitration_id,NEW.user_id,NEW.instance_id,NEW.goal_id,NEW.other_goal_id,NEW.conflict_kind)
        IS DISTINCT FROM
       (OLD.arbitration_id,OLD.user_id,OLD.instance_id,OLD.goal_id,OLD.other_goal_id,OLD.conflict_kind)
        OR NEW.revision<>OLD.revision+1 OR NEW.event_id=OLD.event_id THEN
        RAISE EXCEPTION 'Goal arbitration must preserve identity and advance revision';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER immutable_goal_arbitration_identity BEFORE UPDATE OR DELETE ON goal_arbitrations
    FOR EACH ROW EXECUTE FUNCTION preserve_goal_arbitration_identity();
