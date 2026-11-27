import type { Priority, Sentiment, SlaState, Status } from "./types.ts";

export type Tone = "neutral" | "info" | "ok" | "warn" | "bad" | "purple";

export const statusTone = (s: Status): Tone =>
  s === "in_progress" ? "info" : s === "on_hold" ? "warn" : s === "resolved" || s === "closed" ? "ok" : s === "new" ? "purple" : s === "reopened" ? "bad" : "neutral";
export const priorityTone = (p: Priority): Tone => (p === "Urgent" ? "bad" : p === "High" ? "warn" : "neutral");
export const sentimentTone = (s: Sentiment | null): Tone => (s === "Negative" ? "bad" : s === "Positive" ? "ok" : "neutral");
export const slaTone = (s: SlaState): Tone =>
  s === "breached" || s === "missed" ? "bad" : s === "at_risk" ? "warn" : s === "paused" ? "neutral" : s === "within" || s === "met" ? "ok" : "neutral";
export const SLA_LABEL: Record<SlaState, string> = {
  within: "On track", at_risk: "Due soon", breached: "Overdue", paused: "Paused", met: "Met target", missed: "Missed target", none: "—",
};
export const AVAILABILITY_LABEL: Record<string, string> = { available: "Available", busy: "Busy", on_leave: "On leave", off_duty: "Off duty" };
export const availabilityTone = (a: string): Tone => (a === "available" ? "ok" : a === "busy" ? "warn" : "neutral");

export function duration(mins: number | null | undefined): string {
  if (mins === null || mins === undefined) return "—";
  const m = Math.round(Math.abs(mins));
  if (m < 60) return `${m} min`;
  if (m < 1440) return `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
  const d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60);
  return `${d} d${h ? ` ${h} h` : ""}`;
}

export function slaText(state: SlaState, remaining: number | null): string {
  if (remaining === null) return SLA_LABEL[state];
  if (state === "breached") return `Overdue by ${duration(-remaining)}`;
  if (state === "at_risk" || state === "within") return `${duration(remaining)} left`;
  if (state === "paused") return `Paused · ${duration(remaining)} left`;
  return SLA_LABEL[state];
}

const pad = (n: number) => String(n).padStart(2, "0");
export function when(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "—";
  const d = new Date(iso), n = new Date(now);
  const time = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (d.toDateString() === n.toDateString()) return `Today, ${time}`;
  if (d.toDateString() === new Date(now - 86400000).toDateString()) return `Yesterday, ${time}`;
  return `${d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: d.getFullYear() === n.getFullYear() ? undefined : "numeric" })}, ${time}`;
}
export const dateOnly = (iso: string | null | undefined) =>
  iso ? new Date(iso.length === 10 ? `${iso}T00:00:00` : iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "—";
export function ago(iso: string, now = Date.now()): string {
  const m = (now - new Date(iso).getTime()) / 60000;
  if (m < 1) return "just now";
  return `${duration(m)} ago`;
}
export const initials = (n: string) => n.replace(/\(.*?\)/g, "").split(/\s+/).filter(Boolean).map((x) => x[0]).join("").slice(0, 2).toUpperCase();
export const pct = (v: number | null | undefined, digits = 0) => (v === null || v === undefined ? "—" : `${v.toFixed(digits)}%`);
export const num = (v: number | null | undefined) => (v === null || v === undefined ? "—" : v.toLocaleString("en-IN"));
export const isoDate = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
