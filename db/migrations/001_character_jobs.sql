CREATE TABLE character_jobs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'submitting', 'in_progress', 'completed', 'failed')),
    video_path text NOT NULL,
    image_path text NOT NULL,
    role text NOT NULL DEFAULT '' CHECK (char_length(role) <= 200),
    seed bigint NOT NULL DEFAULT 0 CHECK (seed BETWEEN 0 AND 4294967295),
    provider_id text,
    result_path text,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (status NOT IN ('in_progress', 'completed') OR provider_id IS NOT NULL),
    CHECK ((status = 'completed') = (result_path IS NOT NULL)),
    CHECK ((status = 'failed') = (error IS NOT NULL))
);

CREATE INDEX character_jobs_pending ON character_jobs (created_at, id) WHERE status = 'pending';
