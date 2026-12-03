"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError } from "@/lib/api";
import { initials, priorityTone, sentimentTone, slaText, slaTone, statusTone, type Tone } from "@/lib/format";
import type { Priority, Sentiment, Sla, Status } from "@/lib/types";
import { STATUS_LABEL } from "@/lib/types";

const PATHS: Record<string, ReactNode> = {
  home: <><path d="M3 11 12 4l9 7" /><path d="M5 10v10h14V10" /></>,
  grid: <><rect x="3" y="3" width="7" height="7" rx="1" /><rect x="14" y="3" width="7" height="7" rx="1" /><rect x="3" y="14" width="7" height="7" rx="1" /><rect x="14" y="14" width="7" height="7" rx="1" /></>,
  ticket: <><path d="M4 6h16v4a2 2 0 0 0 0 4v4H4v-4a2 2 0 0 0 0-4V6Z" /><path d="M13 6v12" strokeDasharray="2 2" /></>,
  phone: <path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2Z" />,
  users: <><circle cx="9" cy="8" r="3" /><path d="M3 19c0-3.5 2.5-6 6-6s6 2.5 6 6" /><path d="M16 5a3 3 0 0 1 0 6m1.5 2.5c2.5.6 3.5 2.6 3.5 5.5" /></>,
  person: <><circle cx="12" cy="8" r="4" /><path d="M4 21c0-4.5 3.5-7.5 8-7.5s8 3 8 7.5" /></>,
  building: <><path d="M4 21V5l8-2v18M12 7h8v14M7 8h2m-2 4h2m-2 4h2m6-5h2m-2 4h2" /><path d="M2 21h20" /></>,
  route: <><circle cx="6" cy="6" r="2" /><circle cx="18" cy="18" r="2" /><path d="M8 6h5a4 4 0 0 1 0 8H11a4 4 0 0 0 0 8h5" /></>,
  clock: <><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></>,
  chart: <><path d="M4 20V10m6 10V4m6 16v-7" /><path d="M2 20h20" /></>,
  file: <><path d="M6 3h8l4 4v14H6z" /><path d="M14 3v4h4M9 12h6m-6 4h6" /></>,
  upload: <><path d="M12 15V4m0 0L8 8m4-4 4 4" /><path d="M4 15v5h16v-5" /></>,
  download: <><path d="M12 4v11m0 0 4-4m-4 4-4-4" /><path d="M4 19h16" /></>,
  settings: <><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.6 1.6 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.6 1.6 0 0 0-1.8-.3 1.6 1.6 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.6 1.6 0 0 0-1-1.5 1.6 1.6 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.6 1.6 0 0 0 .3-1.8 1.6 1.6 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.6 1.6 0 0 0 1.5-1 1.6 1.6 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.6 1.6 0 0 0 1.8.3H9a1.6 1.6 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.6 1.6 0 0 0 1 1.5 1.6 1.6 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.6 1.6 0 0 0-.3 1.8V9a1.6 1.6 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.6 1.6 0 0 0-1.5 1Z" /></>,
  bell: <><path d="M6 17h12l-1.5-2.5V10a4.5 4.5 0 0 0-9 0v4.5L6 17Z" /><path d="M10 20h4" /></>,
  search: <><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4.5 4.5" /></>,
  plus: <path d="M12 5v14M5 12h14" />,
  check: <path d="m5 12.5 4.5 4.5L19 7.5" />,
  x: <path d="M6 6l12 12M18 6 6 18" />,
  chevron: <path d="m9 6 6 6-6 6" />,
  back: <path d="m15 6-6 6 6 6" />,
  alert: <><path d="M12 3 2 20h20L12 3Z" /><path d="M12 10v4m0 3v.5" /></>,
  menu: <path d="M4 6h16M4 12h16M4 18h16" />,
  lock: <><rect x="5" y="11" width="14" height="9" rx="1" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></>,
  swap: <><path d="M7 4 3 8l4 4M3 8h14" /><path d="m17 20 4-4-4-4m4 4H7" /></>,
  shield: <path d="M12 3 5 6v5c0 4.5 3 8.5 7 10 4-1.5 7-5.5 7-10V6l-7-3Z" />,
  spark: <path d="m12 3 1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Z" />,
  logout: <><path d="M15 4h4v16h-4" /><path d="M10 8l-4 4 4 4M6 12h10" /></>,
  edit: <><path d="M4 20h4L19 9l-4-4L4 16v4Z" /></>,
  inbox: <><path d="M4 5h16v14H4z" /><path d="M4 13h5l1.5 2.5h3L15 13h5" /></>,
};

