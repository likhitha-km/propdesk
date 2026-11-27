"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Guard, PageHead } from "@/components/Shell";
import { Badge, Button, Empty, ErrorNote, Field, Loading, Modal, Panel, useRun } from "@/components/ui";
import { api } from "@/lib/api";
import { AVAILABILITY_LABEL, availabilityTone } from "@/lib/format";
import { categoryTree, useCan, useCategories, useDepartments, useMe, useProperties, useRules, useStaff } from "@/lib/hooks";
import { PRIORITIES, type Rule } from "@/lib/types";

type Preview = { assignee_id: number | null; backup_id: number | null; explanation: string; candidates: { user_id: number; name: string; eligible: boolean; reasons: string[]; source: string; open_count: number }[] };

function RuleModal({ existing, onClose }: { existing?: Rule; onClose: () => void }) {
  const run = useRun();
  const qc = useQueryClient();
  const { data: me } = useMe();
  const props = useProperties().data ?? [];
  const tree = categoryTree(useCategories().data?.filter((c) => c.active));
  const depts = useDepartments().data ?? [];
  const staff = (useStaff().data ?? []).filter((s) => s.active);
  const workers = staff.filter((s) => s.role.receives_tickets);
  const [f, setF] = useState<Omit<Rule, "id">>(existing ?? { name: "", property_id: me?.user?.scope_all ? null : props[0]?.id ?? null, category_id: null, department_id: null,
    primary_user_id: null, backup_user_ids: [], use_team_pool: true, manager_user_id: null, position: 0, active: true });
  const covers = (id: number) => { const s = staff.find((x) => x.id === id); return !f.property_id || !s || s.all_properties || s.property_ids.includes(f.property_id); };
  const num = (v: string) => (v ? Number(v) : null);
  return <Modal wide title={existing ? "Edit allocation rule" : "New allocation rule"} subtitle="Tickets for this property and category go to the first available person in the order below." onClose={onClose}
    footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" onClick={async () => {
      if (await run(() => existing ? api(`/allocation-rules/${existing.id}`, { method: "PUT", body: f }) : api("/allocation-rules", { body: f }), "Rule saved.")) { qc.invalidateQueries({ queryKey: ["rules"] }); onClose(); }
    }}>Save rule</Button></>}>
    <div className="form-grid">
      <Field label="Rule name" className="full"><input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="e.g. Sorrel Oaks plumbing" /></Field>
      <Field label="Property"><select className="select" value={f.property_id ?? ""} onChange={(e) => setF({ ...f, property_id: num(e.target.value) })}>
        {me?.user?.scope_all && <option value="">Any property</option>}{props.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
      <Field label="Category"><select className="select" value={f.category_id ?? ""} onChange={(e) => setF({ ...f, category_id: num(e.target.value) })}><option value="">Any category</option>
        {tree.map((c) => <optgroup key={c.id} label={c.name}><option value={c.id}>{c.name} (all)</option>{c.children.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</optgroup>)}</select></Field>
      <Field label="Primary contact" hint="Gets the ticket when available"><select className="select" value={f.primary_user_id ?? ""} onChange={(e) => setF({ ...f, primary_user_id: num(e.target.value) })}><option value="">None</option>
        {workers.map((s) => <option key={s.id} value={s.id}>{s.name}{covers(s.id) ? "" : " (does not cover this property)"}</option>)}</select></Field>
      <Field label="Escalation manager" hint="Alerted when nobody is available"><select className="select" value={f.manager_user_id ?? ""} onChange={(e) => setF({ ...f, manager_user_id: num(e.target.value) })}><option value="">Property managers</option>
        {staff.filter((s) => !s.role.receives_tickets).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
    </div>
    <Field label="Backups, in order" hint="Used when the primary contact is busy, on leave, off duty, at their workload limit or declines">
      <div className="stack" style={{ gap: 6 }}>{f.backup_user_ids.map((id, i) => <div key={id} className="row"><Badge>{i + 1}</Badge><span style={{ flex: 1 }}>{staff.find((s) => s.id === id)?.name}</span>
        <Button size="sm" variant="ghost" disabled={i === 0} onClick={() => { const b = [...f.backup_user_ids]; [b[i - 1], b[i]] = [b[i], b[i - 1]]; setF({ ...f, backup_user_ids: b }); }}>Move up</Button>
        <Button size="sm" variant="ghost" onClick={() => setF({ ...f, backup_user_ids: f.backup_user_ids.filter((x) => x !== id) })}>Remove</Button></div>)}
        <select className="select" value="" onChange={(e) => e.target.value && setF({ ...f, backup_user_ids: [...f.backup_user_ids, Number(e.target.value)] })}>
          <option value="">Add a backup…</option>{workers.filter((s) => s.id !== f.primary_user_id && !f.backup_user_ids.includes(s.id)).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></div>
    </Field>
    <div className="form-grid">
      <label className="checkbox"><input type="checkbox" checked={f.use_team_pool} onChange={(e) => setF({ ...f, use_team_pool: e.target.checked })} />If none of them is available, give it to the least busy person in the team</label>
      <Field label="Team"><select className="select" value={f.department_id ?? ""} onChange={(e) => setF({ ...f, department_id: num(e.target.value) })}><option value="">The category&apos;s usual department</option>
        {depts.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
      <label className="checkbox"><input type="checkbox" checked={f.active} onChange={(e) => setF({ ...f, active: e.target.checked })} />Rule is active</label>
    </div>
  </Modal>;
}

function Tester() {
  const props = useProperties().data ?? [];
  const tree = categoryTree(useCategories().data?.filter((c) => c.active));
  const [f, setF] = useState({ property_id: 0, category_id: 0, priority: "Normal" });
  const pid = f.property_id || props[0]?.id;
  const cid = f.category_id || tree[0]?.id;
  const q = useQuery({ queryKey: ["alloc-test", pid, cid, f.priority], enabled: !!pid && !!cid,
    queryFn: () => api<Preview>("/allocation/preview", { body: { property_id: pid, category_id: cid, priority: f.priority } }) });
  return <Panel title="Who would get a ticket right now?" subtitle="Uses each person's current availability and workload">
    <div className="row" style={{ marginBottom: 12 }}>
      <select className="select" style={{ width: 240 }} value={pid ?? ""} onChange={(e) => setF({ ...f, property_id: Number(e.target.value) })} aria-label="Property">{props.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
      <select className="select" style={{ width: 220 }} value={cid ?? ""} onChange={(e) => setF({ ...f, category_id: Number(e.target.value) })} aria-label="Category">{tree.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
      <select className="select" style={{ width: 140 }} value={f.priority} onChange={(e) => setF({ ...f, priority: e.target.value })} aria-label="Priority">{PRIORITIES.map((p) => <option key={p}>{p}</option>)}</select>
    </div>
    {q.data && <div className="stack" style={{ gap: 8 }}><div className="note t-info">{q.data.explanation}</div>
      <div className="chips">{q.data.candidates.slice(0, 8).map((c) => <span key={c.user_id} className={`badge ${c.eligible ? "t-ok" : "t-neutral"}`} title={c.eligible ? "Can take it" : c.reasons.join(", ")}>
        {c.name} · {c.source === "primary" ? "primary" : c.source === "backup" ? "backup" : "team"} · {c.eligible ? `${c.open_count} open` : c.reasons.map((r) => AVAILABILITY_LABEL[r] ?? r).join(", ")}</span>)}</div></div>}
  </Panel>;
}

export default function AllocationPage() {
  const can = useCan();
  const run = useRun();
  const qc = useQueryClient();
  const rules = useRules();
  const props = useProperties().data ?? [];
  const cats = useCategories().data ?? [];
  const staff = useStaff().data ?? [];
  const [edit, setEdit] = useState<Rule | "new" | null>(null);
  const name = (id: number | null) => staff.find((s) => s.id === id)?.name ?? "—";
  const person = (id: number | null) => { const s = staff.find((x) => x.id === id); return s ? <span className="nowrap">{s.name} <Badge tone={availabilityTone(s.availability)} dot>{AVAILABILITY_LABEL[s.availability]}</Badge></span> : "—"; };
  return <Guard allow={can("allocation.manage")}>
    <div className="page">
      <PageHead title="Allocation rules" subtitle="Decide who receives tickets for each property and category, with backups when someone is unavailable." actions={<Button variant="primary" icon="plus" onClick={() => setEdit("new")}>New rule</Button>} />
      <Tester />
      <div>
        <section className="panel">
          {rules.error ? <div style={{ padding: 16 }}><ErrorNote error={rules.error} /></div> : !rules.data ? <Loading /> : rules.data.length === 0 ? <Empty title="No allocation rules yet">Without rules, tickets go to the least busy available person with the right skill.</Empty> :
            <div className="table-wrap"><table className="table"><thead><tr><th>Property</th><th>Category</th><th>Primary</th><th>Backups</th><th>Then</th><th>Status</th><th /></tr></thead><tbody>
              {rules.data.map((r) => <tr key={r.id}>
                <td>{r.property_id ? props.find((p) => p.id === r.property_id)?.name : "Any property"}</td>
                <td>{r.category_id ? cats.find((c) => c.id === r.category_id)?.name : "Any category"}</td>
                <td>{person(r.primary_user_id)}</td>
                <td className="small">{r.backup_user_ids.map(name).join(" → ") || "—"}</td>
                <td className="small nowrap">{r.use_team_pool ? "Least busy in team" : "Unassigned queue"}{r.manager_user_id ? <span className="cell-sub">Alerts {name(r.manager_user_id)}</span> : null}</td>
                <td>{r.active ? <Badge tone="ok">Active</Badge> : <Badge>Paused</Badge>}</td>
                <td className="nowrap"><Button size="sm" variant="ghost" onClick={() => setEdit(r)}>Edit</Button>
                  <Button size="sm" variant="ghost" onClick={() => confirm("Remove this rule?") && run(() => api(`/allocation-rules/${r.id}`, { method: "DELETE" }).then(() => qc.invalidateQueries({ queryKey: ["rules"] })), "Rule removed.")}>Remove</Button></td>
              </tr>)}</tbody></table></div>}
        </section>
      </div>
      {edit && <RuleModal existing={edit === "new" ? undefined : edit} onClose={() => setEdit(null)} />}
    </div>
  </Guard>;
}
