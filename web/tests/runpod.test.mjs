import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { mock, test } from "node:test";

const libUrl = new URL("../lib/", import.meta.url);
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (context.parentURL?.startsWith(libUrl.href) && specifier.startsWith("./")) {
      return nextResolve(`${specifier}.ts`, context);
    }
    return nextResolve(specifier, context);
  },
});

const ownerId = "11111111-1111-4111-8111-111111111111";
const publicId = "22222222-2222-4222-8222-222222222222";
const secondId = "33333333-3333-4333-8333-333333333333";
const prefix = `${ownerId}/${publicId}`;
const credentials = { RUNPOD_ENDPOINT_ID: "test-endpoint", RUNPOD_API_KEY: "test-api-key", APP_ORIGIN: "https://studio.example" };
const version = "test-terms";
let jobs;
let queries;
let credits;
let heldReview;
let readFile;
const adminId = "44444444-4444-4444-8444-444444444444";
const settledRender = sql => sql.includes("moderation_reason = $7");

async function query(sql, values) {
  queries.push({ sql, values });
  if (sql.includes("SET appeal_text =") || sql.includes("appeal_reviewer =")) {
    const job = jobs.get(values[0]);
    const submitting = sql.includes("SET appeal_text =");
    assert.match(sql, submitting ? /owner_id = \$2/ : /owner_id <> \$2/);
    if (!job || job.status !== "output_review") return { rowCount: 0 };
    if (submitting) {
      if (job.owner_id !== values[1] || job.appealed_at) return { rowCount: 0 };
      job.appealed_at = new Date();
    } else {
      if (job.owner_id === values[1] || !job.appealed_at) return { rowCount: 0 };
      job.status = values[2];
    }
    return { rowCount: 1 };
  }
  if (sql.includes("SELECT result_path FROM character_jobs") && sql.includes("owner_id = $2")) {
    assert.match(sql, /status = 'completed'/);
    const job = jobs.get(values[0]);
    return { rows: job?.owner_id === values[1] && job.status === "completed" ? [{ result_path: job.result_path }] : [] };
  }
  if (sql.includes("AS legacy_review")) return { rows: [{ legacy_review: heldReview }] };
  if (sql.includes("FROM upload_intents")) {
    const folder = `${ownerId}/${values[0]}`;
    return { rows: [{ video_path: `${folder}/source.mp4`, image_path: `${folder}/reference.jpg` }] };
  }
  if (sql.startsWith("SELECT") && sql.includes("FROM beta_accounts")) return { rows: [{ credits, suspended: false, terms_version: version }] };
  if (sql.includes("SELECT 1 FROM character_jobs")) return { rowCount: Number(jobs.has(values[0])) };
  if (sql.includes("Closed when a new render")) {
    const rowCount = Number(heldReview);
    const released = rowCount * 2;
    credits += released;
    heldReview = false;
    return { rowCount, rows: rowCount ? [{ credit_cost: 2 }] : [] };
  }
  if (sql.includes("INSERT INTO character_jobs")) {
    assert.match(sql, /'submitting'/);
    assert.equal(heldReview, false, "The old review row must be closed before claiming the new job.");
    jobs.set(values[9], { public_id: values[9], owner_id: values[8], provider_id: values[10], start_seconds: values[5], status: "submitting", updated_at: new Date() });
    return { rows: [{ id: 100 + jobs.size }] };
  }
  if (sql.includes("UPDATE beta_accounts SET credits = credits - $2")) credits -= values[1];
  if (sql.includes("SET status = 'pending'")) {
    const job = jobs.get(values[0]);
    job.provider_id = values[1];
    job.status = "pending";
  }
  if (sql.includes("SET status = $2") && values[1] === "in_progress") jobs.get(values[0]).status = "in_progress";
  if (settledRender(sql)) {
    assert.match(sql, /owner.id = job.owner_id AND owner.is_admin AND NOT owner.suspended/);
    const job = jobs.get(values[0]);
    job.status = values[1] === "output_review" && job.owner_id === adminId ? "completed" : values[1];
  }
  if (sql.includes("SELECT public_id, owner_id, provider_id")) {
    if (sql.includes("WHERE owner_id")) return { rows: [...jobs.values()].filter(job => job.owner_id === values[0]) };
    const job = jobs.get(values[0]);
    return { rows: job ? [job] : [] };
  }
  return { rowCount: 1 };
}

