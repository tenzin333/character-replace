BEGIN;
SET LOCAL lock_timeout = '5s';
DROP INDEX IF EXISTS public.character_jobs_one_active_per_owner;
COMMIT;