export function Icon({ name, size = 16 }: { name: string; size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{PATHS[name] ?? PATHS.grid}</svg>;
}

type BtnProps = { children?: ReactNode; variant?: "primary" | "secondary" | "danger" | "ghost"; size?: "sm"; icon?: string; onClick?: () => void; disabled?: boolean; type?: "button" | "submit"; title?: string; busy?: boolean };
export function Button({ children, variant = "secondary", size, icon, onClick, disabled, type = "button", title, busy }: BtnProps) {
  return <button type={type} className={`btn ${variant} ${size ?? ""}`} onClick={onClick} disabled={disabled || busy} title={title}>
    {busy ? <span className="spinner" style={{ width: 14, height: 14 }} /> : icon && <Icon name={icon} size={15} />}{children}
  </button>;
}

export const Badge = ({ tone = "neutral", dot, children, title }: { tone?: Tone; dot?: boolean; children: ReactNode; title?: string }) =>
  <span className={`badge t-${tone}`} title={title}>{dot && <i />}{children}</span>;

export const StatusBadge = ({ s }: { s: Status }) => <Badge tone={statusTone(s)}>{STATUS_LABEL[s]}</Badge>;
export const PriorityBadge = ({ p }: { p: Priority }) => <Badge tone={priorityTone(p)}>{p}</Badge>;
export const SentimentBadge = ({ s }: { s: Sentiment | null }) => s ? <Badge tone={sentimentTone(s)} dot>{s}</Badge> : <span className="muted small">Not yet analysed</span>;
export function SlaBadge({ sla }: { sla: Sla }) {
  if (sla.state === "none") return <span className="muted">—</span>;
  return <Badge tone={slaTone(sla.state)} dot>{slaText(sla.state, sla.remaining_mins)}</Badge>;
}

export function Panel({ title, subtitle, action, children, tight, className = "" }: { title?: ReactNode; subtitle?: ReactNode; action?: ReactNode; children: ReactNode; tight?: boolean; className?: string }) {
  return <section className={`panel ${className}`}>
    {title && <div className="panel-head"><div><h3>{title}</h3>{subtitle && <p>{subtitle}</p>}</div>{action}</div>}
    <div className={`panel-body ${tight ? "tight" : ""}`}>{children}</div>
  </section>;
}

export const Avatar = ({ name, lg }: { name: string; lg?: boolean }) => <span className={`avatar ${lg ? "lg" : ""}`} aria-hidden="true">{initials(name) || "?"}</span>;
export const Person = ({ name, sub }: { name: string; sub?: ReactNode }) =>
  <span className="person"><Avatar name={name} /><span><span className="cell-main">{name}</span>{sub && <span className="cell-sub">{sub}</span>}</span></span>;

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className="empty"><strong>{title}</strong>{children && <div>{children}</div>}{action && <div style={{ marginTop: 12 }}>{action}</div>}</div>;
}

export function Loading({ rows = 4 }: { rows?: number }) {
  return <div className="stack" style={{ padding: 16, gap: 10 }} aria-busy="true" aria-label="Loading">{Array.from({ length: rows }, (_, i) => <div key={i} className="skeleton" style={{ height: 18, width: `${90 - i * 12}%` }} />)}</div>;
}

export function ErrorNote({ error, retry }: { error: unknown; retry?: () => void }) {
  const msg = error instanceof ApiError ? error.message : "Something went wrong. Please try again.";
  return <div className="note t-bad row between"><span>{msg}</span>{retry && <Button size="sm" onClick={retry}>Try again</Button>}</div>;
}

