import type { MultiOption } from "@/components/ui";
import { PRIORITIES, STATUS_LABEL, type Property } from "./types";

/** Option lists for the checkbox dropdowns. */
export const propertyOptions = (props: Property[]): MultiOption[] => props.map((p) => ({ value: String(p.id), label: p.name }));
export const categoryOptions = (tree: { id: number; name: string }[]): MultiOption[] => tree.map((c) => ({ value: String(c.id), label: c.name }));
export const priorityOptions: MultiOption[] = PRIORITIES.map((p) => ({ value: p, label: p }));
export const statusOptions: MultiOption[] = Object.entries(STATUS_LABEL).map(([k, v]) => ({ value: k, label: v }));
export const sentimentOptions: MultiOption[] = ["Negative", "Neutral", "Positive"].map((s) => ({ value: s, label: s }));

/** "3,7" -> ["3","7"]; used for filters kept in the address bar. */
export const splitParam = (v: string | null) => (v ? v.split(",").filter(Boolean) : []);
