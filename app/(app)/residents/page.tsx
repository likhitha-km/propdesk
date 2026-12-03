"use client";

import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { Guard, PageHead } from "@/components/Shell";
import { Badge, Button, Empty, ErrorNote, Field, Icon, Loading, Modal, MultiSelect, Pager, Panel, SentimentBadge, useRun } from "@/components/ui";
import { api } from "@/lib/api";
import { dateOnly } from "@/lib/format";
import { useCan, useProperties } from "@/lib/hooks";
import { propertyOptions } from "@/lib/options";
import type { ResidentHit, Sentiment } from "@/lib/types";
import { useDebounced } from "@/lib/useDebounced";

type Profile = { id: number; name: string; phone: string; email: string; type: string; notes: string; property: { id: number; name: string; code: string };
  leases: { id: number; reference: string; unit: { id: number; code: string }; status: string; start_date: string; end_date: string | null }[];
  tickets: { number: string; subject: string; status: string; priority: string; sentiment: Sentiment | null; created_at: string }[];
  sentiment_summary: { analysed: number; negative: number; negative_share: number | null } };

function ResidentProfile({ id, onClose }: { id: number; onClose: () => void }) {
  const can = useCan();
  const q = useQuery({ queryKey: ["resident", id], queryFn: () => api<Profile>(`/residents/${id}`) });
  const [leaseOpen, setLeaseOpen] = useState(false);
  const [edit, setEdit] = useState(false);
  const r = q.data;
  return <Panel title={r?.name ?? "Resident"} subtitle={r ? `${r.property.name} · ${r.type}` : undefined} action={<div className="row">
    {r && can("residents.manage") && <><Button size="sm" onClick={() => setEdit(true)}>Edit</Button><Button size="sm" onClick={() => setLeaseOpen(true)}>Add lease</Button></>}
    <Button size="sm" variant="ghost" onClick={onClose} title="Close"><Icon name="x" /></Button></div>}>
    {q.error ? <ErrorNote error={q.error} /> : !r ? <Loading /> : <div className="stack" style={{ gap: 14 }}>
      <div><div className="kv"><span>Phone</span><span>{r.phone || "—"}</span></div><div className="kv"><span>Email</span><span>{r.email || "—"}</span></div>
        {r.notes && <div className="kv"><span>Notes</span><span>{r.notes}</span></div>}
        <div className="kv"><span>Unhappy on</span><span>{r.sentiment_summary.analysed ? `${r.sentiment_summary.negative} of ${r.sentiment_summary.analysed} tickets` : "—"}</span></div></div>
      <div><strong className="small">Leases</strong>{r.leases.length === 0 ? <div className="muted small">No leases on record.</div> : r.leases.map((l) => <div className="kv" key={l.id}><span>{l.reference} · Unit {l.unit.code}</span>
        <span>{dateOnly(l.start_date)} – {l.end_date ? dateOnly(l.end_date) : "present"} <Badge tone={l.status === "active" ? "ok" : "neutral"}>{l.status === "active" ? "Active" : "Ended"}</Badge></span></div>)}</div>
      <div><strong className="small">Tickets</strong>{r.tickets.length === 0 ? <div className="muted small">No tickets yet.</div> : r.tickets.map((t) => <div className="kv" key={t.number}>
        <span><Link href={`/tickets/${t.number}`}>{t.number}</Link> · {t.subject}</span><span className="row nowrap"><SentimentBadge s={t.sentiment} />{t.status}</span></div>)}</div>
      {can("tickets.create") && <Link className="btn primary" href="/tickets/new">Log a call for this resident</Link>}
    </div>}
    {leaseOpen && r && <LeaseModal resident={r} onClose={() => setLeaseOpen(false)} />}
    {edit && r && <ResidentModal propertyId={r.property.id} existing={r} onClose={() => setEdit(false)} />}
  </Panel>;
}

function LeaseModal({ resident, onClose }: { resident: Profile; onClose: () => void }) {
  const run = useRun();
  const qc = useQueryClient();
  const units = useQuery({ queryKey: ["units", resident.property.id], queryFn: () => api<{ id: number; code: string }[]>(`/properties/${resident.property.id}/units`) });
  const [f, setF] = useState({ unit_id: "", start_date: "", end_date: "", reference: "" });
  return <Modal title={`New lease for ${resident.name}`} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button>
    <Button variant="primary" disabled={!f.unit_id || !f.start_date} onClick={async () => {
      if (await run(() => api("/leases", { body: { resident_id: resident.id, unit_id: Number(f.unit_id), start_date: f.start_date, end_date: f.end_date || null, reference: f.reference } }), "Lease added.")) {
        qc.invalidateQueries({ queryKey: ["resident", resident.id] }); onClose(); }
    }}>Add lease</Button></>}>
    <div className="form-grid">
      <Field label="Unit" required><select className="select" value={f.unit_id} onChange={(e) => setF({ ...f, unit_id: e.target.value })}><option value="">Choose…</option>{units.data?.map((u) => <option key={u.id} value={u.id}>{u.code}</option>)}</select></Field>
      <Field label="Lease reference" hint="Leave empty to create one"><input className="input" value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} /></Field>
      <Field label="Start date" required><input className="input" type="date" value={f.start_date} onChange={(e) => setF({ ...f, start_date: e.target.value })} /></Field>
      <Field label="End date"><input className="input" type="date" value={f.end_date} onChange={(e) => setF({ ...f, end_date: e.target.value })} /></Field>
    </div>
  </Modal>;
}