class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}
mock.module(new URL("server.ts", libUrl).href, {
  exports: {
    account: async (request, options) => {
      const actor = request.headers.get("x-test-user") || ownerId;
      if (options?.admin && actor !== adminId) throw new ApiError(403, "Admin access required.");
      return { id: actor, is_admin: actor === adminId };
    },
    ApiError,
    body: request => request.json(),
    database: () => ({ query }),
    env: name => process.env[name],
    IMAGE_TYPES: { jpg: 100 },
    json: (data, status = 200) => Response.json(data, { status }),
    POLICY_VERSION: version,
    reference: value => value,
    signedRead: path => readFile(path),
    storage: () => ({
      info: async () => ({ data: { size: 4 } }),
      createSignedUploadUrl: async path => ({ data: { path, token: "test-upload" } }),
    }),
    transaction: work => work({ query }),
    VIDEO_TYPES: { mp4: 100 },
  },
});
const { download, playback, prepareUpload, reviewJob, submitJob } = await import("../lib/jobs.ts");
const { runpodWebhook, syncAccountRenders } = await import("../lib/runpod-jobs.ts");
const { renderOutcome } = await import("../lib/runpod.ts");
const { lostPersonSeconds } = await import("../lib/job-limits.ts");
const { reviewAppeal, submitAppeal } = await import("../lib/moderation.ts");
const { containsNsfwPromptTerms } = await import("../lib/nsfw-prompt.ts");

function startTest(t) {
  jobs = new Map();
  queries = [];
  credits = 4;
  heldReview = false;
  readFile = () => { throw new Error("Unexpected signed read"); };
  for (const [name, value] of Object.entries(credentials)) {
    const previous = process.env[name];
    process.env[name] = value;
    t.after(() => {
      if (previous === undefined) delete process.env[name];
      else process.env[name] = previous;
    });
  }
}

function submitRequest(id = publicId, options = {}) {
  return new Request("https://studio.example/api/jobs", {
    method: "POST",
    body: JSON.stringify({
      id, role: "A traveler", resolution: "768p", durationSeconds: 6, consent: true,
      ...options,
    }),
  });
}

test("submits a new job directly and does not resubmit a duplicate request", async t => {
  startTest(t);
  const fetch = t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "https://api.runpod.ai/v2/test-endpoint/run");
    assert.equal(options.method, "POST");
    assert.equal(options.headers.Authorization, "Bearer test-api-key");
    const payload = JSON.parse(options.body);
    assert.deepEqual(payload.input, {
      video_path: `${prefix}/source.mp4`, image_path: `${prefix}/reference.jpg`,
      role: "A traveler", resolution: "768p", duration_seconds: 6, start_seconds: 0,
      seed: queries.find(q => q.sql.includes("INSERT INTO character_jobs")).values[7],
    });
    assert.equal(new URL(payload.webhook).searchParams.get("job"), publicId);
    return Response.json({ id: "render-123", status: "IN_QUEUE" });
  });
  const response = await submitJob(submitRequest());
  assert.equal(response.status, 202);
  assert.deepEqual(await response.json(), { id: publicId, status: "pending" });
  assert.deepEqual(queries.find(q => q.sql.includes("SET status = 'pending'")).values,
    [publicId, "runpod:test-endpoint:render-123", "runpod:test-endpoint:"]);
  assert.equal(queries.filter(q => q.sql.includes("INSERT INTO credit_events")).length, 1);
  assert.equal(queries.find(q => q.sql.includes("INSERT INTO credit_events")).values[2], -2);
  assert.equal(credits, 2);
  assert.equal((await submitJob(submitRequest())).status, 202);
  assert.equal(fetch.mock.callCount(), 1);
});

test("moves a queued Runpod job to generating only when a worker starts it", async t => {
  startTest(t);
  let checks = 0;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    if (options.method === "POST") return Response.json({ id: "render-123", status: "IN_QUEUE" });
    checks += 1;
    return Response.json({ status: "IN_PROGRESS" });
  });
  await submitJob(submitRequest());
  assert.equal(jobs.get(publicId).status, "pending");

  assert.equal(await syncAccountRenders(ownerId), true);
  assert.equal(jobs.get(publicId).status, "in_progress");
  assert.equal(checks, 1);
  const transition = queries.find(q => q.sql.includes("started_at = CASE"));
  assert.deepEqual(transition.values, [publicId, "in_progress", "runpod:test-endpoint:render-123"]);
});

