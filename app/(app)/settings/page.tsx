"use client";

import { useState } from "react";
import { AuditTab, CategoriesTab, DeclineReasonsTab, DepartmentsTab, OrganisationTab, RolesTab, ServiceLevelsTab } from "@/components/settings/Basics";
import { ImportTab, SmartTab } from "@/components/settings/Data";
import { Guard, PageHead } from "@/components/Shell";
import { Tabs } from "@/components/ui";
import { useCan, useMe } from "@/lib/hooks";

type Tab = "org" | "roles" | "departments" | "categories" | "sla" | "reasons" | "smart" | "import" | "audit";

export default function Settings() {
  const can = useCan();
  const { data: me } = useMe();
  const modules = me?.licence?.modules ?? [];
  const tabs = ([
    ["org", "Organisation", can("settings.manage")], ["roles", "Roles & permissions", can("roles.manage")], ["departments", "Departments", can("settings.manage")],
    ["categories", "Categories", can("settings.manage")], ["sla", "Service levels", can("settings.manage")], ["reasons", "Decline reasons", can("settings.manage")],
    ["smart", "Smart suggestions", can("settings.manage") && modules.includes("ai")], ["import", "Import ticket history", can("history.import") && modules.includes("migration")],
    ["audit", "Audit history", can("audit.view")],
  ] as [Tab, string, boolean][]).filter(([, , ok]) => ok).map(([k, l]) => [k, l] as [Tab, string]);
  const [tab, setTab] = useState<Tab | null>(null);
  const current = tab ?? tabs[0]?.[0];
  return <Guard allow={tabs.length > 0}>
    <div className="page">
      <PageHead title="Settings" subtitle={`How PropDesk works for ${me?.organisation?.name ?? "your organisation"}.`} />
      <section className="panel"><Tabs value={current as Tab} onChange={setTab} tabs={tabs} /></section>
      {current === "org" && <OrganisationTab />}
      {current === "roles" && <RolesTab />}
      {current === "departments" && <DepartmentsTab />}
      {current === "categories" && <CategoriesTab />}
      {current === "sla" && <ServiceLevelsTab />}
      {current === "reasons" && <DeclineReasonsTab />}
      {current === "smart" && <SmartTab />}
      {current === "import" && <ImportTab />}
      {current === "audit" && <AuditTab />}
    </div>
  </Guard>;
}
