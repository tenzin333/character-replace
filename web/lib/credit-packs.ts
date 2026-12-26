/** The one price list: the pricing page shows it and checkout charges it. */
export const PACK_CURRENCY = "usd";
export const CREDIT_PACKS = [
  { id: "starter", name: "Starter", cents: 900, credits: 25, caption: "For casual creators", popular: false },
  { id: "creator", name: "Creator", cents: 1900, credits: 60, caption: "For regular creators", popular: true },
  { id: "studio", name: "Studio", cents: 4900, credits: 170, caption: "For frequent creators", popular: false },
] as const;
export type CreditPack = (typeof CREDIT_PACKS)[number];
export type PackId = CreditPack["id"];

/** What a purchase was sold at, kept with it so a later price change cannot affect a payment under way. */
export function packTerms(pack: CreditPack) {
  return `${pack.id}:${PACK_CURRENCY}:${pack.cents}`;
}
