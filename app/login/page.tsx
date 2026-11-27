"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { api, ApiError } from "@/lib/api";
import { Button, Field } from "@/components/ui";

export default function Login() {
  const router = useRouter();
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!email.trim() || !password) return setError("Enter your email and password.");
    setBusy(true);
    try {
      const r = await api<{ must_change_password: boolean }>("/auth/login", { body: { email, password } });
      qc.clear();
      router.replace(r.must_change_password ? "/account?first=1" : "/");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Sign-in failed. Please try again.");
    } finally { setBusy(false); }
  };
  return <div className="auth">
    <div className="auth-side">
      <div className="brand" style={{ border: 0, padding: 0 }}><span className="brand-mark">PD</span><div><strong>PropDesk</strong><small>Property helpdesk</small></div></div>
      <div><h1>Every resident call, tracked from the first ring to resolution.</h1>
        <p>Log calls in seconds, route them to the right person automatically, and see every property&apos;s service at a glance. Daily and monthly reports are ready each morning.</p></div>
      <small style={{ color: "#7489a6" }}>Your organisation&apos;s data is kept separate from every other organisation.</small>
    </div>
    <div className="auth-form">
      <form onSubmit={submit} noValidate>
        <div><h2>Sign in</h2><p className="muted" style={{ margin: "4px 0 0" }}>Use the work email your administrator registered.</p></div>
        <Field label="Email"><input className="input" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus /></Field>
        <Field label="Password"><input className="input" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
        {error && <div className="note t-bad" role="alert">{error}</div>}
        <Button type="submit" variant="primary" busy={busy}>Sign in</Button>
        <small className="muted">Forgotten your password? Ask your PropDesk administrator to reset it.</small>
      </form>
    </div>
  </div>;
}