test("rejects an unsupported output resolution before dispatch", async t => {
  startTest(t);
  const fetch = t.mock.method(globalThis, "fetch", async () => {
    throw new Error("Unexpected provider request");
  });
  const request = new Request("https://studio.example/api/jobs", {
    method: "POST",
    body: JSON.stringify({ id: publicId, role: "A traveler", resolution: "4k", durationSeconds: 6, consent: true }),
  });
  await assert.rejects(submitJob(request), { status: 400 });
  assert.equal(fetch.mock.callCount(), 0);
  assert.equal(queries.some(query => query.sql.includes("INSERT INTO character_jobs")), false);
});

test("requires a target role before dispatching analysis", async t => {
  startTest(t);
  const fetch = t.mock.method(globalThis, "fetch", async () => {
    throw new Error("Unexpected provider request");
  });
  await assert.rejects(submitJob(submitRequest(publicId, { role: "   " })), {
    status: 400,
    message: "Describe who should be replaced.",
  });
  assert.equal(fetch.mock.callCount(), 0);
  assert.equal(queries.some(query => query.sql.includes("INSERT INTO character_jobs")), false);
});

test("charges partial duration blocks and resolution multipliers", async t => {
  startTest(t);
  credits = 12;
  t.mock.method(globalThis, "fetch", async () => Response.json({ id: "render-123", status: "IN_QUEUE" }));
  const response = await submitJob(submitRequest(publicId, { resolution: "1080p", durationSeconds: 10 }));
  assert.equal(response.status, 202);
  assert.equal(credits, 6);
  assert.equal(queries.find(q => q.sql.includes("INSERT INTO character_jobs")).values[6], 6);
  assert.equal(queries.find(q => q.sql.includes("INSERT INTO credit_events")).values[2], -6);
});

test("renders the picked part from point A and reserves all its credits", async t => {
  startTest(t);
  credits = 15;
  const fetch = t.mock.method(globalThis, "fetch", async (url, options) => {
    const { input } = JSON.parse(options.body);
    assert.equal(input.start_seconds, 120);
    assert.equal(input.duration_seconds, 30);
    return Response.json({ id: "render-long", status: "IN_QUEUE" });
  });
  const response = await submitJob(submitRequest(publicId, {
    resolution: "1080p",
    durationSeconds: 30,
    startSeconds: 120,
  }));
  assert.equal(response.status, 202);
  assert.equal(credits, 0);
  const insert = queries.find(q => q.sql.includes("INSERT INTO character_jobs"));
  assert.deepEqual(insert.values.slice(4, 7), [30, 120, 15]);
  assert.equal(fetch.mock.callCount(), 1);
});

test("a part longer than 30 seconds or past five minutes is refused before any charge", async t => {
  startTest(t);
  const fetch = t.mock.method(globalThis, "fetch", async () => {
    throw new Error("Unexpected provider request");
  });
  for (const part of [{ durationSeconds: 31 }, { durationSeconds: 300 }, { startSeconds: 280, durationSeconds: 30 },
    { startSeconds: -1 }, { startSeconds: 1.5 }, { startSeconds: "10" }]) {
    await assert.rejects(submitJob(submitRequest(publicId, part)), { status: 400 });
  }
  assert.equal(fetch.mock.callCount(), 0);
  assert.equal(queries.some(q => q.sql.includes("INSERT INTO character_jobs")), false);
});

test("rejects a charge that exceeds the available balance", async t => {
  startTest(t);
  credits = 5;
  const fetch = t.mock.method(globalThis, "fetch", async () => {
    throw new Error("Unexpected provider request");
  });
  await assert.rejects(
    submitJob(submitRequest(publicId, { resolution: "1080p", durationSeconds: 10 })),
    { status: 402 },
  );
  assert.equal(fetch.mock.callCount(), 0);
  assert.equal(queries.some(q => q.sql.includes("INSERT INTO character_jobs")), false);
});

