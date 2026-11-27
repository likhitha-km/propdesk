"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/lib/api";
import { AVAILABILITY_LABEL } from "@/lib/format";
import type { Staff } from "@/lib/types";
import { Button, Field, Modal, useRun } from "./ui";

export function AvailabilityModal({ s, onClose }: { s: Staff | { id: number; name: string; availability: string }; onClose: () => void }) {
  const run = useRun();
  const qc = useQueryClient();
  const [f, setF] = useState({ availability: s.availability, until: "", note: "", reassign: true });
  return <Modal title={`Availability · ${s.name}`} subtitle="New tickets only go to people who are available." onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button>
    <Button variant="primary" onClick={async () => {
      const r = await run(async () => {
        const out = await api<{ reassigned: string[] }>(`/staff/${s.id}/availability`, { method: "PATCH", body: { availability: f.availability, until: f.until ? new Date(f.until).toISOString() : null, note: f.note, reassign_unstarted: f.reassign } });
        if (out.reassigned.length) alert(`${out.reassigned.length} unstarted ticket(s) moved to available colleagues: ${out.reassigned.join(", ")}`);
      }, "Availability updated.");
      if (r) { qc.invalidateQueries({ queryKey: ["staff"] }); qc.invalidateQueries({ queryKey: ["me"] }); onClose(); }
    }}>Save</Button></>}>
    <div className="seg" role="radiogroup">{["available", "busy", "on_leave", "off_duty"].map((a) => <button key={a} className={f.availability === a ? "on" : ""} onClick={() => setF({ ...f, availability: a as Staff["availability"] })}>{AVAILABILITY_LABEL[a]}</button>)}</div>
    {f.availability !== "available" && <>
      <Field label="Until (optional)" hint="Back to available automatically at this time"><input className="input" type="datetime-local" value={f.until} onChange={(e) => setF({ ...f, until: e.target.value })} /></Field>
      <Field label="Note (optional)"><input className="input" value={f.note} maxLength={200} onChange={(e) => setF({ ...f, note: e.target.value })} placeholder="e.g. Annual leave" /></Field>
      <label className="checkbox"><input type="checkbox" checked={f.reassign} onChange={(e) => setF({ ...f, reassign: e.target.checked })} />Move tickets not yet started to available colleagues</label>
    </>}
  </Modal>;
}

