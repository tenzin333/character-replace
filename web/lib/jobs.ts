import { randomInt, randomUUID } from "node:crypto";
import {
  LEGACY_REVIEW_STATUSES, MAX_CHARACTER_DIRECTION_LENGTH, MAX_OUTPUT_DURATION_SECONDS,
  MIN_VIDEO_DURATION_SECONDS, SELECTION_EXPIRED_ERROR, TARGET_UNCONFIRMED_ERROR, VIDEO_RESOLUTIONS, videoCreditCost, type VideoResolution,
} from "./job-limits";
import { dispatchRender, runpodConfig, RUNPOD_REJECTION_ERROR, syncAccountRenders } from "./runpod-jobs";
import { MAX_CANDIDATES, parseCandidates, providerRef } from "./runpod";
import { containsProfanity, PROFANITY_WARNING } from "./profanity";
import { containsNsfwPromptTerms, NSFW_PROMPT_WARNING } from "./nsfw-prompt";
import {
  account, ApiError, body, database, IMAGE_TYPES, json, POLICY_VERSION,
  reference, signedRead, storage, transaction, VIDEO_TYPES,
} from "./server";

export async function dashboard(request: Request) {
  const user = await account(request);
  let settled = false;
  try {
    settled = await syncAccountRenders(user.id);
  } catch (error) {
    console.warn(
      "Dashboard render sync deferred",
      error instanceof Error ? error.name : "unknown",
      "status",
    );
  }
  // An abandoned selection would hold credits forever; the settle trigger refunds them.
  const expired = await database().query(
    `UPDATE character_jobs SET status = 'failed', error = $2, updated_at = now()
     WHERE owner_id = $1 AND status = 'awaiting_selection' AND updated_at < now() - $3::interval`,
    [user.id, SELECTION_EXPIRED_ERROR, SELECTION_WINDOW],
  );
  if (expired.rowCount) settled = true;
  if (user.is_admin) {
    await database().query(
      `UPDATE character_jobs SET status = 'completed', updated_at = now()
       WHERE owner_id = $1 AND status = 'output_review' AND moderation_reason IS NOT NULL
         AND revoked_at IS NULL AND media_deleted_at IS NULL
         AND EXISTS (SELECT 1 FROM beta_accounts WHERE id = $1 AND is_admin AND NOT suspended)`,
      [user.id],
    );
  }
  const { rows: jobs } = await database().query(
    `SELECT public_id AS id, status,
       COALESCE(to_jsonb(character_jobs)->>'resolution', '480p') AS resolution,
       COALESCE((to_jsonb(character_jobs)->>'duration_seconds')::int, 6) AS duration_seconds,
       COALESCE((to_jsonb(character_jobs)->>'credit_cost')::int, 1) AS credit_cost,
       created_at, started_at, completed_at, revoked_at, media_deleted_at,
       CASE WHEN status IN ('submitting', 'pending') THEN 1 + (
         SELECT count(*) FROM character_jobs queued
         WHERE queued.status IN ('submitting', 'pending')
           AND (queued.created_at, queued.id) < (character_jobs.created_at, character_jobs.id)
       ) END AS queue_position,
       (status = 'failed' AND error IS NOT DISTINCT FROM $2::text) AS submission_rejected,
       CASE WHEN status = 'failed' AND error IN ($3, $4) THEN error END AS target_error,
       (selected_appearances IS NOT NULL) AS selection_confirmed,
       moderation_reason, appealed_at, appeal_decision
     FROM character_jobs WHERE owner_id = $1 ORDER BY created_at DESC, id DESC LIMIT 40`,
    [user.id, RUNPOD_REJECTION_ERROR, TARGET_UNCONFIRMED_ERROR, SELECTION_EXPIRED_ERROR],
  );
  const credits = settled
    ? (await database().query("SELECT credits FROM beta_accounts WHERE id = $1", [user.id])).rows[0].credits
    : user.credits;
  const pack = Number(process.env.STRIPE_PACK_CREDITS);
  return json({ credits, accepted: user.terms_version === POLICY_VERSION, admin: user.is_admin, jobs,
    packCredits: process.env.STRIPE_SECRET_KEY && process.env.STRIPE_WEBHOOK_SECRET && process.env.STRIPE_PRICE_ID
      && Number.isInteger(pack) && pack >= 1 && pack <= 10000 ? pack : null,
  });
}

