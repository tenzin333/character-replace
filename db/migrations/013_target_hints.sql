BEGIN;
SET LOCAL lock_timeout = '5s';

-- People the owner picked in the browser before Generate: per person, a few
-- [seconds, x, y, width, height] sightings the renderer matches to its tracks.
ALTER TABLE public.character_jobs
    ADD COLUMN IF NOT EXISTS target_hints jsonb
        CHECK (target_hints IS NULL OR jsonb_typeof(target_hints) = 'array');

COMMIT;
