"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { ContentsEditor, contentsProblem, describeContents, useReportSetup } from "@/components/ReportContents";
import { Guard, PageHead } from "@/components/Shell";
import { Badge, Button, CheckGroup, Empty, ErrorNote, Field, Icon, Loading, Modal, MultiSelect, Panel, Tabs, useRun } from "@/components/ui";
import { api, download } from "@/lib/api";
import { dateOnly, isoDate, num, pct, when } from "@/lib/format";
import { categoryTree, useCan, useCategories, useMe, useProperties } from "@/lib/hooks";
import { propertyOptions } from "@/lib/options";
import type { ReportContents, ReportLayout, ReportSetup } from "@/lib/types";

type Run = { id: number; kind: "daily" | "monthly" | "custom"; period_start: string; period_end: string; title: string; totals: Record<string, number | null>;
  filters: string; contents_label: string; generated_at: string; generated_by: string; xlsx_bytes: number | null; pdf_bytes: number | null };

const size = (b: number) => (b > 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`);

export default function Reports() {
  const can = useCan();
  const { data: me } = useMe();
  const setup = useReportSetup();
  const [view, setView] = useState<"reports" | "setup">("reports");
  const tz = me?.organisation?.timezone;
  const configure = !!setup.data?.can_configure;
  return <Guard allow={can("reports.view")}>
    <div className="page">
      <PageHead title="Reports" subtitle={`Daily and monthly reports are created automatically each morning${tz ? ` (${tz} time)` : ""}. You can also create one at any time.`} />
      {configure && <section className="panel"><Tabs value={view} onChange={setView} tabs={[["reports", "Reports"], ["setup", "Layouts & automatic reports"]]} /></section>}
      {view === "setup" && configure && setup.data ? <SetupView setup={setup.data} /> : <ReportsView setup={setup.data} />}
    </div>
  </Guard>;
}

function ReportsView({ setup }: { setup?: ReportSetup }) {
  const [kind, setKind] = useState<"" | "daily" | "monthly" | "custom">("");
  const list = useQuery({ queryKey: ["reports", kind], queryFn: () => api<{ total: number; items: Run[] }>("/reports", { query: { kind } }) });
  return <div className="split">
    <section className="panel">
      <Tabs value={kind} onChange={setKind} tabs={[["", "All"], ["daily", "Daily"], ["monthly", "Monthly"], ["custom", "Custom"]]} />
      {list.error ? <div style={{ padding: 16 }}><ErrorNote error={list.error} /></div> : !list.data ? <Loading /> : list.data.items.length === 0 ? <Empty title="No reports yet">The first automatic reports appear tomorrow morning. You can create one now.</Empty> :
        <div className="table-wrap"><table className="table"><thead><tr><th>Report</th><th>Period</th><th className="num">Logged</th><th className="num">Resolved</th><th className="num">On time</th><th className="num">Open at end</th><th>Created</th><th>Download</th></tr></thead><tbody>
          {list.data.items.map((r) => <tr key={r.id}>
            <td style={{ maxWidth: 340 }}><span className="cell-main">{r.title}</span>
              <span className="cell-sub"><Badge tone={r.kind === "monthly" ? "purple" : r.kind === "daily" ? "info" : "neutral"}>{r.kind === "daily" ? "Daily" : r.kind === "monthly" ? "Monthly" : "Custom"}</Badge> {r.contents_label}</span>
              {r.filters && <span className="cell-sub">Only: {r.filters}</span>}</td>
            <td className="nowrap">{r.period_start === r.period_end ? dateOnly(r.period_start) : `${dateOnly(r.period_start)} – ${dateOnly(r.period_end)}`}</td>
            <td className="num">{num(r.totals.logged)}</td><td className="num">{num(r.totals.resolved)}</td><td className="num">{pct(r.totals.on_time_percent)}</td><td className="num">{num(r.totals.open_at_end)}</td>
            <td className="nowrap">{when(r.generated_at)}<span className="cell-sub">{r.generated_by}</span></td>
            <td className="nowrap">{r.xlsx_bytes ? <a className="btn sm" href={download(`/reports/${r.id}/download?format=xlsx`)}><Icon name="download" size={14} />Excel <span className="muted">{size(r.xlsx_bytes)}</span></a> : null}{" "}
              {r.pdf_bytes ? <a className="btn sm" href={download(`/reports/${r.id}/download?format=pdf`)}><Icon name="download" size={14} />PDF <span className="muted">{size(r.pdf_bytes)}</span></a> : null}</td>
          </tr>)}</tbody></table></div>}
    </section>
    {setup ? <CreatePanel setup={setup} /> : <Panel title="Create a report now"><Loading rows={3} /></Panel>}
  </div>;
}

/** "standard" | "layout:<id>" | "custom" */
type Choice = string;

function choiceContents(setup: ReportSetup, choice: Choice): ReportContents {
  if (choice.startsWith("layout:")) return setup.layouts.find((l) => `layout:${l.id}` === choice)?.contents ?? setup.standard;
  return setup.standard;
}

function CreatePanel({ setup }: { setup: ReportSetup }) {
  const run = useRun();
  const qc = useQueryClient();
  const props = useProperties().data ?? [];
  const tree = categoryTree(useCategories().data);
  const catName = (id: number) => tree.find((c) => c.id === id)?.name;
  const y = new Date(); y.setDate(y.getDate() - 1);
  const lastMonth = new Date(); lastMonth.setDate(1); lastMonth.setMonth(lastMonth.getMonth() - 1);
  const [f, setF] = useState({ kind: "daily", day: isoDate(y), month: isoDate(lastMonth).slice(0, 7), start: isoDate(lastMonth), end: isoDate(y) });
  const [propIds, setPropIds] = useState<string[]>([]);
  const usual: Choice = setup.schedule.layout_id && setup.layouts.some((l) => l.id === setup.schedule.layout_id) ? `layout:${setup.schedule.layout_id}` : "standard";
  const [choice, setChoice] = useState<Choice>(usual);
  const [custom, setCustom] = useState<ReportContents>(setup.standard);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<ReportContents>(setup.standard);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (choice !== "custom" && choice !== "standard" && !setup.layouts.some((l) => `layout:${l.id}` === choice)) setChoice(usual); }, [setup, choice, usual]);

  const pickChoice = (c: Choice) => {
    if (c === "custom") { setDraft(choice === "custom" ? custom : choiceContents(setup, choice)); setEditing(true); return; }
    setChoice(c);
  };
  const problem = choice === "custom" ? contentsProblem(setup, custom) : null;
  const generate = async () => {
    setBusy(true);
    const contents = choice === "custom" ? { contents: custom } : choice === "standard" ? { use_standard: true } : { layout_id: Number(choice.slice(7)) };
    await run(() => api("/reports/generate", { body: { kind: f.kind, day: f.day, month: f.month, start: f.start, end: f.end, property_ids: propIds.map(Number), ...contents } }), "Report ready to download.");
    qc.invalidateQueries({ queryKey: ["reports"] });
    setBusy(false);
  };
  return <Panel title="Create a report now" subtitle="Uses the same figures as the dashboard">
    <div className="stack" style={{ gap: 12 }}>
      <div className="seg">{[["daily", "One day"], ["monthly", "One month"], ["custom", "Date range"]].map(([k, l]) => <button key={k} className={f.kind === k ? "on" : ""} onClick={() => setF({ ...f, kind: k })}>{l}</button>)}</div>
      {f.kind === "daily" && <Field label="Day"><input className="input" type="date" value={f.day} max={isoDate(new Date())} onChange={(e) => setF({ ...f, day: e.target.value })} /></Field>}
      {f.kind === "monthly" && <Field label="Month"><input className="input" type="month" value={f.month} onChange={(e) => setF({ ...f, month: e.target.value })} /></Field>}
      {f.kind === "custom" && <div className="form-grid"><Field label="From"><input className="input" type="date" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></Field>
        <Field label="To"><input className="input" type="date" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></Field></div>}
      {props.length > 1 && <Field group label="Properties" hint="Tick one property, several, or keep all of yours.">
        <MultiSelect block label="Properties" allLabel="All my properties" noun="properties" options={propertyOptions(props)} value={propIds} onChange={setPropIds} /></Field>}
      <Field label="What to include" hint={describeContents(setup, choice === "custom" ? custom : choiceContents(setup, choice), catName)}>
        <select className="select" value={choice} onChange={(e) => pickChoice(e.target.value)}>
          <option value="standard">{setup.standard_name}</option>
          {setup.layouts.map((l) => <option key={l.id} value={`layout:${l.id}`}>{l.name}</option>)}
          {setup.can_customise && <option value="custom">{choice === "custom" ? "Chosen for this report" : "Choose for this report…"}</option>}
        </select>
      </Field>
      {choice === "custom" && <div><Button size="sm" icon="edit" onClick={() => { setDraft(custom); setEditing(true); }}>Change what&apos;s included</Button></div>}
      {editing && <Modal wide title="What to include in this report" subtitle="Only for this report. Saved layouts stay as they are." onClose={() => setEditing(false)}
        footer={<><Button variant="ghost" onClick={() => setEditing(false)}>Cancel</Button>
          <Button variant="primary" disabled={!!contentsProblem(setup, draft)} onClick={() => { setCustom(draft); setChoice("custom"); setEditing(false); }}>Use these contents</Button></>}>
        <ContentsEditor setup={setup} value={draft} onChange={setDraft} />
      </Modal>}
      <Button variant="primary" busy={busy} disabled={!!problem} onClick={generate}>Create report</Button>
      {!setup.can_customise && <div className="small muted">Your role uses the saved layouts. Ask a manager who sets up reports if you need different contents.</div>}
    </div>
  </Panel>;
}

// --- Layouts and automatic reports (people allowed to configure reports) ----------------------------------
function SetupView({ setup }: { setup: ReportSetup }) {
  const run = useRun();
  const qc = useQueryClient();
  const props = useProperties().data ?? [];
  const tree = categoryTree(useCategories().data);
  const catName = (id: number) => tree.find((c) => c.id === id)?.name;
  const [s, setS] = useState(setup.schedule);
  const [edit, setEdit] = useState<ReportLayout | "new" | null>(null);
  useEffect(() => setS(setup.schedule), [setup.schedule]);
  const refresh = () => qc.invalidateQueries({ queryKey: ["report-setup"] });
  const flags = [...(s.daily ? ["daily"] : []), ...(s.monthly ? ["monthly"] : []), ...(s.per_property ? ["per_property"] : [])];
  const changed = JSON.stringify(s) !== JSON.stringify(setup.schedule);
  const scheduleLayout = setup.layouts.find((l) => l.id === s.layout_id);
  return <div className="split">
    <Panel title="Report layouts" subtitle="Saved choices of what a report includes. Anyone who can see reports can create a report with these."
      action={<Button variant="primary" size="sm" icon="plus" onClick={() => setEdit("new")}>New layout</Button>} tight>
      <div className="table-wrap"><table className="table"><thead><tr><th>Layout</th><th>Includes</th><th /></tr></thead><tbody>
        <tr><td><span className="cell-main">{setup.standard_name}</span><span className="cell-sub">Built in · cannot be changed</span></td>
          <td className="small">{describeContents(setup, setup.standard, catName)}</td><td /></tr>
        {setup.layouts.map((l) => <tr key={l.id}>
          <td style={{ maxWidth: 260 }}><span className="cell-main">{l.name}</span>{l.description && <span className="cell-sub">{l.description}</span>}
            {setup.schedule.layout_id === l.id && <span className="cell-sub"><Badge tone="info">Used for automatic reports</Badge></span>}</td>
          <td className="small" style={{ maxWidth: 320 }}>{describeContents(setup, l.contents, catName)}</td>
          <td className="nowrap"><Button size="sm" variant="ghost" onClick={() => setEdit(l)}>Edit</Button>
            <Button size="sm" variant="ghost" onClick={() => { if (confirm(`Remove the layout "${l.name}"?${setup.schedule.layout_id === l.id ? " Automatic reports will go back to the standard contents." : ""}`)) run(() => api(`/reports/layouts/${l.id}`, { method: "DELETE" }).then(refresh), "Layout removed."); }}>Remove</Button></td>
        </tr>)}
      </tbody></table></div>
      {setup.layouts.length === 0 && <div className="small muted" style={{ padding: "0 16px 14px" }}>No saved layouts yet. Create one to offer a shorter report, for example figures only without resident details.</div>}
    </Panel>
    <Panel title="Automatic reports" subtitle="Created each morning for the previous day and month">
      <div className="stack" style={{ gap: 14 }}>
        <Field group label="Create">
          <CheckGroup columns={1} value={flags} onChange={(v) => setS({ ...s, daily: v.includes("daily"), monthly: v.includes("monthly"), per_property: v.includes("per_property") })}
            options={[{ value: "daily", label: "Daily report", hint: "For the previous day" }, { value: "monthly", label: "Monthly report", hint: "For the previous month, on the 1st" },
              ...(props.length > 1 ? [{ value: "per_property", label: "A separate report for each property", hint: "In addition to the one for the whole organisation, so property managers get their own" }] : [])]} />
        </Field>
        <Field label="What they include" hint={describeContents(setup, scheduleLayout?.contents ?? setup.standard, catName)}>
          <select className="select" value={s.layout_id ?? ""} onChange={(e) => setS({ ...s, layout_id: e.target.value ? Number(e.target.value) : null })}>
            <option value="">{setup.standard_name}</option>{setup.layouts.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</select>
        </Field>
        {!s.daily && !s.monthly && <div className="small warn-text">No automatic reports will be created.</div>}
        <div className="row"><Button variant="primary" disabled={!changed} onClick={() => run(() => api("/reports/schedule", { method: "PUT", body: s }).then(refresh), "Automatic reports updated.")}>Save</Button>
          {changed && <Button variant="ghost" onClick={() => setS(setup.schedule)}>Undo changes</Button>}</div>
        <div className="small muted">Changes apply from the next morning. Reports already created stay as they are.</div>
      </div>
    </Panel>
    {edit && <LayoutModal setup={setup} existing={edit === "new" ? undefined : edit} onClose={() => setEdit(null)} onSaved={refresh} />}
  </div>;
}

function LayoutModal({ setup, existing, onClose, onSaved }: { setup: ReportSetup; existing?: ReportLayout; onClose: () => void; onSaved: () => void }) {
  const run = useRun();
  const [name, setName] = useState(existing?.name ?? "");
  const [description, setDescription] = useState(existing?.description ?? "");
  const [contents, setContents] = useState<ReportContents>(existing?.contents ?? setup.standard);
  const [busy, setBusy] = useState(false);
  const problem = contentsProblem(setup, contents) ?? (name.trim().length < 2 ? "Give the layout a name." : null);
  const save = async () => {
    setBusy(true);
    const ok = await run(() => api(existing ? `/reports/layouts/${existing.id}` : "/reports/layouts", { method: existing ? "PUT" : "POST", body: { name, description, contents } }),
      existing ? "Layout saved." : "Layout created.");
    setBusy(false);
    if (ok) { onSaved(); onClose(); }
  };
  return <Modal wide title={existing ? `Edit ${existing.name}` : "New report layout"} subtitle="Choose what reports made with this layout include." onClose={onClose}
    footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!!problem} onClick={save}>{existing ? "Save layout" : "Create layout"}</Button></>}>
    <div className="stack" style={{ gap: 14 }}>
      <div className="form-grid">
        <Field label="Name" required><input className="input" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} placeholder="For example: Board pack" /></Field>
        <Field label="Description"><input className="input" value={description} maxLength={300} onChange={(e) => setDescription(e.target.value)} placeholder="Who it is for" /></Field>
      </div>
      <ContentsEditor setup={setup} value={contents} onChange={setContents} />
    </div>
  </Modal>;
}