export async function acceptTerms(request: Request) {
  const user = await account(request);
  const data = await body(request);
  if (data.version !== POLICY_VERSION || data.accept !== true) throw new ApiError(400, "Accept the current beta terms.");
  await database().query(
    "UPDATE beta_accounts SET terms_version = $2, terms_accepted_at = now() WHERE id = $1",
    [user.id, POLICY_VERSION],
  );
  return json({ accepted: true });
}

function extension(value: unknown, allowed: Record<string, number>) {
  if (typeof value !== "string" || !Object.hasOwn(allowed, value)) throw new ApiError(400, "Unsupported file type.");
  return value;
}

export async function prepareUpload(request: Request) {
  const user = await account(request, { terms: true });
  const data = await body(request);
  const video = extension(data.video, VIDEO_TYPES);
  const image = extension(data.image, IMAGE_TYPES);
  const id = randomUUID();
  const videoPath = `${user.id}/${id}/source.${video}`;
  const imagePath = `${user.id}/${id}/reference.${image}`;
  await transaction(async (db) => {
    const { rows: [current] } = await db.query("SELECT credits, suspended FROM beta_accounts WHERE id = $1 FOR UPDATE", [user.id]);
    if (current.suspended) throw new ApiError(403, "This account does not have access.");
    const { rows: [quota] } = await db.query(
      `SELECT EXISTS (SELECT 1 FROM character_jobs WHERE owner_id = $1 AND status = ANY($2::text[]) AND moderation_reason IS NULL) AS legacy_review,
       (SELECT count(*)::int FROM upload_intents WHERE owner_id = $1 AND created_at > now() - interval '3 hours') AS attempts`,
      [user.id, LEGACY_REVIEW_STATUSES],
    );
    if (current.credits < 1 && !quota.legacy_review) throw new ApiError(402, "You need one available credit.");
    if (quota.attempts >= 6) throw new ApiError(429, "Upload limit reached. Try again later.");
    await db.query(
      "INSERT INTO upload_intents (id, owner_id, video_path, image_path) VALUES ($1,$2,$3,$4)",
      [id, user.id, videoPath, imagePath],
    );
  });
  const bucket = storage();
  const results = await Promise.all([videoPath, imagePath].map(path => bucket.createSignedUploadUrl(path, { upsert: false })));
  if (results.some(result => result.error)) throw new ApiError(503, "Upload storage is unavailable.");
  const [videoUpload, imageUpload] = results.map(result => ({ path: result.data!.path, token: result.data!.token }));
  return json({ id, videoUpload, imageUpload });
}

async function checkUpload(path: string, allowed: Record<string, number>) {
  const { data, error } = await storage().info(path);
  const ext = path.split(".").pop()!;
  const size = data?.size;
  if (error || typeof size !== "number" || !Number.isSafeInteger(size) || size <= 0 || size > allowed[ext]) {
    throw new ApiError(400, "An upload is missing or exceeds the file size limit.");
  }
}

