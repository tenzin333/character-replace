# AlterFrame business model and pricing recommendation

Research date: 11 December 2026  
Scope: a focused character-replacement studio whose current product produces a fixed 6-second clip at 480p, 576p, 736p, 768p, or 1080p on Runpod Serverless.

## Executive recommendation

Position AlterFrame as a **specialist production tool**, not a general-purpose AI playground. Sell predictable finished character swaps to creators, small agencies, music-video teams, and social production shops. The product's economic unit should remain a generation credit, but the number of credits consumed must reflect the expensive settings.

Launch with **prepaid packs first**, because the current application already supports one-time Stripe Checkout and pack credits. Do not launch an unlimited plan. Add subscriptions only after measured render costs and repeat usage establish a safe allowance.

Recommended launch SKU:

| Pack | Price | Customer price per credit | Purpose |
|---|---:|---:|---|
| 10 generation credits | **$39** | **$3.90** | Simple launch offer supported by the current single-pack checkout |

Recommended consumption:

| 6-second output | Credits |
|---|---:|
| 480p or 576p | 1 |
| 736p or 768p | 2 |
| 1080p | 3 |

These multipliers are provisional. Replace them with measured cost ratios before exposing them to customers. If measurements show little difference, reduce the multiplier; do not use resolution as an arbitrary price fence.

At an assumed 5% blended payment/tax/refund leakage, the $39 pack nets about **$3.705 per credit** before infrastructure. To maintain a strong 70% contribution margin, the fully loaded cost of a one-credit render must remain at or below **$1.11**. For a 75% margin, it must remain at or below **$0.93**.

Do not claim profitability until production telemetry confirms those thresholds.

## Why this pricing is credible

The market already trains users to expect metered AI video:

