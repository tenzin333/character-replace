import { randomUUID } from "node:crypto";
import Stripe from "stripe";
import { CREDIT_PACKS, PACK_CURRENCY, packTerms } from "./credit-packs";
import { paymentsEnabled } from "./payment-settings";
import { account, ApiError, body, boundedBody, database, env, json, transaction, UUID } from "./server";

export async function checkout(request: Request) {
  const user = await account(request, { terms: true });
  const data = await body(request);
  const pack = CREDIT_PACKS.find(item => item.id === data.pack);
  if (!pack) throw new ApiError(400, "Choose a credit pack.");
  if (!paymentsEnabled()) throw new ApiError(503, "Checkout is unavailable right now.");
  const origin = new URL(env("APP_ORIGIN")).origin;
  const id = randomUUID();
  await database().query("INSERT INTO checkout_purchases (id, owner_id, price_id, credits) VALUES ($1,$2,$3,$4)",
    [id, user.id, packTerms(pack), pack.credits]);
  const stripe = new Stripe(env("STRIPE_SECRET_KEY").trim());
  // Payment methods come from the Stripe dashboard, so cards and local methods need no code.
  const session = await stripe.checkout.sessions.create({
    mode: "payment",
    line_items: [{
      quantity: 1,
      price_data: {
        currency: PACK_CURRENCY,
        unit_amount: pack.cents,
        product_data: { name: `Riborn ${pack.name}: ${pack.credits} credits` },
      },
    }],
    client_reference_id: id,
    success_url: `${origin}/pricing?checkout=success`,
    cancel_url: `${origin}/pricing?checkout=canceled`,
  }, { idempotencyKey: id });
  if (!session.url) throw new ApiError(503, "Checkout is unavailable right now.");
  return json({ url: session.url });
}

export async function stripeWebhook(request: Request) {
  const signature = request.headers.get("stripe-signature");
  if (!signature) throw new ApiError(400, "Missing Stripe signature.");
  const raw = await boundedBody(request, 1024 * 1024);
  const stripe = new Stripe(env("STRIPE_SECRET_KEY").trim());
  const secret = env("STRIPE_WEBHOOK_SECRET").trim();
  let event: Stripe.Event;
  try {
    event = stripe.webhooks.constructEvent(raw, signature, secret);
  } catch {
    throw new ApiError(400, "Invalid Stripe signature.");
  }
  if (event.type !== "checkout.session.completed" && event.type !== "checkout.session.async_payment_succeeded") {
    return json({ received: true });
  }
  const session = event.data.object;
  const id = session.client_reference_id;
  if (session.mode !== "payment" || session.payment_status !== "paid" || !id || !UUID.test(id)) {
    return json({ received: true });
  }
  const { rows: [purchase] } = await database().query("SELECT price_id, paid_at FROM checkout_purchases WHERE id = $1", [id]);
  if (!purchase || purchase.paid_at) return json({ received: true });
  // The amount Stripe charged must be the one this purchase was opened at.
  const [, currency, cents] = String(purchase.price_id).split(":");
  if (session.currency !== currency || String(session.amount_subtotal) !== cents) {
    console.error("Checkout purchase amount failed validation");
    throw new ApiError(409, "Checkout purchase could not be verified.");
  }
  await transaction(async db => {
    const { rows: [paid] } = await db.query(
      "UPDATE checkout_purchases SET session_id = $2, paid_at = now() WHERE id = $1 AND paid_at IS NULL RETURNING owner_id, credits",
      [id, session.id],
    );
    if (!paid) return;
    await db.query("UPDATE beta_accounts SET credits = credits + $2 WHERE id = $1", [paid.owner_id, paid.credits]);
    await db.query("INSERT INTO credit_events (reference, owner_id, delta, kind) VALUES ($1,$2,$3,'purchase')",
      [`stripe:${session.id}`, paid.owner_id, paid.credits]);
  });
  return json({ received: true });
}
