"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { Badge, Button, Empty, ErrorNote, Field, Loading, Modal, Note, Panel, PriorityBadge, SentimentBadge, SlaBadge, StatusBadge, useRun } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { AVAILABILITY_LABEL, availabilityTone, dateOnly, duration, when } from "@/lib/format";
import { categoryTree, useAction, useCategories, useStaff } from "@/lib/hooks";
import { PRIORITIES, type Priority, type TicketDetail } from "@/lib/types";

type ModalKind = null | "hold" | "resolve" | "close" | "reopen" | "cancel" | "duplicate" | "assign" | "decline" | "reclassify" | "edit";

const SOURCE_LABEL: Record<string, string> = { staff: "Staff", manager: "Manager", system: "System", auto: "Automatic" };
const CAT_SOURCE: Record<string, string> = { auto: "Suggested automatically", staff: "Chosen by staff", corrected: "Corrected by staff", import: "From ticket history", pending: "Being worked out" };
const ASSIGN_REASON: Record<string, string> = { auto: "Primary contact", backup: "Backup", team_pool: "Team member", manual: "Assigned by manager", declined: "After decline",
  unavailable: "Staff unavailable", import: "From ticket history", none_available: "Nobody available" };

export default function TicketPage() {
  const { number } = useParams<{ number: string }>();
  const router = useRouter();
  const run = useRun();
  const [modal, setModal] = useState<ModalKind>(null);
  const [reply, setReply] = useState({ kind: "reply" as "reply" | "note", body: "" });
  const key = ["ticket", number];
  const q = useQuery({
    queryKey: key, queryFn: () => api<TicketDetail>(`/tickets/${number}`),
    refetchInterval: (query) => (query.state.data?.analysis_status === "pending" ? 1500 : 30_000),
  });
  const act = useAction((body: Record<string, unknown>) => api(`/tickets/${number}/actions`, { body }), [key, ["tickets"]]);
  const comment = useAction((body: { kind: string; body: string }) => api(`/tickets/${number}/comments`, { body }), [key]);
  const ack = useAction(() => api(`/tickets/${number}/escalation/acknowledge`, { body: {} }), [key]);
  const auto = useAction(() => api<{ explanation: string }>(`/tickets/${number}/auto-assign`, { body: {} }), [key, ["tickets"]]);

  if (q.error) return <div className="page">{q.error instanceof ApiError && q.error.status === 404 ?
    <div className="panel"><Empty title="Ticket not found" action={<Button onClick={() => router.push("/tickets")}>Back to tickets</Button>}>{number} does not exist, or it is at a property or team you do not have access to.</Empty></div>
    : <ErrorNote error={q.error} retry={() => q.refetch()} />}</div>;
  if (!q.data) return <div className="page"><Loading rows={8} /></div>;
  const t = q.data;
  const can = (a: string) => t.allowed_actions.includes(a);
  const doAction = (action: string, extra: Record<string, unknown> = {}, msg?: string) => run(() => act.mutateAsync({ action, ...extra }), msg);
  const sla = t.sla;
  const meterTone = sla.state === "breached" || sla.state === "missed" ? "bad" : sla.state === "at_risk" ? "warn" : "";

  return <div className="page">
    <div className="row"><Link href="/tickets" className="btn ghost sm">‹ Tickets</Link></div>
    <div className="page-head">
      <div>
        <div className="row small muted"><span className="ticket-no">{t.number}</span><span>· {t.property.name}</span><span>· logged {when(t.created_at)}{t.created_by ? ` by ${t.created_by}` : ""} · {t.channel}</span></div>
        <h2 style={{ marginTop: 4 }}>{t.subject}</h2>
        <div className="row" style={{ marginTop: 8 }}><StatusBadge s={t.status} /><PriorityBadge p={t.priority} /><SentimentBadge s={t.sentiment} /><SlaBadge sla={sla} />
          {t.escalation_level > 0 && <Badge tone="bad">{t.escalation_level > 1 ? "Escalated to senior management" : "Escalated to property management"}</Badge>}</div>
      </div>
      <div className="row">
        {can("take") && <Button variant="primary" onClick={() => doAction("take", {}, "The ticket is now yours.")}>Take this ticket</Button>}
        {can("start") && <Button variant="primary" onClick={() => doAction("start", {}, "Work started.")}>Start work</Button>}
        {can("resume") && <Button variant="primary" onClick={() => doAction("resume", {}, "Work resumed.")}>Resume work</Button>}
        {can("hold") && <Button onClick={() => setModal("hold")}>Put on hold</Button>}
        {can("resolve") && <Button variant={t.status === "in_progress" ? "primary" : "secondary"} icon="check" onClick={() => setModal("resolve")}>Resolve</Button>}
        {can("close") && <Button variant="primary" onClick={() => setModal("close")}>Close</Button>}
        {can("reopen") && <Button onClick={() => setModal("reopen")}>Reopen</Button>}
        {can("decline") && <Button onClick={() => setModal("decline")}>I can&apos;t take this</Button>}
        {can("edit") && <Button variant="ghost" onClick={() => setModal("edit")}>Edit details</Button>}
        {can("duplicate") && <Button variant="ghost" onClick={() => setModal("duplicate")}>Mark duplicate</Button>}
        {can("cancel") && <Button variant="ghost" onClick={() => setModal("cancel")}>Cancel ticket</Button>}
      </div>
    </div>

    {t.analysis_status === "pending" && <Note tone="info"><span className="spinner" style={{ width: 12, height: 12, verticalAlign: -1, marginRight: 8 }} />Reading the call notes to choose the category, priority and the right person…</Note>}
    {t.analysis_status === "failed" && <Note tone="warn">Automatic suggestions were not available for this ticket. Please check the category and priority.</Note>}
    {t.needs_category_review && t.analysis_status !== "pending" && <div className="banner t-warn"><div className="grow"><strong>Please check the category</strong>
      PropDesk was only {t.category_confidence ? Math.round(t.category_confidence * 100) : 0}% sure this is {t.category?.name ?? "categorised correctly"}{t.category_alternatives.length > 1 ? ` (other possibilities: ${t.category_alternatives.slice(1).map((a) => a.name).join(", ")})` : ""}.</div>
      {can("reclassify") && <div className="row"><Button size="sm" onClick={() => run(() => api(`/tickets/${number}/classification`, { method: "PATCH", body: { category_id: t.category?.id, subcategory_id: t.subcategory?.id ?? null, priority: t.priority } }).then(() => q.refetch()), "Category confirmed.")} disabled={!t.category}>It is correct</Button><Button size="sm" variant="primary" onClick={() => setModal("reclassify")}>Change category</Button></div>}</div>}
    {t.escalation_state === "waiting" && <div className="banner t-bad"><div className="grow"><strong>Escalated{t.escalated_at ? ` ${when(t.escalated_at)}` : ""}</strong>{t.escalation_reason}. {t.escalation_level === 1 ? "If nobody acknowledges it, it goes to senior management." : ""}</div>
      {can("acknowledge") && <Button size="sm" variant="primary" onClick={() => run(() => ack.mutateAsync(undefined), "Escalation acknowledged.")}>Acknowledge</Button>}</div>}
    {t.status === "on_hold" && <Note tone="warn"><strong>On hold:</strong> {t.hold_reason}. The resolution target is paused.</Note>}
    {t.is_imported && <Note tone="neutral">Imported from the previous ticket log.{t.legacy && Object.keys(t.legacy).length > 0 && <> Original values kept: {Object.entries(t.legacy).map(([k, v]) => `${k.replace("_", " ")} “${v}”`).join(", ")}.</>}</Note>}

    <div className="split">
      <div className="stack">
        <Panel title="Call notes">
          <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{t.description}</p>
          {t.urgency_signals.length > 0 && <div className="chips" style={{ marginTop: 12 }}>{t.urgency_signals.map((s) => <Badge key={s} tone="warn">{s}</Badge>)}</div>}
          {t.resolution_notes && t.status !== "cancelled" && <div className="comment resolution" style={{ marginTop: 14 }}><header><strong>Resolution</strong>{t.resolved_at && <span>{when(t.resolved_at)}</span>}</header><p>{t.resolution_notes}</p></div>}
          {t.status === "cancelled" && t.resolution_notes && <Note tone="neutral"><strong>Cancelled:</strong> {t.resolution_notes}</Note>}
        </Panel>
        <Panel title="Updates" subtitle="Updates record what was said to or by the resident. Internal notes are for staff only." action={<Badge>{t.comments.length}</Badge>}>
          <div className="stack" style={{ gap: 10 }}>
            {t.comments.length === 0 && <div className="muted small">No updates yet.</div>}
            {t.comments.map((c) => <div key={c.id} className={`comment ${c.kind === "note" ? "note-kind" : c.kind}`}><header><strong>{c.author}</strong>
              <span>{c.kind === "reply" ? "Update" : c.kind === "note" ? "Internal note" : "Resolution"}</span><span>· {when(c.created_at)}</span>
              {c.sentiment && <span style={{ marginLeft: "auto" }}><SentimentBadge s={c.sentiment} /></span>}</header><p>{c.body}</p></div>)}
            {(can("reply") || can("note")) && <div className="stack" style={{ gap: 8 }}>
              <div className="seg" role="radiogroup" aria-label="Update type">
                {can("reply") && <button className={reply.kind === "reply" ? "on" : ""} onClick={() => setReply({ ...reply, kind: "reply" })}>Update</button>}
                <button className={reply.kind === "note" || !can("reply") ? "on" : ""} onClick={() => setReply({ ...reply, kind: "note" })}>Internal note</button>
              </div>
              <textarea className="textarea" rows={3} value={reply.body} maxLength={5000} onChange={(e) => setReply({ ...reply, body: e.target.value })}
                placeholder={reply.kind === "reply" && can("reply") ? "What was done or what did the resident say?" : "Visible to staff only"} aria-label="Update text" />
              <div className="row" style={{ justifyContent: "flex-end" }}><Button variant="primary" disabled={reply.body.trim().length < 2} busy={comment.isPending}
                onClick={async () => { if (await run(() => comment.mutateAsync({ kind: can("reply") ? reply.kind : "note", body: reply.body }), "Update added.")) setReply({ ...reply, body: "" }); }}>Add {reply.kind === "reply" && can("reply") ? "update" : "note"}</Button></div>
            </div>}
          </div>
        </Panel>
        <Panel title="Activity history" subtitle="Every change to this ticket, newest first">
          <ul className="timeline">{t.events.map((e) => <li key={e.id}><span className={`tdot ${e.source}`} /><div><strong>{e.summary}</strong>
            <small>{when(e.created_at)} · {e.actor ?? SOURCE_LABEL[e.source] ?? e.source}</small></div></li>)}</ul>
        </Panel>
      </div>

      <div className="stack">
        <Panel title="Service level" action={<SlaBadge sla={sla} />}>
          <div className="stack" style={{ gap: 10 }}>
            {sla.percent_elapsed !== null && <div className={`meter ${meterTone}`}><i style={{ width: `${Math.min(100, sla.percent_elapsed)}%` }} /></div>}
            <div className="kv"><span>First response due</span><span className={t.respond_breached ? "danger-text" : ""}>{when(t.respond_due_at)}</span></div>
            <div className="kv"><span>First response</span><span>{t.first_response_at ? `${when(t.first_response_at)}${t.respond_breached ? " · late" : ""}` : <span className={sla.respond === "breached" ? "danger-text" : "muted"}>Not yet</span>}</span></div>
            <div className="kv"><span>Resolution due</span><span className={t.resolve_breached ? "danger-text" : ""}>{when(t.resolve_due_at)}</span></div>
            {t.resolved_at && <div className="kv"><span>Resolved</span><span>{when(t.resolved_at)}</span></div>}
            {t.closed_at && <div className="kv"><span>Closed</span><span>{when(t.closed_at)}{t.rating ? ` · rated ${t.rating}/5` : ""}</span></div>}
            {t.hold_minutes > 0 && <div className="kv"><span>Time on hold</span><span>{duration(t.hold_minutes)}</span></div>}
          </div>
        </Panel>
        <Panel title="Resident and location">
          <div className="stack" style={{ gap: 8 }}>
            <div className="kv"><span>Caller</span><span>{t.resident ? <Link href={`/residents?id=${t.resident.id}`}>{t.resident.name}</Link> : t.caller_name}</span></div>
            <div className="kv"><span>Phone</span><span>{t.resident?.phone || t.caller_phone || "—"}</span></div>
            <div className="kv"><span>Property</span><span>{t.property.name}</span></div>
            <div className="kv"><span>{t.unit ? "Unit" : "Common area"}</span><span>{t.unit ? `${t.unit.code}${t.unit.block ? ` · ${t.unit.block}` : ""}` : t.common_area?.name ?? "—"}</span></div>
            {t.unit && t.common_area && <div className="kv"><span>Common area</span><span>{t.common_area.name}</span></div>}
            <div className="kv"><span>Lease</span><span>{t.lease ? `${t.lease.reference} · since ${dateOnly(t.lease.start_date)}` : <span className="muted">Not linked</span>}</span></div>
            {t.resident_history.length > 0 && <><div className="small muted" style={{ marginTop: 6 }}>Recent tickets from this resident</div>
              {t.resident_history.map((h) => <div key={h.number} className="row small between"><Link href={`/tickets/${h.number}`}>{h.number}</Link><span className="muted" style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{h.subject}</span><span>{h.status}</span></div>)}</>}
          </div>
        </Panel>
        <Panel title="Category and priority" action={can("reclassify") && <Button size="sm" variant="ghost" onClick={() => setModal("reclassify")}>Change</Button>}>
          <div className="stack" style={{ gap: 8 }}>
            <div className="kv"><span>Category</span><strong>{t.category?.name ?? "Not set"}</strong></div>
            <div className="kv"><span>Sub-category</span><span>{t.subcategory?.name ?? "—"}</span></div>
            <div className="kv"><span>Priority</span><PriorityBadge p={t.priority} /></div>
            <div className="small muted">{CAT_SOURCE[t.category_source] ?? ""}{t.category_source === "auto" && t.category_confidence ? ` · ${Math.round(t.category_confidence * 100)}% sure` : ""}
              {t.sentiment_confidence ? ` · sentiment ${Math.round(t.sentiment_confidence * 100)}% sure` : ""}</div>
          </div>
        </Panel>
        <Panel title="Allocation" action={can("assign") && <div className="row"><Button size="sm" variant="ghost" onClick={() => run(async () => { const r = await auto.mutateAsync(undefined); return r; }, "Allocation re-run.")}>Re-run</Button><Button size="sm" onClick={() => setModal("assign")}>Reassign</Button></div>}>
          <div className="stack" style={{ gap: 8 }}>
            <div className="kv"><span>Assigned to</span><strong>{t.assignee?.name ?? <Badge tone="purple">Unassigned</Badge>}</strong></div>
            <div className="kv"><span>Backup</span><span>{t.backup?.name ?? "—"}</span></div>
            {t.assignments[0] && <div className="small muted">{t.assignments[0].explanation}</div>}
            {t.assignments.length > 1 && <details><summary className="small" style={{ cursor: "pointer" }}>Allocation history ({t.assignments.length})</summary>
              <ul className="timeline" style={{ marginTop: 6 }}>{t.assignments.map((a, i) => <li key={i}><span className="tdot" /><div><strong>{a.assignee ?? "Unassigned"}</strong><small>{ASSIGN_REASON[a.reason] ?? a.reason} · {when(a.assigned_at)}{a.assigned_by ? ` · by ${a.assigned_by}` : ""}</small></div></li>)}</ul></details>}
          </div>
        </Panel>
      </div>
    </div>
    <ActionModals kind={modal} t={t} onClose={() => setModal(null)} doAction={doAction} refetch={() => q.refetch()} />
  </div>;
}

