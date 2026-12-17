BEGIN;
SET LOCAL lock_timeout = '5s';

-- Point A of the part of the source the owner picked: the render covers
-- start_seconds to start_seconds + duration_seconds (at most 30 s). Earlier
-- jobs rendered from the start of the source.
ALTER TABLE public.character_jobs
    ADD COLUMN IF NOT EXISTS start_seconds integer NOT NULL DEFAULT 0
        CHECK (start_seconds BETWEEN 0 AND 297);

COMMIT;