export async function submitJob(request: Request) {
  const user = await account(request, { terms: true });
  const data = await body(request);
  const id = reference(data.id);
  if (data.consent !== true) throw new ApiError(400, "Confirm your rights and permissions for these files.");
  const role = typeof data.role === "string" ? data.role.trim() : "";
  if (!role) throw new ApiError(400, "Describe who should be replaced.");
  if (!user.is_admin) {
    if (containsNsfwPromptTerms(role) && data.acknowledgeNsfwPrompt !== true) throw new ApiError(400, NSFW_PROMPT_WARNING);
    if (containsProfanity(role) && data.acknowledgeProfanity !== true) throw new ApiError(400, PROFANITY_WARNING);
  }
  const resolution = VIDEO_RESOLUTIONS.includes(data.resolution as VideoResolution)
    ? data.resolution as VideoResolution
    : null;
  if (!resolution) throw new ApiError(400, "Choose a supported output resolution.");
  const durationSeconds = typeof data.durationSeconds === "number" ? data.durationSeconds : null;
  if (durationSeconds === null || !Number.isInteger(durationSeconds) || durationSeconds < MIN_VIDEO_DURATION_SECONDS
      || durationSeconds > MAX_OUTPUT_DURATION_SECONDS) {
    throw new ApiError(400, `Choose an output duration between ${MIN_VIDEO_DURATION_SECONDS} and ${MAX_OUTPUT_DURATION_SECONDS} seconds.`);
  }
  const creditCost = videoCreditCost(resolution, durationSeconds);
  if (role.length > MAX_CHARACTER_DIRECTION_LENGTH) {
    throw new ApiError(400, `Keep the description to ${MAX_CHARACTER_DIRECTION_LENGTH} characters.`);
  }
  const { rows: [intent] } = await database().query(
    "SELECT video_path, image_path FROM upload_intents WHERE id = $1 AND owner_id = $2",
    [id, user.id],
  );
  if (!intent) throw new ApiError(404, "Upload not found.");
  const existing = await database().query("SELECT 1 FROM character_jobs WHERE public_id = $1 AND owner_id = $2", [id, user.id]);
  if (existing.rowCount) return json({ id }, 202);
  const runpod = runpodConfig();
  await Promise.all([checkUpload(intent.video_path, VIDEO_TYPES), checkUpload(intent.image_path, IMAGE_TYPES)]);
  const seed = await transaction(async (db) => {
    const { rows: [current] } = await db.query("SELECT credits, suspended, terms_version FROM beta_accounts WHERE id = $1 FOR UPDATE", [user.id]);
    if (current.suspended || current.terms_version !== POLICY_VERSION) throw new ApiError(403, "This account does not have access.");
    const existingJob = await db.query("SELECT 1 FROM character_jobs WHERE public_id = $1 AND owner_id = $2", [id, user.id]);
    if (existingJob.rowCount) return null;
    // Close only this account's old review jobs and let the credit trigger refund them.
    const retired = await db.query<{ credit_cost: number }>(
      `UPDATE character_jobs SET status = 'failed', result_path = NULL,
       error = 'Closed when a new render was requested after review was disabled.', updated_at = now()
       WHERE owner_id = $1 AND status = ANY($2::text[]) AND moderation_reason IS NULL RETURNING credit_cost`,
      [user.id, LEGACY_REVIEW_STATUSES],
    );
    const releasedCredits = retired.rows.reduce((total, job) => total + job.credit_cost, 0);
    if (current.credits + releasedCredits < creditCost) {
      throw new ApiError(402, `You need ${creditCost} available credits.`);
    }
    const renderSeed = randomInt(2 ** 32);
    const { rows: [job] } = await db.query(
      `INSERT INTO character_jobs (status, video_path, image_path, role, resolution, duration_seconds, credit_cost, seed, owner_id, public_id, consent_at, provider_id)
       VALUES ('submitting',$1,$2,$3,$4,$5,$6,$7,$8,$9,now(),$10) RETURNING id`,
      [intent.video_path, intent.image_path, role, resolution, durationSeconds, creditCost, renderSeed, user.id, id, providerRef(runpod.endpointId)],
    );
    await db.query("UPDATE beta_accounts SET credits = credits - $2 WHERE id = $1", [user.id, creditCost]);
    await db.query("INSERT INTO credit_events (reference, owner_id, delta, kind) VALUES ($1,$2,$3,'reserve')",
      [`reserve:${job.id}`, user.id, -creditCost]);
    return renderSeed;
  });
  if (seed === null) return json({ id }, 202);
  const status = await dispatchRender(runpod, id, {
    video_path: intent.video_path, image_path: intent.image_path, role, resolution, duration_seconds: durationSeconds, seed,
    phase: "analyze",
  });
  return json({ id, status }, 202);
}

const SELECTION_WINDOW = "24 hours";

type SelectionRow = {
  owner_id: string; video_path: string; image_path: string; role: string; resolution: VideoResolution;
  duration_seconds: number; seed: number | string; candidates: unknown;
};

function candidateFolder(ownerId: string, jobId: string) {
  return `${ownerId}/${jobId}`;
}