export const Note = ({ tone = "info", children }: { tone?: Tone; children: ReactNode }) => <div className={`note t-${tone}`}>{children}</div>;

/** `group` renders a div (role=group) instead of a label, for fields holding several controls such as checkboxes. */
export function Field({ label, required, hint, error, children, className = "", group }: { label: string; required?: boolean; hint?: ReactNode; error?: string | null; children: ReactNode; className?: string; group?: boolean }) {
  const body = <><span>{label}{required && <span className="req">*</span>}</span>{children}
    {error ? <span className="field-error">{error}</span> : hint ? <span className="field-hint">{hint}</span> : null}</>;
  return group ? <div className={`field ${className}`} role="group" aria-label={label}>{body}</div> : <label className={`field ${className}`}>{body}</label>;
}

export function Modal({ title, subtitle, onClose, children, footer, wide }: { title: string; subtitle?: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  useEffect(() => { close.current = onClose; });
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLElement>("input, select, textarea, button.primary")?.focus();
    const k = (e: KeyboardEvent) => { if (e.key === "Escape" && !e.defaultPrevented) close.current(); };  // a dropdown inside may have handled it
    document.addEventListener("keydown", k);
    return () => { document.removeEventListener("keydown", k); prev?.focus?.(); };
  }, []);
  return <div className="backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
    <div className={`modal ${wide ? "wide" : ""}`} role="dialog" aria-modal="true" aria-label={title} ref={ref}>
      <header><div><h3>{title}</h3>{subtitle && <p>{subtitle}</p>}</div><button className="icon-btn" onClick={onClose} aria-label="Close"><Icon name="x" /></button></header>
      <div className="body">{children}</div>
      {footer && <footer>{footer}</footer>}
    </div>
  </div>;
}

export function Tabs<T extends string>({ value, onChange, tabs }: { value: T; onChange: (v: T) => void; tabs: [T, string, number?][] }) {
  return <div className="tabs" role="tablist">{tabs.map(([id, label, n]) =>
    <button key={id} role="tab" aria-selected={value === id} className={value === id ? "on" : ""} onClick={() => onChange(id)}>{label}{n !== undefined && <b>{n}</b>}</button>)}</div>;
}

export function Pager({ page, pageSize, total, onPage }: { page: number; pageSize: number; total: number; onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  if (total === 0) return null;
  return <div className="pager"><span>{(page - 1) * pageSize + 1}–{Math.min(page * pageSize, total)} of {total.toLocaleString("en-IN")}</span>
    <div className="row"><Button size="sm" disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</Button><span>Page {page} of {pages}</span><Button size="sm" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</Button></div></div>;
}

/* ---------- Toasts ---------- */
type Toast = { id: number; tone: Tone; text: string };
const ToastCtx = createContext<(text: string, tone?: Tone) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = useCallback((text: string, tone: Tone = "ok") => {
    const id = Date.now() + Math.random();
    setItems((t) => [...t.slice(-3), { id, tone, text }]);
    setTimeout(() => setItems((t) => t.filter((x) => x.id !== id)), 5000);
  }, []);
  return <ToastCtx.Provider value={push}>{children}
    <div className="toasts" role="status" aria-live="polite">{items.map((t) => <div key={t.id} className={`toast t-${t.tone}`}>{t.text}</div>)}</div>
  </ToastCtx.Provider>;
}

/** Shows an API error as a toast and returns false; returns true on success. */
export function useRun() {
  const toast = useToast();
  return async (fn: () => Promise<unknown>, success?: string) => {
    try { await fn(); if (success) toast(success); return true; }
    catch (e) { toast(e instanceof ApiError ? e.message : "Something went wrong. Please try again.", "bad"); return false; }
  };
}

export function useOutside<T extends HTMLElement>(open: boolean, close: () => void) {
  const ref = useRef<T>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) close(); };
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    document.addEventListener("mousedown", h); document.addEventListener("keydown", k);
    return () => { document.removeEventListener("mousedown", h); document.removeEventListener("keydown", k); };
  }, [open, close]);
  return ref;
}

