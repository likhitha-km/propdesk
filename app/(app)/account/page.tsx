"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { AvailabilityModal } from "@/components/AvailabilityModal";
import { PageHead } from "@/components/Shell";
import { Badge, Button, Field, Note, Panel, useRun } from "@/components/ui";
import { api } from "@/lib/api";
import { AVAILABILITY_LABEL, availabilityTone, when } from "@/lib/format";
import { useCan, useMe } from "@/lib/hooks";

export default function Account() {
  const { data: me } = useMe();
  const can = useCan();
  const run = useRun();
  const qc = useQueryClient();
  const router = useRouter();
  const [f, setF] = useState({ current: "", next: "", confirm: "" });
  const [avail, setAvail] = useState(false);
  const mismatch = f.next && f.confirm && f.next !== f.confirm;
  const first = me?.account.must_change_password;
  return <div className="page">
    <PageHead title="Account" subtitle={me?.account.email} />
    {first && <Note tone="warn">You signed in with a temporary password. Please choose your own password to continue.</Note>}
    <div className="grid g2">
      <Panel title="Change password" subtitle="At least 10 characters with letters and numbers. Other signed-in devices are signed out.">
        <div className="stack" style={{ gap: 12 }}>
          <Field label="Current password"><input className="input" type="password" autoComplete="current-password" value={f.current} onChange={(e) => setF({ ...f, current: e.target.value })} /></Field>
          <Field label="New password"><input className="input" type="password" autoComplete="new-password" value={f.next} onChange={(e) => setF({ ...f, next: e.target.value })} /></Field>
          <Field label="Repeat new password" error={mismatch ? "The passwords do not match." : null}><input className="input" type="password" autoComplete="new-password" value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} /></Field>
          <div className="row"><Button variant="primary" disabled={!f.current || !f.next || !!mismatch || f.next !== f.confirm} onClick={async () => {
            if (await run(() => api("/auth/password", { body: { current_password: f.current, new_password: f.next } }), "Password changed.")) {
              setF({ current: "", next: "", confirm: "" }); await qc.invalidateQueries({ queryKey: ["me"] }); if (first) router.replace("/"); }
          }}>Change password</Button></div>
        </div>
      </Panel>
      {me?.user && <Panel title="My details">
        <div className="stack" style={{ gap: 0 }}>
          <div className="kv"><span>Name</span><span>{me.user.name}</span></div>
          <div className="kv"><span>Role</span><span>{me.user.role}</span></div>
          <div className="kv"><span>Department</span><span>{me.user.department ?? "—"}</span></div>
          <div className="kv"><span>Organisation</span><span>{me.organisation?.name}</span></div>
          {can("tickets.work") && <div className="kv"><span>My availability</span><span className="row">
            <Badge tone={availabilityTone(me.user.availability)} dot>{AVAILABILITY_LABEL[me.user.availability]}</Badge>{me.user.availability_until && <span className="small muted">until {when(me.user.availability_until)}</span>}
            <Button size="sm" onClick={() => setAvail(true)}>Change</Button></span></div>}
        </div>
      </Panel>}
    </div>
    {avail && me?.user && <AvailabilityModal s={{ id: me.user.id, name: me.user.name, availability: me.user.availability }} onClose={() => setAvail(false)} />}
  </div>;
}
