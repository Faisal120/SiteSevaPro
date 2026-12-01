/**
 * Promotional terms are server-owned. Marketing must fail closed whenever the
 * catalogue is loading, unavailable, or has no redeemable slot.
 */
export function isFoundingOfferAvailable({ catalog, loading = false, error = null } = {}) {
  const offer = catalog?.founding_offer;
  return !loading
    && !error
    && offer?.enabled === true
    && Number.isFinite(Number(offer.remaining))
    && Number(offer.remaining) > 0;
}
