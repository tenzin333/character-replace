import { randomUUID } from "node:crypto";
import Stripe from "stripe";
import { account, ApiError, boundedBody, database, env, json, transaction, UUID } from "./server";

export async function checkout(request: Request) {
  const user = await account(request, { terms: true });
  const key = process.env.STRIPE_SECRET_KEY;
  const price = process.env.STRIPE_PRICE_ID;
  const credits = Number(process.env.STRIPE_PACK_CREDITS);
  if (!key || !price || !process.env.STRIPE_WEBHOOK_SECRET || !Number.isInteger(credits) || credits < 1 || credits > 10000) {
    throw new ApiError(503, "Checkout is unavailable during this beta.");
  }
  const origin = new URL(env("APP_ORIGIN")).origin;
  const id = randomUUID();
  await database().query("INSERT INTO checkout_purchases (id, owner_id, price_id, credits) VALUES ($1,$2,$3,$4)",
    [id, user.id, price, credits]);
  const stripe = new Stripe(key);
  const session = await stripe.checkout.sessions.create({
    mode: "payment",
    payment_method_types: ["card"],
    line_items: [{ price, quantity: 1 }],
    client_reference_id: id,
    success_url: `${origin}/studio?checkout=success`,
    cancel_url: `${origin}/studio`,
  }, { idempotencyKey: id });
  if (!session.url) throw new ApiError(503, "Checkout is unavailable.");
  return json({ url: session.url });
}

export async function stripeWebhook(request: Request) {
  const signature = request.headers.get("stripe-signature");
  if (!signature) throw new ApiError(400, "Missing Stripe signature.");
  const raw = await boundedBody(request, 1024 * 1024);
  const stripe = new Stripe(env("STRIPE_SECRET_KEY"));
  const secret = env("STRIPE_WEBHOOK_SECRET");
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
  const items = await stripe.checkout.sessions.listLineItems(session.id, { limit: 2 });
  if (items.data.length !== 1 || items.data[0].price?.id !== purchase.price_id || items.data[0].quantity !== 1) {
    console.error("Checkout purchase line items failed validation");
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
