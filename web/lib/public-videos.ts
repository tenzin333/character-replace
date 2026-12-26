import { account, ApiError, body, database, json, reference, signedRead, storage } from "./server";

const PAGE_SIZE = 24;
// Short, so a video made private or taken down stops playing within minutes.
const LINK_SECONDS = 300;

// What may be public at all. A scan hit stays private unless a moderator approved the appeal;
// admins' own flagged videos skip the hold, so the marker is checked here and not only the status.
const PUBLISHABLE = `status = 'completed' AND result_path IS NOT NULL AND revoked_at IS NULL AND media_deleted_at IS NULL
  AND (moderation_reason IS NULL OR appeal_decision IS NOT DISTINCT FROM 'approved')`;
// Checked again on every read, so a takedown, deletion or suspension hides the video at once.
const VISIBLE = `published_at IS NOT NULL AND ${PUBLISHABLE}
  AND EXISTS (SELECT 1 FROM beta_accounts WHERE beta_accounts.id = character_jobs.owner_id AND NOT suspended)`;

export async function setVisibility(request: Request) {
  const data = await body(request);
  const id = reference(data.id);
  if (typeof data.public !== "boolean") throw new ApiError(400, "Choose public or private.");
  if (!data.public) {
    // Going private never waits on new terms.
    const user = await account(request);
    const { rowCount } = await database().query(
      "UPDATE character_jobs SET published_at = NULL WHERE public_id = $1 AND owner_id = $2", [id, user.id],
    );
    if (!rowCount) throw new ApiError(404, "This creation is unavailable.");
    return json({ public: false });
  }
  const user = await account(request, { terms: true });
  if (data.confirm !== true) throw new ApiError(400, "Confirm you may publish this video.");
  // Whole milliseconds, because the page cursor travels as JSON.
  const { rowCount } = await database().query(
    `UPDATE character_jobs SET published_at = COALESCE(published_at, date_trunc('milliseconds', now()))
     WHERE public_id = $1 AND owner_id = $2 AND ${PUBLISHABLE}`, [id, user.id],
  );
  if (!rowCount) throw new ApiError(409, "This video can't be made public.");
  return json({ public: true });
}

/** Public videos, newest first. No sign-in, and nothing about the owner, prompt or source files. */
export async function explore(request: Request) {
  const before = new URL(request.url).searchParams.get("before");
  const cursor = before === null ? null : new Date(before);
  if (cursor && Number.isNaN(cursor.getTime())) throw new ApiError(400, "Invalid page.");
  const { rows } = await database().query<{ id: string; published_at: Date; result_path: string }>(
    `SELECT public_id AS id, published_at, result_path FROM character_jobs
     WHERE ${VISIBLE} AND ($1::timestamptz IS NULL OR published_at < $1)
     ORDER BY published_at DESC LIMIT $2`, [cursor, PAGE_SIZE + 1],
  );
  const page = rows.slice(0, PAGE_SIZE);
  const posters = new Map<string, string>();
  if (page.length) {
    const { data } = await storage().createSignedUrls(page.map(row => thumbnail(row.result_path)), LINK_SECONDS);
    for (const item of data ?? []) if (item.path && item.signedUrl && !item.error) posters.set(item.path, item.signedUrl);
  }
  return json({
    videos: page.map(row => ({ id: row.id, poster: posters.get(thumbnail(row.result_path)) ?? null })),
    next: rows.length > PAGE_SIZE ? page[page.length - 1].published_at : null,
  });
}

export async function watch(request: Request) {
  const { id } = await body(request);
  const { rows: [row] } = await database().query<{ result_path: string }>(
    `SELECT result_path FROM character_jobs WHERE public_id = $1 AND ${VISIBLE}`, [reference(id)],
  );
  if (!row) throw new ApiError(404, "This video is private or no longer available.");
  return json({ url: await signedRead(row.result_path, false, LINK_SECONDS) });
}

// Renders from before thumbnails were saved have none.
function thumbnail(resultPath: string) {
  return resultPath.replace(/result\.mp4$/, "thumb.jpg");
}
