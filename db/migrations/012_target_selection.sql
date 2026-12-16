BEGIN;
SET LOCAL lock_timeout = '5s';

-- A job first runs people analysis, then waits in awaiting_selection until the
-- owner picks who to replace. Its credits stay reserved; the settle trigger
-- refunds them if the job fails or the selection expires.
ALTER TABLE public.character_jobs
    DROP CONSTRAINT IF EXISTS character_jobs_status_check,
    ADD CONSTRAINT character_jobs_status_check CHECK (status IN (
        'input_review', 'pending', 'submitting', 'in_progress', 'awaiting_selection',
        'output_review', 'completed', 'failed'
    )),
    ADD COLUMN candidates jsonb CHECK (candidates IS NULL OR jsonb_typeof(candidates) = 'array'),
    ADD COLUMN selected_appearances integer[] CHECK (
        selected_appearances IS NULL OR cardinality(selected_appearances) BETWEEN 1 AND 60
    ),
    ADD CONSTRAINT character_jobs_selection_has_candidates
        CHECK (status <> 'awaiting_selection' OR candidates IS NOT NULL);

CREATE INDEX character_jobs_awaiting_selection ON public.character_jobs (updated_at)
    WHERE status = 'awaiting_selection';

COMMIT;
