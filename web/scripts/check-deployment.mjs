// Validate the environment supplied by Vercel without loading local secrets or calling services.
if (process.env.VERCEL_ENV === "production" || process.argv.includes("--production")) {
  const required = [
    "NEXT_PUBLIC_SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY",
    "DATABASE_URL", "RUNPOD_ENDPOINT_ID", "RUNPOD_API_KEY", "APP_ORIGIN",
  ];
  const stripe = ["STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "STRIPE_PRICE_ID", "STRIPE_PACK_CREDITS"];
  const value = key => process.env[key]?.trim();
  if (stripe.some(value)) required.push(...stripe);

  const issues = required.filter(key => !value(key)).map(key => `${key} is missing.`);
  for (const key of ["APP_ORIGIN", "NEXT_PUBLIC_SUPABASE_URL"]) {
    const address = value(key);
    if (!address) continue;
    const url = URL.parse(address);
    if (url?.protocol !== "https:" || url.origin !== address.replace(/\/$/, "") ||
        ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname)) {
      issues.push(`${key} must be a public HTTPS origin without a path.`);
    }
  }
  if (value("DATABASE_URL") && !["postgres:", "postgresql:"].includes(URL.parse(value("DATABASE_URL"))?.protocol)) {
    issues.push("DATABASE_URL must be a PostgreSQL connection URL.");
  }
  if (value("RUNPOD_ENDPOINT_ID") && !/^[A-Za-z0-9_-]{1,128}$/.test(value("RUNPOD_ENDPOINT_ID"))) {
    issues.push("RUNPOD_ENDPOINT_ID must be an endpoint ID.");
  }
  const packCredits = value("STRIPE_PACK_CREDITS");
  if (packCredits && (!/^\d+$/.test(packCredits) || Number(packCredits) < 1 || Number(packCredits) > 10000)) {
    issues.push("STRIPE_PACK_CREDITS must be an integer from 1 to 10000.");
  }

  if (issues.length) {
    console.error(["Production deployment configuration requires attention:", ...issues.map(issue => `- ${issue}`)].join("\n"));
    process.exitCode = 1;
  } else {
    console.log("Production deployment settings passed validation.");
  }
}
