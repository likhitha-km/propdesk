"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Guard, PageHead } from "@/components/Shell";
import { Badge, Button, ErrorNote, Field, Loading, Modal, Note, useRun } from "@/components/ui";
import { api } from "@/lib/api";
import { dateOnly, isoDate } from "@/lib/format";
import { useMe } from "@/lib/hooks";

type Lic = { valid: boolean; plan?: string; valid_from?: string; valid_until?: string; days_left?: number; max_sites?: number; max_users?: number; modules?: string[]; reason?: string };
type Org = { id: string; name: string; short_name: string; region: string; status: string; timezone: string; licence: Lic; sign_ins: number; usage: { properties: number | null; active_staff: number | null } };
const MODULES: [string, string][] = [["helpdesk", "Helpdesk"], ["ai", "Smart suggestions"], ["reports", "Reports"], ["migration", "History import"]];

function LicenceForm({ value, onChange }: { value: { plan: string; valid_from: string; valid_until: string; max_sites: number; max_users: number; modules: string[] }; onChange: (v: typeof value) => void }) {
  return <><div className="form-grid">
    <Field label="Plan"><input className="input" value={value.plan} onChange={(e) => onChange({ ...value, plan: e.target.value })} /></Field>
    <div />
    <Field label="Valid from"><input className="input" type="date" value={value.valid_from} onChange={(e) => onChange({ ...value, valid_from: e.target.value })} /></Field>
    <Field label="Valid until"><input className="input" type="date" value={value.valid_until} onChange={(e) => onChange({ ...value, valid_until: e.target.value })} /></Field>
    <Field label="Properties allowed"><input className="input" type="number" min={1} value={value.max_sites} onChange={(e) => onChange({ ...value, max_sites: Number(e.target.value) })} /></Field>
    <Field label="Active staff allowed"><input className="input" type="number" min={1} value={value.max_users} onChange={(e) => onChange({ ...value, max_users: Number(e.target.value) })} /></Field>
  </div>
  <Field label="Modules"><div className="chips">{MODULES.map(([k, l]) => <button key={k} className={`chip ${value.modules.includes(k) ? "on" : ""}`} disabled={k === "helpdesk"}
    onClick={() => onChange({ ...value, modules: value.modules.includes(k) ? value.modules.filter((m) => m !== k) : [...value.modules, k] })}>{l}</button>)}</div></Field></>;
}

