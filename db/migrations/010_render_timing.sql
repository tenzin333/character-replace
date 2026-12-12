BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE public.character_jobs
    ADD COLUMN IF NOT EXISTS started_at timestamptz,
    ADD COLUMN IF NOT EXISTS completed_at timestamptz;

COMMIT;
