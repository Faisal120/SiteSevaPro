import React from "react";
import { Link } from "react-router-dom";
import { Calendar, CheckCircle2, Crown, Download, Loader2, RefreshCw, ShieldCheck, Sparkles, WalletCards } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { PLAN_FEATURES, fmtDate, inr } from "@/lib/constants";
import { useSubscriptionCatalog } from "@/hooks/useSubscriptionCatalog";
import { toast } from "sonner";
import { Chip } from "@/components/dashboard/Primitives";

const RAZORPAY_SRC = "https://checkout.razorpay.com/v1/checkout.js";
const activeStatuses = new Set(["CREATED", "PENDING", "AUTHORIZED", "FULFILLING", "FULFILLMENT_FAILED"]);

function loadCheckout() {
  if (window.Razorpay) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const existing = document.querySelector(`script[src="${RAZORPAY_SRC}"]`);
    if (existing) { existing.addEventListener("load", resolve, { once: true }); existing.addEventListener("error", reject, { once: true }); return; }
    const script = document.createElement("script"); script.src = RAZORPAY_SRC; script.async = true;
    script.onload = resolve; script.onerror = reject; document.body.appendChild(script);
  });
}

async function downloadReceipt(payment) {
  const { data: receipt } = await api.get(`/payments/subscription/${payment.id}/receipt`);
  const rows = [["Receipt", receipt.receipt_number || receipt.id], ["Plan", receipt.plan], ["Amount", inr(receipt.amount)], ["Status", receipt.status], ["Razorpay payment ID", receipt.razorpay_payment_id || "—"], ["Date", fmtDate(receipt.captured_at || receipt.created_at)]];
  const anchor = document.createElement("a");
  anchor.href = URL.createObjectURL(new Blob([`SiteSeva Pro payment receipt\n\n${rows.map(([key, value]) => `${key}: ${value}`).join("\n")}\n`], { type: "text/plain;charset=utf-8" }));
  anchor.download = `siteseva-receipt-${receipt.receipt_number || receipt.id}.txt`; anchor.click(); window.setTimeout(() => URL.revokeObjectURL(anchor.href), 0);
}

