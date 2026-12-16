import {
  getRunpodStatus, isRunpodId, parseProviderRef, providerRef, renderLifecycleStatus, renderOutcome, RUNPOD_TTL_MS,
  submitToRunpod, validWebhook, type RenderInput, type RenderOutcome, type RunpodConfig,
} from "./runpod";
import { ApiError, body, database, env, json, reference, storage } from "./server";

type ActiveJob = {
  public_id: string;
  owner_id: string;
  provider_id: string;
  status: "submitting" | "pending" | "in_progress";
  updated_at: Date;
};
export const RUNPOD_REJECTION_ERROR = "The render service rejected this request.";

export function runpodConfig(): RunpodConfig {
  const endpointId = process.env.RUNPOD_ENDPOINT_ID?.trim();
  const apiKey = process.env.RUNPOD_API_KEY?.trim();
  if (!isRunpodId(endpointId) || !apiKey) {
    throw new ApiError(503, "The render service is not configured.");
  }
  const origin = URL.canParse(process.env.APP_ORIGIN || "") ? new URL(env("APP_ORIGIN")) : null;
  const localHttp = origin?.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(origin.hostname);
  if (!origin || (origin.protocol !== "https:" && !localHttp)) {
    throw new ApiError(503, "The render service callback URL is not configured.");
  }
  return { endpointId, apiKey, appOrigin: origin };
}

export async function dispatchRender(config: RunpodConfig, publicId: string, input: RenderInput) {
  const response = await submitToRunpod(config, publicId, input);
  const marker = providerRef(config.endpointId);
  if (response.kind === "accepted") {
    await database().query(
      `UPDATE character_jobs SET status = 'pending', provider_id = $2, updated_at = now()
       WHERE public_id = $1 AND status = 'submitting' AND provider_id = $3`,
      [publicId, providerRef(config.endpointId, response.jobId), marker],
    );
    return "pending";
  }
  if (response.kind === "rejected") {
    console.warn("Runpod rejected the render request", publicId, response.status);
    await database().query(
      `UPDATE character_jobs SET status = 'failed', error = $3, updated_at = now()
       WHERE public_id = $1 AND status = 'submitting' AND provider_id = $2`,
      [publicId, marker, RUNPOD_REJECTION_ERROR],
    );
    return "failed";
  }
  // The request may already be queued. A signed callback can reconcile it with
  // the row even if the /run response never reached us.
  console.warn("Awaiting confirmation of Runpod submission", publicId, response.status);
  return "submitting";
}

async function recoverResult(path: string, expired: boolean): Promise<RenderOutcome | null> {
  const { data, error } = await storage().info(path);
  if (data && typeof data.size === "number" && data.size > 0) {
    return expired ? { status: "output_review", resultPath: path, reason: "scan_unavailable" } : null;
  }
  if (error && error.statusCode !== "404" && error.statusCode !== "not_found" && error.statusCode !== "NoSuchKey") {
    throw new Error("Could not check private storage for a finished render.");
  }
  return expired ? { status: "failed", error: "The render expired or no output was saved." } : null;
}

