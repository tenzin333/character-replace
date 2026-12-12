import { account, ApiError, body, database, json, reference, signedRead } from "./server";

const pendingAppeal = `status = 'output_review' AND moderation_reason IS NOT NULL
  AND appealed_at IS NOT NULL AND appeal_decision IS NULL
  AND media_deleted_at IS NULL AND revoked_at IS NULL`;

export async function submitAppeal(request: Request) {
  const user = await account(request, { terms: true });
  const data = await body(request);
  const id = reference(data.id);
  const reason = typeof data.reason === "string" ? data.reason.trim() : "";
  if (!reason || reason.length > 1000) throw new ApiError(400, "Explain your appeal in 1 to 1,000 characters.");
  const result = await database().query(
    `UPDATE character_jobs SET appeal_text = $3, appealed_at = now(), updated_at = now()
     WHERE public_id = $1 AND owner_id = $2 AND status = 'output_review'
       AND moderation_reason IS NOT NULL AND appealed_at IS NULL AND appeal_decision IS NULL
       AND media_deleted_at IS NULL AND revoked_at IS NULL`,
    [id, user.id, reason],
  );
  if (!result.rowCount) throw new ApiError(409, "This video is unavailable for a new appeal.");
  return json({ received: true }, 202);
}

export async function listAppeals(request: Request) {
  const admin = await account(request, { admin: true });
  const { rows } = await database().query(
    `SELECT public_id AS id, moderation_reason, appeal_text, appealed_at FROM character_jobs
     WHERE owner_id <> $1 AND ${pendingAppeal} ORDER BY appealed_at, id LIMIT 40`,
    [admin.id],
  );
  return json({ appeals: rows });
}

export async function reviewAppeal(request: Request) {
  const admin = await account(request, { admin: true });
  const { id, action } = await body(request);
  const jobId = reference(id);
  if (action === "preview") {
    const { rows: [job] } = await database().query(
      `SELECT result_path FROM character_jobs WHERE public_id = $1 AND owner_id <> $2 AND ${pendingAppeal}`,
      [jobId, admin.id],
    );
    if (!job) throw new ApiError(404, "This appeal is unavailable.");
    return json({ video: await signedRead(job.result_path) });
  }
  if (action !== "approve" && action !== "deny") throw new ApiError(400, "Choose an appeal decision.");
  const approved = action === "approve";
  const result = await database().query(
    `UPDATE character_jobs SET status = $3, appeal_decision = $4, appeal_decided_at = now(),
       appeal_reviewer = $2, updated_at = now(),
       result_path = CASE WHEN $3 = 'completed' THEN result_path ELSE NULL END,
       error = CASE WHEN $3 = 'failed' THEN 'Moderation appeal denied.' ELSE NULL END
     WHERE public_id = $1 AND owner_id <> $2 AND ${pendingAppeal}`,
    [jobId, admin.id, approved ? "completed" : "failed", approved ? "approved" : "denied"],
  );
  if (!result.rowCount) throw new ApiError(409, "This appeal was already resolved or is unavailable.");
  return json({ ok: true });
}