function ActionModals({ kind, t, onClose, doAction, refetch }: { kind: ModalKind; t: TicketDetail; onClose: () => void; doAction: (a: string, x?: Record<string, unknown>, m?: string) => Promise<boolean>; refetch: () => void }) {
  const [text, setText] = useState("");
  const [rating, setRating] = useState<number | null>(null);
  if (!kind) return null;
  const simple: Record<string, [string, string, string, string, number]> = {
    hold: ["Put on hold", "Why is work paused? The resolution target pauses while the ticket is on hold.", "e.g. Waiting for the spare part / resident not at home", "Put on hold", 3],
    resolve: ["Resolve ticket", "Describe what was done. The helpdesk will confirm with the resident before closing.", "e.g. Replaced the leaking joint and tested for 30 minutes", "Resolve", 5],
    reopen: ["Reopen ticket", "Why is the issue not fixed?", "e.g. Resident reports the leak has started again", "Reopen", 5],
    cancel: ["Cancel ticket", "Cancelled tickets are kept in the history but are not counted as resolved.", "e.g. Logged by mistake / resident withdrew the request", "Cancel ticket", 5],
  };
  if (kind in simple) {
    const [title, sub, ph, cta, min] = simple[kind];
    return <Modal title={title} subtitle={sub} onClose={onClose} footer={<><Button onClick={onClose}>Back</Button>
      <Button variant={kind === "cancel" ? "danger" : "primary"} disabled={text.trim().length < min} onClick={async () => { if (await doAction(kind, { note: text }, `${title.split(" ")[0]} done.`)) onClose(); }}>{cta}</Button></>}>
      <textarea className="textarea" rows={4} value={text} onChange={(e) => setText(e.target.value)} placeholder={ph} aria-label={title} />
    </Modal>;
  }
  if (kind === "close") return <Modal title="Close ticket" subtitle="Confirm the resident is satisfied, and record their rating if they gave one." onClose={onClose}
    footer={<><Button onClick={onClose}>Back</Button><Button variant="primary" onClick={async () => { if (await doAction("close", { rating }, "Ticket closed.")) onClose(); }}>Close ticket</Button></>}>
    <Field label="Resident rating (optional)"><div className="row">{[1, 2, 3, 4, 5].map((n) => <button key={n} className={`chip ${rating === n ? "on" : ""}`} onClick={() => setRating(rating === n ? null : n)}>{n}</button>)}<span className="small muted">1 = very unhappy, 5 = very happy</span></div></Field>
  </Modal>;
  if (kind === "duplicate") return <Modal title="Mark as duplicate" onClose={onClose} footer={<><Button onClick={onClose}>Back</Button>
    <Button variant="primary" disabled={!text.trim()} onClick={async () => { if (await doAction("duplicate", { duplicate_of: text.trim() }, "Marked as duplicate.")) onClose(); }}>Mark as duplicate</Button></>}>
    <Field label="Original ticket number"><input className="input" value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. SOR-00085" /></Field>
  </Modal>;
  if (kind === "assign") return <AssignModal t={t} onClose={onClose} refetch={refetch} />;
  if (kind === "decline") return <DeclineModal t={t} onClose={onClose} refetch={refetch} />;
  if (kind === "reclassify") return <ReclassifyModal t={t} onClose={onClose} refetch={refetch} />;
  if (kind === "edit") return <EditModal t={t} onClose={onClose} refetch={refetch} />;
  return null;
}

