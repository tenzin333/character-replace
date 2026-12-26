/** Both keys, or no checkout: without the webhook secret a payment could never turn into credits. */
export function paymentsEnabled() {
  return Boolean(process.env.STRIPE_SECRET_KEY?.trim() && process.env.STRIPE_WEBHOOK_SECRET?.trim());
}
