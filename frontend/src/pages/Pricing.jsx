import React from "react";
import { Link } from "react-router-dom";
import { CheckCircle2, CalendarDays, Users, Building2 } from "lucide-react";
import PublicNav from "@/components/PublicNav";
import PublicFooter from "@/components/PublicFooter";
import { PLAN_FEATURES } from "@/lib/constants";
import { useSubscriptionCatalog } from "@/hooks/useSubscriptionCatalog";
import { isFoundingOfferAvailable } from "@/lib/pricingVisibility";

const displayFeatures = {
  FREE: ["1 active construction site", "2 supervisor accounts", "Basic estimate creation", "Daily site reports", "Basic labour, material and expense tracking"],
  STARTER: ["Up to 3 active construction sites", "Up to 5 supervisor accounts", "Labour Wallet and Ledger", "Attendance, payments, stock, expenses and vendors", "Standard PDF reports and support"],
  PREMIUM: ["Unlimited sites and supervisors", "Detailed estimates, BOQ and PDF export", "2D floor-plan generation", "250 monthly design credits", "Client portal and advanced analytics"],
  ENTERPRISE: ["Everything in Premium", "Furnished 3D plan renderer", "1,000 monthly design credits", "Technical overlays and AI Construction Assistant", "Priority support and branded PDF export"],
};

function price(plan) {
  return Number(plan?.price_inr || 0).toLocaleString("en-IN");
}

export default function Pricing() {
  const { catalog, loading, error } = useSubscriptionCatalog();
  const plans = catalog?.plans || [];
  const offer = catalog?.founding_offer;
  const offerAvailable = isFoundingOfferAvailable({ catalog, loading, error });

  return (
    <div className="ss-pricing min-h-screen">
      <PublicNav />
      <main className="ss-pricing__main">
      <section aria-labelledby="pricing-title" className="ss-pricing__section">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="mx-auto max-w-2xl text-center">
            <span className="ss-pricing__eyebrow">Plans</span>
            <h1 id="pricing-title" className="ss-pricing__title">Pricing that scales <span>with your sites</span>.</h1>
            <p className="ss-pricing__intro">Monthly plans in INR. Applicable taxes, if any, are shown before payment. No annual price is advertised because annual billing is not currently offered.</p>
          </div>

          {loading && <div className="ss-pricing__notice mt-12" role="status">Loading current plans…</div>}
          {!loading && !plans.length && <div className="ss-pricing__notice ss-pricing__notice--warning mt-12" role="alert">Pricing is temporarily unavailable. Please contact <a href="mailto:support@sitesevapro.in">support@sitesevapro.in</a> for current plan information.</div>}
          {!!plans.length && <div className="ss-pricing__grid">
            {plans.map((plan) => {
              const code = plan.code;
              const cta = code === "FREE" ? "Start Free" : code === "STARTER" ? "Choose Starter" : code === "PREMIUM" ? "Choose Premium" : "Contact Sales";
              return <article key={code} className={`ss-pricing__card ${code === "PREMIUM" ? "ss-pricing__card--featured" : ""}`}>
                <div className="ss-pricing__card-head">
                  {code === "PREMIUM" && <span className="ss-pricing__popular">Most Popular</span>}
                  <h2>{plan.display_name || PLAN_FEATURES[code]?.name || code}</h2>
                  <p className="ss-pricing__price">₹{price(plan)}<span>/month</span></p>
                </div>
                <div className="ss-pricing__limits"><span><Building2 aria-hidden="true" />{plan.max_sites == null ? "Unlimited sites" : `${plan.max_sites} site${plan.max_sites === 1 ? "" : "s"}`}</span><span><Users aria-hidden="true" />{plan.max_supervisors == null ? "Unlimited team" : `${plan.max_supervisors} supervisors`}</span></div>
                <ul className="ss-pricing__features">{(displayFeatures[code] || []).map((feature) => <li key={feature}><CheckCircle2 aria-hidden="true" />{feature}</li>)}</ul>
                <Link to={code === "ENTERPRISE" ? "/contact" : `/register?plan=${code}`} className={`ss-pricing__cta ${code === "PREMIUM" ? "ss-pricing__cta--primary" : ""}`} data-testid={`pricing-page-cta-${code.toLowerCase()}`}>{cta}</Link>
              </article>;
            })}
          </div>}

          {offerAvailable && <section className="ss-pricing__offer" aria-labelledby="founding-offer-title"><div><p>Founding Members Launch Offer</p><h2 id="founding-offer-title">Premium at ₹{Number(offer.price_inr).toLocaleString("en-IN")}/month for the first {offer.billing_periods} months</h2><p>Then ₹{Number(offer.regular_price_inr).toLocaleString("en-IN")}/month on a future renewal only after you choose and authorise a new one-time payment. Includes free onboarding, company setup, first-site setup and personal software training. Limited to the first {offer.remaining} eligible paying compan{offer.remaining === 1 ? "y" : "ies"} currently available.</p></div><Link to="/register?plan=PREMIUM&offer=founding" className="ss-pricing__offer-cta"><CalendarDays aria-hidden="true" />Claim Launch Offer</Link></section>}

          <nav aria-label="Pricing resources" className="ss-pricing__resources"><a href="mailto:info@sitesevapro.in?subject=SiteSeva%20Pro%20%E2%80%93%20Book%20Free%20Live%20Demo">Book Free Live Demo</a><Link to="/terms">Billing Terms</Link><Link to="/refund-cancellation">Refund &amp; Cancellation</Link></nav>
        </div>
      </section>
      </main>
      <PublicFooter />
    </div>
  );
}
