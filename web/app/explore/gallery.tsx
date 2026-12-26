"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../icons";

type Video = { id: string; poster: string | null };

async function request<T>(path: string, payload?: unknown): Promise<T> {
  const response = await fetch(path, payload === undefined ? { cache: "no-store" }
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Something went wrong.");
  return data as T;
}
const message = (cause: unknown) => cause instanceof Error ? cause.message : "Something went wrong.";

export function ExploreGallery() {
  const [videos, setVideos] = useState<Video[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [open, setOpen] = useState("");

  const load = useCallback(async (before: string | null) => {
    setBusy(true); setError("");
    try {
      const page = await request<{ videos: Video[]; next: string | null }>(`/api/explore${before ? `?before=${encodeURIComponent(before)}` : ""}`);
      setVideos(current => before ? [...(current ?? []), ...page.videos] : page.videos);
      setNext(page.next);
    } catch (cause) { setError(message(cause)); } finally { setBusy(false); }
  }, []);

  useEffect(() => {
    void load(null);
    // A shared link opens its video.
    setOpen(new URLSearchParams(window.location.search).get("v") ?? "");
  }, [load]);

  function show(id: string) {
    setOpen(id);
    window.history.replaceState(null, "", id ? `/explore?v=${id}` : "/explore");
  }

  return <>
    {error && <p className="error" role="alert">{error} <button type="button" onClick={() => void load(videos ? next : null)}>Try again</button></p>}
    {!videos && !error && <p role="status">Loading videos...</p>}
    {videos && !videos.length && <div className="explore-empty">
      <h2>Nothing shared yet</h2>
      <p>Make a swap, then choose Make public in your History.</p>
      <Link className="landing-button" href="/studio">Open Studio<Icon name="arrow" size={17} /></Link>
    </div>}
    <ul className="explore-grid">{videos?.map((video, index) => <li key={video.id}>
      <button type="button" onClick={() => show(video.id)} aria-label={`Play shared video ${index + 1}`}>
        {video.poster && <img src={video.poster} alt="" loading="lazy" />}
        <span><Icon name="play" size={20} /></span>
      </button>
    </li>)}</ul>
    {next && <button type="button" className="explore-more" disabled={busy} onClick={() => void load(next)}>{busy ? "Loading..." : "Show more"}</button>}
    {open && <Player key={open} id={open} onClose={() => show("")} />}
  </>;
}

function Player({ id, onClose }: { id: string; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    dialog.current?.showModal();
    let active = true;
    request<{ url: string }>("/api/watch", { id })
      .then(result => { if (active) setUrl(result.url); })
      .catch(cause => { if (active) setError(message(cause)); });
    return () => { active = false; };
  }, [id]);
  async function copy() {
    try { await navigator.clipboard.writeText(`${window.location.origin}/explore?v=${id}`); setCopied(true); }
    catch { setError("The link could not be copied. Copy it from the address bar."); }
  }
  return <dialog ref={dialog} className="explore-player" aria-label="Shared video" onClose={onClose}
    onClick={event => { if (event.target === event.currentTarget) event.currentTarget.close(); }}>
    <div>
      {error && <p className="error" role="alert">{error}</p>}
      {url ? <video src={url} controls autoPlay loop playsInline onError={() => { setUrl(""); setError("The video could not be loaded. Close it and open it again."); }} />
        : !error && <p role="status">Loading video...</p>}
      <div className="explore-player-bar">
        <span>AI-generated</span>
        <button type="button" onClick={() => void copy()}><Icon name="copy" size={15} /> {copied ? "Link copied" : "Copy link"}</button>
        <Link href={`/report?id=${encodeURIComponent(id)}`}>Report</Link>
        <button type="button" onClick={() => dialog.current?.close()}><Icon name="close" size={15} /> Close</button>
      </div>
    </div>
  </dialog>;
}