test("a signed completion callback reconciles an uncertain submission without a second render", async t => {
  startTest(t);
  let callback;
  const fetch = t.mock.method(globalThis, "fetch", async (url, options) => {
    if (options.method === "POST") {
      callback = new URL(JSON.parse(options.body).webhook);
      return new Response(null, { status: 504 });
    }
    assert.equal(url, "https://api.runpod.ai/v2/test-endpoint/status/render-123");
    return Response.json({ status: "COMPLETED", output: { result_path: `${prefix}/result.mp4`, moderation: "cleared" } });
  });
  const response = await submitJob(submitRequest());
  assert.deepEqual(await response.json(), { id: publicId, status: "submitting" });
  const forged = new URL(callback);
  forged.searchParams.set("sig", "0".repeat(64));
  const body = JSON.stringify({ id: "render-123", output: { result_path: "untrusted" } });
  await assert.rejects(runpodWebhook(new Request(forged, { method: "POST", body })), { status: 403 });
  assert.equal(fetch.mock.callCount(), 1);
  assert.equal((await runpodWebhook(new Request(callback, { method: "POST", body }))).status, 200);
  assert.deepEqual(queries.find(q => settledRender(q.sql)).values,
    [publicId, "completed", "runpod:test-endpoint:render-123", `${prefix}/result.mp4`, null, "runpod:test-endpoint:", null]);
  assert.equal(fetch.mock.callCount(), 2);
});

test("an explicit Runpod rejection marks the job failed so the credit trigger can refund it", async t => {
  startTest(t);
  t.mock.method(globalThis, "fetch", async () => new Response(null, { status: 401 }));
  assert.deepEqual(await (await submitJob(submitRequest())).json(), { id: publicId, status: "failed" });
  assert.deepEqual(queries.find(q => q.sql.includes("SET status = 'failed', error = $3")).values,
    [publicId, "runpod:test-endpoint:", "The render service rejected this request."]);
});

test("a paused Runpod endpoint fails the submission instead of leaving it in Starting", async t => {
  startTest(t);
  t.mock.method(globalThis, "fetch", async () => Response.json({ detail: "Endpoint is paused (max_workers=0)." }, { status: 409 }));
  assert.deepEqual(await (await submitJob(submitRequest())).json(), { id: publicId, status: "failed" });
  assert.deepEqual(queries.find(q => q.sql.includes("SET status = 'failed', error = $3")).values,
    [publicId, "runpod:test-endpoint:", "The render service rejected this request."]);
});

test("a missing API key stops submission before a credit is reserved", async t => {
  startTest(t);
  delete process.env.RUNPOD_API_KEY;
  const fetch = t.mock.method(globalThis, "fetch", async () => { throw new Error("Unexpected provider request"); });
  await assert.rejects(submitJob(submitRequest()), { status: 503 });
  assert.equal(queries.some(q => q.sql.includes("INSERT INTO character_jobs")), false);
  assert.equal(fetch.mock.callCount(), 0);
});

test("a completed provider job can only publish its own result path", () => {
  assert.equal(renderOutcome({ status: "IN_QUEUE" }, "expected"), null);
  assert.deepEqual(renderOutcome({ status: "COMPLETED", output: { result_path: "different" } }, "expected"),
    { status: "failed", error: "The renderer returned no usable output." });
});

test("only the owner may appeal once and only an admin can release the video", async t => {
  startTest(t);
  jobs.set(publicId, { owner_id: ownerId, status: "output_review" });
  const request = (actor, data) => new Request("https://studio.example/api/appeal", {
    method: "POST", headers: { "x-test-user": actor }, body: JSON.stringify({ id: publicId, ...data }),
  });
  const submit = actor => submitAppeal(request(actor, { reason: "The person is wearing a costume." }));
  const approve = actor => reviewAppeal(request(actor, { action: "approve" }));
  await assert.rejects(download(request(ownerId, {})), { status: 404 });
  await assert.rejects(playback(request(ownerId, {})), { status: 404 });
  await assert.rejects(submit(secondId), { status: 409 });
  await assert.rejects(approve(adminId), { status: 409 });
  assert.equal((await submit(ownerId)).status, 202);
  await assert.rejects(submit(ownerId), { status: 409 });
  await assert.rejects(approve(ownerId), { status: 403 });
  assert.equal((await approve(adminId)).status, 200);
  assert.equal(jobs.get(publicId).status, "completed");
  await assert.rejects(approve(adminId), { status: 409 });
});

