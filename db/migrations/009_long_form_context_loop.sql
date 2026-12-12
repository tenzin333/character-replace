BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE public.character_jobs
    DROP CONSTRAINT IF EXISTS character_jobs_duration_seconds_check,
    ADD CONSTRAINT character_jobs_duration_seconds_check
        CHECK (duration_seconds BETWEEN 3 AND 300);

ALTER TABLE public.character_jobs
    DROP CONSTRAINT IF EXISTS character_jobs_credit_cost_check,
    ADD CONSTRAINT character_jobs_credit_cost_check
        CHECK (credit_cost BETWEEN 1 AND 150);

COMMIT;
