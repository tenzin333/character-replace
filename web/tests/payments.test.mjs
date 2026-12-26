import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import test, { mock } from "node:test";
import Stripe from "stripe";

const libUrl = new URL("../lib/", import.meta.url);
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (context.parentURL?.startsWith(libUrl.href) && specifier.startsWith("./")) return nextResolve(`${specifier}.ts`, context);
    return nextResolve(specifier, context);
  },
});
const secret = "whsec_test";
const settings = { STRIPE_SECRET_KEY: "sk_test_x", STRIPE_WEBHOOK_SECRET: secret, APP_ORIGIN: "https://studio.example" };
const owner = "11111111-1111-4111-8111-111111111111";
let purchases, credits, events, sessions;
class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}
async function query(sql, values) {
  if (sql.startsWith("INSERT INTO checkout_purchases")) {
    purchases.set(values[0], { owner_id: values[1], price_id: values[2], credits: values[3], paid_at: null });
    return { rows: [] };
  }
  if (sql.startsWith("SELECT price_id")) return { rows: [purchases.get(values[0])].filter(Boolean) };
  if (sql.startsWith("UPDATE checkout_purchases")) {
    const row = purchases.get(values[0]);
    if (!row || row.paid_at) return { rows: [] };
    row.paid_at = new Date();
    return { rows: [row] };
  }
  if (sql.startsWith("UPDATE beta_accounts")) { credits += values[1]; return { rows: [] }; }
  if (sql.startsWith("INSERT INTO credit_events")) { events.push(values); return { rows: [] }; }
  throw new Error(`Unexpected query: ${sql}`);
}
mock.module(new URL("server.ts", libUrl).href, {
  exports: {
    account: async () => ({ id: owner }), ApiError, body: request => request.json(), boundedBody: request => request.text(),
    database: () => ({ query }), env: name => process.env[name], json: (data, status = 200) => Response.json(data, { status }),
    transaction: work => work({ query }), UUID: /^[a-f0-9-]{36}$/i,
  },
});
// Real signature checks; only the call that would reach Stripe is replaced.
mock.module("stripe", {
  exports: {
    default: class {
      webhooks = new Stripe("sk_test_x").webhooks;
      checkout = { sessions: { create: async (params, options) => { sessions.push({ params, options }); return { url: "https://checkout.stripe.test/pay" }; } } };
    },
  },
});
const { checkout, stripeWebhook } = await import("../lib/payments.ts");
const { paymentsEnabled } = await import("../lib/payment-settings.ts");
const { CREDIT_PACKS } = await import("../lib/credit-packs.ts");

const status = expected => error => error.status === expected;
const buy = pack => checkout(new Request("https://studio.example/api/checkout", { method: "POST", body: JSON.stringify({ pack }) }));
function notify(id, changes = {}, { type = "checkout.session.completed", key = secret } = {}) {
  const payload = JSON.stringify({ id: "evt_1", object: "event", type, data: { object: {
    id: "cs_1", object: "checkout.session", mode: "payment", payment_status: "paid", client_reference_id: id, currency: "usd", amount_subtotal: 1900, ...changes,
  } } });
  const signature = new Stripe("sk_test_x").webhooks.generateTestHeaderString({ payload, secret: key });
  return stripeWebhook(new Request("https://studio.example/api/stripe-webhook", { method: "POST", headers: { "stripe-signature": signature }, body: payload }));
}
test.beforeEach(() => { purchases = new Map(); credits = 0; events = []; sessions = []; Object.assign(process.env, settings); });
test.after(() => { for (const name of Object.keys(settings)) delete process.env[name]; });

test("each pack opens checkout at its listed price", async () => {
  for (const pack of CREDIT_PACKS) {
    assert.equal((await (await buy(pack.id)).json()).url, "https://checkout.stripe.test/pay");
    const { params, options } = sessions.at(-1);
    assert.equal(params.line_items[0].price_data.unit_amount, pack.cents);
    assert.equal(params.line_items[0].price_data.currency, "usd");
    assert.equal(purchases.get(params.client_reference_id).credits, pack.credits);
    assert.equal(options.idempotencyKey, params.client_reference_id);
  }
});

test("unknown packs and missing keys never open checkout", async () => {
  await assert.rejects(buy("free"), status(400));
  await assert.rejects(buy(undefined), status(400));
  delete process.env.STRIPE_WEBHOOK_SECRET;
  assert.equal(paymentsEnabled(), false);
  await assert.rejects(buy("creator"), status(503));
  assert.equal(sessions.length + purchases.size, 0);
});

test("a paid session adds the pack's credits once, even when Stripe repeats itself", async () => {
  await buy("creator");
  const [id] = purchases.keys();
  await notify(id);
  await notify(id);
  await notify(id, {}, { type: "checkout.session.async_payment_succeeded" });
  assert.equal(credits, 60);
  assert.deepEqual(events, [["stripe:cs_1", owner, 60]]);
});

test("unpaid, altered, unknown and unsigned payments add nothing", async () => {
  await buy("creator");
  const [id] = purchases.keys();
  await notify(id, { payment_status: "unpaid" });
  await notify("22222222-2222-4222-8222-222222222222");
  await assert.rejects(notify(id, { amount_subtotal: 100 }), status(409));
  await assert.rejects(notify(id, { currency: "inr" }), status(409));
  await assert.rejects(notify(id, {}, { key: "whsec_wrong" }), status(400));
  assert.equal(credits, 0);
});