test("playback returns the saved thumbnail, or none for older renders", async t => {
  startTest(t);
  jobs.set(publicId, { public_id: publicId, owner_id: ownerId, status: "completed", result_path: `${prefix}/result.mp4` });
  const play = async () => (await playback(new Request("https://studio.example/api/playback", { method: "POST", body: JSON.stringify({ id: publicId }) }))).json();
  readFile = async path => `signed:${path}`;
  assert.deepEqual(await play(), { url: `signed:${prefix}/result.mp4`, poster: `signed:${prefix}/thumb.jpg` });
  readFile = async path => { if (path.endsWith("thumb.jpg")) throw new ApiError(404, "missing"); return `signed:${path}`; };
  assert.deepEqual(await play(), { url: `signed:${prefix}/result.mp4`, poster: null });
});

test("a generated video needs an explicit clearance to become downloadable", () => {
  for (const [moderation, reason] of [["nsfw", "nsfw"], ["scan_unavailable", "scan_unavailable"], [undefined, "scan_unavailable"]]) {
    assert.deepEqual(renderOutcome({ status: "COMPLETED", output: { result_path: "expected", moderation } }, "expected"),
      { status: "output_review", resultPath: "expected", reason });
  }
});

test("a profanity warning precedes reservation and can be acknowledged", async t => {
  startTest(t);
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({ id: "render-profane" }));
  await assert.rejects(submitJob(submitRequest(publicId, { role: "the fucking traveler" })), {
    status: 400, message: /profanity/,
  });
  assert.equal(credits, 4);
  assert.equal(fetch.mock.callCount(), 0);
  const result = await submitJob(submitRequest(publicId, { role: "the fucking traveler", acknowledgeProfanity: true }));
  assert.equal(result.status, 202);
  assert.equal(fetch.mock.callCount(), 1);
});

test("NSFW prompt terms are matched as words and normalized", () => {
  assert.equal(containsNsfwPromptTerms("the ＮＡＫＥＤ dancer"), true);
  assert.equal(containsNsfwPromptTerms("the source is sexually explicit"), true);
  assert.equal(containsNsfwPromptTerms("the person holding the Janude sign"), false);
});

test("a nudity warning needs its own acknowledgment before dispatch", async t => {
  startTest(t);
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({ id: "render-nudity-warning" }));
  const role = "the naked traveler";
  await assert.rejects(submitJob(submitRequest(publicId, { role, acknowledgeProfanity: true })), {
    status: 400, message: /nudity/,
  });
  assert.equal(credits, 4);
  assert.equal(fetch.mock.callCount(), 0);
  assert.equal((await submitJob(submitRequest(publicId, { role, acknowledgeNsfwPrompt: true }))).status, 202);
  assert.equal(fetch.mock.callCount(), 1);
});

test("the new character's look is checked, stored and sent to the renderer", async t => {
  startTest(t);
  const inputs = [];
  t.mock.method(globalThis, "fetch", async (_url, options) => {
    inputs.push(JSON.parse(options.body).input);
    return Response.json({ id: "render-look" });
  });
  await assert.rejects(submitJob(submitRequest(publicId, { look: "a fucking hat" })), { status: 400, message: /profanity/ });
  await assert.rejects(submitJob(submitRequest(publicId, { look: "naked" })), { status: 400, message: /nudity/ });
  await assert.rejects(submitJob(submitRequest(publicId, { look: "x".repeat(301) })), { status: 400, message: /300/ });
  assert.equal(credits, 4);
  assert.equal((await submitJob(submitRequest(publicId, { look: " red jacket " }))).status, 202);
  assert.equal(inputs[0].look, "red jacket");
  const insert = queries.find(q => q.sql.includes("INSERT INTO character_jobs"));
  assert.match(insert.sql, /character_look\)/);
  assert.equal(insert.values[12], "red jacket");
});

test("prompt exemption follows the authenticated admin role", async t => {
  startTest(t);
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({ id: "render-admin" }));
  const role = "the fucking naked traveler";
  await assert.rejects(submitJob(submitRequest(publicId, { role, is_admin: true })), { status: 400 });
  assert.equal(fetch.mock.callCount(), 0);
  const adminRequest = new Request(submitRequest(publicId, { role }), {
    headers: { "x-test-user": adminId },
  });
  assert.equal((await submitJob(adminRequest)).status, 202);
  assert.equal(fetch.mock.callCount(), 1);
});

