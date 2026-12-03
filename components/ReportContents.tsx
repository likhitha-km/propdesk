"use client";

import { useQuery } from "@tanstack/react-query";
import { CheckGroup, Field, MultiSelect, Note } from "@/components/ui";
import { api } from "@/lib/api";
import { categoryTree, useCategories } from "@/lib/hooks";
import { categoryOptions } from "@/lib/options";
import type { ReportContents, ReportSetup } from "@/lib/types";

export const useReportSetup = () => useQuery({ queryKey: ["report-setup"], queryFn: () => api<ReportSetup>("/reports/setup"), staleTime: 30_000 });

const LISTS = ["tickets_logged", "open_at_end"];

/** Mirrors the server's checks so problems show before anything is sent. */
export function contentsProblem(setup: ReportSetup, c: ReportContents): string | null {
  if (!c.formats.length) return "Choose Excel, PDF or both.";
  if (!c.sections.length) return "Choose at least one thing to include.";
  for (const f of c.formats) {
    if (!c.sections.some((s) => setup.sections.find((x) => x.key === s)?.formats.includes(f)))
      return `The ${f === "pdf" ? "PDF" : "Excel"} file would be empty: ticket lists are only in Excel. Add a summary section or untick ${f === "pdf" ? "PDF" : "Excel"}.`;
  }
  return null;
}

/** One line such as "6 of 9 sections · 12 columns · Excel and PDF · Urgent, High only". */
export function describeContents(setup: ReportSetup, c: ReportContents, catName: (id: number) => string | undefined): string {
  const parts = [c.sections.length === setup.sections.length ? "Every section" : `${c.sections.length} of ${setup.sections.length} sections`];
  if (c.formats.includes("xlsx") && c.sections.some((s) => LISTS.includes(s)))
    parts.push(c.columns.length === setup.columns.length ? "all ticket columns" : `${c.columns.length} ticket columns`);
  parts.push(c.formats.map((f) => (f === "pdf" ? "PDF" : "Excel")).join(" and "));
  if (c.category_ids.length) parts.push(c.category_ids.map(catName).filter(Boolean).join(", ") + " only");
  if (c.priorities.length) parts.push(`${c.priorities.join(", ")} priority only`);
  return parts.join(" · ");
}

/** Sections, ticket-list columns, file types and filters. */
export function ContentsEditor({ setup, value, onChange }: { setup: ReportSetup; value: ReportContents; onChange: (c: ReportContents) => void }) {
  const tree = categoryTree(useCategories().data);
  const set = (patch: Partial<ReportContents>) => onChange({ ...value, ...patch });
  const required = setup.columns.filter((c) => c.required).map((c) => c.key);
  const hasLists = value.sections.some((s) => LISTS.includes(s));
  const problem = contentsProblem(setup, value);
  return <div className="stack" style={{ gap: 14 }}>
    <Field group label="Include">
      <CheckGroup value={value.sections} onChange={(sections) => set({ sections })}
        options={setup.sections.map((s) => ({ value: s.key, label: s.label + (s.formats.length === 1 ? " (Excel only)" : ""), hint: s.description }))} />
    </Field>
    {hasLists && value.formats.includes("xlsx") && <Field group label={`Columns in the ticket lists (${value.columns.length} of ${setup.columns.length})`}
      hint={`${setup.columns.filter((c) => c.required).map((c) => c.label).join(", ")} is always included so every row can be traced back.`}>
      <div className="row" style={{ gap: 6 }}>
        <button type="button" className="btn ghost sm" onClick={() => set({ columns: setup.columns.map((c) => c.key) })}>Tick all</button>
        <button type="button" className="btn ghost sm" onClick={() => set({ columns: required })}>Untick all</button>
      </div>
      <div className="column-box"><CheckGroup columns={3} value={value.columns} locked={required} onChange={(v) => set({ columns: [...new Set([...required, ...v])] })}
        options={setup.columns.map((c) => ({ value: c.key, label: c.label }))} /></div>
    </Field>}
    <Field group label="Files">
      <CheckGroup columns={2} value={value.formats} onChange={(formats) => set({ formats })}
        options={setup.formats.map((f) => ({ value: f.key, label: f.label, hint: f.key === "xlsx" ? "Every section, including ticket lists" : "Summary sections, ready to print or share" }))} />
    </Field>
    <div className="form-grid">
      <Field group label="Only tickets in these categories">
        <MultiSelect block label="Categories" allLabel="All categories" noun="categories" options={categoryOptions(tree)}
          value={value.category_ids.map(String)} onChange={(v) => set({ category_ids: v.map(Number) })} />
      </Field>
      <Field group label="Only tickets with these priorities">
        <MultiSelect block label="Priorities" allLabel="All priorities" noun="priorities" options={setup.priorities.map((p) => ({ value: p, label: p }))}
          value={value.priorities} onChange={(priorities) => set({ priorities })} />
      </Field>
    </div>
    {problem && <Note tone="warn">{problem}</Note>}
  </div>;
}
