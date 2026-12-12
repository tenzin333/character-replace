import { createClient } from "@supabase/supabase-js";
import { Pool, type PoolClient } from "pg";
import { POLICY_VERSION } from "./policy";
export { POLICY_VERSION } from "./policy";

export const VIDEO_TYPES: Record<string, number> = { mp4: 25 * 1024 ** 2, mov: 25 * 1024 ** 2 };
export const IMAGE_TYPES: Record<string, number> = { jpg: 8 * 1024 ** 2, png: 8 * 1024 ** 2, webp: 8 * 1024 ** 2 };
export const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
export class ApiError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

export function env(name: string) {
  const value = process.env[name];
  if (!value) throw new Error(`Missing environment setting: ${name}`);
  return value;
}

let pool: Pool | undefined;
export function database() {
  return pool ??= new Pool({ connectionString: env("DATABASE_URL"), max: 5, connectionTimeoutMillis: 5000 });
}

export async function transaction<T>(fn: (db: PoolClient) => Promise<T>) {
  const db = await database().connect();
  try {
    await db.query("BEGIN");
    const result = await fn(db);
    await db.query("COMMIT");
    return result;
  } catch (error) {
    await db.query("ROLLBACK");
    throw error;
  } finally {
    db.release();
  }
}

function supabase(key: string) {
  return createClient(env("NEXT_PUBLIC_SUPABASE_URL"), key, {
    auth: { persistSession: false, autoRefreshToken: false },
  });
}

export function storage() {
  return supabase(env("SUPABASE_SERVICE_ROLE_KEY")).storage.from(process.env.NEXT_PUBLIC_SUPABASE_MEDIA_BUCKET || "character-media");
}

export async function account(request: Request, options?: { admin?: boolean; terms?: boolean }) {
  const token = request.headers.get("authorization")?.match(/^Bearer (\S+)$/i)?.[1];
  if (!token) throw new ApiError(401, "Sign in to continue.");
  const { data, error } = await supabase(env("NEXT_PUBLIC_SUPABASE_ANON_KEY")).auth.getUser(token);
  if (error || !data.user || data.user.is_anonymous) throw new ApiError(401, "Sign in to continue.");
  const db = database();
  const id = data.user.id;
  const selectAccount = "SELECT id, credits, is_admin, suspended, terms_version FROM beta_accounts WHERE id = $1";
  let { rows: [user] } = await db.query(selectAccount, [id]);
  if (!user && !options?.admin) {
    await db.query("INSERT INTO beta_accounts (id) VALUES ($1) ON CONFLICT (id) DO NOTHING", [id]);
    ({ rows: [user] } = await db.query(selectAccount, [id]));
  }
  if (!user || user.suspended || (options?.admin && !user.is_admin)) throw new ApiError(403, "This account does not have access.");
  if (options?.terms && user.terms_version !== POLICY_VERSION) throw new ApiError(403, "Accept the current beta terms first.");
  return user as { id: string; credits: number; is_admin: boolean; terms_version: string | null };
}

export function json(value: unknown, status = 200) {
  return Response.json(value, { status, headers: { "Cache-Control": "no-store" } });
}

export function endpoint(fn: (request: Request) => Promise<Response>) {
  return async (request: Request) => {
    try {
      return await fn(request);
    } catch (error) {
      if (error instanceof ApiError) return json({ error: error.message }, error.status);
      // Driver and upstream errors can contain input or infrastructure details.
      const diagnostic = error && typeof error === "object" && "code" in error
        ? String(error.code)
        : error instanceof Error ? error.name : "unknown";
      console.error("Request failed", new URL(request.url).pathname, diagnostic);
      return json({ error: "The service could not complete the request. Try again shortly." }, 500);
    }
  };
}

export async function boundedBody(request: Request, max: number) {
  if (!request.body || Number(request.headers.get("content-length")) > max) {
    throw new ApiError(413, "Request is too large or missing a body.");
  }
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let length = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      length += value.byteLength;
      if (length > max) {
        await reader.cancel();
        throw new ApiError(413, "Request is too large.");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  return Buffer.concat(chunks).toString("utf8");
}

export async function body(request: Request, max = 8192): Promise<Record<string, unknown>> {
  const raw = await boundedBody(request, max);
  try {
    const value: unknown = JSON.parse(raw);
    if (value && typeof value === "object" && !Array.isArray(value)) return value as Record<string, unknown>;
  } catch { /* invalid JSON */ }
  throw new ApiError(400, "Expected a JSON object.");
}

export function reference(value: unknown) {
  if (typeof value !== "string" || !UUID.test(value)) throw new ApiError(400, "Invalid reference ID.");
  return value.toLowerCase();
}

export async function signedRead(path: string, download = false, expiresIn = 60) {
  const { data, error } = await storage().createSignedUrl(
    path,
    expiresIn,
    download ? { download: "character-replacement.mp4" } : {},
  );
  if (error || !data) throw new ApiError(404, "This file is unavailable.");
  return data.signedUrl;
}
