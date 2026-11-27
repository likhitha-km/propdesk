"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Badge, Button, Empty, ErrorNote, Field, Loading, Modal, Note, Panel, useRun } from "@/components/ui";
import { api } from "@/lib/api";
import { when } from "@/lib/format";
import { categoryTree, useCategories, useDepartments, useMe, useRoles } from "@/lib/hooks";
import { PRIORITIES, type Category, type Priority, type Role } from "@/lib/types";

/* ---------------- Organisation ---------------- */
type OrgSettings = { org_name: string; timezone: string; at_risk_percent: number; escalate_l2_after_mins: number; negative_alert_confidence: number;
  category_min_confidence: number; auto_close_after_days: number; reopen_window_days: number; default_max_open_per_staff: number };

export function OrganisationTab() {
  const run = useRun();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["org-settings"], queryFn: () => api<OrgSettings>("/settings") });
  const [f, setF] = useState<OrgSettings | null>(null);
  useEffect(() => { if (q.data) setF(q.data); }, [q.data]);
  if (q.error) return <ErrorNote error={q.error} />;
  if (!f) return <Loading />;
  const n = (k: keyof OrgSettings, scale = 1) => (e: { target: { value: string } }) => setF({ ...f, [k]: Number(e.target.value) / scale });
  return <Panel title="Organisation settings" action={<Button variant="primary" onClick={() => run(() => api("/settings", { method: "PUT", body: f }).then(() => qc.invalidateQueries()), "Settings saved.")}>Save</Button>}>
    <div className="form-grid">
      <Field label="Organisation name"><input className="input" value={f.org_name} onChange={(e) => setF({ ...f, org_name: e.target.value })} /></Field>
      <Field label="Time zone" hint="Used for report days and the morning report time"><input className="input" value={f.timezone} onChange={(e) => setF({ ...f, timezone: e.target.value })} /></Field>
      <Field label="“Due soon” warning" hint="Warn when this much of the resolution time has passed (%)"><input className="input" type="number" min={10} max={99} value={f.at_risk_percent} onChange={n("at_risk_percent")} /></Field>
      <Field label="Escalate to senior management after (minutes)" hint="If property management has not acknowledged the escalation"><input className="input" type="number" min={10} value={f.escalate_l2_after_mins} onChange={n("escalate_l2_after_mins")} /></Field>
      <Field label="Ask staff to check the category below (% sure)" hint="Lower values mean fewer checks but more mistakes"><input className="input" type="number" min={10} max={95} value={Math.round(f.category_min_confidence * 100)} onChange={n("category_min_confidence", 100)} /></Field>
      <Field label="Alert on unhappy residents above (% sure)" hint="Higher values mean fewer, more certain alerts"><input className="input" type="number" min={50} max={99} value={Math.round(f.negative_alert_confidence * 100)} onChange={n("negative_alert_confidence", 100)} /></Field>
      <Field label="Close resolved tickets automatically after (days)" hint="0 = never"><input className="input" type="number" min={0} max={60} value={f.auto_close_after_days} onChange={n("auto_close_after_days")} /></Field>
      <Field label="Allow reopening closed tickets for (days)"><input className="input" type="number" min={0} max={90} value={f.reopen_window_days} onChange={n("reopen_window_days")} /></Field>
      <Field label="Default most open tickets per person"><input className="input" type="number" min={1} max={100} value={f.default_max_open_per_staff} onChange={n("default_max_open_per_staff")} /></Field>
    </div>
  </Panel>;
}

