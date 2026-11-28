-- P2-F2.1: preserve whether an admitted appraisal contributed to mood.
-- Legacy applied appraisals retain their original semantics during replay.
ALTER TABLE emotion_appraisals ADD COLUMN mood_contributed boolean;
UPDATE emotion_appraisals SET mood_contributed=applied;
ALTER TABLE emotion_appraisals ALTER COLUMN mood_contributed SET NOT NULL;
ALTER TABLE emotion_appraisals ADD CONSTRAINT emotion_mood_contribution_requires_admission
    CHECK (NOT mood_contributed OR applied);
