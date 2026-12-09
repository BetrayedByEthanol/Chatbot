-- P3.5-F2b: Conversation records actual bounded affect guidance supplied to
-- the model context of a committed response, NOT measured expressed affect.
-- No raw text, provider output or inferred user feeling is added.
ALTER TABLE conversation_responses ADD COLUMN reaction_hint text
    CHECK(reaction_hint IN ('WARMTH','CONCERN','ENTHUSIASM','APPRECIATION',
                            'REPAIR','ACKNOWLEDGE_CORRECTION'));
