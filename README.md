# Character Replace

Character Replace is an AI character-replacement studio. Upload a source video and a reference image, describe who should be replaced, and render a new version using the source performance as motion guidance. Open the landing page at `/` and the creation workspace at `/studio`.

## What it does

- Analyzes the selected video section, shows each detected person, and lets the user choose who to replace before rendering only those appearances. Credits stay reserved while the user chooses and are returned if no one is chosen within 24 hours.
- Lets users choose output length and resolution, then preview and download completed videos from their private workspace.
- Warns about common English profanity and explicit terms in prompts. Generated videos are screened for possible explicit nudity using sampled frames. Users can appeal a moderation hold from History. Admins are exempt from these warnings and holds on their own jobs.

## Run the web app locally

Use Node.js 24 and npm. Copy [`web/.env.example`](web/.env.example) to `web/.env.local` and set the values for your environment. The landing page can run without provider credentials. Sign-in and generation require the services described in the [private beta setup](docs/BETA_SETUP.md).

From the repository root:

```sh
cd web
npm ci
npm run dev
```

Open [http://localhost:3000](http://localhost:3000). Keep local environment files and service credentials out of source control.

## Deploy

| Service | Role | Setup |
| --- | --- | --- |
| Vercel | Next.js site, Studio, and server API | [Vercel deployment guide](docs/VERCEL_DEPLOYMENT.md) |
| Supabase | Authentication, PostgreSQL, and private media storage | [Private beta setup](docs/BETA_SETUP.md) |
| RunPod | GPU worker running OpenJutsu and ComfyUI, plus output moderation | [RunPod worker setup](docs/RUNPOD_SETUP.md#run-the-renderer-on-serverless) |

Set the Vercel project root to `web`. Apply outstanding [database migrations](db/migrations/) in order before deploying the web app. The optional Stripe setup is covered in the [beta guide](docs/BETA_SETUP.md#optional-stripe-checkout).

## Project layout

- [`web/`](web/) contains the landing page, Studio, and server routes.
- [`worker/`](worker/) handles video analysis, render submission, and output screening.
- [`scripts/`](scripts/) contains worker bootstrap and deployment scripts.
- [`db/migrations/`](db/migrations/) contains database schema changes.

## Verification

From `web/`, run `npm test` and `npm run build`. To run the worker tests, install [`requirements.txt`](requirements.txt) in a Python 3.12 virtual environment and run `python -m unittest discover -s tests` from the repository root.
