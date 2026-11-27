"use client";

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { api, ApiError } from "@/lib/api";
import { ago } from "@/lib/format";
import { useCounts, useMe, useNotifications } from "@/lib/hooks";
import type { Me } from "@/lib/types";
import { Avatar, Button, Empty, Icon, useOutside, useRun } from "./ui";

type NavItem = { href: string; label: string; icon: string; show: (p: Set<string>, me: Me) => boolean; badge?: "active" | "alerts" | "breached" };
const NAV: [string, NavItem[]][] = [
  ["Work", [
    { href: "/dashboard", label: "Dashboard", icon: "grid", show: (p) => p.has("dashboard.view") },
    { href: "/tickets/new", label: "Log a call", icon: "phone", show: (p) => p.has("tickets.create") },
    { href: "/tickets", label: "Tickets", icon: "ticket", show: (p) => p.size > 0, badge: "active" },
    { href: "/alerts", label: "Alerts", icon: "bell", show: (p) => p.size > 0, badge: "alerts" },
  ]],
  ["Records", [
    { href: "/residents", label: "Residents & units", icon: "person", show: (p) => p.has("residents.view") },
    { href: "/properties", label: "Properties", icon: "building", show: (p) => p.has("residents.view") || p.has("settings.manage") },
  ]],
  ["Team", [
    { href: "/staff", label: "Staff & availability", icon: "users", show: (p) => ["staff.manage", "tickets.assign", "allocation.manage", "dashboard.view"].some((x) => p.has(x)) },
    { href: "/allocation", label: "Allocation rules", icon: "route", show: (p) => p.has("allocation.manage") },
  ]],
  ["Insights", [
    { href: "/reports", label: "Reports", icon: "chart", show: (p, me) => p.has("reports.view") && !!me.licence?.modules.includes("reports") },
  ]],
  ["Administration", [
    { href: "/settings", label: "Settings", icon: "settings", show: (p) => ["settings.manage", "roles.manage", "history.import", "audit.view"].some((x) => p.has(x)) },
    { href: "/platform", label: "Organisations & licences", icon: "shield", show: (_, me) => me.account.is_platform_admin },
  ]],
];

function Bell() {
  const [open, setOpen] = useState(false);
  const ref = useOutside<HTMLDivElement>(open, () => setOpen(false));
  const { data } = useNotifications();
  const qc = useQueryClient();
  const router = useRouter();
  const read = async (ids: number[] | "all") => {
    await api("/notifications/read", { body: ids === "all" ? { all: true } : { ids } }).catch(() => {});
    qc.invalidateQueries({ queryKey: ["notifications"] });
  };
  const unread = data?.unread ?? 0;
  return <div className="anchor" ref={ref}>
    <button className="icon-btn" aria-label={`Alerts, ${unread} unread`} onClick={() => setOpen((v) => !v)}><Icon name="bell" size={18} />{unread > 0 && <span className="dot">{unread > 9 ? "9+" : unread}</span>}</button>
    {open && <div className="pop notif">
      <div className="panel-head"><div><h3>Alerts</h3><p>{unread} unread</p></div>{unread > 0 && <Button size="sm" variant="ghost" onClick={() => read("all")}>Mark all read</Button>}</div>
      {!data?.items.length && <Empty title="You're all caught up">New assignments, escalations and service level alerts appear here.</Empty>}
      {data?.items.slice(0, 12).map((n) => <button key={n.id} className={`notif-item ${n.read ? "" : "unread"}`} onClick={() => {
        read([n.id]); setOpen(false); if (n.ticket_number) router.push(`/tickets/${n.ticket_number}`);
      }}><i className={`sev ${n.severity}`} /><span><strong>{n.title}</strong><span>{n.body}</span><em>{ago(n.created_at)}</em></span></button>)}
      <div style={{ padding: 10, textAlign: "center" }}><Link href="/alerts" onClick={() => setOpen(false)}>See all alerts</Link></div>
    </div>}
  </div>;
}

function QuickFind() {
  const router = useRouter();
  const [q, setQ] = useState("");
  const go = (e: FormEvent) => {
    e.preventDefault();
    const v = q.trim();
    if (!v) return;
    router.push(/^[A-Za-z0-9]{2,10}-\d+$/.test(v) ? `/tickets/${v.toUpperCase()}` : `/tickets?q=${encodeURIComponent(v)}`);
    setQ("");
  };
  return <form onSubmit={go} className="search" style={{ width: 300, maxWidth: "40vw" }} role="search">
    <Icon name="search" /><input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a ticket, resident or unit" aria-label="Find a ticket, resident or unit" />
  </form>;
}

function UserMenu({ me }: { me: Me }) {
  const [open, setOpen] = useState(false);
  const ref = useOutside<HTMLDivElement>(open, () => setOpen(false));
  const router = useRouter();
  const qc = useQueryClient();
  const run = useRun();
  const switchTo = async (id: string) => {
    if (await run(() => api("/auth/switch", { body: { customer_id: id } }))) { qc.clear(); router.replace("/"); }
  };
  const logout = async () => { await api("/auth/logout", { body: {} }).catch(() => {}); qc.clear(); router.replace("/login"); };
  const others = me.memberships.filter((m) => m.id !== me.organisation?.id);
  return <div className="anchor" ref={ref}>
    <button className="user-btn" onClick={() => setOpen((v) => !v)} aria-haspopup="menu"><Avatar name={me.user?.name ?? me.account.name} />
      <span><strong>{me.user?.name ?? me.account.name}</strong><small>{me.user?.role ?? "Platform administrator"}</small></span></button>
    {open && <div className="pop menu" style={{ bottom: 52, left: 0 }} role="menu">
      <Link href="/account" onClick={() => setOpen(false)}><Icon name="lock" />Account and password</Link>
      {others.length > 0 && <><hr /><small className="muted" style={{ padding: "4px 10px", display: "block" }}>Switch organisation</small>
        {others.map((m) => <button key={m.id} onClick={() => switchTo(m.id)}><Icon name="swap" />{m.name}{!m.licence_valid && <span className="badge t-bad">Licence ended</span>}</button>)}</>}
      <hr /><button onClick={logout}><Icon name="logout" />Sign out</button>
    </div>}
  </div>;
}

