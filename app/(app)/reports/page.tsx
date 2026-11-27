"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Guard, PageHead } from "@/components/Shell";
import { Badge, Button, Empty, ErrorNote, Field, Icon, Loading, Panel, Tabs, useRun } from "@/components/ui";
import { api, download } from "@/lib/api";
import { dateOnly, isoDate, num, pct, when } from "@/lib/format";
import { useCan, useMe, useProperties } from "@/lib/hooks";

type Run = { id: number; kind: "daily" | "monthly" | "custom"; period_start: string; period_end: string; title: string; totals: Record<string, number | null>;
  generated_at: string; generated_by: string; xlsx_bytes: number; pdf_bytes: number };

const size = (b: number) => (b > 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`);

export default function Reports() {
  const can = useCan();
  const run = useRun();
  const qc = useQueryClient();
  const { data: me } = useMe();
  const props = useProperties().data ?? [];
  const [kind, setKind] = useState<"" | "daily" | "monthly" | "custom">("");
  const list = useQuery({ queryKey: ["reports", kind], queryFn: () => api<{ total: number; items: Run[] }>("/reports", { query: { kind } }) });
  const y = new Date(); y.setDate(y.getDate() - 1);
  const lastMonth = new Date(); lastMonth.setDate(1); lastMonth.setMonth(lastMonth.getMonth() - 1);
  const [f, setF] = useState({ kind: "daily", day: isoDate(y), month: isoDate(lastMonth).slice(0, 7), start: isoDate(lastMonth), end: isoDate(y), property_id: "" });
  const [busy, setBusy] = useState(false);
  const generate = async () => {
    setBusy(true);
    await run(() => api("/reports/generate", { body: { kind: f.kind, day: f.day, month: f.month, start: f.start, end: f.end, property_id: f.property_id ? Number(f.property_id) : null } }), "Report ready to download.");
    qc.invalidateQueries({ queryKey: ["reports"] });
    setBusy(false);
  };
  const tz = me?.organisation?.timezone;
  return <Guard allow={can("reports.view")}>
    <div className="page">
      <PageHead title="Reports" subtitle={`The daily report for the previous day and the monthly report for the previous month are created automatically each morning${tz ? ` (${tz} time)` : ""}.`} />
      <div className="split">
        <section className="panel">
          <Tabs value={kind} onChange={setKind} tabs={[["", "All"], ["daily", "Daily"], ["monthly", "Monthly"], ["custom", "Custom"]]} />
          {list.error ? <div style={{ padding: 16 }}><ErrorNote error={list.error} /></div> : !list.data ? <Loading /> : list.data.items.length === 0 ? <Empty title="No reports yet">The first scheduled reports appear tomorrow morning. You can create one now.</Empty> :
            <div className="table-wrap"><table className="table"><thead><tr><th>Report</th><th>Period</th><th className="num">Logged</th><th className="num">Resolved</th><th className="num">On time</th><th className="num">Open at end</th><th>Created</th><th>Download</th></tr></thead><tbody>
              {list.data.items.map((r) => <tr key={r.id}>
                <td style={{ maxWidth: 320 }}><span className="cell-main">{r.title}</span><span className="cell-sub"><Badge tone={r.kind === "monthly" ? "purple" : r.kind === "daily" ? "info" : "neutral"}>{r.kind === "daily" ? "Daily" : r.kind === "monthly" ? "Monthly" : "Custom"}</Badge></span></td>
                <td className="nowrap">{r.period_start === r.period_end ? dateOnly(r.period_start) : `${dateOnly(r.period_start)} – ${dateOnly(r.period_end)}`}</td>
                <td className="num">{num(r.totals.logged)}</td><td className="num">{num(r.totals.resolved)}</td><td className="num">{pct(r.totals.on_time_percent)}</td><td className="num">{num(r.totals.open_at_end)}</td>
                <td className="nowrap">{when(r.generated_at)}<span className="cell-sub">{r.generated_by}</span></td>
                <td className="nowrap"><a className="btn sm" href={download(`/reports/${r.id}/download?format=xlsx`)}><Icon name="download" size={14} />Excel <span className="muted">{size(r.xlsx_bytes)}</span></a>{" "}
                  <a className="btn sm" href={download(`/reports/${r.id}/download?format=pdf`)}><Icon name="download" size={14} />PDF <span className="muted">{size(r.pdf_bytes)}</span></a></td>
              </tr>)}</tbody></table></div>}
        </section>
        <Panel title="Create a report now" subtitle="Uses the same figures as the dashboard">
          <div className="stack" style={{ gap: 12 }}>
            <div className="seg">{[["daily", "One day"], ["monthly", "One month"], ["custom", "Date range"]].map(([k, l]) => <button key={k} className={f.kind === k ? "on" : ""} onClick={() => setF({ ...f, kind: k })}>{l}</button>)}</div>
            {f.kind === "daily" && <Field label="Day"><input className="input" type="date" value={f.day} max={isoDate(new Date())} onChange={(e) => setF({ ...f, day: e.target.value })} /></Field>}
            {f.kind === "monthly" && <Field label="Month"><input className="input" type="month" value={f.month} onChange={(e) => setF({ ...f, month: e.target.value })} /></Field>}
            {f.kind === "custom" && <div className="form-grid"><Field label="From"><input className="input" type="date" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></Field>
              <Field label="To"><input className="input" type="date" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></Field></div>}
            {props.length > 1 && <Field label="Properties"><select className="select" value={f.property_id} onChange={(e) => setF({ ...f, property_id: e.target.value })}><option value="">All my properties</option>{props.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>}
            <Button variant="primary" busy={busy} onClick={generate}>Create report</Button>
            <div className="small muted">Each report has a summary, breakdowns by property, category and staff, a daily trend, and the full ticket list in the same column order as the previous Excel log.</div>
          </div>
        </Panel>
      </div>
    </div>
  </Guard>;
}
