BEGIN;

SET LOCAL lock_timeout = '5s';
ALTER TABLE character_jobs
    DROP CONSTRAINT character_jobs_role_check,
    ADD CONSTRAINT character_jobs_role_check CHECK (char_length(role) <= 400);

COMMIT;
