import React from "react";
import { CreditCard, Calendar, Building2 } from "lucide-react";
import { api } from "@/lib/api";
import { Chip, EmptyState } from "@/components/dashboard/Primitives";
import { inr, fmtDate } from "@/lib/constants";
import { toast } from "sonner";

const PLAN_CHIP = {
  FREE: "bg-gray-100 text-gray-700",
  STARTER: "bg-cyan-100 text-cyan-700",
  PREMIUM: "bg-[#3B82F6]/15 text-[#3B82F6]",
  ENTERPRISE: "bg-purple-100 text-purple-700",
};
const STATUS_CHIP = {
  ACTIVE: "bg-emerald-100 text-emerald-700",
  EXPIRED: "bg-red-100 text-red-700",
  CANCELLED: "bg-gray-100 text-gray-700",
};

export default function Subscriptions() {
  const [list, setList] = React.useState([]);
  const [filter, setFilter] = React.useState("ALL");
  const [loading, setLoading] = React.useState(true);
  const [metrics, setMetrics] = React.useState(null);
  const [offerSettings, setOfferSettings] = React.useState(null);
  const [offerAvailability, setOfferAvailability] = React.useState(null);
  const [updatingOffer, setUpdatingOffer] = React.useState(false);

  React.useEffect(() => {
    Promise.all([api.get("/admin/subscriptions"), api.get("/admin/subscription-metrics"), api.get("/admin/subscription-settings"), api.get("/subscription/catalog")])
      .then(([subscriptions, subscriptionMetrics, settings, catalog]) => {
        setList(subscriptions.data);
        setMetrics(subscriptionMetrics.data);
        setOfferSettings(settings.data?.founding_offer || null);
        setOfferAvailability(catalog.data?.founding_offer || null);
      })
      .catch(() => toast.error("Failed to load subscriptions"))
      .finally(() => setLoading(false));
  }, []);

  const filtered = filter === "ALL" ? list : list.filter((s) => s.plan === filter);
  const counts = list.reduce((acc, s) => ({ ...acc, [s.plan]: (acc[s.plan] || 0) + 1 }), { ALL: list.length });
  const mrr = list
    .filter((s) => s.status === "ACTIVE" && s.plan !== "FREE")
    .reduce((a, s) => a + (s.amount || 0), 0);

  const toggleOffer = async () => {
    if (!offerSettings) return;
    setUpdatingOffer(true);
    try {
      const { data } = await api.patch("/admin/subscription-settings/founding-offer", { enabled: !offerSettings.enabled });
      setOfferSettings(data.founding_offer);
      const catalog = await api.get("/subscription/catalog");
      setOfferAvailability(catalog.data?.founding_offer || null);
    } catch { toast.error("Unable to update the Founding Members offer"); }
    finally { setUpdatingOffer(false); }
  };

  const startTrial = async (companyId) => {
    try {
      await api.post(`/admin/subscriptions/${companyId}/premium-trial`);
      setList((current) => current.map((row) => row.company_id === companyId ? { ...row, plan: "PREMIUM", trial: true, status: "ACTIVE" } : row));
      toast.success("15-day Premium trial started");
    } catch (error) { toast.error(error?.response?.data?.detail || "Unable to start Premium trial"); }
  };

  return (
    <div className="space-y-6 ss-fade-in">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-display text-3xl font-extrabold tracking-tight">Subscriptions</h1>
          <p className="text-sm text-gray-500 mt-1">
            All tenant subscriptions · <span className="font-bold text-[#3B82F6]">{inr(mrr)}</span> active MRR
          </p>
        </div>
        <div className="flex gap-2">
          {["ALL", "FREE", "STARTER", "PREMIUM", "ENTERPRISE"].map((p) => (
            <button key={p} onClick={() => setFilter(p)} className={`ss-chip px-3 py-1.5 ${filter === p ? (PLAN_CHIP[p] || "bg-[#171717] text-white") : "bg-gray-100 text-gray-600 hover:bg-gray-200"}`} data-testid={`subs-filter-${p}`}>
              {p} ({counts[p] || 0})
            </button>
          ))}
        </div>
      </div>
      {offerSettings && <section className="ss-card flex flex-wrap items-center justify-between gap-4 p-5"><div><p className="text-xs font-bold uppercase tracking-wider text-blue-500">Founding Members Offer</p><p className="mt-1 text-sm text-gray-600">Premium ₹{offerSettings.price_inr}/month for {offerSettings.billing_periods} months · {offerAvailability?.remaining ?? 0} slots currently available · {offerSettings.max_redemptions} maximum successful redemptions.</p></div><button onClick={toggleOffer} disabled={updatingOffer} className={`rounded-lg px-4 py-2 text-sm font-semibold text-white disabled:opacity-60 ${offerSettings.enabled ? "bg-red-500 hover:bg-red-600" : "bg-blue-500 hover:bg-blue-600"}`}>{updatingOffer ? "Saving…" : offerSettings.enabled ? "Disable offer" : "Enable offer"}</button></section>}
      {loading ? (
        <div className="p-10 text-center text-gray-500">Loading…</div>
      ) : filtered.length === 0 ? (
        <EmptyState icon={CreditCard} title="No subscriptions yet" />
      ) : (
        <div className="ss-card p-5 overflow-x-auto">
          {metrics && <div className="mb-5 grid gap-3 sm:grid-cols-4"><div><p className="text-xs text-gray-500">Active MRR</p><p className="font-display text-xl font-bold">{inr(metrics.mrr)}</p></div><div><p className="text-xs text-gray-500">Active trials</p><p className="font-display text-xl font-bold">{metrics.active_trials || 0}</p></div><div><p className="text-xs text-gray-500">Paid companies</p><p className="font-display text-xl font-bold">{metrics.active_paid_companies || 0}</p></div><div><p className="text-xs text-gray-500">Trial → paid</p><p className="font-display text-xl font-bold">{metrics.trial_to_paid_conversions || 0}</p></div></div>}
          <table className="ss-table">
            <thead><tr><th>Company</th><th>Plan</th><th>Status</th><th>Amount</th><th>Started</th><th>Expires</th><th /></tr></thead>
            <tbody>
              {filtered.map((s) => (
                <tr key={s.id} data-testid={`subs-row-${s.id}`}>
                  <td className="font-semibold flex items-center gap-2"><Building2 className="h-4 w-4 text-gray-400" /> {s.company_name || s.company_id?.slice(0, 8) + "…"}</td>
                  <td><Chip className={PLAN_CHIP[s.plan]}>{s.plan}{s.trial ? " · Trial" : ""}</Chip></td>
                  <td><Chip className={STATUS_CHIP[s.status] || "bg-gray-100 text-gray-700"}>{s.status}</Chip></td>
                  <td className="font-bold">{inr(s.amount || 0)}</td>
                  <td className="text-gray-500">{fmtDate(s.started_at)}</td>
                  <td className="text-gray-500 flex items-center gap-1"><Calendar className="h-3 w-3" /> {fmtDate(s.expires_at)}</td>
                  <td>{s.plan === "FREE" && !s.premium_trial_used_at && <button onClick={() => startTrial(s.company_id)} className="text-xs font-semibold text-blue-600 hover:text-blue-800">Start Premium trial</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
