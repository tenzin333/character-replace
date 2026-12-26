import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import test, { mock } from "node:test";

const libUrl = new URL("../lib/", import.meta.url);
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (context.parentURL?.startsWith(libUrl.href) && specifier.startsWith("./")) return nextResolve(`${specifier}.ts`, context);
    return nextResolve(specifier, context);
  },
});

const id = "11111111-1111-4111-8111-111111111111";
let queries, answer, accounts;
class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}
mock.module(new URL("server.ts", libUrl).href, {
  exports: {
    account: async (_request, options) => { accounts.push(options ?? {}); return { id: "owner" }; },
    ApiError,
    body: request => request.json(),
    database: () => ({ query: async (sql, values) => { queries.push({ sql, values }); return answer; } }),
    json: (data, status = 200) => Response.json(data, { status }),
    reference: value => value,
    signedRead: async (path, _download, seconds) => `signed:${path}:${seconds}`,
    storage: () => ({ createSignedUrls: async paths => ({ data: paths.map(path => ({ path, signedUrl: `signed:${path}`, error: null })) }) }),
  },
});
const { explore, setVisibility, watch } = await import("../lib/public-videos.ts");

const post = data => new Request("http://localhost/api", { method: "POST", body: JSON.stringify(data) });
const status = expected => error => error.status === expected;
test.beforeEach(() => { queries = []; accounts = []; answer = { rows: [], rowCount: 0 }; });

test("publishing needs an explicit choice and the owner's confirmation", async () => {
  await assert.rejects(setVisibility(post({ id })), status(400));
  await assert.rejects(setVisibility(post({ id, public: "true", confirm: true })), status(400));
  await assert.rejects(setVisibility(post({ id, public: true })), status(400));
  assert.equal(queries.length, 0);
});

test("publishing is limited to the owner's own finished, unflagged videos", async () => {
  await assert.rejects(setVisibility(post({ id, public: true, confirm: true })), status(409));
  assert.deepEqual(queries[0].values, [id, "owner"]);
  assert.match(queries[0].sql, /owner_id = \$2/);
  assert.match(queries[0].sql, /moderation_reason IS NULL OR appeal_decision IS NOT DISTINCT FROM 'approved'/);
  assert.equal(accounts[0].terms, true);
});

test("going private works without accepting new terms", async () => {
  answer = { rows: [], rowCount: 1 };
  assert.deepEqual(await (await setVisibility(post({ id, public: false }))).json(), { public: false });
  assert.notEqual(accounts[0].terms, true);
});

test("anyone can list and watch public videos, and learns nothing about the owner", async () => {
  answer = { rows: [{ id, published_at: new Date(0), result_path: "owner/job/result.mp4", owner_id: "owner", role: "secret" }] };
  const page = await (await explore(new Request("http://localhost/api/explore"))).json();
  assert.deepEqual(page, { videos: [{ id, poster: "signed:owner/job/thumb.jpg" }], next: null });
  assert.deepEqual(await (await watch(post({ id }))).json(), { url: "signed:owner/job/result.mp4:300" });
  assert.equal(accounts.length, 0);
});

test("private or removed videos cannot be watched, and a bad page is refused", async () => {
  await assert.rejects(watch(post({ id })), status(404));
  await assert.rejects(explore(new Request("http://localhost/api/explore?before=nonsense")), status(400));
});
