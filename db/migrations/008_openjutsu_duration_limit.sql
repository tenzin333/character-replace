BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE public.character_jobs
    DROP CONSTRAINT IF EXISTS character_jobs_duration_seconds_check,
    ADD CONSTRAINT character_jobs_duration_seconds_check
        CHECK (duration_seconds BETWEEN 3 AND 15) NOT VALID;

COMMIT;
