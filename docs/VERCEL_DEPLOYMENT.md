# Deploy AlterFrame's web app to Vercel

Import the source repository into Vercel, choose **Next.js**, and set **Root Directory** to `web`. The project configuration uses Node.js 24, installs from the lockfile, and checks required production settings before building. Use the Next.js output directory default. If deploying through the CLI, use `web` as the working directory. [Vercel build settings](https://vercel.com/docs/builds/configure-a-build)

Only the web app runs on Vercel. RunPod runs video generation and moderation, while Supabase hosts authentication, PostgreSQL, and private media. The browser uploads media directly to Supabase using signed upload URLs.

## Environment variables

Set the following in the Vercel project's **Production** environment. Give any preview deployment that needs real features its own staging credentials and HTTPS app origin. [Vercel environment variables](https://vercel.com/docs/environment-variables)

| Variable | Value |
| --- | --- |
| `APP_ORIGIN` | The stable public HTTPS origin, for example `https://app.example.com` |
| `NEXT_PUBLIC_SUPABASE_URL` | Supabase project URL |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | Supabase public anon key |
| `NEXT_PUBLIC_SUPABASE_MEDIA_BUCKET` | Private bucket shared with RunPod. Defaults to `character-media`. |
| `SUPABASE_SERVICE_ROLE_KEY` | Server-only service-role key for the same Supabase project |
| `DATABASE_URL` | TLS PostgreSQL connection string. Supabase recommends its transaction pooler for serverless clients. |
| `RUNPOD_ENDPOINT_ID` | RunPod Serverless queue endpoint ID |
| `RUNPOD_API_KEY` | Server-only RunPod API key |

Leave all Stripe variables unset for the manual-credit beta. To enable checkout, set `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` together. Packs and prices live in `web/lib/credit-packs.ts`; no Stripe products are needed. Configure the Stripe webhook at `/api/stripe-webhook` under the same public origin. See the [beta setup](BETA_SETUP.md#optional-stripe-checkout) for event names.

## Before the first public deployment

1. Apply outstanding [database migrations](../db/migrations) in order. Confirm migration `011_content_moderation.sql` is present on the database in `DATABASE_URL`.
2. Set the Supabase Auth Site URL and allow the production origin's root URL for email confirmations. The landing page forwards the confirmation to Studio. [Supabase redirect settings](https://supabase.com/docs/guides/auth/redirect-urls)
3. Verify the deploy's `/api/runpod-webhook` and, if used, `/api/stripe-webhook` are reachable by their external providers. A preview behind Deployment Protection needs a separate callback setup before testing this flow.
4. Confirm the deployed RunPod image includes video moderation and returns a scan verdict. Results from older workers without a verdict go to manual review.
5. Open `/` and `/studio`, confirm an email sign-in, and verify the dashboard loads. Submit a short authorized test clip, check that its status settles with the browser closed, and confirm that the owner can play a cleared result.

Run `npm test` and `npm run build` from `web/` for local checks. With production settings already exported into the shell, run `node scripts/check-deployment.mjs --production` to validate configuration without calling any providers.