function AssignModal({ t, onClose, refetch }: { t: TicketDetail; onClose: () => void; refetch: () => void }) {
  const staff = useStaff();
  const run = useRun();
  const [pick, setPick] = useState<number | null | undefined>(undefined);
  const [note, setNote] = useState("");
  const [all, setAll] = useState(false);
  const list = (staff.data ?? []).filter((s) => s.active && s.role.receives_tickets && (s.all_properties || s.property_ids.includes(t.property.id)) && s.id !== t.assignee?.id);
  const ranked = [...list].sort((a, b) => Number(b.availability === "available") - Number(a.availability === "available") || a.open_tickets - b.open_tickets);
  const shown = all ? ranked : ranked.filter((s) => !t.category || s.skill_category_ids.includes(t.category.id) || s.skill_category_ids.includes(t.subcategory?.id ?? -1));
  return <Modal wide title={`Reassign ${t.number}`} subtitle={`Currently ${t.assignee?.name ?? "unassigned"}. Staff who cover ${t.property.name}.`} onClose={onClose}
    footer={<><Button onClick={onClose}>Back</Button><Button variant="primary" disabled={pick === undefined} onClick={async () => {
      if (await run(() => api(`/tickets/${t.number}/assign`, { body: { assignee_id: pick, note } }), pick === null ? "Returned to the unassigned queue." : "Ticket reassigned.")) { refetch(); onClose(); }
    }}>{pick === null ? "Return to queue" : "Assign"}</Button></>}>
    {staff.isLoading ? <Loading /> : <div className="result-list" style={{ maxHeight: 340 }}>
      {t.assignee && <button className={pick === null ? "on" : ""} onClick={() => setPick(null)}><span className="avatar">—</span><span style={{ flex: 1 }}><span className="cell-main">Unassigned queue</span><span className="cell-sub">Anyone in the team can take it</span></span></button>}
      {shown.length === 0 && <div className="empty" style={{ padding: 14 }}>Nobody with this skill covers the property. Show everyone to override.</div>}
      {shown.map((s) => <button key={s.id} className={pick === s.id ? "on" : ""} onClick={() => setPick(s.id)}>
        <span className="avatar">{s.name.split(" ").map((x) => x[0]).join("").slice(0, 2)}</span>
        <span style={{ flex: 1 }}><span className="cell-main">{s.name}</span><span className="cell-sub">{s.department?.name ?? s.role.name}{s.title ? ` · ${s.title}` : ""} · {s.open_tickets} open</span></span>
        <Badge tone={availabilityTone(s.availability)} dot>{AVAILABILITY_LABEL[s.availability]}</Badge></button>)}
    </div>}
    <label className="checkbox"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />Show everyone who covers this property, not only people with this skill</label>
    <Field label="Reason (optional)"><input className="input" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} placeholder="Shown in the activity history" /></Field>
  </Modal>;
}