export default function Shell({ children }: { children: ReactNode }) {
  const { data: me, error, isLoading } = useMe();
  const router = useRouter();
  const path = usePathname();
  const [navOpen, setNavOpen] = useState(false);          // phones: slide-out menu
  const [collapsed, setCollapsed] = useState(false);      // desktop: sidebar hidden
  useEffect(() => { try { setCollapsed(localStorage.getItem("pd.nav.collapsed") === "1"); } catch { /* storage unavailable */ } }, []);
  const [small, setSmall] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia("(max-width: 900px)");
    const update = () => { setSmall(mq.matches); if (!mq.matches) setNavOpen(false); };
    update();
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, []);
  const toggleNav = () => {
    if (small) return setNavOpen((v) => !v);
    setCollapsed((v) => { try { localStorage.setItem("pd.nav.collapsed", v ? "0" : "1"); } catch { /* ignore */ } return !v; });
  };
  const navVisible = small ? navOpen : !collapsed;
  const notReady = !me?.user;
  const counts = useCounts();
  const notes = useNotifications();
  useEffect(() => { if (error instanceof ApiError && error.status === 401) router.replace("/login"); }, [error, router]);
  useEffect(() => setNavOpen(false), [path]);

  if (isLoading || (error instanceof ApiError && error.status === 401)) return <div className="empty" style={{ paddingTop: 120 }}><span className="spinner" /></div>;
  if (error || !me) return <div className="page"><div className="note t-bad">PropDesk cannot be reached right now. Please refresh in a moment.</div></div>;

  const perms = new Set(me.user?.permissions ?? []);
  const blocked = me.organisation && me.licence && !me.licence.valid;
  const platformOnly = !me.user && me.account.is_platform_admin;

  return <div className={`shell ${collapsed ? "collapsed" : ""}`}>
    <aside id="main-nav" className={`sidebar ${navOpen ? "open" : ""}`}>
      <div className="brand"><span className="brand-mark">PD</span><div><strong>PropDesk</strong><small>Property helpdesk</small></div></div>
      {me.organisation && <div className="org-switch"><small>Organisation</small><strong>{me.organisation.name}</strong>
        {me.licence?.valid && me.licence.days_left <= 30 && <em>Licence ends in {me.licence.days_left} days</em>}</div>}
      <nav className="nav" aria-label="Main">
        {NAV.map(([group, items]) => {
          const shown = items.filter((i) => (platformOnly ? i.href === "/platform" : !blocked && i.show(perms, me)) || (i.href === "/platform" && me.account.is_platform_admin));
          if (!shown.length) return null;
          return <div className="nav-group" key={group}><span>{group}</span>{shown.map((i) => {
            const active = i.href === "/tickets" ? path === "/tickets" || (path.startsWith("/tickets/") && path !== "/tickets/new") : path === i.href || path.startsWith(i.href + "/");
            const n = i.badge === "active" ? counts.data?.active : i.badge === "alerts" ? notes.data?.unread : undefined;
            return <Link key={i.href} href={i.href} className={active ? "active" : ""}><Icon name={i.icon} />{i.label}
              {!!n && <b className={i.badge === "alerts" ? "alert" : ""}>{n}</b>}</Link>;
          })}</div>;
        })}
      </nav>
      <div className="side-foot"><UserMenu me={me} /></div>
    </aside>
    {navOpen && <div className="backdrop" style={{ zIndex: 15 }} onClick={() => setNavOpen(false)} />}
    <main className="main">
      <header className="topbar">
        <button className="icon-btn" aria-label={navVisible ? "Hide navigation" : "Show navigation"} aria-controls="main-nav" aria-expanded={navVisible}
          title={navVisible ? "Hide navigation" : "Show navigation"} onClick={toggleNav}><Icon name="menu" /></button>
        {!notReady && <QuickFind />}
        <div className="topbar-actions">
          {!notReady && <Bell />}
          {perms.has("tickets.create") && path !== "/tickets/new" && <Link href="/tickets/new" className="btn primary"><Icon name="phone" size={15} />Log a call</Link>}
        </div>
      </header>
      {blocked ? <div className="page"><div className="panel"><Empty title={`${me.organisation!.name}: licence not active`}>{me.licence!.reason} Your data is kept safely. Please contact PropDesk support to renew the licence.
        {me.memberships.length > 1 && <> You can switch to another organisation from the menu at the bottom left.</>}</Empty></div></div>
        : notReady && !platformOnly ? <div className="page"><div className="panel"><Empty title="Your account is not set up for this organisation">Ask your administrator to add you as a staff member.</Empty></div></div>
          : children}
    </main>
  </div>;
}

export function PageHead({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return <div className="page-head"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{actions && <div className="row">{actions}</div>}</div>;
}

export function Guard({ allow, children }: { allow: boolean; children: ReactNode }) {
  return allow ? <>{children}</> : <div className="panel"><Empty title="This page is not available to your role">If you need access, ask your PropDesk administrator.</Empty></div>;
}
