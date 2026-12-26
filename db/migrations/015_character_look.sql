BEGIN;
SET LOCAL lock_timeout = '5s';

-- What the owner asked the new character to look like, on top of the picture.
-- Empty: only what the picture shows.
ALTER TABLE public.character_jobs
    ADD COLUMN IF NOT EXISTS character_look text NOT NULL DEFAULT ''
        CHECK (char_length(character_look) <= 300);

COMMIT;
