"use client";

import { useRef, useState } from "react";

type Point = { date: string; logged: number; resolved: number };

const label = (d: string, unit: "day" | "month") =>
  new Date(`${d}T00:00:00`).toLocaleDateString("en-GB", unit === "day" ? { day: "numeric", month: "short" } : { month: "short", year: "2-digit" });

/** Logged vs resolved over time. Two series, legend + end labels, crosshair tooltip, optional table view. */
export function TrendChart({ points, unit }: { points: Point[]; unit: "day" | "month" }) {
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const ref = useRef<SVGSVGElement>(null);
  const W = 720, H = 220, L = 34, R = 56, T = 12, B = 26;
  const max = Math.max(4, ...points.map((p) => Math.max(p.logged, p.resolved)));
  const step = Math.ceil(max / 4);
  const top = step * 4;
  const x = (i: number) => L + (points.length <= 1 ? (W - L - R) / 2 : (i * (W - L - R)) / (points.length - 1));
  const y = (v: number) => T + (H - T - B) * (1 - v / top);
  const path = (k: "logged" | "resolved") => points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(p[k]).toFixed(1)}`).join(" ");
  const every = Math.max(1, Math.ceil(points.length / 8));
  const onMove = (e: React.MouseEvent) => {
    const box = ref.current?.getBoundingClientRect();
    if (!box || !points.length) return;
    const px = ((e.clientX - box.left) / box.width) * W;
    const i = Math.round(((px - L) / (W - L - R)) * (points.length - 1));
    setHover(Math.max(0, Math.min(points.length - 1, i)));
  };
  const last = points.length - 1;
  const sum = (k: "logged" | "resolved") => points.reduce((a, p) => a + p[k], 0);
  return <div>
    <div className="row between" style={{ marginBottom: 8 }}>
      <div className="legend"><span><i style={{ background: "var(--series-1)" }} />Logged · {sum("logged")}</span><span><i style={{ background: "var(--series-2)" }} />Resolved · {sum("resolved")}</span></div>
      <button className="btn ghost sm" onClick={() => setTable((v) => !v)}>{table ? "Show chart" : "Show as table"}</button>
    </div>
    {table ? <div className="table-wrap" style={{ maxHeight: 240, overflowY: "auto" }}><table className="table"><thead><tr><th>{unit === "day" ? "Day" : "Month"}</th><th className="num">Logged</th><th className="num">Resolved</th></tr></thead>
      <tbody>{points.map((p) => <tr key={p.date}><td>{label(p.date, unit)}</td><td className="num">{p.logged}</td><td className="num">{p.resolved}</td></tr>)}</tbody></table></div> :
      <div style={{ position: "relative" }}>
        <svg ref={ref} className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Tickets logged and resolved over time" onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
          {[0, 1, 2, 3, 4].map((g) => <g key={g}><line className="grid-line" x1={L} x2={W - R} y1={y(g * step)} y2={y(g * step)} /><text x={L - 6} y={y(g * step) + 4} textAnchor="end">{g * step}</text></g>)}
          {points.map((p, i) => ((i % every === 0 && (last - i >= every / 2 || i === last)) || i === last) && <text key={p.date} x={x(i)} y={H - 6} textAnchor="middle">{label(p.date, unit)}</text>)}
          <path d={path("logged")} fill="none" stroke="var(--series-1)" strokeWidth={2} strokeLinejoin="round" />
          <path d={path("resolved")} fill="none" stroke="var(--series-2)" strokeWidth={2} strokeLinejoin="round" />
          {last >= 0 && <><text x={x(last) + 6} y={y(points[last].logged) + 4} style={{ fill: "var(--ink-2)" }}>{points[last].logged}</text>
            <text x={x(last) + 6} y={y(points[last].resolved) + 14} style={{ fill: "var(--ink-2)" }}>{points[last].resolved}</text></>}
          {hover !== null && <g><line x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} stroke="var(--line-strong)" />
            <circle cx={x(hover)} cy={y(points[hover].logged)} r={4} fill="var(--series-1)" stroke="white" strokeWidth={2} />
            <circle cx={x(hover)} cy={y(points[hover].resolved)} r={4} fill="var(--series-2)" stroke="white" strokeWidth={2} /></g>}
        </svg>
        {hover !== null && <div className="tip" style={{ position: "absolute", left: `${(x(hover) / W) * 100}%`, top: 0, transform: `translateX(${hover > points.length / 2 ? "-105%" : "8px"})` }}>
          <b>{label(points[hover].date, unit)}</b><br />Logged {points[hover].logged} · Resolved {points[hover].resolved}</div>}
      </div>}
  </div>;
}

/** Single-series magnitude bars (one hue), sorted by the caller. */
export function BarList({ items, onClick }: { items: { key: string | number; label: string; value: number; note?: string }[]; onClick?: (key: string | number) => void }) {
  const max = Math.max(1, ...items.map((i) => i.value));
  if (!items.length) return <div className="muted small">No tickets in this period.</div>;
  return <div className="bars">{items.map((i) => <div key={i.key} className="bar-row" role={onClick ? "button" : undefined} tabIndex={onClick ? 0 : undefined}
    style={{ cursor: onClick ? "pointer" : undefined }} onClick={() => onClick?.(i.key)} title={`${i.label}: ${i.value}${i.note ? ` · ${i.note}` : ""}`}>
    <span className="label">{i.label}</span><span className="track"><i style={{ width: `${(i.value / max) * 100}%` }} /></span><strong>{i.value}</strong></div>)}</div>;
}

/** Diverging sentiment split: positive (blue), neutral (grey), negative (red), always with labelled counts. */
export function SentimentSplit({ counts }: { counts: Record<string, number> }) {
  const pos = counts.Positive ?? 0, neu = counts.Neutral ?? 0, neg = counts.Negative ?? 0;
  const total = pos + neu + neg;
  if (!total) return <div className="muted small">No analysed tickets in this period.</div>;
  const seg = [["Positive", pos, "var(--sent-pos)"], ["Neutral", neu, "var(--sent-neu)"], ["Negative", neg, "var(--sent-neg)"]] as const;
  return <div className="stack" style={{ gap: 10 }}>
    <div className="stackbar" role="img" aria-label={`Positive ${pos}, neutral ${neu}, negative ${neg}`}>{seg.filter(([, v]) => v > 0).map(([k, v, c]) => <i key={k} title={`${k}: ${v}`} style={{ width: `${(v / total) * 100}%`, background: c }} />)}</div>
    <div className="legend">{seg.map(([k, v, c]) => <span key={k}><i className="sq" style={{ background: c }} />{k} · {v} ({Math.round((v / total) * 100)}%)</span>)}</div>
  </div>;
}
