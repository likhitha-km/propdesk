"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useMe } from "@/lib/hooks";

/** Sends each person to the right starting page for their role. */
export default function Home() {
  const router = useRouter();
  const { data, error } = useMe();
  useEffect(() => {
    if (error) router.replace("/login");
    else if (data) {
      const p = new Set(data.user?.permissions ?? []);
      router.replace(!data.user && data.account.is_platform_admin ? "/platform" : p.has("dashboard.view") ? "/dashboard" : p.has("tickets.work") ? "/tickets" : p.has("tickets.create") ? "/tickets/new" : "/tickets");
    }
  }, [data, error, router]);
  return <div className="empty" style={{ paddingTop: 120 }}><span className="spinner" /></div>;
}
