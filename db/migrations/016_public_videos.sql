BEGIN;
SET LOCAL lock_timeout = '5s';

-- When the owner made the finished video public. NULL: private, the default.
ALTER TABLE public.character_jobs
    ADD COLUMN IF NOT EXISTS published_at timestamptz;

CREATE INDEX IF NOT EXISTS character_jobs_published
    ON public.character_jobs (published_at DESC) WHERE published_at IS NOT NULL;

COMMIT;
