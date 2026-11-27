"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { PageHead } from "@/components/Shell";
import { Badge, Button, Empty, ErrorNote, Field, Icon, Loading, Modal, Panel, useRun } from "@/components/ui";
import { api } from "@/lib/api";
import { useCan, useMe, useProperties } from "@/lib/hooks";
import type { Property } from "@/lib/types";

type UnitRow = { id: number; code: string; block: string; floor: number | null; unit_type: string; status: string; occupants: { resident_id: number; name: string; lease: string }[] };

function PropertyModal({ existing, onClose }: { existing?: Property; onClose: () => void }) {
  const run = useRun();
  const qc = useQueryClient();
  const [f, setF] = useState({ code: existing?.code ?? "", name: existing?.name ?? "", address: existing?.address ?? "", city: existing?.city ?? "",
    property_type: existing?.property_type ?? "Residential community", office_phone: existing?.office_phone ?? "", active: existing?.active ?? true });
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return <Modal title={existing ? `Edit ${existing.name}` : "Add a property"} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button>
    <Button variant="primary" onClick={async () => {
      if (await run(() => existing ? api(`/properties/${existing.id}`, { method: "PUT", body: f }) : api("/properties", { body: f }), existing ? "Property updated." : "Property added.")) {
        qc.invalidateQueries({ queryKey: ["properties"] }); qc.invalidateQueries({ queryKey: ["me"] }); onClose(); }
    }}>Save</Button></>}>
    <div className="form-grid">
      <Field label="Name" required className="full"><input className="input" value={f.name} onChange={set("name")} /></Field>
      <Field label="Code" required hint="2–10 letters or digits; starts every ticket number (e.g. SOR-00101)"><input className="input" value={f.code} onChange={set("code")} maxLength={10} /></Field>
      <Field label="Type"><input className="input" value={f.property_type} onChange={set("property_type")} /></Field>
      <Field label="Address" className="full"><input className="input" value={f.address} onChange={set("address")} /></Field>
      <Field label="City"><input className="input" value={f.city} onChange={set("city")} /></Field>
      <Field label="Office phone"><input className="input" value={f.office_phone} onChange={set("office_phone")} /></Field>
    </div>
    {existing && <label className="checkbox"><input type="checkbox" checked={f.active} onChange={(e) => setF({ ...f, active: e.target.checked })} />Active (inactive properties stop accepting new tickets)</label>}
  </Modal>;
}

