"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { BarList, SentimentSplit, TrendChart } from "@/components/charts";
import { Guard, PageHead } from "@/components/Shell";
import { Empty, ErrorNote, Loading, MultiSelect, Panel } from "@/components/ui";
import { api } from "@/lib/api";
import { duration, isoDate, num, pct, when } from "@/lib/format";
import { categoryTree, useCan, useCategories, useProperties, useStaff } from "@/lib/hooks";
import { categoryOptions, priorityOptions, propertyOptions, sentimentOptions, statusOptions } from "@/lib/options";
import { PRIORITIES, type Metrics } from "@/lib/types";

type Range = "today" | "7" | "30" | "month" | "custom";

function rangeDates(r: Range, custom: { start: string; end: string }) {
  const today = new Date();
  const back = (n: number) => { const d = new Date(today); d.setDate(d.getDate() - n); return isoDate(d); };
  if (r === "today") return { start: isoDate(today), end: isoDate(today) };
  if (r === "7") return { start: back(6), end: isoDate(today) };
  if (r === "30") return { start: back(29), end: isoDate(today) };
  if (r === "month") return { start: isoDate(new Date(today.getFullYear(), today.getMonth(), 1)), end: isoDate(today) };
  return custom;
}

export default function Dashboard() {
  const can = useCan();
  const router = useRouter();
  const props = useProperties().data ?? [];
  const tree = categoryTree(useCategories().data);
  const staffOptions = (useStaff().data ?? []).filter((s) => s.role.receives_tickets).map((s) => ({ value: String(s.id), label: s.name }));
  const [range, setRange] = useState<Range>("30");
  const [custom, setCustom] = useState(() => rangeDates("30", { start: "", end: "" }));
  const [f, setF] = useState({ property_id: [] as string[], category_id: [] as string[], priority: [] as string[], status: [] as string[],
    assignee_id: [] as string[], sentiment: [] as string[] });
  const dates = rangeDates(range, custom);
  const query = { ...dates, ...Object.fromEntries(Object.entries(f).filter(([, v]) => v.length).map(([k, v]) => [k, v.join(",")])) };
  const q = useQuery({ queryKey: ["dashboard", query], queryFn: () => api<Metrics>("/dashboard", { query }), placeholderData: keepPreviousData, refetchInterval: 30_000 });
  const go = (tab: string, extra = "") => router.push(`/tickets?tab=${tab}${extra}`);
  const d = q.data;
  const t = d?.totals ?? {};
  const live = d?.live;
  const scope = f.property_id.length ? `&property_id=${f.property_id.join(",")}` : "";

  return <Guard allow={can("dashboard.view")}>
    <div className="page">
      <PageHead title="Dashboard" subtitle={d ? `Updated ${when(d.period.as_of)}${q.isFetching ? " · refreshing" : ""}` : "Live view of tickets across your properties"} />
      <section className="panel"><div className="toolbar" style={{ borderBottom: 0 }}>
        <div className="seg" role="radiogroup" aria-label="Period">{([["today", "Today"], ["7", "7 days"], ["30", "30 days"], ["month", "This month"], ["custom", "Custom"]] as [Range, string][]).map(([k, l]) =>
          <button key={k} className={range === k ? "on" : ""} onClick={() => setRange(k)}>{l}</button>)}</div>
        {range === "custom" && <><input className="input" style={{ width: 150 }} type="date" value={custom.start} onChange={(e) => setCustom({ ...custom, start: e.target.value })} aria-label="From" />
          <input className="input" style={{ width: 150 }} type="date" value={custom.end} onChange={(e) => setCustom({ ...custom, end: e.target.value })} aria-label="To" /></>}
        {props.length > 1 && <MultiSelect label="Property" allLabel="All my properties" noun="properties" options={propertyOptions(props)} value={f.property_id} onChange={(v) => setF({ ...f, property_id: v })} />}
        <MultiSelect label="Category" allLabel="All categories" noun="categories" options={categoryOptions(tree)} value={f.category_id} onChange={(v) => setF({ ...f, category_id: v })} />
        <MultiSelect label="Priority" allLabel="All priorities" noun="priorities" options={priorityOptions} value={f.priority} onChange={(v) => setF({ ...f, priority: v })} />
        <MultiSelect label="Status" allLabel="Any status" noun="statuses" options={statusOptions} value={f.status} onChange={(v) => setF({ ...f, status: v })} />
        {staffOptions.length > 0 && <MultiSelect label="Assigned to" allLabel="All staff" noun="staff" options={staffOptions} value={f.assignee_id} onChange={(v) => setF({ ...f, assignee_id: v })} />}
        <MultiSelect label="Sentiment" allLabel="Any sentiment" noun="sentiments" options={sentimentOptions} value={f.sentiment} onChange={(v) => setF({ ...f, sentiment: v })} />
      </div></section>

      {q.error ? <ErrorNote error={q.error} retry={() => q.refetch()} /> : !d ? <Loading rows={8} /> : <>
        {live && <><h3 style={{ margin: "4px 0 -4px", fontSize: 13, color: "var(--ink-2)", fontWeight: 600 }}>Right now</h3>
          <div className="kpis">
            <button className="kpi" onClick={() => go("open", scope)}><span>Open tickets</span><strong>{num(live.open)}</strong><small>{live.in_progress} in progress · {live.on_hold} on hold</small></button>
            <button className={`kpi ${live.unassigned ? "warn" : ""}`} onClick={() => go("unassigned", scope)}><span>Waiting for an owner</span><strong>{num(live.unassigned)}</strong><small>unassigned</small></button>
            <button className={`kpi ${live.overdue ? "bad" : ""}`} onClick={() => go("attention", scope)}><span>Overdue</span><strong>{num(live.overdue)}</strong><small>past the resolution target</small></button>
            <button className={`kpi ${live.approaching_target ? "warn" : ""}`} onClick={() => go("attention", scope)}><span>Due soon</span><strong>{num(live.approaching_target)}</strong><small>approaching the target</small></button>
            <button className={`kpi ${live.escalated ? "bad" : ""}`} onClick={() => go("escalated", scope)}><span>Escalated</span><strong>{num(live.escalated)}</strong><small>{live.urgent} urgent open</small></button>
            <button className="kpi" onClick={() => go("open", `${scope}&sentiment=Negative`)}><span>Unhappy residents</span><strong>{num(live.negative_sentiment)}</strong><small>open with negative sentiment</small></button>
          </div></>}
        <h3 style={{ margin: "4px 0 -4px", fontSize: 13, color: "var(--ink-2)", fontWeight: 600 }}>{d.period.start === d.period.end ? `On ${d.period.start}` : `${d.period.start} to ${d.period.end}`}</h3>
        <div className="kpis">
          <div className="kpi"><span>Logged</span><strong>{num(t.logged)}</strong><small>{t.urgent_logged} urgent</small></div>
          <div className="kpi"><span>Resolved</span><strong>{num(t.resolved)}</strong><small>{num(t.resolved_on_time)} on time</small></div>
          <div className={`kpi ${(t.on_time_percent ?? 100) < 80 ? "warn" : ""}`}><span>Resolved on time</span><strong>{pct(t.on_time_percent)}</strong><small>{t.resolution_breaches} resolution targets missed</small></div>
          <div className="kpi"><span>Average time to resolve</span><strong>{t.avg_hours_to_resolve === null ? "—" : duration((t.avg_hours_to_resolve ?? 0) * 60)}</strong><small>median {t.median_hours_to_resolve === null ? "—" : duration((t.median_hours_to_resolve ?? 0) * 60)} · excludes time on hold</small></div>
          <div className="kpi"><span>Average first response</span><strong>{duration(t.avg_first_response_mins)}</strong><small>{pct(t.response_on_time_percent)} on time</small></div>
          <div className="kpi"><span>Negative sentiment</span><strong>{pct(t.negative_percent)}</strong><small>{t.negative} of {t.analysed} logged</small></div>
        </div>
        <div className="split-wide">
          <Panel title="Tickets logged and resolved" subtitle={d.trend.unit === "day" ? "Per day" : "Per month"}><TrendChart points={d.trend.points} unit={d.trend.unit} /></Panel>
          <Panel title="Sentiment of tickets logged" subtitle="From the call notes and later updates"><SentimentSplit counts={d.sentiment} />
            <div className="stack" style={{ gap: 0, marginTop: 14 }}>{PRIORITIES.map((p) => <div className="kv" key={p}><span>{p} priority</span><strong className="tabular">{d.by_priority[p] ?? 0}</strong></div>)}</div></Panel>
        </div>
        <div className="grid g2">
          <Panel title="Logged by category" subtitle="Select a category to see its tickets"><BarList items={d.by_category.filter((c) => c.logged).map((c) => ({ key: c.category_id ?? "none", label: c.name, value: c.logged, note: `${c.open_at_end} open` }))}
            onClick={(k) => k !== "none" && router.push(`/tickets?tab=all&category_id=${k}${scope}`)} /></Panel>
          <Panel title="Most reported issues">{d.top_issues.length ? <div className="stack" style={{ gap: 0 }}>{d.top_issues.map((i) => <div className="kv" key={i.name}><span style={{ color: "var(--ink)" }}>{i.name}</span><strong className="tabular">{i.count}</strong></div>)}</div> : <Empty title="No tickets in this period" />}</Panel>
        </div>
        <Panel title="Properties" subtitle="Figures for the selected period; open and overdue are at the end of the period" tight>
          <div className="table-wrap"><table className="table"><thead><tr><th>Property</th><th className="num">Logged</th><th className="num">Resolved</th><th className="num">On time</th><th className="num">Avg time to resolve</th><th className="num">Open</th><th className="num">Overdue</th><th className="num">Negative</th></tr></thead>
            <tbody>{d.by_property.map((p) => <tr key={p.property_id} className="click" onClick={() => router.push(`/tickets?tab=open&property_id=${p.property_id}`)}>
              <td><span className="cell-main">{p.name}</span><span className="cell-sub">{p.code}</span></td><td className="num">{p.logged}</td><td className="num">{p.resolved}</td>
              <td className={`num ${(p.on_time_percent ?? 100) < 80 ? "warn-text" : ""}`}>{pct(p.on_time_percent)}</td><td className="num">{p.avg_hours_to_resolve === null ? "—" : duration(p.avg_hours_to_resolve * 60)}</td>
              <td className="num">{p.open_at_end}</td><td className={`num ${p.overdue_at_end ? "danger-text" : ""}`}>{p.overdue_at_end}</td><td className="num">{pct(p.negative_percent)}</td></tr>)}</tbody></table></div>
        </Panel>
        <Panel title="Staff workload" subtitle="Open now, and work assigned and resolved in the selected period" tight>
          {d.staff.length === 0 ? <Empty title="No assigned work in this period" /> : <div className="table-wrap"><table className="table"><thead><tr><th>Staff member</th><th className="num">Open now</th><th className="num">Assigned</th><th className="num">Resolved</th><th className="num">On time</th><th className="num">Avg time to resolve</th><th className="num">Negative</th></tr></thead>
            <tbody>{d.staff.slice(0, 15).map((s) => <tr key={s.user_id} className="click" onClick={() => router.push(`/tickets?tab=open&assignee=${s.user_id}`)}><td className="cell-main">{s.name}</td><td className="num">{s.open_now}</td><td className="num">{s.assigned}</td><td className="num">{s.resolved}</td>
              <td className="num">{pct(s.on_time_percent)}</td><td className="num">{s.avg_hours_to_resolve === null ? "—" : duration(s.avg_hours_to_resolve * 60)}</td><td className="num">{pct(s.negative_percent)}</td></tr>)}</tbody></table></div>}
        </Panel>
      </>}
    </div>
  </Guard>;
}
