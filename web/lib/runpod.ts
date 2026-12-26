import { createHmac, timingSafeEqual } from "node:crypto";
import { lostPersonError, MULTIPLE_MATCHES_ERROR, TARGET_UNCONFIRMED_ERROR, type VideoResolution } from "./job-limits";
import type { TargetHint } from "./people-groups";

const idPattern = /^[A-Za-z0-9_-]{1,128}$/;
const refused = new Set([400, 401, 403, 404, 405, 409, 413, 415, 422, 429]);
export const RUNPOD_TTL_MS = 24 * 60 * 60 * 1000;

export type RunpodConfig = { endpointId: string; apiKey: string; appOrigin: URL };
export type RenderInput = {
  video_path: string;
  image_path: string;
  role: string;
  // What the new character should look like, on top of the picture.
  look?: string;
  resolution: VideoResolution;
  duration_seconds: number;
  // Point A of the part to render; the targets' times count from it.
  start_seconds: number;
  seed: number;
  // Per picked person, [seconds, x, y, width, height] where the browser saw them.
  targets?: TargetHint[][];
  // The browser saw no one but the single picked person; the worker may skip its people analysis.
  only_person?: true;
  // Return target_lost instead of rendering when the tracking is unsure where the picked person is.
  ask_when_unsure?: true;
};
const MAX_CANDIDATES = 60;
// Rows from the earlier choose-after-analysis flow still list their candidates for cleanup.
export type Candidate = { appearance_id: number; start_seconds: number; end_seconds: number; suggested: boolean };
export type Submission =
  | { kind: "accepted"; jobId: string }
  | { kind: "rejected" | "uncertain"; status?: number };
export type RenderOutcome =
  | { status: "completed"; resultPath: string }
  | { status: "output_review"; resultPath: string; reason: "nsfw" | "scan_unavailable" }
  | { status: "failed"; error: string };

export type RenderLifecycleStatus = "pending" | "in_progress";

export function isRunpodId(value: unknown): value is string {
  return typeof value === "string" && idPattern.test(value);
}

export function providerRef(endpointId: string, jobId = "") {
  return `runpod:${endpointId}:${jobId}`;
}

export function parseProviderRef(value: string | null) {
  const fields = value?.split(":");
  if (fields?.length !== 3) return null;
  const [provider, endpointId, jobId] = fields;
  if (provider !== "runpod" || !isRunpodId(endpointId) || (jobId !== "" && !isRunpodId(jobId))) return null;
  return { endpointId, jobId: jobId || null };
}

function signature(publicId: string, key: string) {
  return createHmac("sha256", key).update(`character-replace/runpod/${publicId}`).digest();
}

export function validWebhook(publicId: string, supplied: string | null, key: string) {
  return supplied !== null && /^[a-f0-9]{64}$/.test(supplied)
    && timingSafeEqual(signature(publicId, key), Buffer.from(supplied, "hex"));
}

function webhookUrl(config: RunpodConfig, publicId: string) {
  // Local development reconciles jobs when the dashboard polls.
  if (config.appOrigin.protocol !== "https:") return undefined;
  const url = new URL("/api/runpod-webhook", config.appOrigin.origin);
  url.searchParams.set("job", publicId);
  url.searchParams.set("sig", signature(publicId, config.apiKey).toString("hex"));
  return url.href;
}

export async function submitToRunpod(config: RunpodConfig, publicId: string, input: RenderInput): Promise<Submission> {
  let response: Response;
  try {
    response = await fetch(`https://api.runpod.ai/v2/${config.endpointId}/run`, {
      method: "POST",
      headers: { Authorization: `Bearer ${config.apiKey}`, "Content-Type": "application/json" },
      body: JSON.stringify({ input, webhook: webhookUrl(config, publicId), policy: { ttl: RUNPOD_TTL_MS } }),
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(10_000),
    });
  } catch {
    return { kind: "uncertain" };
  }
  if (!response.ok) {
    return { kind: refused.has(response.status) ? "rejected" : "uncertain", status: response.status };
  }
  const payload = await response.json().catch(() => null);
  return isRunpodId(payload?.id) ? { kind: "accepted", jobId: payload.id } : { kind: "uncertain" };
}

export async function getRunpodStatus(endpointId: string, jobId: string, key: string): Promise<unknown> {
  const response = await fetch(`https://api.runpod.ai/v2/${endpointId}/status/${jobId}`, {
    headers: { Authorization: `Bearer ${key}` },
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(5000),
  });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`Runpod status check failed (HTTP ${response.status}).`);
  const payload = await response.json();
  if (!payload || typeof payload.status !== "string") throw new Error("Runpod returned an invalid status response.");
  return payload;
}

export function renderOutcome(payload: unknown, expectedPath: string): RenderOutcome | null {
  if (payload === null || typeof payload !== "object" || !("status" in payload)) return null;
  if (payload.status === "COMPLETED") {
    const output = "output" in payload ? payload.output : null;
    if (output && typeof output === "object" && "failure_code" in output && output.failure_code === "target_lost") {
      return { status: "failed", error: lostPersonError("ask_seconds" in output ? output.ask_seconds : null) ?? TARGET_UNCONFIRMED_ERROR };
    }
    if (output && typeof output === "object" && "failure_code" in output
        && output.failure_code === "target_unconfirmed") {
      const multiple = "reason" in output && output.reason === "multiple_matches";
      return { status: "failed", error: multiple ? MULTIPLE_MATCHES_ERROR : TARGET_UNCONFIRMED_ERROR };
    }
    if (!output || typeof output !== "object" || !("result_path" in output) || output.result_path !== expectedPath) {
      return { status: "failed", error: "The renderer returned no usable output." };
    }
    const verdict = "moderation" in output ? output.moderation : null;
    return verdict === "cleared"
      ? { status: "completed", resultPath: expectedPath }
      : { status: "output_review", resultPath: expectedPath, reason: verdict === "nsfw" ? "nsfw" : "scan_unavailable" };
  }
  if (payload.status === "TIMED_OUT") return { status: "failed", error: "The render timed out." };
  if (payload.status === "CANCELLED") return { status: "failed", error: "The render was canceled." };
  if (payload.status === "FAILED") return { status: "failed", error: "The renderer could not complete this job." };
  return null;
}

export function parseCandidates(value: unknown): Candidate[] | null {
  if (!Array.isArray(value) || !value.length || value.length > MAX_CANDIDATES) return null;
  const valid = value.every((item, index) => item && typeof item === "object"
    && item.appearance_id === index
    && Number.isFinite(item.start_seconds) && item.start_seconds >= 0
    && Number.isFinite(item.end_seconds) && item.end_seconds >= item.start_seconds
    && typeof item.suggested === "boolean");
  return valid ? value.map(({ appearance_id, start_seconds, end_seconds, suggested }) =>
    ({ appearance_id, start_seconds, end_seconds, suggested })) : null;
}

export function renderLifecycleStatus(payload: unknown): RenderLifecycleStatus | null {
  if (!payload || typeof payload !== "object" || !("status" in payload)) return null;
  if (payload.status === "IN_QUEUE") return "pending";
  if (payload.status === "IN_PROGRESS") return "in_progress";
  return null;
}
