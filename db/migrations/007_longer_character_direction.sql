BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE public.character_jobs
    DROP CONSTRAINT character_jobs_role_check,
    ADD CONSTRAINT character_jobs_role_check CHECK (char_length(role) <= 1000);

COMMIT;
