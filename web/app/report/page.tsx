"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";

export default function Report() {
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState("");
  const [reference, setReference] = useState("");
  // The Explore page links here with the video already named.
  useEffect(() => { setReference(new URLSearchParams(window.location.search).get("id")?.slice(0, 36) ?? ""); }, []);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/report", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.fromEntries(values)),
      });
      if (!response.ok) throw new Error((await response.json()).error || "The report could not be sent.");
      setSent(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The report could not be sent.");
    } finally {
      setBusy(false);
    }
  }
  return <main className="shell narrow">
    <Link href="/studio">Back to studio</Link>
    <h1>Report misuse</h1>
    <p>You can report a video created with this service even if you don’t have an account.</p>
    <section className="panel" aria-label="Report form">
      {sent ? <p role="status">Your report was received for review.</p> :
        <form onSubmit={submit}>
          <label>Job reference <span className="inline-muted">(if known)</span><input name="id" maxLength={36} value={reference} onChange={event => setReference(event.currentTarget.value)} /></label>
          <label>Your email<input name="email" type="email" maxLength={254} required /></label>
          <label>What happened?<textarea name="description" rows={5} minLength={10} maxLength={2000} required /><span>Include a link if the video appeared elsewhere. Please don’t send private media or passwords.</span></label>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="primary" disabled={busy}>{busy ? "Sending…" : "Send report"}</button>
        </form>}
    </section>
  </main>;
}