function ResidentModal({ propertyId, existing, onClose }: { propertyId: number; existing?: Profile; onClose: () => void }) {
  const run = useRun();
  const qc = useQueryClient();
  const props = useProperties().data ?? [];
  const [f, setF] = useState({ property_id: String(existing?.property.id ?? propertyId), full_name: existing?.name ?? "", phone: existing?.phone ?? "", email: existing?.email ?? "",
    resident_type: existing?.type ?? "tenant", notes: existing?.notes ?? "" });
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return <Modal title={existing ? "Edit resident" : "Add a resident"} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button>
    <Button variant="primary" disabled={f.full_name.trim().length < 2} onClick={async () => {
      const body = { ...f, property_id: Number(f.property_id) };
      if (await run(() => existing ? api(`/residents/${existing.id}`, { method: "PUT", body }) : api("/residents", { body }), existing ? "Resident updated." : "Resident added.")) {
        qc.invalidateQueries({ queryKey: ["residents"] }); if (existing) qc.invalidateQueries({ queryKey: ["resident", existing.id] }); onClose(); }
    }}>Save</Button></>}>
    <div className="form-grid">
      <Field label="Property" required><select className="select" value={f.property_id} disabled={!!existing} onChange={set("property_id")}>{props.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
      <Field label="Type"><select className="select" value={f.resident_type} onChange={set("resident_type")}><option value="tenant">Tenant</option><option value="owner">Owner</option><option value="family">Family member</option></select></Field>
      <Field label="Full name" required className="full"><input className="input" value={f.full_name} onChange={set("full_name")} /></Field>
      <Field label="Phone"><input className="input" value={f.phone} onChange={set("phone")} /></Field>
      <Field label="Email"><input className="input" type="email" value={f.email} onChange={set("email")} /></Field>
      <Field label="Notes" className="full"><input className="input" value={f.notes} onChange={set("notes")} maxLength={500} /></Field>
    </div>
  </Modal>;
}

function Directory() {
  const can = useCan();
  const router = useRouter();
  const params = useSearchParams();
  const props = useProperties().data ?? [];
  const [q, setQ] = useState("");
  const [pid, setPid] = useState<string[]>([]);
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<number | null>(params.get("id") ? Number(params.get("id")) : null);
  const [adding, setAdding] = useState(false);
  const dq = useDebounced(q, 300);
  useEffect(() => setPage(1), [dq, pid]);
  const list = useQuery({ queryKey: ["residents", dq, pid, page], queryFn: () => api<{ total: number; items: ResidentHit[] }>("/residents", { query: { q: dq, property_id: pid.join(","), page } }), placeholderData: keepPreviousData });
  return <Guard allow={can("residents.view")}>
    <div className="page">
      <PageHead title="Residents & units" subtitle="Look up who lives where, their lease and their ticket history." actions={can("residents.manage") && props.length > 0 && <Button variant="primary" icon="plus" onClick={() => setAdding(true)}>Add resident</Button>} />
      <div className={open ? "split-wide" : ""}>
        <section className="panel">
          <div className="toolbar"><div className="search"><Icon name="search" /><input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name, phone, email or unit" aria-label="Search residents" /></div>
            {props.length > 1 && <MultiSelect label="Property" allLabel="All properties" noun="properties" options={propertyOptions(props)} value={pid} onChange={setPid} />}</div>
          {list.error ? <div style={{ padding: 16 }}><ErrorNote error={list.error} /></div> : !list.data ? <Loading /> : list.data.items.length === 0 ? <Empty title="No residents found">Try another name, phone number or unit.</Empty> :
            <div className="table-wrap"><table className="table"><thead><tr><th>Resident</th><th>Unit</th><th>Lease</th><th>Property</th><th>Phone</th></tr></thead><tbody>
              {list.data.items.map((r) => <tr key={`${r.id}-${r.lease?.id ?? 0}`} className="click" onClick={() => { setOpen(r.id); router.replace(`/residents?id=${r.id}`); }}>
                <td><span className="cell-main">{r.name}</span><span className="cell-sub">{r.type}</span></td><td>{r.unit?.code ?? "—"}</td>
                <td>{r.lease ? <><span>{r.lease.reference}</span><span className="cell-sub">since {dateOnly(r.lease.start_date)}</span></> : <span className="muted">None</span>}</td>
                <td>{r.property.name}</td><td className="nowrap">{r.phone || "—"}</td></tr>)}</tbody></table></div>}
          {list.data && <Pager page={page} pageSize={25} total={list.data.total} onPage={setPage} />}
        </section>
        {open && <ResidentProfile id={open} onClose={() => { setOpen(null); router.replace("/residents"); }} />}
      </div>
      {adding && <ResidentModal propertyId={Number(pid) || props[0].id} onClose={() => setAdding(false)} />}
    </div>
  </Guard>;
}

export default function ResidentsPage() { return <Suspense fallback={<Loading />}><Directory /></Suspense>; }
