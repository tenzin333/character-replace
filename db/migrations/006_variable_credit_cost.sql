BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE public.character_jobs
    ADD COLUMN IF NOT EXISTS duration_seconds integer NOT NULL DEFAULT 6
        CHECK (duration_seconds BETWEEN 1 AND 60),
    ADD COLUMN IF NOT EXISTS credit_cost integer NOT NULL DEFAULT 1
        CHECK (credit_cost BETWEEN 1 AND 30);

CREATE OR REPLACE FUNCTION settle_job_credit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.owner_id IS NOT NULL AND OLD.status NOT IN ('completed', 'failed') THEN
        IF NEW.status = 'completed' THEN
            INSERT INTO credit_events (reference, owner_id, delta, kind)
            VALUES ('settle:' || NEW.id, NEW.owner_id, 0, 'spend');
        ELSIF NEW.status = 'failed' THEN
            INSERT INTO credit_events (reference, owner_id, delta, kind)
            VALUES ('settle:' || NEW.id, NEW.owner_id, NEW.credit_cost, 'release');
            UPDATE beta_accounts SET credits = credits + NEW.credit_cost WHERE id = NEW.owner_id;
        END IF;
    END IF;
    RETURN NEW;
END $$;

COMMIT;
