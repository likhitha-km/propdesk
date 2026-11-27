"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { PageHead } from "@/components/Shell";
import { Badge, Button, Empty, ErrorNote, Loading, Tabs } from "@/components/ui";
import { api } from "@/lib/api";
import { when } from "@/lib/format";
import type { Notice } from "@/lib/types";

const KIND: Record<string, string> = { assigned: "Assigned to you", no_staff: "Needs an owner", sla_at_risk: "Due soon", sla_breached: "Target missed", escalated: "Escalation",
  negative: "Unhappy resident", urgent: "Urgent ticket", declined: "Declined", reassigned: "Reassigned", resolved: "Resolved", reopened: "Reopened", comment: "New update" };

export default function Alerts() {
  const [tab, setTab] = useState<"unread" | "all">("unread");
  const qc = useQueryClient();
  const router = useRouter();
  const q = useQuery({ queryKey: ["notifications", "page", tab], queryFn: () => api<{ unread: number; items: Notice[] }>("/notifications", { query: { unread_only: tab === "unread", limit: 100 } }) });
  const read = async (body: object) => { await api("/notifications/read", { body }); qc.invalidateQueries({ queryKey: ["notifications"] }); };
  return <div className="page">
    <PageHead title="Alerts" subtitle="Assignments, escalations, service level warnings and unhappy residents that need your attention."
      actions={q.data?.unread ? <Button onClick={() => read({ all: true })}>Mark all as read</Button> : null} />
    <section className="panel">
      <Tabs value={tab} onChange={setTab} tabs={[["unread", "Unread", q.data?.unread], ["all", "All"]]} />
      {q.error ? <div style={{ padding: 16 }}><ErrorNote error={q.error} /></div> : !q.data ? <Loading /> : q.data.items.length === 0 ? <Empty title={tab === "unread" ? "No unread alerts" : "No alerts yet"}>You will be alerted here when something needs you.</Empty> :
        <div className="table-wrap"><table className="table"><thead><tr><th>When</th><th>Type</th><th>Alert</th><th>Ticket</th><th /></tr></thead><tbody>
          {q.data.items.map((n) => <tr key={n.id} className="click" onClick={() => { if (!n.read) read({ ids: [n.id] }); if (n.ticket_number) router.push(`/tickets/${n.ticket_number}`); }} style={n.read ? undefined : { fontWeight: 500 }}>
            <td className="nowrap">{when(n.created_at)}</td>
            <td><Badge tone={n.severity === "critical" ? "bad" : n.severity === "warning" ? "warn" : "info"}>{KIND[n.kind] ?? n.kind}</Badge></td>
            <td><span className="cell-main">{n.title}</span><span className="cell-sub">{n.body}</span></td>
            <td>{n.ticket_number ? <span className="ticket-no">{n.ticket_number}</span> : "—"}</td>
            <td>{!n.read && <Button size="sm" variant="ghost" onClick={() => read({ ids: [n.id] })}>Mark read</Button>}</td></tr>)}
        </tbody></table></div>}
    </section>
  </div>;
}