test("flagged outputs are released for the render's admin owner only", async t => {
  startTest(t);
  for (const [id, owner, provider] of [[publicId, ownerId, "regular"], [secondId, adminId, "admin"]]) {
    jobs.set(id, { public_id: id, owner_id: owner, provider_id: `runpod:test-endpoint:${provider}`, status: "in_progress", updated_at: new Date() });
  }
  t.mock.method(globalThis, "fetch", async url => {
    const [id, owner] = url.endsWith("/admin") ? [secondId, adminId] : [publicId, ownerId];
    return Response.json({ status: "COMPLETED", output: { result_path: `${owner}/${id}/result.mp4`, moderation: "nsfw" } });
  });
  assert.equal(await syncAccountRenders(ownerId), true);
  assert.equal(await syncAccountRenders(adminId), true);
  assert.equal(jobs.get(publicId).status, "output_review");
  assert.equal(jobs.get(secondId).status, "completed");
});

test("an unconfirmed target is a failed render eligible for a refund", () => {
  assert.deepEqual(renderOutcome({
    status: "COMPLETED", output: { failure_code: "target_unconfirmed", reason: "multiple_matches" },
  }, "expected"), {
    status: "failed",
    error: "Multiple people matched your description at the same time. Select the person from the video thumbnails or narrow the clip. Your credits were returned.",
  });
  assert.deepEqual(renderOutcome({
    status: "COMPLETED", output: { failure_code: "target_unconfirmed" },
  }, "expected"), {
    status: "failed",
    error: "We could not confirm who to replace. Try a more specific description or a shorter clip. Your credits were returned.",
  });
});

test("a lost person is a refunded job that says when to add a box", () => {
  const outcome = ask_seconds => renderOutcome({ status: "COMPLETED", output: { failure_code: "target_lost", ask_seconds } }, "expected");
  const { status, error } = outcome([18.88, 21]);
  assert.equal(status, "failed");
  assert.match(error, /at 18\.9 s, 21\.0 s\. .*credits were returned/);
  assert.deepEqual(lostPersonSeconds(error), [18.9, 21]);
  for (const broken of [undefined, [], ["x"], [-1], [999]]) assert.match(outcome(broken).error, /could not confirm/);
  assert.deepEqual(lostPersonSeconds("Broke at 3.0 s"), []);
  assert.deepEqual(lostPersonSeconds(null), []);
});

test("the worker may ask about one picked person until the owner says to go on", async t => {
  startTest(t);
  const inputs = [];
  t.mock.method(globalThis, "fetch", async (_url, options) => {
    inputs.push(JSON.parse(options.body).input);
    return Response.json({ id: "render-ask" });
  });
  const one = [[1, 0.1, 0.1, 0.2, 0.6]], other = [[1, 0.6, 0.1, 0.2, 0.6]];
  const cases = [[[one], true, true], [[one], false, undefined], [[one, other], true, undefined], [undefined, true, undefined]];
  for (const [targets, askWhenUnsure, expected] of cases) {
    jobs.clear(); credits = 4;
    assert.equal((await submitJob(submitRequest(publicId, { targets, askWhenUnsure }))).status, 202);
    assert.equal(inputs.at(-1).ask_when_unsure, expected);
  }
});

test("a held review can fund a new upload and is closed before the only Runpod submission", async t => {
  startTest(t);
  credits = 0;
  heldReview = true;
  const upload = await prepareUpload(new Request("https://studio.example/api/prepare-upload", {
    method: "POST",
    body: JSON.stringify({ video: "mp4", image: "jpg" }),
  }));
  assert.equal(upload.status, 200);
  assert.equal(heldReview, true, "Preparing files must not close the old job.");
  assert.deepEqual(queries.find(q => q.sql.includes("AS legacy_review")).values,
    [ownerId, ["input_review", "output_review"]]);
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({ id: "new-render", status: "IN_QUEUE" }));
  assert.deepEqual(await (await submitJob(submitRequest())).json(), { id: publicId, status: "pending" });
  assert.deepEqual(queries.find(q => q.sql.includes("Closed when a new render")).values,
    [ownerId, ["input_review", "output_review"]]);
  assert.equal(fetch.mock.callCount(), 1);
});