function DeclineModal({ t, onClose, refetch }: { t: TicketDetail; onClose: () => void; refetch: () => void }) {
  const reasons = useQuery({ queryKey: ["decline-reasons"], queryFn: () => api<{ id: number; label: string }[]>("/decline-reasons") });
  const run = useRun();
  const [rid, setRid] = useState<number | "">("");
  const [why, setWhy] = useState("");
  return <Modal title="I can't take this ticket" subtitle="It moves straight to the next available person, and your manager is told." onClose={onClose}
    footer={<><Button onClick={onClose}>Back</Button><Button variant="primary" disabled={!rid && why.trim().length < 5} onClick={async () => {
      if (await run(() => api(`/tickets/${t.number}/decline`, { body: { reason_id: rid || null, explanation: why } }), "Passed on to the next available person.")) { refetch(); onClose(); }
    }}>Pass it on</Button></>}>
    <Field label="Reason"><select className="select" value={rid} onChange={(e) => setRid(e.target.value ? Number(e.target.value) : "")}><option value="">Choose a reason…</option>{reasons.data?.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}</select></Field>
    <Field label="More detail" hint={rid ? "Optional" : "Required if no reason is chosen"}><textarea className="textarea" rows={3} value={why} onChange={(e) => setWhy(e.target.value)} /></Field>
  </Modal>;
}

