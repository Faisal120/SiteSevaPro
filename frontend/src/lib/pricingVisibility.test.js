import { isFoundingOfferAvailable } from "./pricingVisibility";

const offer = { enabled: true, price_inr: 999, billing_periods: 3, regular_price_inr: 1499, remaining: 1 };

test("does not advertise a disabled founding offer", () => {
  expect(isFoundingOfferAvailable({ catalog: { founding_offer: { ...offer, enabled: false } } })).toBe(false);
});

test("shows an enabled founding offer only while slots remain", () => {
  expect(isFoundingOfferAvailable({ catalog: { founding_offer: offer } })).toBe(true);
  expect(isFoundingOfferAvailable({ catalog: { founding_offer: { ...offer, remaining: 0 } } })).toBe(false);
});

test("fails closed while loading, after a catalogue failure, or without a catalogue", () => {
  expect(isFoundingOfferAvailable({ catalog: { founding_offer: offer }, loading: true })).toBe(false);
  expect(isFoundingOfferAvailable({ catalog: { founding_offer: offer }, error: new Error("network") })).toBe(false);
  expect(isFoundingOfferAvailable()).toBe(false);
});
