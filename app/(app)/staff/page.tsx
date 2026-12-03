"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Guard, PageHead } from "@/components/Shell";
import { Badge, Button, Empty, ErrorNote, Field, Icon, Loading, Modal, MultiSelect, Note, useRun } from "@/components/ui";
import { api } from "@/lib/api";
import { AvailabilityModal } from "@/components/AvailabilityModal";
import { AVAILABILITY_LABEL, availabilityTone, when } from "@/lib/format";
import { categoryTree, useCan, useCategories, useDepartments, useMe, useProperties, useRoles, useStaff } from "@/lib/hooks";
import { propertyOptions } from "@/lib/options";
import type { Staff } from "@/lib/types";

function StaffModal({ existing, onClose }: { existing?: Staff; onClose: () => void }) {
  const run = useRun();
  const qc = useQueryClient();
  const roles = useRoles().data ?? [];
  const depts = useDepartments().data ?? [];
  const props = useProperties().data ?? [];
  const tree = categoryTree(useCategories().data?.filter((c) => c.active));
  const [temp, setTemp] = useState<string | null>(null);
  const [f, setF] = useState({ full_name: existing?.name ?? "", email: existing?.email ?? "", phone: existing?.phone ?? "", title: existing?.title ?? "",
    role_id: existing?.role.id ?? 0, department_id: existing?.department?.id ?? 0, property_ids: existing?.property_ids ?? [], skill_category_ids: existing?.skill_category_ids ?? [],
    max_open_tickets: existing?.max_open_tickets ?? "", active: existing?.active ?? true });
  const role = roles.find((r) => r.id === f.role_id);
  const toggle = (k: "property_ids" | "skill_category_ids", id: number) => setF({ ...f, [k]: f[k].includes(id) ? f[k].filter((x) => x !== id) : [...f[k], id] });
  if (temp) return <Modal title="Staff member added" onClose={onClose} footer={<Button variant="primary" onClick={onClose}>Done</Button>}>
    <Note tone="ok">Share this temporary password with {f.full_name} privately. They will be asked to choose their own password when they first sign in.</Note>
    <div className="picked" style={{ fontSize: 18, fontWeight: 600, justifyContent: "center", userSelect: "all" }}>{temp}</div>
  </Modal>;
  return <Modal wide title={existing ? `Edit ${existing.name}` : "Add a staff member"} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button>
    <Button variant="primary" disabled={!f.full_name || !f.email || !f.role_id} onClick={async () => {
      const body = { ...f, department_id: f.department_id || null, max_open_tickets: f.max_open_tickets === "" ? null : Number(f.max_open_tickets) };
      let pw: string | null = null;
      const ok = await run(async () => { const r = await api<{ temporary_password?: string | null }>(existing ? `/staff/${existing.id}` : "/staff", { method: existing ? "PUT" : "POST", body }); pw = r.temporary_password ?? null; },
        existing ? "Staff member updated." : "Staff member added.");
      if (ok) { qc.invalidateQueries({ queryKey: ["staff"] }); if (pw) setTemp(pw); else onClose(); }
    }}>Save</Button></>}>
    <div className="form-grid">
      <Field label="Full name" required><input className="input" value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
      <Field label="Work email" required hint={existing ? "Used to sign in; cannot be changed" : "Used to sign in"}><input className="input" type="email" value={f.email} disabled={!!existing} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
      <Field label="Phone"><input className="input" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></Field>
      <Field label="Job title"><input className="input" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} placeholder="e.g. Plumber, Lift AMC" /></Field>
      <Field label="Role" required hint={role?.description}><select className="select" value={f.role_id} onChange={(e) => setF({ ...f, role_id: Number(e.target.value) })}><option value={0}>Choose…</option>{roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></Field>
      <Field label="Department"><select className="select" value={f.department_id} onChange={(e) => setF({ ...f, department_id: Number(e.target.value) })}><option value={0}>None</option>{depts.filter((d) => d.active).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
      <Field label="Most open tickets at once" hint="Leave empty for the organisation default"><input className="input" type="number" min={1} max={100} value={f.max_open_tickets} onChange={(e) => setF({ ...f, max_open_tickets: e.target.value })} /></Field>
      {existing && <label className="checkbox" style={{ alignSelf: "end" }}><input type="checkbox" checked={f.active} onChange={(e) => setF({ ...f, active: e.target.checked })} />Active (inactive staff cannot sign in)</label>}
    </div>
    {role?.property_scope === "all" ? <Note tone="neutral">This role can see every property.</Note> :
      <Field label="Properties covered" required><div className="chips">{props.map((p) => <button key={p.id} className={`chip ${f.property_ids.includes(p.id) ? "on" : ""}`} onClick={() => toggle("property_ids", p.id)}>{f.property_ids.includes(p.id) && <Icon name="check" size={12} />}{p.name}</button>)}</div></Field>}
    {(!role || role.permissions.includes("tickets.work")) && <Field label="Can handle these categories" hint="Used to find the right person when there is no specific allocation rule">
      <div className="chips">{tree.map((c) => <button key={c.id} className={`chip ${f.skill_category_ids.includes(c.id) ? "on" : ""}`} onClick={() => toggle("skill_category_ids", c.id)}>{f.skill_category_ids.includes(c.id) && <Icon name="check" size={12} />}{c.name}</button>)}</div></Field>}
  </Modal>;
}

export default function StaffPage() {
  const can = useCan();
  const run = useRun();
  const { data: me } = useMe();
  const staff = useStaff();
  const props = useProperties().data ?? [];
  const depts = (useDepartments().data ?? []).filter((d) => d.active);
  const tree = categoryTree(useCategories().data);
  const [avail, setAvail] = useState<Staff | null>(null);
  const [edit, setEdit] = useState<Staff | "new" | null>(null);
  const [filter, setFilter] = useState({ q: "", who: "field", property: [] as string[], department: [] as string[] });
  const list = (staff.data ?? []).filter((s) => (filter.who === "all" || (filter.who === "field" ? s.role.receives_tickets && s.active : !s.active))
    && (!filter.q || `${s.name} ${s.title} ${s.department?.name ?? ""}`.toLowerCase().includes(filter.q.toLowerCase()))
    && (!filter.property.length || s.all_properties || s.property_ids.some((id) => filter.property.includes(String(id))))
    && (!filter.department.length || (!!s.department && filter.department.includes(String(s.department.id)))));
  const allowed = ["staff.manage", "tickets.assign", "allocation.manage", "dashboard.view"].some(can);
  const catName = (id: number) => tree.find((c) => c.id === id)?.name;
  const available = (staff.data ?? []).filter((s) => s.role.receives_tickets && s.active && s.availability === "available").length;
  return <Guard allow={allowed}>
    <div className="page">
      <PageHead title="Staff & availability" subtitle={`${available} people available to take tickets right now`} actions={can("staff.manage") && <Button variant="primary" icon="plus" onClick={() => setEdit("new")}>Add staff member</Button>} />
      <section className="panel">
        <div className="toolbar">
          <div className="search"><Icon name="search" /><input className="input" value={filter.q} onChange={(e) => setFilter({ ...filter, q: e.target.value })} placeholder="Name, job title or department" aria-label="Search staff" /></div>
          <div className="seg">{[["field", "Receive tickets"], ["all", "Everyone"], ["inactive", "Inactive"]].map(([k, l]) => <button key={k} className={filter.who === k ? "on" : ""} onClick={() => setFilter({ ...filter, who: k })}>{l}</button>)}</div>
          {props.length > 1 && <MultiSelect label="Property" allLabel="All properties" noun="properties" options={propertyOptions(props)} value={filter.property} onChange={(v) => setFilter({ ...filter, property: v })} />}
          {depts.length > 1 && <MultiSelect label="Department" allLabel="All departments" noun="departments" options={depts.map((d) => ({ value: String(d.id), label: d.name }))} value={filter.department} onChange={(v) => setFilter({ ...filter, department: v })} />}
        </div>
        {staff.error ? <div style={{ padding: 16 }}><ErrorNote error={staff.error} /></div> : !staff.data ? <Loading /> : list.length === 0 ? <Empty title="No staff match" /> :
          <div className="table-wrap"><table className="table"><thead><tr><th>Name</th><th>Role / department</th><th>Handles</th><th>Availability</th><th className="num">Open</th><th className="num">Resolved (30 days)</th><th>Last assigned</th><th /></tr></thead><tbody>
            {list.map((s) => <tr key={s.id}>
              <td><span className="cell-main">{s.name}</span><span className="cell-sub">{s.title || s.email}</span></td>
              <td><span>{s.role.name}</span><span className="cell-sub">{s.department?.name ?? "—"}</span></td>
              <td style={{ maxWidth: 220 }}><span className="small">{s.skill_category_ids.map(catName).filter(Boolean).join(", ") || "—"}</span>
                <span className="cell-sub">{s.all_properties ? "All properties" : s.property_ids.map((id) => props.find((p) => p.id === id)?.code).filter(Boolean).join(", ")}</span></td>
              <td><Badge tone={availabilityTone(s.availability)} dot>{AVAILABILITY_LABEL[s.availability]}</Badge>{s.availability_until && <span className="cell-sub">until {when(s.availability_until)}</span>}{s.availability_note && <span className="cell-sub">{s.availability_note}</span>}</td>
              <td className="num">{s.open_tickets}{s.max_open_tickets ? <span className="muted"> / {s.max_open_tickets}</span> : ""}</td>
              <td className="num">{s.resolved_30d}{s.resolved_30d ? <span className="cell-sub">{Math.round((s.resolved_on_time_30d / s.resolved_30d) * 100)}% on time</span> : ""}</td>
              <td className="nowrap">{s.last_assigned_at ? when(s.last_assigned_at) : "—"}</td>
              <td className="nowrap">{(can("staff.manage") || s.id === me?.user?.id) && <Button size="sm" variant="ghost" onClick={() => setAvail(s)}>Availability</Button>}
                {can("staff.manage") && <><Button size="sm" variant="ghost" onClick={() => setEdit(s)}>Edit</Button>
                  <Button size="sm" variant="ghost" onClick={() => { if (confirm(`Reset the password for ${s.name}? They will be signed out.`)) run(async () => { const r = await api<{ temporary_password: string }>(`/staff/${s.id}/reset-password`, { body: {} }); alert(`Temporary password for ${s.name}: ${r.temporary_password}\nShare it privately.`); }); }}>Reset password</Button></>}</td>
            </tr>)}</tbody></table></div>}
      </section>
      {avail && <AvailabilityModal s={avail} onClose={() => setAvail(null)} />}
      {edit && <StaffModal existing={edit === "new" ? undefined : edit} onClose={() => setEdit(null)} />}
    </div>
  </Guard>;
}