/* ---------------- Roles ---------------- */
function RoleModal({ existing, onClose }: { existing?: Role; onClose: () => void }) {
  const run = useRun();
  const qc = useQueryClient();
  const catalogue = useMe().data?.permission_catalogue ?? [];
  const [f, setF] = useState({ name: existing?.name ?? "", description: existing?.description ?? "", permissions: existing?.permissions ?? ["residents.view"], property_scope: existing?.property_scope ?? "assigned" });
  const groups = [...new Set(catalogue.map((c) => c.group))];
  const toggle = (k: string) => setF({ ...f, permissions: f.permissions.includes(k) ? f.permissions.filter((x) => x !== k) : [...f.permissions, k] });
  return <Modal wide title={existing ? `Edit role: ${existing.name}` : "New role"} subtitle="Name the role in your own words and choose exactly what it can do." onClose={onClose}
    footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={f.name.trim().length < 2} onClick={async () => {
      if (await run(() => existing ? api(`/roles/${existing.id}`, { method: "PUT", body: f }) : api("/roles", { body: f }), "Role saved.")) { qc.invalidateQueries({ queryKey: ["roles"] }); qc.invalidateQueries({ queryKey: ["me"] }); onClose(); }
    }}>Save role</Button></>}>
    <div className="form-grid">
      <Field label="Role name" required><input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="e.g. Facility Supervisor" /></Field>
      <Field label="Property access"><select className="select" value={f.property_scope} disabled={existing?.is_protected} onChange={(e) => setF({ ...f, property_scope: e.target.value as "all" | "assigned" })}>
        <option value="assigned">Only the properties assigned to each person</option><option value="all">Every property</option></select></Field>
      <Field label="Responsibilities" className="full"><textarea className="textarea" rows={2} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
    </div>
    {existing?.is_protected && <Note tone="neutral">This is the owner role. It always keeps staff, role and settings management and access to every property, so your organisation can never be locked out.</Note>}
    {groups.map((g) => <div key={g}><strong className="small">{g}</strong><div className="perm-grid" style={{ marginTop: 6 }}>{catalogue.filter((c) => c.group === g).map((c) =>
      <label key={c.key} className="checkbox"><input type="checkbox" checked={f.permissions.includes(c.key)} onChange={() => toggle(c.key)} />{c.label}</label>)}</div></div>)}
  </Modal>;
}

export function RolesTab() {
  const roles = useRoles();
  const run = useRun();
  const qc = useQueryClient();
  const catalogue = useMe().data?.permission_catalogue ?? [];
  const [edit, setEdit] = useState<Role | "new" | null>(null);
  return <Panel title="Roles" subtitle="Rename roles, change their responsibilities or create new ones to match how your organisation works." tight action={<Button variant="primary" icon="plus" onClick={() => setEdit("new")}>New role</Button>}>
    {!roles.data ? <Loading /> : <div className="table-wrap"><table className="table"><thead><tr><th>Role</th><th>Property access</th><th>Can</th><th className="num">People</th><th /></tr></thead><tbody>
      {roles.data.map((r) => <tr key={r.id}><td><span className="cell-main">{r.name} {r.is_protected && <Badge tone="purple">Owner</Badge>}</span><span className="cell-sub">{r.description}</span></td>
        <td>{r.property_scope === "all" ? "Every property" : "Assigned properties"}</td>
        <td className="small" style={{ maxWidth: 360 }}>{r.permissions.length === catalogue.length ? "Everything" : catalogue.filter((c) => r.permissions.includes(c.key)).map((c) => c.label.split(" (")[0]).join("; ")}</td>
        <td className="num">{r.users}</td>
        <td className="nowrap"><Button size="sm" variant="ghost" onClick={() => setEdit(r)}>Edit</Button>
          {!r.is_protected && <Button size="sm" variant="ghost" disabled={r.users > 0} title={r.users ? "Move everyone to another role first" : undefined}
            onClick={() => confirm(`Remove the role ${r.name}?`) && run(() => api(`/roles/${r.id}`, { method: "DELETE" }).then(() => qc.invalidateQueries({ queryKey: ["roles"] })), "Role removed.")}>Remove</Button>}</td></tr>)}
    </tbody></table></div>}
    {edit && <RoleModal existing={edit === "new" ? undefined : edit} onClose={() => setEdit(null)} />}
  </Panel>;
}