- Runway's Standard plan is $15 monthly ($12/month billed annually) for 625 monthly credits. Gen-4.5 is 60 credits per 5 seconds, so the monthly plan contains roughly ten such clips. Runway explicitly prices video by generated second, and monthly plan credits generally expire on the next billing date. Purchased credits do not expire. Sources: [Runway pricing](https://app.runwayml.com/?plan=unlimited-yearly) and [Runway credit guide](https://help.runwayml.com/hc/en-us/articles/15124877443219-How-do-credits-work).
- Krea lists monthly plans at $9 for 5,000 compute units, $35 for 20,000, and $105 for 60,000, with lower annual prices. Its plan comparison estimates about 10, 41, and 83 five-second MiniMax H3 generations respectively. Top-up unit packs become cheaper at volume and expire after 90 days. Source: [Krea pricing](https://www.krea.ai/pricing).
- Higgsfield states that video pricing varies with model, duration, and resolution and shows cost before generation. Its published examples include an 8-second 720p Marketing Studio video at about $2.38 and 15 seconds at about $4.46. A separate MiniMax H3 guide says 2K H3 costs 20 credits for 5 seconds and scales linearly to 40 for 10 seconds and 60 for 15 seconds; video references add cost per referenced second. Sources: [Higgsfield Marketing Studio](https://higgsfield.ai/blog/new-marketing-studio-higgsfield) and [Higgsfield MiniMax H3 guide](https://higgsfield.ai/blog/how-to-access-minimax-h3).

AlterFrame can charge more than a commodity text-to-video clip when it reliably solves the narrower identity-replacement workflow, preserves performance/audio, offers private file handling, and saves manual compositing time. It cannot charge that premium merely because it uses credits; output quality and repeatability must justify it.

## Infrastructure economics

Runpod Serverless bills workers per second, including cold start, request execution, and idle timeout. Current listed prices include approximately:

| GPU class | Runpod Serverless price |
|---|---:|
| 48 GB A6000/A40 | $1.22/hour |
| 48 GB L40/L40S/6000 Ada | $1.89/hour |
| 80 GB A100 | $2.99/hour |
| 80 GB H100 | $5.89/hour |

Source: [Runpod Serverless pricing](https://www.runpod.io/product/serverless).

The AlterFrame model set is documented at roughly 51 GB, so the deployable GPU and actual memory behavior must be confirmed rather than assuming the cheapest class. Runpod also warns that serverless billing includes worker startup and idle time; large-model cold starts can range from seconds to minutes depending on FlashBoot and cached state. Source: [Runpod serverless benchmark and cold-start guide](https://www.runpod.io/blog/benchmark-serverless-endpoint-choose-gpu).

For each successful generation, calculate:

```text
gpu_cost = gpu_hourly_rate * billable_worker_seconds / 3600

fully_loaded_generation_cost =
    gpu_cost
  + failed_and_refunded_gpu_cost_per_success
  + storage_and_egress
  + database_and_auth
  + payment_fees_allocated_per_credit
  + support_and_moderation_allowance
```

Use Runpod's **billable worker duration**, not only model inference time. Attribute failed generations to successful generations because the customer is refunded while AlterFrame may still have incurred compute.

For an India-based Stripe account, Stripe currently lists 2% for domestic Mastercard/Visa, 3% for cards issued outside India, and additional currency-conversion or international-presentment fees in some cases. Refunds generally do not return the original processing fee. Source: [Stripe India pricing](https://stripe.com/in/pricing).

The recommended 5% commercial leakage assumption is therefore a planning buffer, not a quoted Stripe rate. Replace it with AlterFrame's actual customer-country and presentment mix.

## Required margin gate

Use contribution margin, not gross revenue, as the release gate:

```text
net_revenue_per_credit = pack_revenue_after_payment_leakage / credits_sold

contribution_margin =
  (net_revenue_per_credit - fully_loaded_cost_per_credit)
  / net_revenue_per_credit
```

For the proposed $39 / 10-credit pack and 5% leakage:

| Fully loaded cost per credit | Contribution margin |
|---:|---:|
| $0.50 | 86.5% |
| $0.75 | 79.8% |
| $0.93 | 74.9% |
| $1.11 | 70.0% |
| $1.50 | 59.5% |

Decision rule:

- **Ship $39 / 10 credits** only when the p90 fully loaded cost for a 1-credit render is at most $1.11.
- If it is $1.12-$1.50, raise the pack price or reduce included credits.
- If it exceeds $1.50, optimize inference before selling low-resolution output for one credit.
- Benchmark each resolution separately with cold and warm workers. A minimum useful sample is 30 successful jobs plus observed failures per resolution; use p90 rather than the average for pricing.

## Subscription phase after validation

Add subscriptions only after customers demonstrate repeat use. Suggested monthly plans:

| Plan | Monthly price | Included credits | Effective price/credit | Intended customer |
|---|---:|---:|---:|---|
| Creator | $29 | 8 | $3.63 | Individual creator testing several concepts |
| Pro | $79 | 25 | $3.16 | Frequent creator or freelancer |
| Studio | $199 | 70 | $2.84 | Small production team |

Allow unused subscription credits to roll over for one billing cycle, capped at one additional month's allowance. Keep separately purchased top-up credits non-expiring where legally and operationally practical. Offer top-ups at a higher per-credit price than the subscription allowance, for example 5 for $20, 15 for $55, and 40 for $136.

The Studio plan should launch only if the fully loaded one-credit cost is no more than roughly $0.80; at 5% leakage, that leaves about a 70% contribution margin at its lower effective credit price. Team seats, shared workspaces, priority queues, and longer retention can become higher-tier value later, but should not be advertised before implementation.

## Duration pricing

Do not silently charge based on uploaded video length. The product charges based on the output segment the customer selects, from 1 to 60 seconds.

The implemented pricing uses six-second blocks within the supported 3–300 second range. OpenJutsu's Context Loop processes outputs in scene-aware chunks of at most 15 seconds:

```text
base_duration_credits = ceil(selected_output_seconds / 6)
total_credits = base_duration_credits * resolution_multiplier
```

Thus a 10-second 480p/576p output costs 2 credits; a 10-second 1080p output costs 6 credits under the provisional multipliers. Show the exact duration and credit charge beside Generate before submission. Reserve the full amount atomically and refund the full reserved amount when generation fails.

Revisit the six-second block after cost data. Per-second charging is economically precise but harder to understand; blocks keep pricing predictable and match the existing product.

## Acquisition and retention model

1. **Target a narrow buyer:** creators and small agencies who already have footage and need a controlled identity replacement. Avoid competing as a general text-to-video suite.
2. **One controlled trial:** one 480p/576p six-second generation after verified signup. Rate-limit it aggressively. Do not offer daily free video credits; video abuse can erase margin.
3. **Prepaid conversion:** default to the $39 pack after the trial. Purchased credits reduce subscription hesitation and fit project-based work.
4. **Subscription upsell:** offer Creator/Pro only after a customer buys a second pack or reaches a repeat-use threshold. This targets demonstrated intent rather than discounting first-time buyers.
5. **B2B expansion:** later sell shared workspaces, usage controls, invoices, longer retention, and contractual privacy to agencies. These features support higher revenue without multiplying generation cost, but require real implementation and support commitments.

## Policies that protect profit without degrading trust

- Show the exact credit charge before generation.
- Refund credits for provider failures, but not for completed outputs that the customer simply dislikes; instead, consider a narrowly defined quality-support policy reviewed manually.
- Cap concurrent jobs by plan to control runaway scale and cold-start duplication.
- Delete or archive source media on a declared schedule to constrain storage cost; let customers delete immediately.
- Treat 1080p as a premium cost tier until measurements prove otherwise.
- Never market “unlimited” GPU video. Relaxed unlimited plans expose the business to adverse selection from the heaviest users.
- Separate promotional credits from purchased credits in accounting. Promotional credits can expire; purchased credit expiry must follow applicable consumer and tax rules.

## Current implementation status

The application now calculates and reserves the resolution- and duration-dependent credit cost, persists that cost on each job, and refunds the full amount when generation fails. Output selections up to 300 seconds are handled as context-linked chunks by OpenJutsu. The Stripe integration still supports a single one-time Price ID and one pack-credit quantity. Relevant implementation files are `web/lib/jobs.ts`, `web/lib/payments.ts`, and `web/lib/job-limits.ts`.

Minimum commercial milestone:

1. Instrument Runpod billable seconds, resolution, success/failure, cold/warm start, and result size.
2. Establish measured p50/p90 fully loaded cost per resolution.
3. Configure the single $39 / 10-credit Stripe pack only if the margin gate passes.
4. Monitor the implemented duration/resolution pricing against measured production costs and revise multipliers when evidence supports it.
5. Add multi-credit accounting to production reconciliation and continue testing insufficient-credit, concurrent-submission, refund, and webhook idempotency paths.
6. Add multiple pack SKUs and recurring subscriptions only after the prepaid launch validates willingness to pay.

## Bottom line

The strongest launch model is **premium prepaid usage**, not cheap subscriptions or unlimited generation: $39 for 10 credits, with 1/2/3-credit resolution tiers and a hard 70% contribution-margin gate based on p90 fully loaded cost. It fits the current checkout architecture, is understandable to customers, protects against high-resolution cost, and leaves room for subscriptions after repeat demand is proven.
