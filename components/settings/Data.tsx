"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Badge, Button, Empty, ErrorNote, Field, Loading, Note, Panel, Tabs, useRun } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { pct, when } from "@/lib/format";
import { useProperties } from "@/lib/hooks";

/* ---------------- Smart categorisation ---------------- */
type Smart = { history_model: { trained_at: string; samples: number; classes: number; accuracy: number | null; sub_accuracy: number | null; notes: string } | null;
  labelled_tickets: number; status: { sentiment: boolean; category: boolean };
  last_90_days: { automatic_categories: number; corrected_by_staff: number; low_confidence: number; kept_without_change: number; methods: Record<string, number> } };

export function SmartTab() {
  const run = useRun();
  const q = useQuery({ queryKey: ["smart"], queryFn: () => api<Smart>("/smart-assist") });
  const [busy, setBusy] = useState(false);
  if (q.error) return <ErrorNote error={q.error} />;
  if (!q.data) return <Loading />;
  const d = q.data, m = d.history_model, l = d.last_90_days;
  return <div className="grid g2">
    <Panel title="How suggestions are made">
      <div className="stack" style={{ gap: 10 }}>
        <p style={{ margin: 0 }}>When a call is logged, PropDesk reads the notes on its own servers (nothing is sent outside) and suggests the category, priority and the resident&apos;s tone. Staff can always correct it, and every correction is kept.</p>
        <div className="kv"><span>Category suggestions</span>{d.status.category ? <Badge tone="ok">Working</Badge> : <Badge tone="warn">Using keywords only</Badge>}</div>
        <div className="kv"><span>Resident tone</span>{d.status.sentiment ? <Badge tone="ok">Working</Badge> : <Badge tone="warn">Using keywords only</Badge>}</div>
        <div className="kv"><span>Categorised tickets to learn from</span><strong>{d.labelled_tickets}</strong></div>
        <Note tone="neutral">The tone and general category reading come from ready-made language models; they have not been trained on your tickets. Your own ticket history is learned separately, below.</Note>
      </div>
    </Panel>
    <Panel title="Learning from your ticket history" action={<Button busy={busy} onClick={async () => { setBusy(true); await run(() => api("/smart-assist/retrain", { body: {} }).then(() => q.refetch()), "Updated from your latest tickets."); setBusy(false); }}>Learn again now</Button>}>
      {!m ? <Empty title="Not enough history yet">At least 20 categorised tickets are needed. Import your ticket history or keep confirming categories.</Empty> : <div className="stack" style={{ gap: 0 }}>
        <div className="kv"><span>Last learned</span><span>{when(m.trained_at)} from {m.samples} tickets</span></div>
        <div className="kv"><span>Right category on unseen wording</span><strong>{pct(m.accuracy === null ? null : m.accuracy * 100)}</strong></div>
        <div className="kv"><span>Right sub-category on unseen wording</span><strong>{pct(m.sub_accuracy === null ? null : m.sub_accuracy * 100)}</strong></div>
        <p className="small muted" style={{ marginBottom: 0 }}>{m.notes}</p>
      </div>}
    </Panel>
    <Panel title="Last 90 days" subtitle="Automatic categories on new tickets">
      <div className="stack" style={{ gap: 0 }}>
        <div className="kv"><span>Suggested automatically</span><strong>{l.automatic_categories}</strong></div>
        <div className="kv"><span>Kept as suggested</span><strong>{l.kept_without_change}</strong></div>
        <div className="kv"><span>Corrected by staff</span><strong>{l.corrected_by_staff}</strong></div>
        <div className="kv"><span>Flagged for checking</span><strong>{l.low_confidence}</strong></div>
      </div>
    </Panel>
  </div>;
}

/* ---------------- Ticket history import ---------------- */
type Row = { row: number; ticket_number: string; outcome: "ready" | "warning" | "skip" | "error" | "imported"; messages: string[] };
type Validation = { job_id: number; file_name: string; summary: { total: number; ready: number; warning: number; skip: number; error: number; importable: number }; previously_imported: boolean; rows: Row[] };
type Job = { id: number; file_name: string; property_id: number; status: string; total: number; importable: number; imported: number; skipped: number; failed: number; warnings: number; created_at: string; completed_at: string | null };
const OUTCOME: Record<Row["outcome"], [string, "ok" | "warn" | "neutral" | "bad" | "info"]> = { ready: ["Ready", "ok"], warning: ["Ready, with notes", "warn"], skip: ["Already imported", "neutral"], error: ["Cannot import", "bad"], imported: ["Imported", "info"] };