/* ---------------- Departments ---------------- */
export function DepartmentsTab() {
  const depts = useDepartments();
  const run = useRun();
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const save = (id: number | null, body: object) => run(() => (id ? api(`/departments/${id}`, { method: "PUT", body }) : api("/departments", { body })).then(() => qc.invalidateQueries({ queryKey: ["departments"] })), "Saved.");
  return <Panel title="Departments and teams" subtitle="Each category has a usual department; allocation uses it to find a team member." tight>
    {!depts.data ? <Loading /> : <div className="table-wrap"><table className="table"><thead><tr><th>Department</th><th>Status</th><th /></tr></thead><tbody>
      {depts.data.map((d) => <tr key={d.id}><td className="cell-main">{d.name}</td><td>{d.active ? <Badge tone="ok">Active</Badge> : <Badge>Inactive</Badge>}</td>
        <td className="nowrap"><Button size="sm" variant="ghost" onClick={() => { const n = prompt("Department name", d.name); if (n) save(d.id, { name: n, description: d.description, active: d.active }); }}>Rename</Button>
          <Button size="sm" variant="ghost" onClick={() => save(d.id, { name: d.name, description: d.description, active: !d.active })}>{d.active ? "Deactivate" : "Activate"}</Button></td></tr>)}
    </tbody></table></div>}
    <div className="row" style={{ padding: 14 }}><input className="input" style={{ flex: 1 }} value={name} onChange={(e) => setName(e.target.value)} placeholder="New department name" aria-label="New department name" />
      <Button disabled={name.trim().length < 2} onClick={async () => { if (await save(null, { name })) setName(""); }}>Add department</Button></div>
  </Panel>;
}

/* ---------------- Categories ---------------- */
function CategoryModal({ existing, parentId, onClose }: { existing?: Category; parentId: number | null; onClose: () => void }) {
  const run = useRun();
  const qc = useQueryClient();
  const depts = useDepartments().data ?? [];
  const [f, setF] = useState({ name: existing?.name ?? "", parent_id: existing?.parent_id ?? parentId, description: existing?.description ?? "", department_id: existing?.department_id ?? null,
    default_priority: existing?.default_priority ?? "Normal" as Priority, active: existing?.active ?? true, sort_order: existing?.sort_order ?? 0 });
  return <Modal title={existing ? `Edit ${existing.name}` : f.parent_id ? "New sub-category" : "New category"} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button>
    <Button variant="primary" disabled={f.name.trim().length < 2} onClick={async () => {
      if (await run(() => existing ? api(`/categories/${existing.id}`, { method: "PUT", body: f }) : api("/categories", { body: f }), "Category saved.")) { qc.invalidateQueries({ queryKey: ["categories"] }); onClose(); }
    }}>Save</Button></>}>
    <Field label="Name" required><input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
    <Field label="What it covers" hint="Plain words such as “a water leak, dripping pipe or flooding”. PropDesk uses this to recognise the category in call notes."><input className="input" value={f.description} maxLength={300} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
    <div className="form-grid">
      <Field label="Usual department"><select className="select" value={f.department_id ?? ""} onChange={(e) => setF({ ...f, department_id: e.target.value ? Number(e.target.value) : null })}><option value="">None</option>{depts.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
      <Field label="Starting priority" hint="Raised automatically when the notes show urgency"><select className="select" value={f.default_priority} onChange={(e) => setF({ ...f, default_priority: e.target.value as Priority })}>{PRIORITIES.map((p) => <option key={p}>{p}</option>)}</select></Field>
    </div>
    <label className="checkbox"><input type="checkbox" checked={f.active} onChange={(e) => setF({ ...f, active: e.target.checked })} />Available for new tickets</label>
  </Modal>;
}

