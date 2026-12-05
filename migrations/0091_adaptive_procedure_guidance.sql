-- Extend the existing delivered-response association, not run state.
ALTER TABLE procedure_guidance_responses DROP CONSTRAINT procedure_guidance_responses_kind_check;
ALTER TABLE procedure_guidance_responses ADD CONSTRAINT procedure_guidance_responses_kind_check
    CHECK(kind IN ('GUIDE','REVIEW','REPORT','PAUSE','RESUME','CANCEL','STATUS',
                   'BRANCH_QUESTION','BRANCH_INCLUDE','BRANCH_SKIP','DIAGNOSIS'));
ALTER TABLE procedure_guidance_responses ADD CONSTRAINT adaptive_guidance_step_check
    CHECK(kind NOT IN ('BRANCH_QUESTION','BRANCH_INCLUDE','BRANCH_SKIP','DIAGNOSIS') OR step_id IS NOT NULL);
