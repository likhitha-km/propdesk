"use client";

import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { PageHead, Guard } from "@/components/Shell";
import { Badge, Button, Field, Icon, Note, Panel, PriorityBadge, useToast } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { AVAILABILITY_LABEL, dateOnly, sentimentTone } from "@/lib/format";
import { categoryTree, useCan, useCategories, useMe, useProperties } from "@/lib/hooks";
import { CHANNELS, PRIORITIES, type Priority, type ResidentHit, type Sentiment } from "@/lib/types";
import { useDebounced } from "@/lib/useDebounced";

type Suggestion = { available: boolean; category_id: number | null; category: string | null; subcategory_id: number | null; subcategory: string | null;
  confidence: number; sentiment: Sentiment | null; priority: Priority; signals: string[] };
type Preview = { assignee_id: number | null; backup_id: number | null; explanation: string; candidates: { user_id: number; name: string; eligible: boolean; reasons: string[]; source: string; open_count: number }[] };

export default function LogCall() {
  const can = useCan();
  const router = useRouter();
  const toast = useToast();
  const { data: me } = useMe();
  const props = useProperties();
  const cats = useCategories();
  const tree = useMemo(() => categoryTree(cats.data?.filter((c) => c.active)), [cats.data]);
  const [propertyId, setPropertyId] = useState<number | null>(null);
  const [q, setQ] = useState("");
  const [resident, setResident] = useState<ResidentHit | null>(null);
  const [unknownCaller, setUnknownCaller] = useState(false);
  const [caller, setCaller] = useState({ name: "", phone: "" });
  const [place, setPlace] = useState<{ unit_id: number | null; area_id: number | null }>({ unit_id: null, area_id: null });
  const [channel, setChannel] = useState("Phone call");
  const [subject, setSubject] = useState("");
  const [notes, setNotes] = useState("");
  const [catId, setCatId] = useState<number | "">("");
  const [subId, setSubId] = useState<number | "">("");
  const [priority, setPriority] = useState<Priority | "">("");
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const idem = useRef(`${Date.now()}-${Math.random().toString(36).slice(2)}`);

  useEffect(() => { if (!propertyId && props.data?.length) setPropertyId(props.data[0].id); }, [props.data, propertyId]);
  const dq = useDebounced(q, 300);
  // Search every property the user covers; choosing a resident sets the property.
  const hits = useQuery({ queryKey: ["resident-search", dq], enabled: dq.trim().length >= 2 && !resident,
    queryFn: () => api<{ items: ResidentHit[] }>("/residents", { query: { q: dq } }) });
  const units = useQuery({ queryKey: ["units", propertyId], enabled: !!propertyId,
    queryFn: () => api<{ id: number; code: string; block: string }[]>(`/properties/${propertyId}/units`) });
  const areas = useQuery({ queryKey: ["areas", propertyId], enabled: !!propertyId,
    queryFn: () => api<{ id: number; name: string }[]>(`/properties/${propertyId}/common-areas`) });

  const text = `${subject}. ${notes}`.trim();
  const dText = useDebounced(text, 600);
  const suggestion = useQuery({ queryKey: ["suggest", dText], enabled: dText.length >= 20 && can("tickets.create"),
    queryFn: () => api<Suggestion>("/analysis/preview", { body: { text: dText } }), staleTime: Infinity });
  const s = suggestion.data?.available ? suggestion.data : null;
  const effCat = catId || s?.category_id || null;
  const effSub = catId ? subId || null : s?.subcategory_id ?? null;
  const effPriority = priority || s?.priority || "Normal";
  const preview = useQuery({ queryKey: ["alloc-preview", propertyId, effCat, effSub, effPriority], enabled: !!propertyId && !!effCat,
    queryFn: () => api<Preview>("/allocation/preview", { body: { property_id: propertyId, category_id: effCat, subcategory_id: effSub, priority: effPriority } }) });

  const unitId = resident?.unit?.id ?? place.unit_id;
  const problems = {
    caller: !resident && !caller.name.trim() ? "Choose the resident or enter the caller's name." : null,
    place: !unitId && !place.area_id ? "Choose the unit or the common area." : null,
    subject: subject.trim().length < 3 ? "Summarise the issue in a few words." : null,
    notes: notes.trim().length < 10 ? "Write what the resident reported (at least 10 characters)." : null,
  };
  const valid = !Object.values(problems).some(Boolean);

  const submit = async () => {
    setTried(true); setError(null);
    if (!valid || !propertyId) return;
    setBusy(true);
    try {
      const r = await api<{ number: string }>("/tickets", { headers: { "Idempotency-Key": idem.current }, body: {
        property_id: propertyId, resident_id: resident?.id ?? null, lease_id: resident?.lease?.id ?? null, unit_id: unitId,
        common_area_id: place.area_id, caller_name: resident ? resident.name : caller.name, caller_phone: resident ? resident.phone : caller.phone,
        channel, subject, description: notes, category_id: catId || null, subcategory_id: catId ? subId || null : null, priority: priority || null } });
      toast(`Ticket ${r.number} logged`);
      router.push(`/tickets/${r.number}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The ticket could not be saved. Please try again.");
      setBusy(false);
    }
  };

  const reset = (pid: number) => { setPropertyId(pid); setResident(null); setQ(""); setPlace({ unit_id: null, area_id: null }); };
  const subs = tree.find((c) => c.id === catId)?.children ?? [];
  const who = preview.data;
  const nameOf = (id: number | null) => who?.candidates.find((c) => c.user_id === id)?.name;

  return <Guard allow={can("tickets.create")}>
    <div className="page">
      <PageHead title="Log a call" subtitle="Record what the resident tells you. PropDesk suggests the category and priority and finds the right person." />
      <div className="split">
        <div className="stack">
          <Panel title="1. Who is calling?">
            <div className="stack" style={{ gap: 14 }}>
              <div className="form-grid">
                <Field label="Property" required><select className="select" value={propertyId ?? ""} onChange={(e) => reset(Number(e.target.value))}>
                  {props.data?.filter((p) => p.active).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
                <Field label="How did they contact you?"><select className="select" value={channel} onChange={(e) => setChannel(e.target.value)}>
                  {CHANNELS.map((c) => <option key={c}>{c}</option>)}</select></Field>
              </div>
              {resident ? <div className="picked">
                <span className="avatar lg">{resident.name.split(" ").map((x) => x[0]).join("").slice(0, 2)}</span>
                <div style={{ flex: 1 }}><strong>{resident.name}</strong>
                  <div className="small muted">{resident.unit ? `Unit ${resident.unit.code}` : "No current unit"} · {resident.phone || "No phone on file"} · {resident.type}</div>
                  <div className="small">{resident.lease ? <>Lease {resident.lease.reference} since {dateOnly(resident.lease.start_date)}</> : <span className="warn-text">No active lease on record</span>}</div></div>
                <Button size="sm" onClick={() => { setResident(null); setQ(""); }}>Change</Button>
              </div> : !unknownCaller ? <>
                <Field label="Find the resident" hint="Search by name, phone number or unit across your properties" error={tried ? problems.caller : null}>
                  <div className="search"><Icon name="search" /><input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. Kavitha, 98450 or B-902" autoFocus /></div>
                </Field>
                {hits.data && <div className="result-list" role="listbox">
                  {hits.data.items.length === 0 && <div className="empty" style={{ padding: 14 }}>No resident matches “{dq}” at your properties.</div>}
                  {hits.data.items.map((r) => <button key={`${r.id}-${r.lease?.id ?? 0}`} onClick={() => { setPropertyId(r.property.id); setPlace({ unit_id: null, area_id: null }); setResident(r); }} role="option" aria-selected="false">
                    <span className="avatar">{r.name.split(" ").map((x) => x[0]).join("").slice(0, 2)}</span>
                    <span style={{ flex: 1 }}><span className="cell-main">{r.name}</span><span className="cell-sub">{r.unit ? `Unit ${r.unit.code}` : "No current unit"} · {r.property.name} · {r.phone}</span></span>
                    {r.lease ? <Badge tone="ok">Active lease</Badge> : <Badge>No lease</Badge>}</button>)}
                </div>}
                <button className="btn ghost sm" style={{ alignSelf: "flex-start" }} onClick={() => setUnknownCaller(true)}>Caller is not in the records</button>
              </> : <>
                <div className="form-grid">
                  <Field label="Caller name" required error={tried ? problems.caller : null}><input className="input" value={caller.name} onChange={(e) => setCaller({ ...caller, name: e.target.value })} /></Field>
                  <Field label="Phone number"><input className="input" value={caller.phone} onChange={(e) => setCaller({ ...caller, phone: e.target.value })} /></Field>
                </div>
                <button className="btn ghost sm" style={{ alignSelf: "flex-start" }} onClick={() => setUnknownCaller(false)}>Search the resident records instead</button>
              </>}
              <div className="form-grid">
                <Field label="Unit" hint={resident?.unit ? "From the resident's lease" : "Leave empty if the issue is in a shared area"}>
                  <select className="select" value={resident?.unit?.id ?? place.unit_id ?? ""} disabled={!!resident?.unit} onChange={(e) => setPlace({ ...place, unit_id: e.target.value ? Number(e.target.value) : null })}>
                    <option value="">No unit</option>{units.data?.map((u) => <option key={u.id} value={u.id}>{u.code}{u.block ? ` · ${u.block}` : ""}</option>)}</select></Field>
                <Field label="Common area" hint="Lift, pool, gate, parking and other shared spaces" error={tried ? problems.place : null}>
                  <select className="select" value={place.area_id ?? ""} onChange={(e) => setPlace({ ...place, area_id: e.target.value ? Number(e.target.value) : null })}>
                    <option value="">Not a common area</option>{areas.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>
              </div>
            </div>
          </Panel>
          <Panel title="2. What is the issue?">
            <div className="stack" style={{ gap: 14 }}>
              <Field label="Issue summary" required error={tried ? problems.subject : null}><input className={`input ${tried && problems.subject ? "invalid" : ""}`} value={subject} maxLength={200} onChange={(e) => setSubject(e.target.value)} placeholder="e.g. Water leaking from bathroom ceiling" /></Field>
              <Field label="Call notes" required hint={`${notes.trim().length} characters · include what the resident said, how long it has been happening and anything urgent`} error={tried ? problems.notes : null}>
                <textarea className={`textarea ${tried && problems.notes ? "invalid" : ""}`} rows={6} value={notes} maxLength={5000} onChange={(e) => setNotes(e.target.value)} placeholder="What did the resident report?" /></Field>
            </div>
          </Panel>
        </div>
        <div className="stack">
          <Panel title="Suggested from the notes" subtitle="Updates as you type. You can change anything before saving.">
            {!s ? <div className="muted small">{dText.length < 20 ? "Start typing the call notes to see a suggested category and priority." : suggestion.isFetching ? "Reading the notes…" : "Suggestions are not available right now; choose the category yourself."}</div> :
              <div className="stack" style={{ gap: 10 }}>
                <div className="kv"><span>Category</span><strong>{s.category ?? "Not sure"}{s.subcategory ? ` · ${s.subcategory}` : ""}</strong></div>
                <div className="kv"><span>How sure</span><span>{Math.round(s.confidence * 100)}%{s.confidence < 0.45 && <span className="warn-text"> · please check</span>}</span></div>
                <div className="kv"><span>Priority</span><PriorityBadge p={s.priority} /></div>
                <div className="kv"><span>Resident&apos;s tone</span>{s.sentiment ? <Badge tone={sentimentTone(s.sentiment)} dot>{s.sentiment}</Badge> : "—"}</div>
                {s.signals.length > 0 && <div className="chips">{s.signals.map((x) => <Badge key={x} tone="warn">{x}</Badge>)}</div>}
              </div>}
          </Panel>
          <Panel title="Category and priority">
            <div className="stack" style={{ gap: 12 }}>
              <Field label="Category"><select className="select" value={catId} onChange={(e) => { setCatId(e.target.value ? Number(e.target.value) : ""); setSubId(""); }}>
                <option value="">{s?.category ? `Use suggestion (${s.category})` : "Let PropDesk decide"}</option>
                {tree.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
              {catId !== "" && subs.length > 0 && <Field label="Sub-category"><select className="select" value={subId} onChange={(e) => setSubId(e.target.value ? Number(e.target.value) : "")}>
                <option value="">Not sure</option>{subs.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>}
              <Field label="Priority"><select className="select" value={priority} onChange={(e) => setPriority(e.target.value as Priority | "")}>
                <option value="">{s ? `Use suggestion (${s.priority})` : "Let PropDesk decide"}</option>{PRIORITIES.map((p) => <option key={p}>{p}</option>)}</select></Field>
            </div>
          </Panel>
          <Panel title="Who will get it">
            {!effCat ? <div className="muted small">Shown once the category is known.</div> : !who ? <div className="muted small">Checking availability…</div> :
              <div className="stack" style={{ gap: 8 }}>
                {who.assignee_id ? <div className="kv"><span>Assigned to</span><strong>{nameOf(who.assignee_id)}</strong></div> : <Note tone="warn">Nobody is available right now. The ticket will wait in the unassigned queue and the property manager will be alerted.</Note>}
                {who.backup_id && <div className="kv"><span>Backup</span><span>{nameOf(who.backup_id)}</span></div>}
                <div className="small muted">{who.explanation}</div>
                {who.candidates.filter((c) => !c.eligible && c.source !== "team").slice(0, 3).map((c) => <div key={c.user_id} className="small"><span className="muted">{c.name}:</span> {c.reasons.map((r) => AVAILABILITY_LABEL[r] ?? r).join(", ")}</div>)}
              </div>}
          </Panel>
          {error && <Note tone="bad">{error}</Note>}
          {tried && !valid && <Note tone="warn">Please complete the highlighted fields.</Note>}
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <Button onClick={() => router.back()}>Cancel</Button>
            <Button variant="primary" icon="check" busy={busy} onClick={submit}>Save ticket</Button>
          </div>
          <small className="muted" style={{ textAlign: "right" }}>Logged by {me?.user?.name}</small>
        </div>
      </div>
    </div>
  </Guard>;
}