/** The people found in a job's analysis, with short-lived links to their crops. */
export async function selectionCandidates(request: Request) {
  const user = await account(request, { terms: true });
  const jobId = reference((await body(request)).id);
  const { rows: [row] } = await database().query<{ candidates: unknown }>(
    `SELECT candidates FROM character_jobs
     WHERE public_id = $1 AND owner_id = $2 AND status = 'awaiting_selection'`,
    [jobId, user.id],
  );
  const candidates = row ? parseCandidates(row.candidates) : null;
  if (!candidates) throw new ApiError(404, "This job is not waiting for a selection.");
  const folder = candidateFolder(user.id, jobId);
  const { data, error } = await storage().createSignedUrls(
    candidates.map(candidate => `${folder}/candidates/${candidate.appearance_id}.jpg`), 600,
  );
  if (error || !data || data.length !== candidates.length || data.some(item => !item.signedUrl)) {
    throw new ApiError(503, "The candidate pictures are unavailable. Try again shortly.");
  }
  return json({
    candidates: candidates.map((candidate, index) => ({
      appearanceId: candidate.appearance_id,
      startSeconds: candidate.start_seconds,
      endSeconds: candidate.end_seconds,
      suggested: candidate.suggested,
      thumbnailUrl: data[index].signedUrl,
    })),
  });
}

/** Confirm who to replace and start the render with exactly those appearances. */
export async function confirmSelection(request: Request) {
  const user = await account(request, { terms: true });
  const data = await body(request);
  const jobId = reference(data.id);
  const ids = data.appearanceIds;
  if (!Array.isArray(ids) || !ids.length || ids.length > MAX_CANDIDATES
      || !ids.every(id => Number.isSafeInteger(id) && id >= 0) || new Set(ids).size !== ids.length) {
    throw new ApiError(400, "Choose at least one person to replace.");
  }
  const appearanceIds = [...ids as number[]].sort((left, right) => left - right);
  const runpod = runpodConfig();
  const job = await transaction(async (db) => {
    const { rows: [row] } = await db.query<SelectionRow>(
      `SELECT owner_id, video_path, image_path, role, resolution, duration_seconds, seed, candidates
       FROM character_jobs WHERE public_id = $1 AND owner_id = $2 AND status = 'awaiting_selection' FOR UPDATE`,
      [jobId, user.id],
    );
    if (!row) throw new ApiError(409, "This selection was already confirmed or has expired.");
    const candidates = parseCandidates(row.candidates);
    if (!candidates || appearanceIds.some(id => id >= candidates.length)) {
      throw new ApiError(400, "The selection contains an unknown person.");
    }
    await db.query(
      `UPDATE character_jobs SET status = 'submitting', provider_id = $3, selected_appearances = $4::int[],
         started_at = NULL, updated_at = now()
       WHERE public_id = $1 AND owner_id = $2 AND status = 'awaiting_selection'`,
      [jobId, user.id, providerRef(runpod.endpointId), appearanceIds],
    );
    return row;
  });
  const status = await dispatchRender(runpod, jobId, {
    video_path: job.video_path, image_path: job.image_path, role: job.role, resolution: job.resolution,
    duration_seconds: job.duration_seconds, seed: Number(job.seed), phase: "render", appearance_ids: appearanceIds,
  });
  return json({ id: jobId, status }, 202);
}

export async function download(request: Request) {
  const user = await account(request, { terms: true });
  const { id } = await body(request);
  const { rows: [row] } = await database().query(
    "SELECT result_path FROM character_jobs WHERE public_id = $1 AND owner_id = $2 AND status = 'completed' AND revoked_at IS NULL",
    [reference(id), user.id],
  );
  if (!row) throw new ApiError(404, "Result not available.");
  return json({ url: await signedRead(row.result_path, true) });
}

export async function playback(request: Request) {
  const user = await account(request, { terms: true });
  const { id } = await body(request);
  const { rows: [row] } = await database().query(
    "SELECT result_path FROM character_jobs WHERE public_id = $1 AND owner_id = $2 AND status = 'completed' AND revoked_at IS NULL",
    [reference(id), user.id],
  );
  if (!row) throw new ApiError(404, "Result not available.");
  return json({ url: await signedRead(row.result_path, false, 300) });
}

