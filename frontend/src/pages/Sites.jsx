import React from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Building2, Plus, MapPin, LayoutGrid, List, Search, Eye } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Chip, EmptyState } from "@/components/dashboard/Primitives";
import PageHeader from "@/components/common/PageHeader";
import { inr, fmtDate, SITE_STATUS_COLOR } from "@/lib/constants";
import { toast } from "sonner";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";


export default function Sites() {
  const { user } = useAuth();
  const nav = useNavigate();
  const location = useLocation();
  const [sites, setSites] = React.useState([]);
  const [loading, setLoading] = React.useState(true);
  const [open, setOpen] = React.useState(false);
  const [filter, setFilter] = React.useState("ALL");
  const [query, setQuery] = React.useState("");
  const [view, setView] = React.useState("grid");

  const load = async () => {
    setLoading(true);
    try { const { data } = await api.get("/sites"); setSites(data || []); }
    catch (error) { toast.error(error?.response?.data?.detail || "Unable to load sites"); }
    finally { setLoading(false); }
  };
  React.useEffect(() => { load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);
  React.useEffect(() => {
    if (new URLSearchParams(location.search).get("create") === "1" && user?.role === "CONTRACTOR") setOpen(true);
  }, [location.search, user?.role]);

  const filtered = sites.filter((site) => (
    (filter === "ALL" || site.status === filter)
    && `${site.name || ""} ${site.location || ""} ${(site.supervisor_names || []).join(" ")}`.toLowerCase().includes(query.trim().toLowerCase())
  ));

  return (
    <div className="space-y-6 ss-fade-in">
      <PageHeader title="Sites" subtitle="Construction projects, current progress and real ledger totals." actions={user.role === "CONTRACTOR" && <Dialog open={open} onOpenChange={setOpen}><DialogTrigger asChild><button className="ss-action-primary" data-testid="sites-new"><Plus className="h-4 w-4" />New Site</button></DialogTrigger><SiteForm onDone={() => { setOpen(false); load(); }} /></Dialog>} />

      <div className="ss-toolbar">
        <label className="relative grow sm:min-w-[220px]"><Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-slate-400" /><input aria-label="Search sites" value={query} onChange={(event) => setQuery(event.target.value)} className="ss-input w-full pl-9" placeholder="Search site, location or supervisor" /></label>
        <Select value={filter} onValueChange={setFilter}><SelectTrigger className="w-full sm:w-40" data-testid="sites-filter"><SelectValue /></SelectTrigger><SelectContent className="z-[70]">{["ALL", "ACTIVE", "PLANNING", "ON_HOLD", "COMPLETED"].map((status) => <SelectItem key={status} value={status}>{status === "ALL" ? "All statuses" : status.replace("_", " ")}</SelectItem>)}</SelectContent></Select>
        <div className="flex rounded-lg border border-slate-300 p-1 dark:border-slate-600"><button aria-label="Grid view" onClick={() => setView("grid")} className={`rounded p-2 ${view === "grid" ? "bg-blue-600 text-white" : "text-slate-500"}`}><LayoutGrid className="h-4 w-4" /></button><button aria-label="List view" onClick={() => setView("list")} className={`rounded p-2 ${view === "list" ? "bg-blue-600 text-white" : "text-slate-500"}`}><List className="h-4 w-4" /></button></div>
      </div>

      {loading ? (
        <div className="text-center py-20 text-gray-500">Loading…</div>
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={Building2}
          title="No sites yet"
          description={user.role === "CONTRACTOR" ? "Create your first site to start tracking labour, materials, and payments." : "No sites match your view."}
          action={user.role === "CONTRACTOR" ? <button onClick={() => setOpen(true)} className="ss-btn-accent"><Plus className="h-4 w-4" /> Create site</button> : null}
        />
      ) : (
        <div className={view === "grid" ? "grid gap-4 sm:grid-cols-2 xl:grid-cols-3" : "grid gap-3"}>
          {filtered.map((s) => (
            <article key={s.id} className={`ss-card group overflow-hidden text-left ${view === "list" ? "sm:flex" : ""}`} data-testid={`site-card-${s.id}`}>
              <div className={`relative shrink-0 bg-gradient-to-br from-[#111214] via-[#172554] to-[#1e3a8a] ${view === "list" ? "h-32 sm:w-52" : "h-28"}`}>
                {(s.cover_image || s.cover_photo_url || s.image_url) ? <img src={s.cover_image || s.cover_photo_url || s.image_url} alt={s.name} className="w-full h-full object-cover opacity-80" /> : <div className="flex h-full items-end p-5"><span className="font-display text-3xl font-extrabold text-white/90">{s.name?.slice(0, 1)?.toUpperCase() || "S"}</span></div>}
                <Chip className={`${SITE_STATUS_COLOR[s.status]} absolute top-3 right-3`}>{s.status}</Chip>
              </div>
                <div className="min-w-0 flex-1 p-4">
                <div className="flex gap-3"><div className="min-w-0 flex-1"><h3 className="font-display text-lg font-bold truncate">{s.name}</h3><p className="mt-1 flex items-center gap-1 truncate text-xs text-slate-500 dark:text-slate-300"><MapPin className="h-3 w-3" />{s.location || "Location not recorded"}</p></div><div className="flex shrink-0 gap-1"><button onClick={() => nav(`/app/sites/${s.id}`)} className="ss-action-secondary min-h-8 px-2" title="View site"><Eye className="h-4 w-4" /></button></div></div>
                <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-4"><Metric label="Budget" value={s.budget == null ? "—" : inr(s.budget)} /><Metric label="Start" value={fmtDate(s.start_date)} /><Metric label="End" value={fmtDate(s.end_date)} /><Metric label="Supervisor" value={(s.supervisor_names || []).join(", ") || "Unassigned"} /><Metric label="Receipts" value={inr(s.total_client_receipts)} /><Metric label="Expenses" value={inr(s.total_expenses)} /><Metric label="Net cash balance" value={inr(s.net_cash_balance)} /></div>
                <div className="mt-4">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-gray-500">Progress</span>
                    <span className="font-bold">{s.progress}%</span>
                  </div>
                  <div className="w-full h-1.5 bg-gray-200 rounded-full mt-1 overflow-hidden">
                    <div className="h-full bg-[#3B82F6]" style={{ width: `${s.progress}%` }} />
                  </div>
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}

function Metric({ label, value }) { return <div><p className="text-slate-500 dark:text-slate-300">{label}</p><p className="truncate font-semibold text-slate-900 dark:text-white" title={String(value)}>{value}</p></div>; }

function SiteForm({ onDone }) {
  const [f, setF] = React.useState({
    name: "", client_id: "",
    supervisor_ids: [], location: "", budget: 0,
    cover_image: "",
    floors: 1, has_boring: false, has_septic_tank: false,
    has_soak_pit: false, has_mumty: false,
    start_date: new Date().toISOString().slice(0, 10),
    end_date: new Date(Date.now() + 1000 * 60 * 60 * 24 * 180).toISOString().slice(0, 10),
    status: "ACTIVE", description: "",
  });
  const [busy, setBusy] = React.useState(false);
  const [team, setTeam] = React.useState([]);
  React.useEffect(() => {
    api.get("/team")
      .then((res) => setTeam(res.data))
      .catch(console.error);
  }, []);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api.post("/sites", {
        ...f, budget: Number(f.budget), floors: f.floors, has_boring: f.has_boring,

        has_septic_tank:
          f.has_septic_tank,

        has_soak_pit:
          f.has_soak_pit,

        has_mumty:
          f.has_mumty

      });
      toast.success("Site created");
      onDone();
    } catch (err) { toast.error(err?.response?.data?.detail || "Failed"); }
    finally { setBusy(false); }
  };
  return (
    <DialogContent className="max-w-4xl max-h-[90vh] overflow-y-auto rounded-3xl">
      <DialogHeader><DialogTitle>Create New Site</DialogTitle></DialogHeader>
      <form onSubmit={submit} className="grid gap-4 md:grid-cols-2" data-testid="site-form">
        <div className="md:col-span-2">
          <div className="md:col-span-2 border-b pb-2">
            <h3 className="text-lg font-bold">
              Basic Information
            </h3>
          </div>
          <label className="text-xs font-bold uppercase tracking-wider text-gray-500">Site Name</label>
          <input className="ss-input mt-1" required value={f.name} onChange={set("name")} data-testid="site-name" />
        </div>
        <div className="md:col-span-2">
          <label className="text-xs font-bold uppercase tracking-wider text-gray-500">Location</label>
          <input className="ss-input mt-1" required value={f.location} onChange={set("location")} data-testid="site-location" />
        </div>
        <div className="md:col-span-2">
          <label className="text-xs font-bold uppercase tracking-wider text-gray-500">Cover image URL <span className="normal-case font-normal">(optional)</span></label>
          <input className="ss-input mt-1" value={f.cover_image} onChange={set("cover_image")} placeholder="https://…" />
        </div>
        <div>
          <label className="text-xs font-bold uppercase tracking-wider text-gray-500">
            Supervisor
          </label>
          <div>

            <label className="text-xs font-bold">
              Supervisors
            </label>

            <div className="space-y-2 mt-2">

              {
                team
                  .filter(
                    u => u.role === "SUPERVISOR"
                  )
                  .map(
                    sup => (

                      <label
                        key={sup.id}
                        className="flex items-center gap-2"
                      >

                        <input
                          type="checkbox"
                          checked={
                            f.supervisor_ids.includes(
                              sup.id
                            )
                          }
                          onChange={(e) => {

                            if (e.target.checked) {

                              setF({
                                ...f,
                                supervisor_ids: [
                                  ...f.supervisor_ids,
                                  sup.id
                                ]
                              })

                            } else {

                              setF({
                                ...f,
                                supervisor_ids:
                                  f.supervisor_ids.filter(
                                    id => id !== sup.id
                                  )
                              })

                            }

                          }}
                        />

                        {sup.full_name}

                      </label>

                    ))
              }

            </div>

          </div>
        </div>
        <div>
          <label className="text-xs font-bold uppercase tracking-wider text-gray-500">
            Client
          </label>

          <select
            className="ss-input mt-1"
            value={f.client_id}
            onChange={(e) =>
              setF({
                ...f,
                client_id: e.target.value
              })
            }
          >
            <option value="">Select Client</option>

            {team
              .filter((u) => u.role === "CLIENT")
              .map((u) => (
                <option key={u.id} value={u.id}>
                  {u.full_name}
                </option>
              ))}
          </select>
        </div>
        <div>
          <label className="text-xs font-bold uppercase tracking-wider text-gray-500">Start</label>
          <input className="ss-input mt-1" type="date" required value={f.start_date} onChange={set("start_date")} data-testid="site-start" />
        </div>
        <div>
          <label className="text-xs font-bold uppercase tracking-wider text-gray-500">End</label>
          <input className="ss-input mt-1" type="date" required value={f.end_date} onChange={set("end_date")} data-testid="site-end" />
        </div>
        <div>
          <div>
            <label className="text-xs font-bold uppercase tracking-wider text-gray-500">
              Budget (₹)
            </label>

            <input
              className="ss-input mt-1"
              type="number"
              required
              value={f.budget}
              onChange={set("budget")}
            />
          </div>

          <div>
            <label className="text-xs font-bold uppercase tracking-wider text-gray-500">
              Total Floors
            </label>

            <select
              className="ss-input mt-1"
              value={f.floors}
              onChange={(e) =>
                setF({
                  ...f,
                  floors: Number(e.target.value)
                })
              }
            >
              <option value={1}>Ground Floor</option>
              <option value={2}>Ground + First</option>
              <option value={3}>Ground + First + Second</option>
              <option value={4}>Ground + First + Second + Third</option>
            </select>
          </div>

          <div className="grid md:grid-cols-2 gap-3">

            <label className="flex items-center gap-2">

              <input
                type="checkbox"
                checked={f.has_boring}
                onChange={(e) =>
                  setF({
                    ...f,
                    has_boring: e.target.checked
                  })
                }
              />

              Boring
            </label>

            <label className="flex items-center gap-2">

              <input
                type="checkbox"
                checked={f.has_septic_tank}
                onChange={(e) =>
                  setF({
                    ...f,
                    has_septic_tank: e.target.checked
                  })
                }
              />

              Septic Tank
            </label>

            <label className="flex items-center gap-2">

              <input
                type="checkbox"
                checked={f.has_soak_pit}
                onChange={(e) =>
                  setF({
                    ...f,
                    has_soak_pit: e.target.checked
                  })
                }
              />

              Soak Pit
            </label>

            <label className="flex items-center gap-2">

              <input
                type="checkbox"
                checked={f.has_mumty}
                onChange={(e) =>
                  setF({
                    ...f,
                    has_mumty: e.target.checked
                  })
                }
              />
              Mumty
            </label>

          </div>

        </div>


        <div>
          <label className="text-xs font-bold uppercase tracking-wider text-gray-500">Status</label>
          <Select value={f.status} onValueChange={(v) => setF({ ...f, status: v })}>
            <SelectTrigger className="mt-1" data-testid="site-status"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="PLANNING">Planning</SelectItem>
              <SelectItem value="ACTIVE">Active</SelectItem>
              <SelectItem value="ON_HOLD">On Hold</SelectItem>
              <SelectItem value="COMPLETED">Completed</SelectItem>
            </SelectContent>
          </Select>
        </div>



        <div className="md:col-span-2">
          <label className="text-xs font-bold uppercase tracking-wider text-gray-500">Description</label>
          <textarea className="ss-input mt-1 min-h-[80px]" value={f.description} onChange={set("description")} data-testid="site-description" />
        </div>
        <button type="submit" disabled={busy} className="ss-btn-accent md:col-span-2" data-testid="site-submit">
          {busy ? "Saving…" : "Create Site"}
        </button>
      </form>
    </DialogContent>
  );
}
