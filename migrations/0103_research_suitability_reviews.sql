-- P3-F7.5c: local context review of Task-derived research, never a tool grant.
CREATE TABLE goal_research_suitability_reviews (
    review_id uuid PRIMARY KEY,
    strategy_id uuid NOT NULL,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    goal_version bigint NOT NULL CHECK(goal_version>=1),
    review_revision bigint NOT NULL CHECK(review_revision>=1),
    previous_review_id uuid,
    snapshot text NOT NULL CHECK(char_length(snapshot) BETWEEN 2 AND 16000),
    snapshot_sha256 text NOT NULL CHECK(snapshot_sha256=encode(sha256(convert_to(snapshot,'UTF8')),'hex')),
    notes text NOT NULL CHECK(char_length(notes) BETWEEN 2 AND 5000),
    notes_sha256 text NOT NULL CHECK(notes_sha256=encode(sha256(convert_to(notes,'UTF8')),'hex')),
    decision text NOT NULL CHECK(decision IN ('CONSIDER','DEFER','REJECT')),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(strategy_id,review_revision),
    UNIQUE(review_id,strategy_id,goal_id,user_id,instance_id),
    CHECK((review_revision=1)=(previous_review_id IS NULL)),
    CHECK(previous_review_id IS DISTINCT FROM review_id),
    CHECK(source_turn_id<>approval_turn_id),
    FOREIGN KEY(strategy_id,goal_id,user_id,instance_id)
        REFERENCES goal_strategy_research(strategy_id,goal_id,user_id,instance_id),
    FOREIGN KEY(previous_review_id,strategy_id,goal_id,user_id,instance_id)
        REFERENCES goal_research_suitability_reviews(review_id,strategy_id,goal_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_research_suitability_review
    BEFORE UPDATE OR DELETE ON goal_research_suitability_reviews
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();

-- Keep source eligibility separate from a selected strategy's context
-- judgment so a withdrawn judgment can be reviewed again without
-- reviving a stale source or creating a circular eligibility predicate.
CREATE FUNCTION strategy_research_source_only_usable(uid uuid,iid uuid,sid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (SELECT 1 FROM goal_strategies s
        WHERE s.user_id=uid AND s.instance_id=iid AND s.strategy_id=sid)
    AND (NOT EXISTS (SELECT 1 FROM goal_strategy_research r
        WHERE r.user_id=uid AND r.instance_id=iid AND r.strategy_id=sid)
    OR (
        strategy_research_sources_current(uid,iid,sid)
        AND (external_strategy_references_current(uid,iid,sid)
          OR (NOT EXISTS (SELECT 1 FROM goal_strategy_external_sources x
              WHERE x.strategy_id=sid AND x.user_id=uid AND x.instance_id=iid)
        AND EXISTS (SELECT 1 FROM goal_strategy_research_sources p
            WHERE p.user_id=uid AND p.instance_id=iid AND p.strategy_id=sid)
        AND NOT EXISTS (
            SELECT 1 FROM goal_strategy_research_sources p
            LEFT JOIN memory_knowledge_documents d ON d.document_id=p.document_id
              AND d.user_id=p.user_id AND d.instance_id=p.instance_id
            LEFT JOIN memory_knowledge_versions v ON v.document_id=p.document_id
              AND v.version=p.version AND v.user_id=p.user_id AND v.instance_id=p.instance_id
            LEFT JOIN memory_knowledge_passages passage ON passage.document_id=p.document_id
              AND passage.version=p.version AND passage.position=p.position
              AND passage.user_id=p.user_id AND passage.instance_id=p.instance_id
            WHERE p.user_id=uid AND p.instance_id=iid AND p.strategy_id=sid
              AND (
                d.document_id IS NULL OR d.current_version<>p.version
                OR d.record_status<>'ACTIVE' OR d.privacy_class<>'NORMAL'
                OR (d.expires_at IS NOT NULL AND d.expires_at<=clock_timestamp())
                OR v.document_id IS NULL OR v.privacy_class<>'NORMAL'
                OR (v.expires_at IS NOT NULL AND v.expires_at<=clock_timestamp())
                OR NOT workflow_source_current(v.user_id,v.instance_id,
                       v.source_conversation_id,v.evidence_turn_id,v.approval_turn_id)
                OR v.content_sha256 IS DISTINCT FROM p.content_sha256
                OR v.content_sha256 IS DISTINCT FROM encode(sha256(convert_to(v.content,'UTF8')),'hex')
                OR passage.document_id IS NULL
                OR passage.passage_text IS DISTINCT FROM substring(
                       v.content FROM passage.start_offset+1 FOR passage.end_offset-passage.start_offset)
              )
        )
    ))))
$$;

CREATE INDEX research_suitability_selection_idx
    ON goal_strategy_selections(user_id,instance_id,strategy_id,goal_version DESC);

CREATE FUNCTION research_selection_review_current(uid uuid,iid uuid,sid uuid)
RETURNS boolean LANGUAGE sql AS $$
    WITH head AS (
        SELECT s.goal_id,s.goal_version,s.source_conversation_id,s.source_turn_id,
               e.payload,e.event_type,e.trust_level
        FROM goal_strategy_selections s JOIN events e ON e.event_id=s.event_id
            AND e.user_id=s.user_id AND e.instance_id=s.instance_id
        WHERE s.strategy_id=sid AND s.user_id=uid AND s.instance_id=iid
        ORDER BY s.goal_version DESC LIMIT 1
    )
    SELECT NOT EXISTS(SELECT 1 FROM head WHERE payload ? 'suitability_review_id')
       OR EXISTS (
           SELECT 1 FROM head h
           JOIN goal_research_suitability_reviews r ON r.review_id::text=h.payload->>'suitability_review_id'
               AND r.strategy_id=sid AND r.goal_id=h.goal_id AND r.user_id=uid AND r.instance_id=iid
           JOIN events e ON e.event_id=r.event_id AND e.user_id=r.user_id AND e.instance_id=r.instance_id
           JOIN conversation_turns approval ON approval.turn_id::text=h.payload->>'approval_turn_id'
               AND approval.conversation_id=h.source_conversation_id
               AND approval.user_id=uid AND approval.instance_id=iid
           WHERE h.event_type='goal.strategy.selected.v1' AND h.trust_level='AUTHENTICATED_USER'
             AND h.payload->>'goal_id'=h.goal_id::text
             AND h.payload->>'strategy_id'=sid::text
             AND h.payload->>'goal_version'=h.goal_version::text
             AND h.payload->>'source_turn_id'=h.source_turn_id::text
             AND approval.turn_id<>h.source_turn_id
             AND workflow_source_current(uid,iid,h.source_conversation_id,h.source_turn_id,approval.turn_id)
             AND r.decision='CONSIDER' AND r.goal_version=h.goal_version-1
             AND h.payload->>'suitability_snapshot_sha256'=r.snapshot_sha256
             AND e.event_type='goal.research.suitability_reviewed.v1' AND e.trust_level='AUTHENTICATED_USER'
             AND e.payload=jsonb_build_object(
                 'review_id',r.review_id::text,'goal_id',r.goal_id::text,'strategy_id',r.strategy_id::text,
                 'goal_version',r.goal_version,'review_revision',r.review_revision,
                 'snapshot_sha256',r.snapshot_sha256,'notes_sha256',r.notes_sha256,'decision',r.decision,
                 'previous_review_id',r.previous_review_id::text,'source_turn_id',r.source_turn_id::text,
                 'approval_turn_id',r.approval_turn_id::text,'independently_verified_suitability',false,
                 'independently_verified_effectiveness',false,'dispatch_authorized',false,'strategy_changed',false)
             AND workflow_source_current(uid,iid,r.source_conversation_id,r.source_turn_id,r.approval_turn_id)
             AND NOT EXISTS(SELECT 1 FROM goal_research_suitability_reviews newer
                 WHERE newer.strategy_id=sid AND newer.goal_id=r.goal_id AND newer.user_id=uid
                   AND newer.instance_id=iid AND newer.review_revision>r.review_revision)
       )
$$;

CREATE OR REPLACE FUNCTION strategy_research_usable(uid uuid,iid uuid,sid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT strategy_research_source_only_usable(uid,iid,sid)
       AND research_selection_review_current(uid,iid,sid)
$$;
