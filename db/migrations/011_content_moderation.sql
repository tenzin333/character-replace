BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE public.character_jobs
    ADD COLUMN moderation_reason text CHECK (moderation_reason IN ('nsfw', 'scan_unavailable')),
    ADD COLUMN appeal_text text CHECK (char_length(appeal_text) BETWEEN 1 AND 1000),
    ADD COLUMN appeal_decision text CHECK (appeal_decision IN ('approved', 'denied')),
    ADD COLUMN appealed_at timestamptz,
    ADD COLUMN appeal_decided_at timestamptz,
    ADD COLUMN appeal_reviewer uuid REFERENCES public.beta_accounts(id);

CREATE INDEX character_jobs_pending_appeals ON public.character_jobs (appealed_at, id)
    WHERE status = 'output_review' AND appealed_at IS NOT NULL AND appeal_decision IS NULL;

COMMIT;
