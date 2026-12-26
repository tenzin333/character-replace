import {
  acceptTerms, dashboard, deleteMedia, download, playback, prepareUpload, reportAbuse, resolveReport,
  reuseJob, reviewJob, reviewQueue, submitJob, suspendAccount,
} from "../../../lib/jobs";
import { checkout, stripeWebhook } from "../../../lib/payments";
import { listAppeals, reviewAppeal, submitAppeal } from "../../../lib/moderation";
import { explore, setVisibility, watch } from "../../../lib/public-videos";
import { runpodWebhook } from "../../../lib/runpod-jobs";
import { endpoint, json } from "../../../lib/server";

export const runtime = "nodejs";
type Context = { params: Promise<{ action: string }> };
type Handler = (request: Request) => Promise<Response>;
const reads = new Map<string, Handler>([["dashboard", dashboard], ["review", reviewQueue], ["appeals", listAppeals], ["explore", explore]]);
const writes = new Map<string, Handler>([
  ["accept-terms", acceptTerms], ["prepare-upload", prepareUpload], ["jobs", submitJob],
  ["download", download], ["playback", playback], ["delete-media", deleteMedia], ["reuse", reuseJob], ["review", reviewJob], ["report", reportAbuse], ["resolve-report", resolveReport],
  ["suspend", suspendAccount], ["checkout", checkout], ["stripe-webhook", stripeWebhook],
  ["runpod-webhook", runpodWebhook],
  ["visibility", setVisibility], ["watch", watch],
  ["appeal", submitAppeal], ["appeals", reviewAppeal],
]);

export async function GET(request: Request, { params }: Context) {
  const handler = reads.get((await params).action);
  return handler ? endpoint(handler)(request) : json({ error: "Not found." }, 404);
}

export async function POST(request: Request, { params }: Context) {
  const handler = writes.get((await params).action);
  return handler ? endpoint(handler)(request) : json({ error: "Not found." }, 404);
}