export function CategoriesTab() {
  const tree = categoryTree(useCategories().data);
  const depts = useDepartments().data ?? [];
  const [edit, setEdit] = useState<{ c?: Category; parent: number | null } | null>(null);
  const dept = (id: number | null) => depts.find((d) => d.id === id)?.name ?? "—";
  return <Panel title="Categories" subtitle="Your own categories and sub-categories. Old categories can be switched off without losing history." tight action={<Button variant="primary" icon="plus" onClick={() => setEdit({ parent: null })}>New category</Button>}>
    {tree.length === 0 ? <Empty title="No categories" /> : <div className="table-wrap"><table className="table"><thead><tr><th>Category</th><th>What it covers</th><th>Department</th><th>Starting priority</th><th /></tr></thead><tbody>
      {tree.map((c) => [<tr key={c.id} style={{ background: "var(--surface-2)" }}><td className="cell-main">{c.name} {!c.active && <Badge>Off</Badge>}</td><td className="small">{c.description}</td><td>{dept(c.department_id)}</td><td>{c.default_priority}</td>
        <td className="nowrap"><Button size="sm" variant="ghost" onClick={() => setEdit({ c, parent: null })}>Edit</Button><Button size="sm" variant="ghost" onClick={() => setEdit({ parent: c.id })}>Add sub-category</Button></td></tr>,
        ...c.children.map((s) => <tr key={s.id}><td style={{ paddingLeft: 28 }}>{s.name} {!s.active && <Badge>Off</Badge>}</td><td className="small">{s.description}</td><td>{dept(s.department_id)}</td><td>{s.default_priority}</td>
          <td><Button size="sm" variant="ghost" onClick={() => setEdit({ c: s, parent: c.id })}>Edit</Button></td></tr>)])}
    </tbody></table></div>}
    {edit && <CategoryModal existing={edit.c} parentId={edit.parent} onClose={() => setEdit(null)} />}
  </Panel>;
}

/* ---------------- Service levels ---------------- */
type Policy = { category_id: number | null; priority: Priority; respond_mins: number; resolve_mins: number };
export function ServiceLevelsTab() {
  const run = useRun();
  const qc = useQueryClient();
  const tree = categoryTree(useCategories().data);
  const q = useQuery({ queryKey: ["sla-policies"], queryFn: () => api<Policy[]>("/sla-policies") });
  const [rows, setRows] = useState<Policy[] | null>(null);
  const [addCat, setAddCat] = useState("");
  useEffect(() => { if (q.data) setRows(q.data); }, [q.data]);
  if (!rows) return <Loading />;
  const cats = [null, ...[...new Set(rows.filter((r) => r.category_id !== null).map((r) => r.category_id))]];
  const get = (c: number | null, p: Priority) => rows.find((r) => r.category_id === c && r.priority === p);
  const set = (c: number | null, p: Priority, k: "respond_mins" | "resolve_mins", hours: string) => {
    const v = Math.round(Number(hours) * 60);
    const ex = get(c, p);
    setRows(ex ? rows.map((r) => (r === ex ? { ...r, [k]: v } : r)) : [...rows, { category_id: c, priority: p, respond_mins: 60, resolve_mins: 480, [k]: v }]);
  };
  const name = (id: number | null) => id === null ? "All categories (default)" : tree.flatMap((c) => [c, ...c.children]).find((c) => c.id === id)?.name ?? "Category";
  return <Panel title="Service level targets" subtitle="First response and resolution targets in hours. A category row overrides the default for that category. Time on hold is not counted." tight
    action={<Button variant="primary" onClick={() => run(() => api("/sla-policies", { method: "PUT", body: { policies: rows } }).then(() => qc.invalidateQueries({ queryKey: ["sla-policies"] })), "Targets saved. New and reclassified tickets use them.")}>Save targets</Button>}>
    <div className="table-wrap"><table className="table"><thead><tr><th>Applies to</th>{PRIORITIES.map((p) => <th key={p}>{p}<span className="cell-sub">respond / resolve (h)</span></th>)}<th /></tr></thead><tbody>
      {cats.map((c) => <tr key={c ?? "default"}><td className="cell-main">{name(c)}</td>{PRIORITIES.map((p) => { const r = get(c, p); return <td key={p}>
        {r || c === null ? <div className="row" style={{ flexWrap: "nowrap" }}><input className="input" style={{ width: 70 }} type="number" min={0.05} step={0.25} value={r ? +(r.respond_mins / 60).toFixed(2) : ""} onChange={(e) => set(c, p, "respond_mins", e.target.value)} aria-label={`${name(c)} ${p} respond hours`} />
          <input className="input" style={{ width: 70 }} type="number" min={0.05} step={0.5} value={r ? +(r.resolve_mins / 60).toFixed(2) : ""} onChange={(e) => set(c, p, "resolve_mins", e.target.value)} aria-label={`${name(c)} ${p} resolve hours`} /></div>
          : <Button size="sm" variant="ghost" onClick={() => setRows([...rows, { ...(get(null, p) as Policy), category_id: c }])}>Override</Button>}</td>; })}
        <td>{c !== null && <Button size="sm" variant="ghost" onClick={() => setRows(rows.filter((r) => r.category_id !== c))}>Remove</Button>}</td></tr>)}
    </tbody></table></div>
    <div className="row" style={{ padding: 14 }}><select className="select" style={{ width: 280 }} value={addCat} onChange={(e) => setAddCat(e.target.value)} aria-label="Category to override"><option value="">Add targets for a category…</option>
      {tree.flatMap((c) => [c, ...c.children]).filter((c) => !cats.includes(c.id)).map((c) => <option key={c.id} value={c.id}>{c.parent_id ? "— " : ""}{c.name}</option>)}</select>
      <Button disabled={!addCat} onClick={() => { const id = Number(addCat); setRows([...rows, ...PRIORITIES.map((p) => ({ ...(get(null, p) as Policy), category_id: id }))]); setAddCat(""); }}>Add</Button></div>
  </Panel>;
}