test("a second render can start with a credit even while the first is still running", async t => {
  startTest(t);
  credits = 4;
  let submissions = 0;
  const fetch = t.mock.method(globalThis, "fetch", async (url, options) => {
    if (options.method === "POST") {
      return Response.json({ id: `render-${++submissions}`, status: "IN_QUEUE" });
    }
    if (url.endsWith("/render-1")) return new Response(null, { status: 503 });
    assert.ok(url.endsWith("/render-2"));
    return Response.json({ status: "COMPLETED", output: { result_path: `${ownerId}/${secondId}/result.mp4` } });
  });
  assert.equal((await submitJob(submitRequest())).status, 202);
  const upload = await prepareUpload(new Request("https://studio.example/api/prepare-upload", {
    method: "POST", body: JSON.stringify({ video: "mp4", image: "jpg" }),
  }));
  assert.equal(upload.status, 200);
  assert.equal((await submitJob(submitRequest(secondId))).status, 202);
  assert.equal(credits, 0);
  await assert.rejects(submitJob(submitRequest("44444444-4444-4444-8444-444444444444")), { status: 402 });
  assert.equal(submissions, 2);
  assert.equal(queries.filter(q => q.sql.includes("INSERT INTO credit_events")).length, 2);
  assert.equal(await syncAccountRenders(ownerId), true);
  assert.equal(fetch.mock.callCount(), 4);
  assert.deepEqual(queries.filter(q => settledRender(q.sql)).map(q => q.values[0]), [secondId]);
});

test("the old approval action cannot dispatch", async t => {
  startTest(t);
  const fetch = t.mock.method(globalThis, "fetch", async () => { throw new Error("Unexpected provider request"); });
  await assert.rejects(reviewJob(new Request("https://studio.example/api/review", {
    method: "POST",
    headers: { "x-test-user": adminId },
    body: JSON.stringify({ id: publicId, action: "approve", status: "input_review" }),
  })), { status: 400 });
  assert.equal(queries.some(q => q.sql.includes("Closed when a new render")), false);
  assert.equal(fetch.mock.callCount(), 0);
});

const { groupSightings, onlyPersonSeen, parseTargets, targetHints } = await import("../lib/people-groups.ts");
const left = [0.1, 0.16, 0.2, 0.78];
const right = [0.6, 0.16, 0.2, 0.78];

test("picked people are stored with the job and sent to the renderer", async t => {
  startTest(t);
  const targets = [[[0.5, ...left], [2, ...left]], [[4, ...right]]];
  const fetch = t.mock.method(globalThis, "fetch", async (url, options) => {
    const { input } = JSON.parse(options.body);
    assert.deepEqual(input.targets, targets);
    assert.equal(input.role, "the selected person", "A description is optional once people are picked.");
    assert.equal("phase" in input, false);
    assert.equal("only_person" in input, false, "Two picked people always need the analysis.");
    return Response.json({ id: "render-123", status: "IN_QUEUE" });
  });
  const response = await submitJob(submitRequest(publicId, { role: "", targets, onlyPerson: true }));
  assert.equal(response.status, 202);
  const insert = queries.find(q => q.sql.includes("INSERT INTO character_jobs"));
  assert.deepEqual(JSON.parse(insert.values[11]), targets);
  assert.equal(fetch.mock.callCount(), 1);
});

test("a sole picked person lets the worker skip its people analysis", async t => {
  startTest(t);
  const inputs = [];
  t.mock.method(globalThis, "fetch", async (url, options) => {
    inputs.push(JSON.parse(options.body).input);
    return Response.json({ id: "render-123", status: "IN_QUEUE" });
  });
  await submitJob(submitRequest(publicId, { targets: [[[0.5, ...left]]], onlyPerson: true }));
  assert.equal(inputs[0].only_person, true);
  await submitJob(submitRequest("33333333-3333-4333-8333-333333333333", { targets: [[[0.5, ...left]]], onlyPerson: "yes" }));
  assert.equal("only_person" in (inputs[1] ?? {}), false);
});

test("only a lone listed person with no other sighting in the rendered part counts as alone", () => {
  assert.equal(onlyPersonSeen(1, [], 6), true);
  assert.equal(onlyPersonSeen(1, [7.5], 6), true, "Someone seen after the rendered part does not matter.");
  assert.equal(onlyPersonSeen(1, [3], 6), false, "A brief or small sighting keeps the analysis.");
  assert.equal(onlyPersonSeen(2, [], 6), false);
  assert.equal(onlyPersonSeen(0, [], 6), false);
});

