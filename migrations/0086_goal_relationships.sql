-- P3-F2.3a: explicitly approved planning relationships between independent
-- root Goals. Immutable event history is the revision journal. No runtime
-- dependency gate or new execution authorization is implied by these rows.
CREATE TABLE goal_relationships (
    relationship_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    goal_id uuid NOT NULL,
    other_goal_id uuid NOT NULL,
    relationship_kind text NOT NULL CHECK(relationship_kind IN ('RELATED','DEPENDS_ON')),
    status text NOT NULL CHECK(status IN ('ACTIVE','REMOVED')),
    version bigint NOT NULL CHECK(version>=1),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    source_quote text NOT NULL CHECK(char_length(source_quote) BETWEEN 1 AND 300),
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(user_id,instance_id,relationship_kind,goal_id,other_goal_id),
    CHECK(goal_id<>other_goal_id),
    CHECK(relationship_kind<>'RELATED' OR goal_id<other_goal_id),
    CHECK(source_turn_id<>approval_turn_id),
    FOREIGN KEY(goal_id,user_id,instance_id)
        REFERENCES goal_records(goal_id,user_id,instance_id),
    FOREIGN KEY(other_goal_id,user_id,instance_id)
        REFERENCES goal_records(goal_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id)
);
CREATE INDEX active_goal_relationships_idx ON goal_relationships(user_id,instance_id,goal_id,other_goal_id)
    WHERE status='ACTIVE';

-- The owner is the only writer. Retire/re-add via CAS rather than deleting
-- identity/history or mutating the endpoints of an approved relationship.
CREATE FUNCTION preserve_goal_relationship_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'Goal relationship must be retired, not deleted';
    END IF;
    IF (NEW.relationship_id,NEW.user_id,NEW.instance_id,NEW.goal_id,
        NEW.other_goal_id,NEW.relationship_kind)
        IS DISTINCT FROM
       (OLD.relationship_id,OLD.user_id,OLD.instance_id,OLD.goal_id,
        OLD.other_goal_id,OLD.relationship_kind)
        OR NEW.version<>OLD.version+1 OR NEW.status=OLD.status
        OR NEW.event_id=OLD.event_id THEN
        RAISE EXCEPTION 'Goal relationship transition must preserve identity and advance revision';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER immutable_goal_relationship_identity
    BEFORE UPDATE OR DELETE ON goal_relationships
    FOR EACH ROW EXECUTE FUNCTION preserve_goal_relationship_identity();
