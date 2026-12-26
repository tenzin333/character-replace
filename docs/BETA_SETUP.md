# Run the Character Replace private beta

The Next.js server uses PostgreSQL for accounts, credits, and job state. It
sends each new job directly to a Runpod Serverless queue after the uploads
and consent checks pass. The Runpod worker and the web app share the private
Supabase Storage bucket. Only the web app needs a Postgres connection.

For Vercel, follow the [web deployment guide](VERCEL_DEPLOYMENT.md).

## Provision the beta

For picking people before Generate, apply migrations `012_target_selection.sql`
and `013_target_hints.sql`, deploy a freshly built Runpod worker (it now needs
NumPy), then deploy the web app. The Studio finds people on the user's device
with MediaPipe, loading its runtime from jsDelivr and its models from Google
Cloud Storage; a strict Content-Security-Policy must allow both. For each picked
person it sends a few timestamped boxes; the worker keeps the tracked
appearances whose masks fall inside them. Jobs left waiting for a choice by the
earlier choose-after-analysis flow are closed after 24 hours and refunded.

Long videos need a freshly built worker image: the build patches ComfyUI's SAM 3
tracker and the H3 Track Crops node so tracking no longer holds every person's
masks two or three times over at once (the build stops if either upstream file
changed, rather than ship unpatched). Every job now logs the container's memory
use every 15 seconds and how many tracks the people analysis kept, so an
out-of-memory stop shows the step it happened in. When the browser saw the one
picked person and nobody else, the worker skips its people analysis and renders
in single-person mode; set `ANALYZE_SOLE_PERSON=1` on the endpoint to always run
it. Deploy the worker before the web app.

When the user picks people, the worker tracks only them with SAM 3.1, starting
from the box of the picture they ticked and running forwards and backwards from
there (our ComfyUI node in `comfy_nodes/character_replace_pick`, installed by the
image build). It detects "person" on every frame, which keeps the track alive
through blur. Every place the browser saw the person is an anchor: whichever SAM
track lies in that box is them, so a lost person is picked up again at the next
sighting, and a track that slid onto someone else (a hug) stops at the sighting
it misses; a sighting whose box holds two people (a tackle, a hug) decides
nothing. Without a sighting, a new track starting where they vanished, within
2 s, continues them. Where the track still shows no one at a sighting (heavy
blur), SAM starts again from that sighting's box over just that gap, up to 8
times. This replaces the people analysis for picked jobs.

With one picked person, the node also compares colours where the track is empty
for over half a second (`find_again.py`): after a cut or a long time hidden. A
strong, clear match continues them. Someone who only could be them (a teammate in
the same kit, or the same person in other light) is a question: the job ends with
`target_lost` before any render, its credits return, and the Studio offers to add
a box at that moment. The user can also say the person is not there, which renders
without asking. Someone who resembles nobody known is taken as off screen. The
thresholds come from one football clip; the log lines `Found again by their look:`
and `Unsure who the picked person is at (s):` show what happened. The worker asks
only when the web app sends `ask_when_unsure`, so either can be deployed first.

If the tracking fails, or the track is not inside the browser's box at 60% of the
moments the browser saw the person, the worker falls back to the people analysis.
The log line `Picked tracking checks:` shows that agreement. Set
`PICKED_TRACKING=off` on the endpoint to always use the people analysis.

The image build also rewords H3's swap prompt (PROMPT_PATCHES in
`scripts/runpod_bootstrap.py`): upstream describes a real person in live-action
footage, so with a picture of an animal or a cartoon H3 drew an ordinary person
wherever the replaced person was tangled with someone. The build fails if the
pinned node's prompt code ever changes, rather than ship it unpatched.

The build also stops H3 adding clothes and accessories the picture does not
show. The picture describer lists only what is clearly visible
(DESCRIBE_VISIBLE), and the swap prompt limits the person to that. Do not list
items in that rule ("no hats"): H3 tends to draw whatever its prompt names.

Users can also describe the new character in the Studio. That text goes to H3
next to the picture's description and wins where the two disagree; Wan ignores
it. Apply migration `015_character_look.sql`, deploy a freshly built worker,
then the web app: without the migration the web app cannot start any job.

The worker saves `thumb.jpg` next to each `result.mp4`, and the web app shows it
as the video's poster. Renders without one fall back to drawing a frame in the
browser. If the storage bucket limits file types, it must allow `image/jpeg`.

H3 fails a clip with no one to replace in it. For absences of at least 4 s,
the worker renders the occupied stretches separately and splices them into
the original video with ffmpeg.