test("malformed picks are rejected before credits are reserved", async t => {
  startTest(t);
  const fetch = t.mock.method(globalThis, "fetch", async () => { throw new Error("Unexpected provider request"); });
  for (const targets of [[], [[]], [[[7, ...left]]], [[[1, 0.9, 0, 0.5, 0.5]]], [[[1, 0, 0, 0, 0.5]]], [[["1", ...left]]], "left"]) {
    await assert.rejects(submitJob(submitRequest(publicId, { targets })), { status: 400 }, JSON.stringify(targets));
  }
  await assert.rejects(submitJob(submitRequest(publicId, { role: "" })), { status: 400 });
  assert.equal(credits, 4);
  assert.equal(fetch.mock.callCount(), 0);
});

const look = (...values) => values;
function sighting(sample, box, embedding) {
  return { sample, t: sample * 0.5, box, embedding };
}

test("the browser scan follows people within a shot and finds them again after a cut", () => {
  const red = look(1, 0, 0);
  const blue = look(0, 1, 0);
  const people = groupSightings([
    [sighting(0, [0.1, 0.1, 0.2, 0.7], red), sighting(0, [0.6, 0.1, 0.2, 0.7], blue)],
    // Moving a little: matched by overlap even though the look drifts.
    [sighting(1, [0.12, 0.1, 0.2, 0.7], look(0.6, 0.4, 0.7)), sighting(1, [0.58, 0.1, 0.2, 0.7], blue)],
    // A cut: positions swap, looks decide.
    [sighting(2, [0.6, 0.2, 0.2, 0.6], red), sighting(2, [0.1, 0.2, 0.2, 0.6], blue)],
    // A brief, small stranger is dropped.
    [sighting(3, [0.45, 0.45, 0.05, 0.1], look(0, 0, 1))],
  ]);
  assert.equal(people.length, 2);
  assert.deepEqual(people.map(person => person.sightings.map(({ box }) => box[0])), [[0.1, 0.12, 0.6], [0.6, 0.58, 0.1]]);
});

test("hints cover every sighting in the rendered part, are capped, and pass the server check", () => {
  const person = { id: 0, sightings: Array.from({ length: 200 }, (_, index) => sighting(index, [0.1, 0.1, 0.2, 0.7], [1])) };
  // Sightings every 0.5 s: 13 of them fall within 6 s, and all are sent.
  const hints = targetHints(person, 6);
  assert.equal(hints.length, 13);
  assert.ok(hints.every(([t]) => t <= 6));
  assert.deepEqual(parseTargets([hints], 6), [hints]);
  assert.equal(parseTargets([hints], 5), null);
  assert.equal(parseTargets(Array(11).fill(hints), 6), null);
  const capped = targetHints(person, 100);
  assert.equal(capped.length, 90);
  assert.equal(parseTargets([[...capped, capped[0]]], 100), null);
});

test("the browser scan keeps one person who is lost behind someone, but never joins two people seen together", () => {
  const runner = look(1, 0.2, 0);
  const teammate = look(0.9, 0.3, 0.1);
  const people = groupSightings([
    [sighting(0, [0.3, 0.2, 0.2, 0.6], runner)],
    [sighting(1, [0.35, 0.2, 0.2, 0.6], runner)],
    // A teammate runs in and hides the runner for a moment.
    [sighting(2, [0.4, 0.1, 0.3, 0.8], look(0, 1, 0))],
    // The runner, on the ground now: a new box with a drifted look, near where they were.
    [sighting(3, [0.3, 0.6, 0.4, 0.3], look(0.7, 0.5, 0.3)), sighting(3, [0.4, 0.1, 0.3, 0.8], look(0, 1, 0))],
    [sighting(4, [0.3, 0.6, 0.4, 0.3], look(0.7, 0.5, 0.3)), sighting(4, [0.75, 0.1, 0.2, 0.7], teammate)],
    [sighting(5, [0.75, 0.1, 0.2, 0.7], teammate)],
  ]);
  const runnerTile = people.find(person => person.sightings[0].sample === 0);
  assert.deepEqual(runnerTile.sightings.map(({ sample }) => sample), [0, 1, 3, 4]);
  // The teammate who stood in front of the runner was on screen with them and stays apart.
  assert.ok(people.every(person => person === runnerTile || !person.sightings.some(({ sample }) => sample < 2)));
});