export async function deleteMedia(request: Request) {
  const user = await account(request);
  const { id } = await body(request);
  const jobId = reference(id);
  const { rows: [row] } = await database().query(
    `UPDATE character_jobs SET revoked_at = COALESCE(revoked_at, now()),
       status = CASE WHEN status = 'output_review' THEN 'failed' ELSE status END,
       result_path = CASE WHEN status = 'output_review' THEN NULL ELSE result_path END,
       error = CASE WHEN status = 'output_review' THEN 'Owner deleted video under review.' ELSE error END
     WHERE public_id = $1 AND owner_id = $2 AND (status IN ('completed', 'failed')
       OR (status = 'output_review' AND moderation_reason IS NOT NULL))
     RETURNING video_path, image_path, media_deleted_at, candidates`, [jobId, user.id],
  );
  if (!row) throw new ApiError(404, "This job is unavailable or still in progress.");
  if (!row.media_deleted_at) {
    const folder = candidateFolder(user.id, jobId);
    const thumbnails = (parseCandidates(row.candidates) || [])
      .map(candidate => `${folder}/candidates/${candidate.appearance_id}.jpg`);
    const { error } = await storage().remove([
      row.video_path, row.image_path, `${folder}/result.mp4`,
      `${folder}/analysis.json`, `${folder}/tracks.npz`, ...thumbnails,
    ]);
    if (error) throw new ApiError(503, "Downloads were disabled. Retry to finish deleting the files.");
    await database().query("UPDATE character_jobs SET media_deleted_at = now(), role = '', appeal_text = NULL WHERE public_id = $1 AND owner_id = $2",
      [jobId, user.id]);
  }
  return json({ ok: true });
}

export async function reviewQueue(request: Request) {
  await account(request, { admin: true });
  const { rows: reports } = await database().query(
    `SELECT r.id, r.job_reference, r.email, r.description, j.owner_id, j.status, j.revoked_at
     FROM abuse_reports r LEFT JOIN character_jobs j ON j.public_id = r.job_reference
     WHERE r.resolved_at IS NULL ORDER BY r.created_at LIMIT 40`,
  );
  return json({ reports });
}

export async function reviewJob(request: Request) {
  await account(request, { admin: true });
  const { id, action } = await body(request);
  const jobId = reference(id);
  if (action === "preview") {
    const { rows: [row] } = await database().query(
      "SELECT result_path FROM character_jobs WHERE public_id = $1 AND status = 'completed' AND media_deleted_at IS NULL", [jobId],
    );
    if (!row) throw new ApiError(404, "Media is unavailable.");
    return json({ video: await signedRead(row.result_path) });
  }
  if (action !== "revoke") throw new ApiError(400, "Unknown moderation action.");
  const changed = await database().query(
    "UPDATE character_jobs SET revoked_at = now() WHERE public_id = $1 AND status = 'completed' AND revoked_at IS NULL",
    [jobId],
  );
  if (!changed.rowCount) throw new ApiError(409, "This item is no longer available for that action.");
  return json({ ok: true });
}

export async function reportAbuse(request: Request) {
  const data = await body(request);
  const id = data.id === "" || data.id === undefined ? null : reference(data.id);
  const email = typeof data.email === "string" ? data.email.trim().toLowerCase() : "";
  const description = typeof data.description === "string" ? data.description.trim() : "";
  if (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || description.length < 10 || description.length > 2000) {
    throw new ApiError(400, "Enter a valid email and a description between 10 and 2,000 characters.");
  }
  await database().query(
    `INSERT INTO abuse_reports (job_reference,email,description)
     SELECT $1,$2,$3 WHERE NOT EXISTS (
       SELECT 1 FROM abuse_reports WHERE job_reference IS NOT DISTINCT FROM $1 AND email = $2 AND created_at > now() - interval '1 hour'
     )`, [id, email, description],
  );
  return json({ received: true }, 202);
}

export async function resolveReport(request: Request) {
  await account(request, { admin: true });
  const data = await body(request);
  if (typeof data.id !== "string" || !/^\d{1,18}$/.test(data.id)) throw new ApiError(400, "Invalid report.");
  await database().query("UPDATE abuse_reports SET resolved_at = now() WHERE id = $1 AND resolved_at IS NULL", [data.id]);
  return json({ ok: true });
}

export async function suspendAccount(request: Request) {
  const admin = await account(request, { admin: true });
  const data = await body(request);
  const owner = reference(data.id);
  if (owner === admin.id) throw new ApiError(400, "You cannot suspend your own account.");
  const result = await database().query("UPDATE beta_accounts SET suspended = true WHERE id = $1 AND NOT is_admin", [owner]);
  if (!result.rowCount) throw new ApiError(404, "Account not found.");
  await database().query(
    `UPDATE character_jobs SET status = 'failed', result_path = NULL, error = 'Account suspended.', updated_at = now()
     WHERE owner_id = $1 AND (status IN ('input_review', 'pending', 'awaiting_selection')
       OR (status = 'output_review' AND moderation_reason IS NULL))`, [owner],
  );
  return json({ ok: true });
}