export function ImportTab() {
  const props = useProperties().data ?? [];
  const run = useRun();
  const qc = useQueryClient();
  const file = useRef<HTMLInputElement>(null);
  const [pid, setPid] = useState("");
  const [v, setV] = useState<Validation | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [show, setShow] = useState<"problems" | "all">("problems");
  const [done, setDone] = useState<Record<string, unknown> | null>(null);
  const jobs = useQuery({ queryKey: ["imports"], queryFn: () => api<Job[]>("/imports") });
  const property = pid || String(props[0]?.id ?? "");
  const check = async () => {
    const f = file.current?.files?.[0];
    if (!f) return setErr("Choose the Excel or CSV file first.");
    setErr(null); setBusy(true); setDone(null);
    const form = new FormData(); form.append("property_id", property); form.append("file", f);
    try { setV(await api<Validation>("/imports/validate", { form })); }
    catch (e) { setErr(e instanceof ApiError ? e.message : "The file could not be checked."); }
    finally { setBusy(false); jobs.refetch(); }
  };
  const commit = async () => {
    if (!v) return;
    setBusy(true);
    await run(async () => { const r = await api<Record<string, unknown>>(`/imports/${v.job_id}/commit`, { body: {} }); setDone(r); setV(null); qc.invalidateQueries(); }, "Import complete.");
    setBusy(false);
  };
  const rows = v ? (show === "all" ? v.rows : v.rows.filter((r) => r.outcome !== "ready")) : [];
  return <div className="stack">
    <Panel title="Import ticket history" subtitle="One-time move of the previous Excel ticket log into PropDesk. Your file is not changed. Running it again never creates duplicates.">
      <div className="stack" style={{ gap: 12 }}>
        <div className="form-grid">
          <Field label="Property the tickets belong to"><select className="select" value={property} onChange={(e) => { setPid(e.target.value); setV(null); }}>{props.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
          <Field label="Ticket log file" hint="Excel (.xlsx) or CSV, up to 10 MB, with the usual columns (ticket number, logged date, category, sub-category, subject, description, priority, status, unit, resident, assigned to, dates…)">
            <input ref={file} className="input" type="file" accept=".xlsx,.csv" style={{ paddingTop: 6 }} onChange={() => { setV(null); setDone(null); }} /></Field>
        </div>
        {err && <Note tone="bad">{err}</Note>}
        <div className="row"><Button variant="primary" icon="upload" busy={busy && !v} onClick={check}>Check the file</Button><span className="small muted">Nothing is imported until you confirm.</span></div>
      </div>
    </Panel>
    {done && <Note tone="ok"><strong>Imported {String(done.imported)} tickets.</strong> {String(done.skipped)} were already in PropDesk, {String(done.failed)} could not be imported, {String(done.new_residents)} resident records and {String(done.new_common_areas)} common areas were added.
      {done.learned_from_history ? " PropDesk has also learned from these tickets to improve category suggestions." : ""}</Note>}
    {v && <Panel title={`Check results · ${v.file_name}`} subtitle={`${v.summary.total} rows`} action={<Button variant="primary" busy={busy} disabled={!v.summary.importable} onClick={commit}>Import {v.summary.importable} tickets</Button>}>
      <div className="kpis" style={{ marginBottom: 14 }}>
        <div className="kpi"><span>Ready</span><strong>{v.summary.ready}</strong></div>
        <div className="kpi warn"><span>Ready, with notes</span><strong>{v.summary.warning}</strong><small>imported; see notes</small></div>
        <div className="kpi"><span>Already imported</span><strong>{v.summary.skip}</strong><small>skipped</small></div>
        <div className={`kpi ${v.summary.error ? "bad" : ""}`}><span>Cannot import</span><strong>{v.summary.error}</strong><small>fix and re-check</small></div>
      </div>
      {v.previously_imported && <Note tone="neutral">This exact file was imported before. Rows already in PropDesk will be skipped.</Note>}
      <Tabs value={show} onChange={setShow} tabs={[["problems", "Rows with notes or problems"], ["all", "All rows"]]} />
      {rows.length === 0 ? <Empty title="Every row is ready" /> : <div className="table-wrap" style={{ maxHeight: 420, overflowY: "auto" }}><table className="table"><thead><tr><th className="num">Row</th><th>Ticket</th><th>Result</th><th>Notes</th></tr></thead><tbody>
        {rows.map((r) => <tr key={r.row}><td className="num">{r.row}</td><td>{r.ticket_number || "—"}</td><td><Badge tone={OUTCOME[r.outcome][1]}>{OUTCOME[r.outcome][0]}</Badge></td><td className="small">{r.messages.join(" · ") || "—"}</td></tr>)}</tbody></table></div>}
    </Panel>}
    <Panel title="Previous imports" tight>
      {!jobs.data ? <Loading /> : jobs.data.length === 0 ? <Empty title="No imports yet" /> : <div className="table-wrap"><table className="table"><thead><tr><th>File</th><th>Property</th><th>Status</th><th className="num">Rows</th><th className="num">Imported</th><th className="num">Skipped</th><th className="num">Failed</th><th>When</th></tr></thead><tbody>
        {jobs.data.map((j) => <tr key={j.id}><td className="cell-main">{j.file_name}</td><td>{props.find((p) => p.id === j.property_id)?.code}</td><td><Badge tone={j.status === "imported" ? "ok" : "neutral"}>{j.status === "imported" ? "Imported" : "Checked only"}</Badge></td>
          <td className="num">{j.total}</td><td className="num">{j.imported}</td><td className="num">{j.skipped}</td><td className="num">{j.failed}</td><td className="nowrap">{when(j.completed_at ?? j.created_at)}</td></tr>)}</tbody></table></div>}
    </Panel>
  </div>;
}

