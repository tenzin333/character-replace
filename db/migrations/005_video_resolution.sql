BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE public.character_jobs
    ADD COLUMN IF NOT EXISTS resolution text NOT NULL DEFAULT '480p'
    CHECK (resolution IN ('480p', '576p', '736p', '768p', '1080p'));
COMMIT;