function Units({ p }: { p: Property }) {
  const can = useCan();
  const run = useRun();
  const qc = useQueryClient();
  const units = useQuery({ queryKey: ["units-full", p.id], queryFn: () => api<UnitRow[]>(`/properties/${p.id}/units`) });
  const areas = useQuery({ queryKey: ["areas", p.id], queryFn: () => api<{ id: number; name: string }[]>(`/properties/${p.id}/common-areas`) });
  const [unit, setUnit] = useState({ code: "", block: "", floor: "" });
  const [area, setArea] = useState("");
  const [filter, setFilter] = useState("");
  const shown = (units.data ?? []).filter((u) => !filter || u.code.toLowerCase().includes(filter.toLowerCase()) || u.occupants.some((o) => o.name.toLowerCase().includes(filter.toLowerCase())));
  return <div className="split-wide">
    <Panel title={`Units at ${p.name}`} subtitle={`${units.data?.length ?? "…"} units · ${(units.data ?? []).filter((u) => u.occupants.length).length} with an active lease`} tight
      action={<div className="search" style={{ width: 220 }}><Icon name="search" /><input className="input" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Unit or resident" aria-label="Filter units" /></div>}>
      {units.error ? <div style={{ padding: 16 }}><ErrorNote error={units.error} /></div> : !units.data ? <Loading /> : shown.length === 0 ? <Empty title="No units" /> :
        <div className="table-wrap" style={{ maxHeight: 520, overflowY: "auto" }}><table className="table"><thead><tr><th>Unit</th><th>Block</th><th className="num">Floor</th><th>Type</th><th>Current resident</th></tr></thead><tbody>
          {shown.map((u) => <tr key={u.id}><td className="cell-main">{u.code}</td><td>{u.block || "—"}</td><td className="num">{u.floor ?? "—"}</td><td>{u.unit_type || "—"}</td>
            <td>{u.occupants.length ? u.occupants.map((o) => <div key={o.resident_id}><a href={`/residents?id=${o.resident_id}`}>{o.name}</a> <span className="muted small">{o.lease}</span></div>) : <span className="muted">No active lease</span>}</td></tr>)}
        </tbody></table></div>}
    </Panel>
    <div className="stack">
      <Panel title="Common areas" subtitle="Shared spaces residents can report issues about">
        <div className="chips">{areas.data?.map((a) => <Badge key={a.id}>{a.name}</Badge>)}</div>
        {can("residents.manage") && <div className="row" style={{ marginTop: 12 }}><input className="input" style={{ flex: 1 }} value={area} onChange={(e) => setArea(e.target.value)} placeholder="e.g. Terrace garden" aria-label="New common area" />
          <Button disabled={area.trim().length < 2} onClick={async () => { if (await run(() => api(`/properties/${p.id}/common-areas`, { body: { name: area } }), "Common area added.")) { setArea(""); qc.invalidateQueries({ queryKey: ["areas", p.id] }); } }}>Add</Button></div>}
      </Panel>
      {can("residents.manage") && <Panel title="Add a unit">
        <div className="form-grid"><Field label="Unit code" required><input className="input" value={unit.code} onChange={(e) => setUnit({ ...unit, code: e.target.value })} placeholder="e.g. A-1301" /></Field>
          <Field label="Block / tower"><input className="input" value={unit.block} onChange={(e) => setUnit({ ...unit, block: e.target.value })} /></Field>
          <Field label="Floor"><input className="input" type="number" value={unit.floor} onChange={(e) => setUnit({ ...unit, floor: e.target.value })} /></Field></div>
        <div className="row" style={{ justifyContent: "flex-end", marginTop: 12 }}><Button variant="primary" disabled={!unit.code.trim()} onClick={async () => {
          if (await run(() => api(`/properties/${p.id}/units`, { body: { code: unit.code, block: unit.block, floor: unit.floor ? Number(unit.floor) : null } }), "Unit added.")) {
            setUnit({ code: "", block: "", floor: "" }); qc.invalidateQueries({ queryKey: ["units-full", p.id] }); qc.invalidateQueries({ queryKey: ["units", p.id] }); }
        }}>Add unit</Button></div>
      </Panel>}
    </div>
  </div>;
}

export default function Properties() {
  const can = useCan();
  const { data: me } = useMe();
  const props = useProperties();
  const [sel, setSel] = useState<number | null>(null);
  const [modal, setModal] = useState<Property | "new" | null>(null);
  const list = props.data ?? [];
  const current = list.find((p) => p.id === sel) ?? list[0];
  const limit = me?.licence?.max_sites ?? 0;
  return <div className="page">
    <PageHead title="Properties" subtitle={`${list.filter((p) => p.active).length} active${limit ? ` of ${limit} in your licence` : ""}`}
      actions={can("settings.manage") && <Button variant="primary" icon="plus" onClick={() => setModal("new")}>Add property</Button>} />
    {props.error ? <ErrorNote error={props.error} /> : !props.data ? <Loading /> : list.length === 0 ? <div className="panel"><Empty title="No properties yet">{can("settings.manage") ? "Add your first property to start logging tickets." : "You have not been given access to any property."}</Empty></div> : <>
      <section className="panel"><div className="table-wrap"><table className="table"><thead><tr><th>Property</th><th>Code</th><th>City</th><th className="num">Units</th><th className="num">Residents</th><th className="num">Open tickets</th><th>Status</th><th /></tr></thead><tbody>
        {list.map((p) => <tr key={p.id} className="click" onClick={() => setSel(p.id)} style={current?.id === p.id ? { background: "var(--accent-soft)" } : undefined}>
          <td><span className="cell-main">{p.name}</span><span className="cell-sub">{p.address}</span></td><td>{p.code}</td><td>{p.city || "—"}</td><td className="num">{p.units}</td><td className="num">{p.residents}</td><td className="num">{p.open_tickets}</td>
          <td>{p.active ? <Badge tone="ok">Active</Badge> : <Badge>Inactive</Badge>}</td>
          <td>{can("settings.manage") && <Button size="sm" variant="ghost" onClick={() => setModal(p)}>Edit</Button>}</td></tr>)}
      </tbody></table></div></section>
      {current && can("residents.view") && <Units key={current.id} p={current} />}
    </>}
    {modal && <PropertyModal existing={modal === "new" ? undefined : modal} onClose={() => setModal(null)} />}
  </div>;
}
