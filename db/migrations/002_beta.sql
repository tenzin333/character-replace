BEGIN;

CREATE TABLE beta_accounts (
    id uuid PRIMARY KEY,
    credits integer NOT NULL DEFAULT 0 CHECK (credits >= 0),
    is_admin boolean NOT NULL DEFAULT false,
    suspended boolean NOT NULL DEFAULT false,
    terms_version text,
    terms_accepted_at timestamptz
);

CREATE TABLE upload_intents (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES beta_accounts(id),
    video_path text NOT NULL,
    image_path text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX upload_intents_owner_time ON upload_intents (owner_id, created_at DESC);

ALTER TABLE character_jobs DROP CONSTRAINT character_jobs_status_check;
ALTER TABLE character_jobs
    ADD CHECK (status IN ('input_review', 'pending', 'submitting', 'in_progress', 'output_review', 'completed', 'failed')),
    ADD CHECK (status <> 'output_review' OR (provider_id IS NOT NULL AND result_path IS NOT NULL)),
    ADD COLUMN owner_id uuid REFERENCES beta_accounts(id),
    ADD COLUMN public_id uuid UNIQUE REFERENCES upload_intents(id),
    ADD COLUMN consent_at timestamptz,
    ADD COLUMN reviewed_at timestamptz,
    ADD COLUMN reviewed_by uuid REFERENCES beta_accounts(id),
    ADD COLUMN revoked_at timestamptz,
    ADD COLUMN media_deleted_at timestamptz,
    ADD CHECK (owner_id IS NULL OR (public_id IS NOT NULL AND consent_at IS NOT NULL));

-- The first migration required a result path only for completed jobs. Preserve
-- that invariant for local jobs and allow private output review for beta jobs.
DO $$
DECLARE existing_check text;
BEGIN
    SELECT conname INTO STRICT existing_check FROM pg_constraint
    WHERE conrelid = 'character_jobs'::regclass AND contype = 'c'
      AND pg_get_constraintdef(oid) LIKE '%result_path%'
      AND pg_get_constraintdef(oid) NOT LIKE '%output_review%';
    EXECUTE format('ALTER TABLE character_jobs DROP CONSTRAINT %I', existing_check);
END $$;
ALTER TABLE character_jobs
    ADD CHECK ((status IN ('output_review', 'completed')) = (result_path IS NOT NULL));
CREATE INDEX character_jobs_owner ON character_jobs (owner_id, created_at DESC);
CREATE UNIQUE INDEX character_jobs_one_active_per_owner ON character_jobs (owner_id)
WHERE owner_id IS NOT NULL AND status IN ('input_review','pending','submitting','in_progress','output_review');

CREATE TABLE credit_events (
    reference text PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES beta_accounts(id),
    delta integer NOT NULL,
    kind text NOT NULL CHECK (kind IN ('purchase', 'grant', 'reserve', 'spend', 'release')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION settle_job_credit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.owner_id IS NOT NULL AND OLD.status NOT IN ('completed', 'failed') THEN
        IF NEW.status = 'completed' THEN
            INSERT INTO credit_events (reference, owner_id, delta, kind)
            VALUES ('settle:' || NEW.id, NEW.owner_id, 0, 'spend');
        ELSIF NEW.status = 'failed' THEN
            INSERT INTO credit_events (reference, owner_id, delta, kind)
            VALUES ('settle:' || NEW.id, NEW.owner_id, 1, 'release');
            UPDATE beta_accounts SET credits = credits + 1 WHERE id = NEW.owner_id;
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER settle_job_credit AFTER UPDATE OF status ON character_jobs
FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status)
EXECUTE FUNCTION settle_job_credit();

CREATE TABLE checkout_purchases (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES beta_accounts(id),
    price_id text NOT NULL,
    credits integer NOT NULL CHECK (credits BETWEEN 1 AND 10000),
    session_id text UNIQUE,
    paid_at timestamptz
);

CREATE TABLE abuse_reports (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_reference uuid,
    email text NOT NULL,
    description text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz
);

-- Use server-side database credentials. Browser roles receive no direct access.
ALTER TABLE beta_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE upload_intents ENABLE ROW LEVEL SECURITY;
ALTER TABLE character_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE credit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE checkout_purchases ENABLE ROW LEVEL SECURITY;
ALTER TABLE abuse_reports ENABLE ROW LEVEL SECURITY;

COMMIT;
