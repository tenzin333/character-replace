# Run the Character Replace private beta

The Next.js server uses PostgreSQL for accounts, credits, and job state. It
sends each new job directly to a Runpod Serverless queue after the uploads
and consent checks pass. The Runpod worker and the web app share the private
Supabase Storage bucket. Only the web app needs a Postgres connection.

For Vercel, follow the [web deployment guide](VERCEL_DEPLOYMENT.md).

## Provision the beta

For target selection, apply migration `012_target_selection.sql`, deploy a
freshly built Runpod worker, then deploy the web app. The worker saves each
job's people analysis, person pictures and tracks next to its private inputs,
and restores the tracks into ComfyUI's temp folder for the render, so the
render may run on a different worker than the analysis. Requests from an older
web app carry no phase and keep the automatic single-pass render.

For video moderation, apply migration `011_content_moderation.sql`, deploy the
web app, then deploy a freshly built Runpod worker. During rollout, a result
from an older worker without a scan verdict is held for manual review. The
worker uses FFmpeg and NudeNet to screen sampled frames locally. Appeals
appear in the customer's History and the admin Moderation view. Set up an
admin account before testing the workflow.

1. Apply the outstanding migrations in `db/migrations/` in numeric order.
   The web app needs server-side database credentials with access to these tables.
2. Create a **private** Supabase Storage bucket called `character-media` with
   a bucket limit of at least 250 MiB for long-form outputs. Do not add public read, update, or listing
   policies. The web server creates signed upload URLs and short-lived
   download URLs. Add rate limits for `/api/report` at the hosting edge.
3. In Supabase Authentication, enable the Email provider and **Allow new users to sign up**.
   Keep email confirmation enabled and add the app URL to the allowed redirect URLs
   (for local development, `http://localhost:3000/`). Set the Site URL to the
   deployed app URL. For public signup, configure custom SMTP so confirmation
   emails can reach users.

   Users create an email/password account from the studio and confirm their
   email. The studio creates their beta account on first authenticated access
   with zero credits. To grant test credits after their first sign-in, use
   their Supabase Auth UUID and a unique grant reference.

   ```sql
   BEGIN;
   INSERT INTO credit_events (reference, owner_id, delta, kind)
   VALUES ('grant:UNIQUE_REASON_OR_TICKET', 'USER_UUID', 3, 'grant');
   UPDATE beta_accounts SET credits = credits + 3 WHERE id = 'USER_UUID';
   COMMIT;
   ```

   Set `is_admin` to true only for trusted moderators. Confirm they can open
   Moderation and respond to reports.
4. Copy `web/.env.example` to `web/.env.local` and set server values using the
   host's secret store when deploying. Use the same Supabase project for
   Auth, Storage, and the database. Use TLS with certificate verification
   for a remote database and set `APP_ORIGIN` to the actual site origin.
   Public Supabase variables are required at Next.js build time. Never expose
   the service-role key, database connection, or Runpod API key in a
   `NEXT_PUBLIC_` variable.
5. From `web/`, run `npm ci` and `npm run dev` for local testing. Deploy to a
   Node.js host using `npm run build` and `npm start`. Keep Stripe variables
   unset for a manual-credit beta.

## Connect Runpod

Use the [Serverless worker setup](RUNPOD_SETUP.md#run-the-renderer-on-serverless)
and set the worker's Supabase variables:

- `SUPABASE_URL` to your Supabase project URL.
- `SUPABASE_SERVICE_ROLE_KEY` to the service-role JWT for that project.
- `SUPABASE_MEDIA_BUCKET` to the same bucket configured in the web app
  (default `character-media`).

Set `RUNPOD_ENDPOINT_ID` to the queue endpoint ID and `RUNPOD_API_KEY` to an
API key authorized for that endpoint in the **Next.js server environment**.
For local development, put them in `web/.env.local`. Set `APP_ORIGIN` to the
public HTTPS origin of the deployed web app so Runpod can deliver completion
callbacks to `/api/runpod-webhook`. The app signs each callback URL and
confirms the job state with Runpod. Local HTTP development uses the
dashboard's status polling.

New submissions skip manual review. When a user submits a new render, any
old input or output review job belonging to that account is closed and its
reserved credits are returned in the same transaction. The old clip is not
rendered or published. Moderation still handles abuse reports and revocation.

Migration `004_allow_concurrent_renders.sql` allows an account to submit
another clip while an earlier render runs. Each submission reserves credits
for the selected duration and resolution and counts toward the upload limit.
Credits are charged in six-second blocks with a 1x multiplier for 480p/576p,
2x for 736p/768p, and 3x for 1080p. Runpod queues any jobs that exceed the
endpoint's worker capacity.

## Verify before inviting users

- Submit an authorized test clip with an audio track. Verify the displayed
  charge matches the selected duration and resolution, submission reserves
  that amount, and Runpod runs it once. Close the app while it renders
  to exercise the callback, then reopen it and download the MP4 from the
  submitting account. Confirm another account cannot download it.
- Check a failed render. Verify the full reserved amount returns, with one
  ledger entry. Test the unauthenticated abuse report form, account
  suspension, result revocation, and file deletion.
- Audit storage and set an appropriate retention rule for inputs, outputs,
  and incomplete uploads. Removing files in the UI keeps the job and credit
  record. A signed download already issued can remain valid for up to 60
  seconds unless the file is removed.

## Optional Stripe Checkout

Use Stripe test mode first. Configure the secret key, webhook signing secret,
single one-time Price ID, and credits per pack in the web server environment.
Register `POST /api/stripe-webhook` for `checkout.session.completed` and
`checkout.session.async_payment_succeeded`. Confirm that replaying a signed
event cannot grant a second pack. Refunds and disputes need an operator
process before live payments.

Before opening paid access, confirm the permitted MiniMax H3 launch markets
and compute location, have the starter beta terms and privacy disclosures
reviewed for your deployment, and staff the report queue. The app does not
automatically enforce territory rules.