export default function Platform() {
  const { data: me } = useMe();
  const run = useRun();
  const q = useQuery({ queryKey: ["platform"], queryFn: () => api<Org[]>("/platform/customers"), enabled: !!me?.account.is_platform_admin });
  const [renew, setRenew] = useState<Org | null>(null);
  const [create, setCreate] = useState(false);
  const year = new Date(); year.setFullYear(year.getFullYear() + 1);
  const [lic, setLic] = useState({ plan: "Business", valid_from: isoDate(new Date()), valid_until: isoDate(year), max_sites: 5, max_users: 50, modules: ["helpdesk", "ai", "reports", "migration"] });
  const [org, setOrg] = useState({ id: "", name: "", short_name: "", region: "", timezone: "Asia/Kolkata", admin_email: "", admin_name: "", admin_password: "" });
  return <Guard allow={!!me?.account.is_platform_admin}>
    <div className="page">
      <PageHead title="Organisations & licences" subtitle="Each organisation has its own separate database. This page shows only licence information and usage counts." actions={<Button variant="primary" icon="plus" onClick={() => setCreate(true)}>New organisation</Button>} />
      {q.error ? <ErrorNote error={q.error} /> : !q.data ? <Loading /> : <section className="panel"><div className="table-wrap"><table className="table">
        <thead><tr><th>Organisation</th><th>Licence</th><th>Valid until</th><th className="num">Properties</th><th className="num">Active staff</th><th>Modules</th><th /></tr></thead><tbody>
          {q.data.map((o) => <tr key={o.id}><td><span className="cell-main">{o.name}</span><span className="cell-sub">{o.region} · {o.timezone}</span></td>
            <td>{o.licence.valid ? <Badge tone="ok">Active · {o.licence.plan}</Badge> : <Badge tone="bad">Not active</Badge>}{!o.licence.valid && <span className="cell-sub">{o.licence.reason}</span>}</td>
            <td className="nowrap">{o.licence.valid_until ? dateOnly(o.licence.valid_until) : "—"}{o.licence.valid && (o.licence.days_left ?? 99) <= 30 && <span className="cell-sub warn-text">{o.licence.days_left} days left</span>}</td>
            <td className="num">{o.usage.properties ?? "—"} / {o.licence.max_sites ?? "—"}</td><td className="num">{o.usage.active_staff ?? "—"} / {o.licence.max_users ?? "—"}</td>
            <td className="small">{(o.licence.modules ?? []).map((m) => MODULES.find(([k]) => k === m)?.[1]).join(", ")}</td>
            <td><Button size="sm" onClick={() => { setRenew(o); setLic({ plan: o.licence.plan ?? "Business", valid_from: isoDate(new Date()), valid_until: isoDate(year), max_sites: o.licence.max_sites ?? 5, max_users: o.licence.max_users ?? 50, modules: o.licence.modules ?? ["helpdesk"] }); }}>Change licence</Button></td></tr>)}
        </tbody></table></div></section>}
      {renew && <Modal wide title={`Licence for ${renew.name}`} subtitle="A new licence replaces the current one; the history is kept." onClose={() => setRenew(null)}
        footer={<><Button onClick={() => setRenew(null)}>Cancel</Button><Button variant="primary" onClick={async () => { if (await run(() => api(`/platform/customers/${renew.id}/licence`, { method: "PUT", body: lic }), "Licence updated.")) { setRenew(null); q.refetch(); } }}>Save licence</Button></>}>
        <LicenceForm value={lic} onChange={setLic} /></Modal>}
      {create && <Modal wide title="New organisation" subtitle="Creates a separate database for the organisation, adds its licence and its first administrator." onClose={() => setCreate(false)}
        footer={<><Button onClick={() => setCreate(false)}>Cancel</Button><Button variant="primary" onClick={async () => { if (await run(() => api("/platform/customers", { body: { ...org, ...lic } }), "Organisation created.")) { setCreate(false); q.refetch(); } }}>Create organisation</Button></>}>
        <div className="form-grid">
          <Field label="Organisation name" required><input className="input" value={org.name} onChange={(e) => setOrg({ ...org, name: e.target.value })} /></Field>
          <Field label="Short id" required hint="Lower-case letters and digits, e.g. acmehomes"><input className="input" value={org.id} onChange={(e) => setOrg({ ...org, id: e.target.value.toLowerCase().replace(/[^a-z0-9]/g, "") })} /></Field>
          <Field label="Initials"><input className="input" maxLength={8} value={org.short_name} onChange={(e) => setOrg({ ...org, short_name: e.target.value })} /></Field>
          <Field label="Region"><input className="input" value={org.region} onChange={(e) => setOrg({ ...org, region: e.target.value })} /></Field>
          <Field label="Time zone"><input className="input" value={org.timezone} onChange={(e) => setOrg({ ...org, timezone: e.target.value })} /></Field>
          <div />
          <Field label="Administrator name" required><input className="input" value={org.admin_name} onChange={(e) => setOrg({ ...org, admin_name: e.target.value })} /></Field>
          <Field label="Administrator email" required><input className="input" type="email" value={org.admin_email} onChange={(e) => setOrg({ ...org, admin_email: e.target.value })} /></Field>
          <Field label="Administrator first password" required hint="10+ characters with letters and numbers"><input className="input" type="password" value={org.admin_password} onChange={(e) => setOrg({ ...org, admin_password: e.target.value })} /></Field>
        </div>
        <LicenceForm value={lic} onChange={setLic} />
        <Note tone="neutral">The organisation starts with standard roles, departments, categories (Maintenance, Billing, Leasing, Complaint, General) and service level targets, all of which its administrator can change.</Note>
      </Modal>}
    </div>
  </Guard>;
}