function ReclassifyModal({ t, onClose, refetch }: { t: TicketDetail; onClose: () => void; refetch: () => void }) {
  const tree = categoryTree(useCategories().data?.filter((c) => c.active));
  const run = useRun();
  const [cat, setCat] = useState<number | "">(t.category?.id ?? "");
  const [sub, setSub] = useState<number | "">(t.subcategory?.id ?? "");
  const [prio, setPrio] = useState<Priority>(t.priority);
  const [note, setNote] = useState("");
  const [realloc, setRealloc] = useState(["new", "assigned", "reopened"].includes(t.status));
  const subs = useMemo(() => tree.find((c) => c.id === cat)?.children ?? [], [tree, cat]);
  return <Modal title="Change category or priority" subtitle="Corrections help PropDesk suggest better categories in future." onClose={onClose}
    footer={<><Button onClick={onClose}>Back</Button><Button variant="primary" disabled={!cat} onClick={async () => {
      if (await run(() => api(`/tickets/${t.number}/classification`, { method: "PATCH", body: { category_id: cat, subcategory_id: sub || null, priority: prio, note, reallocate: realloc } }), "Ticket updated.")) { refetch(); onClose(); }
    }}>Save</Button></>}>
    <div className="form-grid">
      <Field label="Category" required><select className="select" value={cat} onChange={(e) => { setCat(e.target.value ? Number(e.target.value) : ""); setSub(""); }}><option value="">Choose…</option>{tree.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
      <Field label="Sub-category"><select className="select" value={sub} onChange={(e) => setSub(e.target.value ? Number(e.target.value) : "")} disabled={!subs.length}><option value="">{subs.length ? "Not sure" : "None"}</option>{subs.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
      <Field label="Priority" required><select className="select" value={prio} onChange={(e) => setPrio(e.target.value as Priority)}>{PRIORITIES.map((p) => <option key={p}>{p}</option>)}</select></Field>
      <Field label="Reason (optional)"><input className="input" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} /></Field>
    </div>
    {["new", "assigned", "reopened"].includes(t.status) && <label className="checkbox"><input type="checkbox" checked={realloc} onChange={(e) => setRealloc(e.target.checked)} />Find the right person again for the new category</label>}
    <Note tone="neutral">Changing the priority recalculates the service level targets from now.</Note>
  </Modal>;
}

function EditModal({ t, onClose, refetch }: { t: TicketDetail; onClose: () => void; refetch: () => void }) {
  const run = useRun();
  const [f, setF] = useState({ subject: t.subject, description: t.description, caller_name: t.caller_name, caller_phone: t.caller_phone });
  return <Modal wide title="Edit ticket details" subtitle="Changes to the call notes are re-checked for the resident's tone." onClose={onClose}
    footer={<><Button onClick={onClose}>Back</Button><Button variant="primary" onClick={async () => {
      if (await run(() => api(`/tickets/${t.number}`, { method: "PATCH", body: f }), "Details updated.")) { refetch(); onClose(); }
    }}>Save changes</Button></>}>
    <Field label="Issue summary"><input className="input" value={f.subject} maxLength={200} onChange={(e) => setF({ ...f, subject: e.target.value })} /></Field>
    <Field label="Call notes"><textarea className="textarea" rows={6} value={f.description} maxLength={5000} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
    <div className="form-grid"><Field label="Caller name"><input className="input" value={f.caller_name} onChange={(e) => setF({ ...f, caller_name: e.target.value })} /></Field>
      <Field label="Caller phone"><input className="input" value={f.caller_phone} onChange={(e) => setF({ ...f, caller_phone: e.target.value })} /></Field></div>
  </Modal>;
}
