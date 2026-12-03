"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { PageHead } from "@/components/Shell";
import { Badge, Button, Empty, ErrorNote, Icon, Loading, MultiSelect, Pager, PriorityBadge, SentimentBadge, SlaBadge, StatusBadge, Tabs } from "@/components/ui";
import { api } from "@/lib/api";
import { when } from "@/lib/format";
import { categoryTree, useCan, useCategories, useCounts, useProperties } from "@/lib/hooks";
import { categoryOptions, priorityOptions, propertyOptions, sentimentOptions, splitParam, statusOptions } from "@/lib/options";
import type { Page, TicketRow } from "@/lib/types";
import { useDebounced } from "@/lib/useDebounced";

type Tab = "mine" | "open" | "unassigned" | "attention" | "escalated" | "review" | "all";
const TAB_QUERY: Record<Tab, Record<string, string | boolean>> = {
  mine: { assignee: "me", status: "active" }, open: { status: "active" }, unassigned: { assignee: "unassigned", status: "active" },
  attention: { sla: "attention" }, escalated: { escalated: true }, review: { needs_review: true }, all: {},
};

function Queue() {
  const can = useCan();
  const router = useRouter();
  const params = useSearchParams();
  const counts = useCounts().data;
  const props = useProperties().data ?? [];
  const tree = categoryTree(useCategories().data);
  const works = can("tickets.work");
  const [tab, setTab] = useState<Tab>((params.get("tab") as Tab) || (works && !can("tickets.view_all") ? "mine" : "open"));
  const [q, setQ] = useState(params.get("q") ?? "");
  const [f, setF] = useState({ property_id: splitParam(params.get("property_id")), category_id: splitParam(params.get("category_id")), priority: splitParam(params.get("priority")),
    status: [] as string[], sentiment: splitParam(params.get("sentiment")), date_from: "", date_to: "", sort: "newest" });
  const [assignee, setAssignee] = useState(params.get("assignee") ?? "");
  const [page, setPage] = useState(1);
  const dq = useDebounced(q, 300);
  useEffect(() => setPage(1), [tab, dq, f, assignee]);
  useEffect(() => { const pq = params.get("q"); if (pq !== null) setQ(pq); }, [params]);

  // Lists (several properties, categories, ...) travel as comma-separated values; an empty list means "all".
  const flat = Object.entries(f).map(([k, v]) => [k, Array.isArray(v) ? v.join(",") : v] as const).filter(([, v]) => v);
  const query: Record<string, string | number | boolean> = { ...TAB_QUERY[tab], ...(assignee ? { assignee } : {}), ...Object.fromEntries(flat), q: dq, page, page_size: 25 };
  const list = useQuery({ queryKey: ["tickets", query], queryFn: () => api<Page<TicketRow>>("/tickets", { query }), placeholderData: keepPreviousData, refetchInterval: 30_000 });
  const tabs: [Tab, string, number?][] = [
    ...(works ? [["mine", "My work", counts?.mine] as [Tab, string, number?]] : []),
    ["open", "All open", counts?.active], ["unassigned", "Unassigned", counts?.unassigned], ["attention", "Due soon or overdue", counts?.attention],
    ["escalated", "Escalated", counts?.escalated], ["review", "Category to check", counts?.needs_review], ["all", "All tickets"],
  ];
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF((p) => ({ ...p, [k]: e.target.value }));
  const pick = (k: "property_id" | "category_id" | "priority" | "status" | "sentiment") => (v: string[]) => setF((p) => ({ ...p, [k]: v }));
  const filtered = Object.entries(f).some(([k, v]) => k !== "sort" && (Array.isArray(v) ? v.length > 0 : !!v));

  return <div className="page">
    <PageHead title="Tickets" subtitle="Search, filter and open any ticket you are responsible for." actions={can("tickets.create") && <Button variant="primary" icon="phone" onClick={() => router.push("/tickets/new")}>Log a call</Button>} />
    <section className="panel">
      <Tabs value={tab} onChange={setTab} tabs={tabs} />
      <div className="toolbar">
        <div className="search"><Icon name="search" /><input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ticket number, resident, phone, unit or issue" aria-label="Search tickets" /></div>
        {props.length > 1 && <MultiSelect label="Property" allLabel="All properties" noun="properties" options={propertyOptions(props)} value={f.property_id} onChange={pick("property_id")} />}
        <MultiSelect label="Category" allLabel="All categories" noun="categories" options={categoryOptions(tree)} value={f.category_id} onChange={pick("category_id")} />
        <MultiSelect label="Priority" allLabel="Any priority" noun="priorities" options={priorityOptions} value={f.priority} onChange={pick("priority")} />
        {(tab === "all" || tab === "attention" || tab === "escalated" || tab === "review") && <MultiSelect label="Status" allLabel="Any status" noun="statuses" options={statusOptions} value={f.status} onChange={pick("status")} />}
        <MultiSelect label="Sentiment" allLabel="Any sentiment" noun="sentiments" options={sentimentOptions} value={f.sentiment} onChange={pick("sentiment")} />
        <input className="input" style={{ width: 150 }} type="date" value={f.date_from} onChange={set("date_from")} aria-label="Logged from" title="Logged from" />
        <input className="input" style={{ width: 150 }} type="date" value={f.date_to} onChange={set("date_to")} aria-label="Logged until" title="Logged until" />
        <select className="select" value={f.sort} onChange={set("sort")} aria-label="Sort"><option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="priority">Highest priority</option><option value="due">Due soonest</option><option value="updated">Recently updated</option></select>
        {assignee && <Badge tone="info">One staff member <button className="btn ghost sm" style={{ height: 18, padding: 0 }} onClick={() => setAssignee("")} aria-label="Remove staff filter">×</button></Badge>}
        {filtered && <Button variant="ghost" size="sm" onClick={() => setF({ property_id: [], category_id: [], priority: [], status: [], sentiment: [], date_from: "", date_to: "", sort: f.sort })}>Clear filters</Button>}
      </div>
      {list.error ? <div style={{ padding: 16 }}><ErrorNote error={list.error} retry={() => list.refetch()} /></div> : !list.data ? <Loading rows={6} /> :
        list.data.items.length === 0 ? <Empty title={dq || filtered ? "No tickets match" : tab === "mine" ? "Nothing assigned to you right now" : "No tickets here"}>{dq || filtered ? "Try a different search or clear the filters." : "New tickets will appear here as they are logged."}</Empty> :
          <div className="table-wrap"><table className="table">
            <thead><tr><th>Ticket</th><th>Issue</th><th>Resident / location</th><th>Category</th><th>Priority</th><th>Sentiment</th><th>Assigned to</th><th>Status</th><th>Target</th></tr></thead>
            <tbody>{list.data.items.map((t) => <tr key={t.number} className="click" onClick={() => router.push(`/tickets/${t.number}`)}>
              <td><a className="ticket-no" href={`/tickets/${t.number}`} onClick={(e) => e.preventDefault()}>{t.number}</a><span className="cell-sub">{when(t.created_at)}</span></td>
              <td style={{ maxWidth: 280 }}><span className="cell-main">{t.subject}</span>{t.escalation_level > 0 && <span className="cell-sub danger-text">Escalated{t.escalation_level > 1 ? " to senior management" : ""}</span>}</td>
              <td><span className="cell-main">{t.resident ?? t.caller_name}</span><span className="cell-sub">{t.unit ? `Unit ${t.unit}` : t.common_area ?? "—"}{props.length > 1 ? ` · ${t.property.code}` : ""}</span></td>
              <td>{t.analysis_status === "pending" ? <span className="muted small">Working it out…</span> : <>{t.category ?? <span className="muted">Not set</span>}{t.subcategory && <span className="cell-sub">{t.subcategory}</span>}
                {t.needs_category_review && <span className="cell-sub warn-text">Please check</span>}</>}</td>
              <td><PriorityBadge p={t.priority} /></td>
              <td><SentimentBadge s={t.sentiment} /></td>
              <td>{t.assignee ? t.assignee.name : <Badge tone="purple">Unassigned</Badge>}</td>
              <td><StatusBadge s={t.status} /></td>
              <td><SlaBadge sla={t.sla} /></td>
            </tr>)}</tbody>
          </table></div>}
      {list.data && <Pager page={page} pageSize={25} total={list.data.total} onPage={setPage} />}
    </section>
  </div>;
}

export default function TicketsPage() {
  return <Suspense fallback={<Loading />}><Queue /></Suspense>;
}