/* ---------------- Decline reasons ---------------- */
export function DeclineReasonsTab() {
  const run = useRun();
  const q = useQuery({ queryKey: ["decline-reasons-all"], queryFn: () => api<{ id: number; label: string; active: boolean }[]>("/settings/decline-reasons") });
  const [label, setLabel] = useState("");
  const save = (id: number | null, body: object) => run(() => (id ? api(`/settings/decline-reasons/${id}`, { method: "PUT", body }) : api("/settings/decline-reasons", { body })).then(() => q.refetch()), "Saved.");
  return <Panel title="Reasons staff can give for passing a ticket on" tight>
    {!q.data ? <Loading /> : <div className="table-wrap"><table className="table"><tbody>{q.data.map((r) => <tr key={r.id}><td>{r.label}</td><td>{r.active ? <Badge tone="ok">In use</Badge> : <Badge>Off</Badge>}</td>
      <td><Button size="sm" variant="ghost" onClick={() => save(r.id, { label: r.label, active: !r.active })}>{r.active ? "Switch off" : "Switch on"}</Button></td></tr>)}</tbody></table></div>}
    <div className="row" style={{ padding: 14 }}><input className="input" style={{ flex: 1 }} value={label} onChange={(e) => setLabel(e.target.value)} placeholder="New reason" aria-label="New reason" />
      <Button disabled={label.trim().length < 3} onClick={async () => { if (await save(null, { label })) setLabel(""); }}>Add reason</Button></div>
  </Panel>;
}

/* ---------------- Audit history ---------------- */
export function AuditTab() {
  const [page, setPage] = useState(1);
  const q = useQuery({ queryKey: ["audit", page], queryFn: () => api<{ total: number; items: { id: number; at: string; actor: string; action: string; entity: string; entity_id: string; summary: string }[] }>("/audit", { query: { page } }) });
  return <Panel title="Audit history" subtitle="Changes to settings, staff, roles, allocation and important ticket actions." tight>
    {q.error ? <div style={{ padding: 16 }}><ErrorNote error={q.error} /></div> : !q.data ? <Loading /> : q.data.items.length === 0 ? <Empty title="Nothing recorded yet" /> :
      <div className="table-wrap"><table className="table"><thead><tr><th>When</th><th>Who</th><th>What</th></tr></thead><tbody>
        {q.data.items.map((a) => <tr key={a.id}><td className="nowrap">{when(a.at)}</td><td>{a.actor}</td><td>{a.summary || a.action}</td></tr>)}</tbody></table></div>}
    {q.data && q.data.total > 50 && <div className="pager"><span>Page {page}</span><div className="row"><Button size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Newer</Button><Button size="sm" disabled={page * 50 >= q.data.total} onClick={() => setPage(page + 1)}>Older</Button></div></div>}
  </Panel>;
}