export type MultiOption = { value: string; label: string; hint?: string };

/**
 * Dropdown with checkboxes. An empty value means "all" (the "All …" box is ticked);
 * ticking individual boxes narrows it to one or several; unticking the last one, or ticking
 * the "All …" box, returns to all.
 */
export function MultiSelect({ label, allLabel, noun, options, value, onChange, block, disabled }: {
  label: string; allLabel: string; noun: string; options: MultiOption[]; value: string[]; onChange: (v: string[]) => void; block?: boolean; disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const close = useCallback(() => { setOpen(false); setQ(""); }, []);
  const ref = useOutside<HTMLDivElement>(open, close);
  const chosen = options.filter((o) => value.includes(o.value)).map((o) => o.value);
  // Nothing ticked and everything ticked both mean "all"; the boxes show exactly what was ticked.
  const all = chosen.length === 0 || chosen.length === options.length;
  const toggle = (v: string) => {
    const next = chosen.includes(v) ? chosen.filter((x) => x !== v) : [...chosen, v];
    onChange(options.filter((o) => next.includes(o.value)).map((o) => o.value));
  };
  const shown = q ? options.filter((o) => o.label.toLowerCase().includes(q.toLowerCase())) : options;
  const summary = all ? allLabel : chosen.length === 1 ? options.find((o) => o.value === chosen[0])?.label ?? allLabel : `${chosen.length} ${noun}`;
  // Escape closes only this dropdown, not a dialog it sits in.
  const onKey = (e: React.KeyboardEvent) => {
    if (open && e.key === "Escape") { e.preventDefault(); e.stopPropagation(); e.nativeEvent.stopImmediatePropagation(); close(); }
  };
  return <div className={`anchor ms ${block ? "block" : ""}`} ref={ref} onKeyDown={onKey}>
    <button type="button" className={`select ms-btn ${all ? "" : "narrowed"}`} aria-label={`${label}: ${summary}`} aria-haspopup="true" aria-expanded={open}
      disabled={disabled} onClick={() => setOpen((v) => !v)} title={all ? allLabel : options.filter((o) => chosen.includes(o.value)).map((o) => o.label).join(", ")}>
      <span>{summary}</span><Icon name="chevron" size={14} />
    </button>
    {open && <div className="pop ms-pop" role="group" aria-label={label}>
      {options.length > 7 && <input className="input ms-search" autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder={`Find ${noun}`} aria-label={`Find ${noun}`} />}
      <label className="ms-opt ms-all"><input type="checkbox" checked={all} onChange={() => onChange([])} />{allLabel}</label>
      <div className="ms-list">
        {shown.map((o) => <label key={o.value} className="ms-opt"><input type="checkbox" checked={chosen.includes(o.value)} onChange={() => toggle(o.value)} />
          <span>{o.label}{o.hint && <em>{o.hint}</em>}</span></label>)}
        {shown.length === 0 && <div className="muted small" style={{ padding: "6px 8px" }}>No matches</div>}
      </div>
      <div className="ms-foot"><span className="muted small">{all ? `All ${options.length} included` : `${chosen.length} of ${options.length} ticked`}</span>
        <button type="button" className="btn ghost sm" onClick={close}>Done</button></div>
    </div>}
  </div>;
}

/** Checkbox group laid out in a grid (for choices that are always visible, e.g. report sections). */
export function CheckGroup({ options, value, onChange, locked = [], columns = 2 }: {
  options: MultiOption[]; value: string[]; onChange: (v: string[]) => void; locked?: string[]; columns?: number;
}) {
  const toggle = (v: string) => onChange(options.map((o) => o.value).filter((k) => k === v ? !value.includes(v) : value.includes(k)));
  return <div className="check-grid" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}>
    {options.map((o) => <label key={o.value} className="ms-opt"><input type="checkbox" checked={value.includes(o.value) || locked.includes(o.value)} disabled={locked.includes(o.value)}
      onChange={() => toggle(o.value)} /><span>{o.label}{o.hint && <em>{o.hint}</em>}</span></label>)}
  </div>;
}