For a single SAM pick, the worker also starts a fresh render when the person
emerges alone after close contact. SAM already tracks the other people.
The node looks for overlapping person boxes in at least 12 of the previous
48 frames, then 24 solo frames starting on a whole second. A mask held over
a tracking gap cannot establish that the person is alone. These checks
estimate visibility. Only the browser sightings check identity.

Each adjacent stretch gets its own reference picture and no generated frames
from the previous stretch. A second of repeated final frames and masks lets
H3 round its output length down and lets a two-second ending meet the worker's
three-second minimum. The splice drops the padding and uses the original
soundtrack. Separate renders can add GPU time and visible seams. Rebuild the
worker image to update both the node and handler. The log line
`Rendering independent stretches:` lists the intervals. Set `SPLIT_RENDERS=off`
to disable both kinds of split.

ComfyUI holds every source frame in memory as 32-bit floats, so a 140-second
1080p upload alone fills about 84 GB. Before the people analysis, the worker
makes a smaller copy of any source whose short edge is above 720 px or the
chosen output resolution, whichever is larger. Tracking already works at
1008 px and the render at the output resolution, so the result looks the
same. The analysis and the render use the same copy, and the render still
runs as one continuous pass of 15-second clips, so the replaced person stays
consistent across the whole video. At startup the worker copies only the
model files it uses from `MODEL_VOLUME_DIR` (default `/runpod-volume/models`)
to `COMFY_MODELS_DIR` (default `/opt/character-replace-models`, on the
container disk), drops those copies from the page cache, and refuses to stage
into a tmpfs folder. It copies 256 MB chunks over `MODEL_STAGE_STREAMS`
parallel reads (default 16), because one read stream from the volume runs at
about 80 MB/s, and logs the overall speed when done. Each memory line also
splits use into processes, file cache (which the kernel frees under pressure)
and in-memory files.

Users pick the part to swap with two handles, point A and point B, under the
video preview: at most 30 seconds (shorter at the very end of a video) of a
source of up to 5 minutes. Only that part is scanned for people in the
browser, cut out by the worker (frame-exact, with its audio, in the same
ffmpeg pass that reduces a large source) and sent to OpenJutsu, so the
picked people's times count from A. Apply migration `014_clip_start.sql`,
deploy the worker, then the web app: an older worker ignores the start and
would render from the beginning of the video.

The build also patches the video loader, the frame scaler, the tracker and
H3 Montage Tracks so the video's frames, its scaled copies and the people
masks live in files on the container disk instead of in RAM. ComfyUI reads in
only the frames it is working on, so a long video no longer runs out of
memory; the values are exactly the same. The folder is
`CHARACTER_REPLACE_SPILL_DIR` (default `/opt/character-replace-spill`; set it
to an empty value to turn this off). The files are deleted automatically when
ComfyUI no longer needs them. Give the endpoint enough **container disk**:
the models take about 51 GB and a 30-second 720p part about 25 GB more, so
use at least 100 GB. When the disk is too small, the worker logs it and keeps
that video in memory as before. A job's log shows lines like
`character-replace: 37.0 GB of video frames kept on disk`.

For video moderation, apply migration `011_content_moderation.sql`, deploy the
web app, then deploy a freshly built Runpod worker. During rollout, a result
from an older worker without a scan verdict is held for manual review. The
worker uses FFmpeg and NudeNet to screen sampled frames locally. Appeals
appear in the customer's History and the admin Moderation view. Set up an
admin account before testing the workflow.

For public videos, apply migration `016_public_videos.sql` before deploying
the web app. Videos stay private until their owner makes one public from
History; it then plays on `/explore` without an account. Videos the scan
flagged cannot be published unless a moderator approved the appeal. To take a
public video down, revoke it from its abuse report in Moderation. The terms
version changed with this feature, so everyone accepts the terms once more.
Add rate limits for `/api/explore` and `/api/watch` at the hosting edge.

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

Use Stripe test mode first. Set `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET`
in the web server environment. Packs and prices live in
`web/lib/credit-packs.ts`; no Stripe products or Price IDs are needed. Choose
payment methods in the Stripe dashboard.
Register `POST /api/stripe-webhook` for `checkout.session.completed` and
`checkout.session.async_payment_succeeded`. Confirm that replaying a signed
event cannot grant a second pack. Refunds and disputes need an operator
process before live payments.

Before opening paid access, confirm the permitted MiniMax H3 launch markets
and compute location, have the starter beta terms and privacy disclosures
reviewed for your deployment, and staff the report queue. The app does not
automatically enforce territory rules.