export default function Subscription() {
  const { user } = useAuth();
  const { catalog, refresh: refreshCatalog } = useSubscriptionCatalog();
  const [sub, setSub] = React.useState(null);
  const [history, setHistory] = React.useState([]);
  const [wallet, setWallet] = React.useState(null);
  const [checkoutAvailability, setCheckoutAvailability] = React.useState({ status: "DISABLED", checkout_available: false });
  const [busyPlan, setBusyPlan] = React.useState("");
  const [loading, setLoading] = React.useState(true);

  const load = React.useCallback(async () => {
    setLoading(true);
    try {
      const [subscription, payments, availability, designWallet] = await Promise.all([api.get("/subscription"), api.get("/payments/subscription/history"), api.get("/payments/subscription/checkout-availability"), api.get("/design-wallet")]);
      setSub(subscription.data); setHistory(payments.data || []); setCheckoutAvailability(availability.data || { status: "NOT_CONFIGURED", checkout_available: false }); setWallet(designWallet.data || null);
    } catch (error) { toast.error(error?.response?.data?.detail || "Unable to load subscription billing"); }
    finally { setLoading(false); }
  }, []);
  React.useEffect(() => { load(); }, [load]);

  const checkout = async (plan, foundingOffer = false) => {
    if (!checkoutAvailability.checkout_available) {
      toast.message(checkoutAvailability.status === "RESTRICTED" ? "Checkout is not enabled for this account." : checkoutAvailability.status === "NOT_CONFIGURED" ? "Online payments are not configured." : "Online Payments Coming Soon"); return;
    }
    setBusyPlan(foundingOffer ? "FOUNDING_PREMIUM" : plan);
    try {
      const { data: order } = await api.post("/payments/subscription/orders", { plan, founding_offer: foundingOffer });
      await loadCheckout(); if (!window.Razorpay) throw new Error("Secure checkout could not be loaded");
      const checkoutInstance = new window.Razorpay({
        key: order.key_id, amount: order.amount, currency: order.currency, order_id: order.order_id,
        name: "SiteSeva Pro", description: `${order.plan} monthly subscription`, theme: { color: "#3B82F6" },
        modal: { ondismiss: () => { toast.message("Checkout cancelled. No payment was recorded."); setBusyPlan(""); } },
        handler: async (response) => {
          try { const result = await api.post("/payments/subscription/verify", response); if (result.data?.status === "CAPTURED") toast.success("Payment verified and subscription activated."); else toast.message("Payment is pending verification. Refresh status shortly."); await Promise.all([load(), refreshCatalog()]); }
          catch (error) { toast.error(error?.response?.data?.detail || "Payment received but verification is pending. Do not pay again."); await load(); }
          finally { setBusyPlan(""); }
        },
      });
      checkoutInstance.on("payment.failed", () => { toast.error("Payment failed. No subscription was activated."); setBusyPlan(""); load(); refreshCatalog(); }); checkoutInstance.open();
    } catch (error) { toast.error(error?.response?.data?.detail || error.message || "Unable to start secure checkout"); setBusyPlan(""); refreshCatalog(); }
  };

  const current = (sub?.plan || user?.plan || "FREE").toUpperCase();
  const plans = catalog?.plans || [];
  const offer = catalog?.founding_offer;
  const pending = history.some((payment) => activeStatuses.has(payment.status));
  const latestPayment = [...history].sort((a, b) =>
    String(b.created_at || "").localeCompare(String(a.created_at || ""))
  )[0];
  const latestPending = latestPayment && activeStatuses.has(latestPayment.status);
  const checkoutAvailable = Boolean(checkoutAvailability.checkout_available);
  const trial = sub?.entitlements?.trial || sub?.trial;
  const trialEnds = sub?.entitlements?.trial_expires_at || sub?.trial_expiry;

  return <div className="space-y-6 ss-fade-in">
    <div className="flex flex-wrap items-end justify-between gap-3"><div><h1 className="font-display text-3xl font-extrabold tracking-tight">Subscription</h1><p className="mt-1 text-sm text-gray-500">{checkoutAvailable ? "Plans activate only after secure Razorpay capture verification." : "Keep using your current plan while online payments are prepared for launch."}</p></div><button onClick={() => { load(); refreshCatalog(); }} disabled={loading} className="ss-chip bg-white/5 text-gray-300 hover:bg-white/10"><RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />Refresh</button></div>
    {!checkoutAvailable && <div role="status" className="rounded-xl border border-blue-400/30 bg-blue-500/10 px-4 py-3 text-sm font-semibold text-blue-100">{checkoutAvailability.status === "RESTRICTED" ? "Checkout is not enabled for this account." : checkoutAvailability.status === "NOT_CONFIGURED" ? "Online payments are not configured." : "Online Payments Coming Soon"}</div>}
    <div className="ss-card p-6"><div className="flex flex-wrap items-center gap-4"><div className="flex h-14 w-14 items-center justify-center rounded-xl bg-[#3B82F6] text-white"><Crown className="h-6 w-6" /></div><div><div className="text-xs font-bold uppercase tracking-wider text-gray-500">Current plan</div><div className="font-display text-2xl font-extrabold">{plans.find((item) => item.code === current)?.display_name || PLAN_FEATURES[current]?.name || current}</div>{trial && trialEnds && <div className="mt-0.5 flex items-center gap-1 text-xs text-blue-300"><Sparkles className="h-3 w-3" />Premium trial ends {fmtDate(trialEnds)} · {sub?.entitlements?.trial_days_remaining ?? 0} day(s) remaining</div>}{!trial && sub?.expires_at && <div className="mt-0.5 flex items-center gap-1 text-xs text-gray-500"><Calendar className="h-3 w-3" />Valid through {fmtDate(sub.expires_at)}</div>}{wallet && <div className="mt-1 flex items-center gap-2 text-xs text-gray-500">AI credits available: {wallet.available_credits ?? wallet.credits ?? 0}<Link to="/app/maps#credit-packs" className="inline-flex items-center gap-1 font-semibold text-blue-400 hover:text-blue-300"><WalletCards className="h-3 w-3" />Buy credits</Link></div>}</div>{latestPending && <Chip className="ml-auto bg-yellow-500/15 text-yellow-300"><Loader2 className="h-3.5 w-3.5 animate-spin" />Pending verification</Chip>}</div></div>
    <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-4">{plans.map((plan) => { const code = plan.code; const isCurrent = current === code; const renew = isCurrent && code !== "FREE"; const purchaseDisabled = code === "FREE" || code === "ENTERPRISE" || !checkoutAvailable || Boolean(busyPlan); const local = PLAN_FEATURES[code] || { features: [] }; return <div key={code} className={`rounded-2xl border p-6 ${code === "PREMIUM" ? "border-blue-400 bg-card" : "border-border bg-card"}`}><div className="flex items-center justify-between"><h2 className="font-display text-xl font-extrabold text-foreground">{plan.display_name}</h2>{isCurrent && <Chip className="bg-blue-500/15 text-blue-200">Current</Chip>}</div><div className="mt-3 font-display text-3xl font-extrabold text-foreground">₹{Number(plan.price_inr || 0).toLocaleString("en-IN")}<span className="text-sm font-medium text-gray-400">/month</span></div><ul className="mt-5 space-y-1.5 text-sm text-muted-foreground">{local.features.map((feature) => <li key={feature} className="flex gap-2"><CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-blue-400" />{feature}</li>)}</ul><button disabled={purchaseDisabled} onClick={() => code !== "ENTERPRISE" && checkout(code)} className="mt-5 w-full rounded-lg bg-blue-500 px-5 py-2.5 text-sm font-semibold text-white hover:bg-blue-600 disabled:cursor-not-allowed disabled:opacity-60">{busyPlan === code ? <span className="inline-flex items-center gap-2"><Loader2 className="h-4 w-4 animate-spin" />Opening checkout…</span> : code === "FREE" ? "Default plan" : code === "ENTERPRISE" ? "Contact Sales" : !checkoutAvailable ? "Online Payments Coming Soon" : renew ? "Renew subscription" : `Upgrade to ${plan.display_name}`}</button></div>; })}</div>
    {offer?.enabled && current === "FREE" && <section className="rounded-2xl border border-blue-400/40 bg-blue-500/10 p-6"><div className="flex flex-wrap items-center justify-between gap-4"><div><p className="text-xs font-bold uppercase tracking-wider text-blue-200">Founding Members Offer</p><h2 className="mt-1 font-display text-xl font-extrabold">Premium at ₹{Number(offer.price_inr).toLocaleString("en-IN")}/month for the first {offer.billing_periods} monthly periods</h2><p className="mt-1 text-sm text-slate-300">Regular Premium renewal is ₹{Number(offer.regular_price_inr).toLocaleString("en-IN")}/month after the promotion. {offer.remaining} slot(s) currently available; a slot is confirmed only after captured payment.</p></div><button disabled={!checkoutAvailable || !offer.remaining || Boolean(busyPlan)} onClick={() => checkout("PREMIUM", true)} className="rounded-lg bg-blue-500 px-5 py-3 text-sm font-bold text-white hover:bg-blue-600 disabled:opacity-60">{busyPlan === "FOUNDING_PREMIUM" ? "Opening checkout…" : "Claim Launch Offer"}</button></div></section>}
    {pending && !latestPending && <p className="text-sm text-gray-500">Earlier payment orders are awaiting reconciliation. See transaction history for details.</p>}
    <section className="ss-card overflow-x-auto p-5"><div className="mb-3 flex items-center gap-2 font-display text-lg font-bold"><ShieldCheck className="h-5 w-5 text-blue-400" />Transaction history</div>{history.length ? <table className="ss-table"><thead><tr><th>Date</th><th>Plan</th><th>Amount</th><th>Payment ID</th><th>Status</th><th /></tr></thead><tbody>{history.map((payment) => <tr key={payment.id}><td>{fmtDate(payment.captured_at || payment.created_at)}</td><td>{payment.plan}</td><td className="font-bold">{inr(payment.amount)}</td><td className="font-mono text-xs">{payment.razorpay_payment_id || "—"}</td><td><Chip className={payment.status === "CAPTURED" ? "bg-emerald-500/15 text-emerald-300" : payment.status === "FAILED" ? "bg-red-500/15 text-red-300" : "bg-yellow-500/15 text-yellow-300"}>{payment.status === "FULFILLING" ? "PENDING VERIFICATION" : payment.status}</Chip></td><td>{["CAPTURED", "REFUNDED", "REFUND_REVIEW_REQUIRED"].includes(payment.status) && <button onClick={() => downloadReceipt(payment).catch(() => toast.error("Receipt is not available right now"))} className="inline-flex items-center gap-1 text-xs font-semibold text-blue-300 hover:text-white"><Download className="h-3.5 w-3.5" />Receipt</button>}</td></tr>)}</tbody></table> : <p className="py-6 text-sm text-gray-500">No online subscription transactions yet.</p>}</section>
  </div>;
}
