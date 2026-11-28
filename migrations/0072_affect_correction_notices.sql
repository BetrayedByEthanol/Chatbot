-- P2-F2.2: exact authenticated affect corrections are read barriers,
-- not replacement affect estimates or retroactive mood mutations.
CREATE TABLE emotion_affect_corrections (
    source_turn_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    source_event_id uuid NOT NULL UNIQUE,
    denied_label text NOT NULL CHECK(denied_label IN ('HAPPY','SAD','EXCITED','FRUSTRATED')),
    FOREIGN KEY(conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id)
);
CREATE INDEX emotion_affect_corrections_scope_idx
    ON emotion_affect_corrections(user_id,instance_id,denied_label);
CREATE CONSTRAINT TRIGGER historical_recall_affect_correction_changed
    AFTER INSERT OR UPDATE OR DELETE ON emotion_affect_corrections
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION bump_historical_recall_revision();