async function syncJob(job: ActiveJob, apiKey: string, callbackId?: string) {
  const provider = parseProviderRef(job.provider_id);
  if (!provider || (callbackId && provider.jobId && callbackId !== provider.jobId)) return false;
  const jobId = provider.jobId || callbackId;
  const expectedPath = `${job.owner_id}/${job.public_id}/result.mp4`;
  const age = Date.now() - job.updated_at.getTime();
  let outcome: RenderOutcome | null;
  if (jobId) {
    const status = await getRunpodStatus(provider.endpointId, jobId, apiKey);
    outcome = status === null && age >= 60_000
      ? await recoverResult(expectedPath, age >= RUNPOD_TTL_MS)
      : renderOutcome(status, expectedPath);
    if (!outcome) {
      const lifecycle = renderLifecycleStatus(status);
      if (lifecycle && lifecycle !== job.status) {
        const trackedProvider = providerRef(provider.endpointId, jobId);
        const result = await database().query(
          `UPDATE character_jobs
           SET status = $2, provider_id = $3,
               started_at = CASE WHEN $2 = 'in_progress' THEN COALESCE(started_at, now()) ELSE started_at END,
               updated_at = now()
           WHERE public_id = $1 AND status IN ('submitting', 'pending', 'in_progress')`,
          [job.public_id, lifecycle, trackedProvider],
        );
        return Boolean(result.rowCount);
      }
      return false;
    }
  } else {
    outcome = age >= RUNPOD_TTL_MS ? await recoverResult(expectedPath, true) : null;
  }
  if (!outcome) return false;
  const marker = providerRef(provider.endpointId);
  const trackedProvider = providerRef(provider.endpointId, jobId);
  if (outcome.status === "awaiting_selection") {
    // Analysis finished: credits stay reserved while the owner chooses who to replace.
    const result = await database().query(
      `UPDATE character_jobs SET status = 'awaiting_selection', provider_id = $2, candidates = $4::jsonb,
         updated_at = now()
       WHERE public_id = $1 AND status IN ('submitting', 'pending', 'in_progress') AND provider_id IN ($2, $3)`,
      [job.public_id, trackedProvider, marker, JSON.stringify(outcome.candidates)],
    );
    return Boolean(result.rowCount);
  }
  const result = await database().query(
    `UPDATE character_jobs AS job
     SET status = CASE WHEN $2 = 'output_review' AND EXISTS (
       SELECT 1 FROM beta_accounts owner
       WHERE owner.id = job.owner_id AND owner.is_admin AND NOT owner.suspended
     ) THEN 'completed' ELSE $2 END,
       provider_id = $3, result_path = $4, error = $5,
       started_at = CASE WHEN $2 = 'in_progress' THEN COALESCE(started_at, now()) ELSE started_at END,
       completed_at = now(), updated_at = now(), moderation_reason = $7
     WHERE public_id = $1 AND status IN ('submitting', 'pending', 'in_progress') AND provider_id IN ($3, $6)`,
    [job.public_id, outcome.status, trackedProvider,
      outcome.status !== "failed" ? outcome.resultPath : null,
      outcome.status === "failed" ? outcome.error : null, marker,
      outcome.status === "output_review" ? outcome.reason : null],
  );
  return Boolean(result.rowCount);
}

export async function syncAccountRenders(ownerId: string) {
  const apiKey = process.env.RUNPOD_API_KEY?.trim();
  if (!apiKey) return false;
  const { rows: jobs } = await database().query<ActiveJob>(
    `SELECT public_id, owner_id, provider_id, status, updated_at FROM character_jobs
     WHERE owner_id = $1 AND status IN ('submitting', 'pending', 'in_progress') AND provider_id LIKE 'runpod:%'`,
    [ownerId],
  );
  const settled = await Promise.all(jobs.map(async job => {
    try {
      return await syncJob(job, apiKey);
    } catch {
      // A failure for one render should not stop the other status checks.
      console.warn("Could not refresh Runpod status", job.public_id);
      return false;
    }
  }));
  return settled.some(Boolean);
}

export async function runpodWebhook(request: Request) {
  const params = new URL(request.url).searchParams;
  const publicId = reference(params.get("job"));
  const apiKey = process.env.RUNPOD_API_KEY?.trim();
  if (!apiKey || !validWebhook(publicId, params.get("sig"), apiKey)) {
    throw new ApiError(403, "Invalid render callback.");
  }
  const data = await body(request, 64 * 1024);
  if (!isRunpodId(data.id)) throw new ApiError(400, "Invalid Runpod job ID.");
  const { rows: [job] } = await database().query<ActiveJob>(
    `SELECT public_id, owner_id, provider_id, status, updated_at FROM character_jobs
     WHERE public_id = $1 AND status IN ('submitting', 'pending', 'in_progress') AND provider_id LIKE 'runpod:%'`,
    [publicId],
  );
  if (!job) return json({ ok: true }); // Duplicate delivery after settlement.
  const provider = parseProviderRef(job.provider_id);
  if (!provider || (provider.jobId && provider.jobId !== data.id)) {
    throw new ApiError(403, "Invalid render callback.");
  }
  if (!await syncJob(job, apiKey, data.id)) {
    throw new ApiError(503, "The render status is not ready yet.");
  }
  return json({ ok: true });
}
