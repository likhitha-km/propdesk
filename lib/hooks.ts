"use client";

import { useMutation, useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { api } from "./api";
import type { Category, Department, Me, Notice, Property, Role, Rule, Staff } from "./types";

export const useMe = () => useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me"), staleTime: 60_000, retry: false });

export function useCan() {
  const { data } = useMe();
  const perms = new Set(data?.user?.permissions ?? []);
  return (p: string) => perms.has(p);
}

export const useProperties = () => useQuery({ queryKey: ["properties"], queryFn: () => api<Property[]>("/properties"), staleTime: 60_000 });
export const useCategories = () => useQuery({ queryKey: ["categories"], queryFn: () => api<Category[]>("/categories"), staleTime: 300_000 });
export const useDepartments = () => useQuery({ queryKey: ["departments"], queryFn: () => api<Department[]>("/departments"), staleTime: 300_000 });
export const useStaff = (enabled = true) => useQuery({ queryKey: ["staff"], queryFn: () => api<Staff[]>("/staff"), enabled, staleTime: 15_000 });
export const useRoles = (enabled = true) => useQuery({ queryKey: ["roles"], queryFn: () => api<Role[]>("/roles"), enabled });
export const useRules = () => useQuery({ queryKey: ["rules"], queryFn: () => api<Rule[]>("/allocation-rules") });
/** Only fetched once the signed-in person has an active licence and a staff profile. */
function useReady() {
  const { data } = useMe();
  return !!data?.user && !!data.licence?.valid;
}
export const useNotifications = () =>
  useQuery({ queryKey: ["notifications"], queryFn: () => api<{ unread: number; items: Notice[] }>("/notifications", { query: { limit: 30 } }), refetchInterval: 20_000, enabled: useReady() });
export const useCounts = () =>
  useQuery({ queryKey: ["counts"], queryFn: () => api<Record<string, number>>("/tickets/counts"), refetchInterval: 30_000, enabled: useReady() });

/** Mutation that refreshes the given queries afterwards (ticket changes also refresh queue counts and the dashboard). */
export function useAction<TVars, TOut = unknown>(fn: (v: TVars) => Promise<TOut>, invalidate: QueryKey[] = []) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      for (const k of [...invalidate, ["counts"], ["dashboard"], ["notifications"]]) qc.invalidateQueries({ queryKey: k });
    },
  });
}

export function categoryTree(cats: Category[] = []) {
  const top = cats.filter((c) => c.parent_id === null).sort((a, b) => a.sort_order - b.sort_order || a.name.localeCompare(b.name));
  return top.map((c) => ({ ...c, children: cats.filter((s) => s.parent_id === c.id).sort((a, b) => a.sort_order - b.sort_order || a.name.localeCompare(b.name)) }));
}
