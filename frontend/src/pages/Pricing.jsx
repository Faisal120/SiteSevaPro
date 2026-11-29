import React from "react";
import { Link } from "react-router-dom";
import { CheckCircle2, CalendarDays, Users, Building2 } from "lucide-react";
import PublicNav from "@/components/PublicNav";
import PublicFooter from "@/components/PublicFooter";
import { PLAN_FEATURES } from "@/lib/constants";
import { useSubscriptionCatalog } from "@/hooks/useSubscriptionCatalog";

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
  const { catalog, loading } = useSubscriptionCatalog();
  const plans = catalog?.plans || [];
  const offer = catalog?.founding_offer;

  return (
    <div className="min-h-screen ss-mesh">
      <PublicNav />
      <section className="py-16 lg:py-24">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="mx-auto max-w-2xl text-center">
            <span className="text-xs font-bold uppercase tracking-[0.2em] text-[#3B82F6]">Plans</span>
            <h1 className="mt-2 font-display text-4xl font-extrabold tracking-tight sm:text-5xl lg:text-6xl">Pricing that scales <span className="text-[#3B82F6]">with your sites</span>.</h1>
            <p className="mt-4 text-gray-600">Monthly plans in INR. Applicable taxes, if any, are shown before payment. No annual price is advertised because annual billing is not currently offered.</p>
          </div>

          {loading && <div className="mt-12 rounded-2xl border border-gray-200 bg-white p-8 text-center text-sm text-gray-500">Loading current plans…</div>}
          {!loading && !plans.length && <div className="mt-12 rounded-2xl border border-amber-200 bg-amber-50 p-6 text-center text-sm text-amber-900">Pricing is temporarily unavailable. Please contact support@sitesevapro.in for current plan information.</div>}
          {!!plans.length && <div className="mt-12 grid gap-6 sm:grid-cols-2 xl:grid-cols-4">
            {plans.map((plan) => {
              const code = plan.code;
              const enterprise = code === "ENTERPRISE";
              const cta = code === "FREE" ? "Start Free" : code === "STARTER" ? "Choose Starter" : code === "PREMIUM" ? "Choose Premium" : "Contact Sales";
              return <article key={code} className={`relative rounded-2xl p-7 ${enterprise ? "bg-[#171717] text-white" : "border border-gray-200 bg-white"} ${code === "PREMIUM" ? "ring-2 ring-[#3B82F6]" : ""}`}>
                {code === "PREMIUM" && <span className="mb-4 inline-flex rounded-full bg-[#3B82F6] px-3 py-1 text-xs font-bold text-white">Most Popular</span>}
                <h2 className={`font-display text-2xl font-extrabold ${enterprise ? "text-white" : "text-[#171717]"}`}>{plan.display_name || PLAN_FEATURES[code]?.name || code}</h2>
                <p className={`mt-3 font-display text-4xl font-extrabold ${enterprise ? "text-white" : "text-[#171717]"}`}>₹{price(plan)}<span className={`text-sm font-medium ${enterprise ? "text-gray-300" : "text-gray-500"}`}>/month</span></p>
                <div className={`mt-4 flex gap-3 text-xs ${enterprise ? "text-gray-300" : "text-gray-500"}`}><span className="inline-flex items-center gap-1"><Building2 className="h-3.5 w-3.5" />{plan.max_sites == null ? "Unlimited sites" : `${plan.max_sites} site${plan.max_sites === 1 ? "" : "s"}`}</span><span className="inline-flex items-center gap-1"><Users className="h-3.5 w-3.5" />{plan.max_supervisors == null ? "Unlimited team" : `${plan.max_supervisors} supervisors`}</span></div>
                <ul className={`mt-6 space-y-2 text-sm ${enterprise ? "text-gray-200" : "text-gray-700"}`}>{(displayFeatures[code] || []).map((feature) => <li key={feature} className="flex gap-2"><CheckCircle2 className={`mt-0.5 h-4 w-4 shrink-0 ${enterprise ? "text-blue-400" : "text-emerald-500"}`} />{feature}</li>)}</ul>
                <Link to={code === "ENTERPRISE" ? "/contact" : `/register?plan=${code}`} className={`mt-7 inline-flex w-full justify-center rounded-lg px-5 py-2.5 text-sm font-semibold transition ${enterprise || code === "PREMIUM" ? "bg-[#3B82F6] text-white hover:bg-[#2563EB]" : "bg-[#171717] text-white hover:bg-[#262626]"}`} data-testid={`pricing-page-cta-${code.toLowerCase()}`}>{cta}</Link>
              </article>;
            })}
          </div>}

          {offer?.enabled && <section className="mt-10 rounded-2xl border border-blue-300 bg-blue-50 p-6 sm:p-8"><div className="flex flex-col justify-between gap-5 md:flex-row md:items-center"><div><p className="text-xs font-bold uppercase tracking-[.16em] text-blue-700">Founding Members Launch Offer</p><h2 className="mt-2 font-display text-2xl font-extrabold text-slate-900">Premium at ₹{Number(offer.price_inr).toLocaleString("en-IN")}/month for the first {offer.billing_periods} months</h2><p className="mt-2 max-w-3xl text-sm leading-6 text-slate-700">Then ₹{Number(offer.regular_price_inr).toLocaleString("en-IN")}/month on a future renewal only after you choose and authorise a new one-time payment. Includes free onboarding, company setup, first-site setup and personal software training. Limited to the first {offer.remaining} eligible paying compan{offer.remaining === 1 ? "y" : "ies"} currently available.</p></div><Link to="/register?plan=PREMIUM&offer=founding" className="inline-flex shrink-0 items-center justify-center gap-2 rounded-lg bg-blue-600 px-5 py-3 text-sm font-bold text-white hover:bg-blue-700"><CalendarDays className="h-4 w-4" />Claim Launch Offer</Link></div></section>}

          <div className="mt-8 flex flex-wrap justify-center gap-4 text-sm"><a className="font-semibold text-blue-700 hover:text-blue-900" href="mailto:info@sitesevapro.in?subject=SiteSeva%20Pro%20%E2%80%93%20Book%20Free%20Live%20Demo">Book Free Live Demo</a><Link className="font-semibold text-blue-700 hover:text-blue-900" to="/terms">Billing terms</Link><Link className="font-semibold text-blue-700 hover:text-blue-900" to="/refund-cancellation">Refund &amp; cancellation</Link></div>
        </div>
      </section>
      <PublicFooter />
    </div>
  );
}
