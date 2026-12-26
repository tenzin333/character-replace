"use client";

import { createClient, type Session } from "@supabase/supabase-js";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode, type RefObject } from "react";
import { POLICY_VERSION } from "../lib/policy";
import { containsProfanity, PROFANITY_WARNING } from "../lib/profanity";
import { containsNsfwPromptTerms, NSFW_PROMPT_WARNING } from "../lib/nsfw-prompt";
import {
  LEGACY_REVIEW_STATUSES, MAX_CHARACTER_DIRECTION_LENGTH, MAX_CHARACTER_LOOK_LENGTH, MAX_OUTPUT_DURATION_SECONDS, MIN_VIDEO_DURATION_SECONDS,
  VIDEO_RESOLUTIONS, videoCreditCost, type VideoResolution,
  lostPersonSeconds,
} from "../lib/job-limits";
import { GallerySkeleton, HistorySkeleton, QueueSkeleton, Skeleton } from "./skeleton";
import { PeoplePicker, type PeopleSelection } from "./candidate-picker";
import { BoxPicker } from "./box-picker";
import { restoredMarks, type Mark } from "../lib/box-marks";
import { Icon } from "./icons";
import { showFirstFrame } from "../lib/first-frame";
import { MediaPicker, videoDuration } from "./media-picker";
import type { TargetHint } from "../lib/people-groups";
import { CREDIT_PACKS, type PackId } from "../lib/credit-packs";

const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const key = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
const auth = url && key ? createClient(url, key) : null;
const bucket = process.env.NEXT_PUBLIC_SUPABASE_MEDIA_BUCKET || "character-media";
const statusLabels: Record<string, string> = { input_review: "Review paused", pending: "Queued", submitting: "Adding to queue", in_progress: "Generating", output_review: "Review paused", completed: "Ready", failed: "Failed" };

type Job = { id: string; status: string; resolution: VideoResolution; duration_seconds: number; credit_cost: number; start_seconds: number; role: string; people_count: number; created_at: string; started_at: string | null; completed_at: string | null; queue_position: number | null; revoked_at: string | null; media_deleted_at: string | null; submission_rejected: boolean; target_error?: string | null; moderation_reason?: "nsfw" | "scan_unavailable" | null; appealed_at?: string | null; appeal_decision?: "approved" | "denied" | null; is_public: boolean };
type Dashboard = { credits: number; accepted: boolean; admin: boolean; payments: boolean; jobs: Job[] };
type Upload = { path: string; token: string };
/** A past job's inputs, from the reuse endpoint. */
type Template = { role: string; look: string; resolution: VideoResolution; durationSeconds: number; startSeconds: number; targets: TargetHint[][] | null; askSeconds: number[]; media: { video: string; image: string; videoName: string; imageName: string } | null };
type Report = { id: string; status: string | null; job_reference: string | null; email: string; description: string; owner_id: string | null; revoked_at: string | null };
type Review = { reports: Report[] };
type AuthMode = "sign-in" | "sign-up";
type StudioView = "studio" | "history" | "pricing";
type Toast = { text: string; tone?: "success" | "error" | "warning"; actionLabel?: string; onAction?: () => void | Promise<void> };

async function api<T>(token: string, endpoint: string, payload?: unknown): Promise<T> {
  const response = await fetch(`/api/${endpoint}`, { method: payload === undefined ? "GET" : "POST", headers: { Authorization: `Bearer ${token}`, ...(payload === undefined ? {} : { "Content-Type": "application/json" }) }, body: payload === undefined ? undefined : JSON.stringify(payload), cache: "no-store" });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "The request failed.");
  return data as T;
}
function errorText(error: unknown) { return error instanceof Error ? error.message : "Something went wrong."; }
function elapsed(from: string, to = new Date()) {
  const seconds = Math.max(0, Math.floor((to.getTime() - new Date(from).getTime()) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  return remainder ? `${minutes}m ${remainder}s` : `${minutes}m`;
}
function generationDuration(job: Job) {
  if (!job.started_at || !job.completed_at) return null;
  return elapsed(job.started_at, new Date(job.completed_at));
}

export function Studio({ initialView = "studio" }: { initialView?: StudioView }) {
  const [session, setSession] = useState<Session | null>(null);
  const [ready, setReady] = useState(false);
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [toast, setToast] = useState<Toast | null>(null);
  const [connectionError, setConnectionError] = useState("");
  const [showReview, setShowReview] = useState(false);
  const [authMode, setAuthMode] = useState<AuthMode | null>(null);
  const [video, setVideo] = useState<File | null>(null);
  const [image, setImage] = useState<File | null>(null);
  const [direction, setDirection] = useState("");
  const [look, setLook] = useState("");
  const [acknowledgedPrompt, setAcknowledgedPrompt] = useState("");
  const promptText = `${direction}\n${look}`;
  const hasProfanity = !dashboard?.admin && containsProfanity(promptText);
  const hasNsfwTerms = !dashboard?.admin && containsNsfwPromptTerms(promptText);
  const hasPromptWarning = hasProfanity || hasNsfwTerms;
  const acknowledgeProfanity = hasProfanity && acknowledgedPrompt === promptText;
  const acknowledgeNsfwPrompt = hasNsfwTerms && acknowledgedPrompt === promptText;
  const warningPending = hasPromptWarning && acknowledgedPrompt !== promptText;
  const [resolution, setResolution] = useState<VideoResolution>("480p");
  const [durationSeconds, setDurationSeconds] = useState(6);
  // Point A of the part to render; it runs durationSeconds from there.
  const [startSeconds, setStartSeconds] = useState(0);
  const [sourceDurationSeconds, setSourceDurationSeconds] = useState<number | null>(null);
  const [consent, setConsent] = useState(false);
  const [people, setPeople] = useState<PeopleSelection | null>(null);
  const targets = people?.targets ?? null;
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [uploaded, setUploaded] = useState<{ id: string; video: File; image: File } | null>(null);
  const [activeJobId, setActiveJobId] = useState("");
  const [restore, setRestore] = useState<{ video: File; targets: TargetHint[][] } | null>(null);
  const [restoreMarks, setRestoreMarks] = useState<{ video: File; marks: Mark[]; ask?: number[] } | null>(null);
  // How the person to replace is chosen: a box drawn on a frame, or an entry from the people scan.
  const [pickMode, setPickMode] = useState<"box" | "list">("box");
  const token = session?.access_token;
  const reuseLoaded = useRef(false);

  useEffect(() => {
    if (!auth) { setReady(true); return; }
    const { data: { subscription } } = auth.auth.onAuthStateChange((_event, value) => {
      setSession(value); setReady(true);
      if (!value) { setDashboard(null); setShowReview(false); setConnectionError(""); }
    });
    return () => subscription.unsubscribe();
  }, []);
  const refresh = useCallback(async () => { if (token) setDashboard(await api<Dashboard>(token, "dashboard")); }, [token]);
  useEffect(() => {
    if (!token) return;
    let stopped = false;
    async function poll() { try { const data = await api<Dashboard>(token!, "dashboard"); if (!stopped) { setDashboard(data); setConnectionError(""); } } catch (cause) { if (!stopped) setConnectionError(errorText(cause)); } }
    void poll(); const timer = window.setInterval(() => void poll(), 7000);
    return () => { stopped = true; window.clearInterval(timer); };
  }, [token]);

  // Back from Stripe. The webhook adds the credits, usually within seconds, and the poll above shows them.
  useEffect(() => {
    const checkout = new URLSearchParams(window.location.search).get("checkout");
    if (!checkout) return;
    window.history.replaceState(null, "", window.location.pathname);
    setToast(checkout === "success"
      ? { text: "Payment received. Your credits will show here shortly.", tone: "success" }
      : { text: "Checkout canceled. You were not charged.", tone: "warning" });
  }, []);

  // /studio?reuse=<id> refills the form from that earlier generation.
  useEffect(() => {
    if (!token || initialView !== "studio" || reuseLoaded.current) return;
    const id = new URLSearchParams(window.location.search).get("reuse");
    if (!id) return;
    reuseLoaded.current = true;
    window.history.replaceState(null, "", "/studio");
    reuseJob(id);
  }, [token, initialView]); // eslint-disable-line react-hooks/exhaustive-deps

  /** Refills the form with an earlier generation's video, image and settings. */
  function reuseJob(id: string) {
    if (!token) return;
    void perform("Loading previous settings...", async () => {
      const template = await api<Template>(token, "reuse", { id });
      let files: { video: File; image: File; duration: number } | null = null;
      if (template.media) {
        const fetchFile = async (link: string, name: string) => {
          const response = await fetch(link);
          if (!response.ok) throw new Error("The earlier files could not be loaded.");
          const blob = await response.blob();
          return new File([blob], name, { type: blob.type });
        };
        try {
          const [video, image] = await Promise.all([fetchFile(template.media.video, template.media.videoName), fetchFile(template.media.image, template.media.imageName)]);
          files = { video, image, duration: await videoDuration(video) };
        } catch { files = null; }
      }
      setVideo(files?.video ?? null); setImage(files?.image ?? null); setSourceDurationSeconds(files?.duration ?? null);
      setResolution(template.resolution); setDurationSeconds(template.durationSeconds); setStartSeconds(template.startSeconds);
      setDirection(template.role); setLook(template.look); setAcknowledgedPrompt(""); setConsent(false); setPeople(null); setUploaded(null); setActiveJobId("");
      const marks = restoredMarks(template.targets);
      setPickMode(template.targets && !marks.length ? "list" : "box");
      setRestoreMarks(files && marks.length ? { video: files.video, marks, ask: template.askSeconds } : null);
      setRestore(files && template.targets && !marks.length ? { video: files.video, targets: template.targets } : null);
      const asking = files && marks.length > 0 && template.askSeconds.length > 0;
      setToast(files
        ? asking ? { text: "Add a box where they come back, then confirm consent and generate.", tone: "success" } : { text: "Previous settings loaded. Check them, confirm consent and generate.", tone: "success" }
        : { text: "Settings loaded, but the earlier files are gone. Add the video and image again.", tone: "warning" });
      document.querySelector(asking ? ".people-field" : ".creation-layout")?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }
  function downloadJob(id: string) {
    void perform("Preparing download...", async () => { const result = await api<{ url: string }>(token!, "download", { id }); window.location.assign(result.url); });
  }
  function deleteJob(id: string) {
    setToast({ text: "Permanently delete this creation and its files?", tone: "warning", actionLabel: "Delete", onAction: () => void perform("Deleting creation...", async () => {
      await api(token!, "delete-media", { id });
      if (activeJobId === id) setActiveJobId("");
      await refresh();
      setToast({ text: "Creation deleted.", tone: "success" });
    }) });
  }

  const activeJob = useMemo(() => {
    const jobs = dashboard?.jobs || [];
    if (activeJobId) return jobs.find(job => job.id === activeJobId);
    return jobs.find(job => ["submitting", "pending", "in_progress"].includes(job.status));
  }, [dashboard, activeJobId]);
  async function perform(label: string, task: () => Promise<void>) { setBusy(label); setError(""); setMessage(""); try { await task(); } catch (cause) { const text = errorText(cause); setError(text); setToast({ text, tone: "error" }); } finally { setBusy(""); } }
  function openAuth(mode: AuthMode) { setError(""); setAuthMode(mode); }
  function submitAuth(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (!auth || !authMode) return;
    const values = new FormData(event.currentTarget); const credentials = { email: String(values.get("email")).trim(), password: String(values.get("password")) }; const signingUp = authMode === "sign-up";
    void perform(signingUp ? "Creating account..." : "Signing in...", async () => {
      const { data, error: authError } = signingUp ? await auth.auth.signUp({ ...credentials, options: { emailRedirectTo: new URL("/", window.location.origin).href } }) : await auth.auth.signInWithPassword(credentials);
      if (authError) throw authError; setAuthMode(null); if (signingUp && !data.session) setMessage("Check your email for a confirmation link, then sign in.");
    });
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (!token) { openAuth("sign-in"); return; } if (!video || !image || !consent || blocked) return;
    if (warningPending) { setError(hasNsfwTerms ? NSFW_PROMPT_WARNING : PROFANITY_WARNING); return; }
    void perform("Uploading media...", async () => {
      let id = uploaded?.video === video && uploaded.image === image ? uploaded.id : undefined;
      if (!id) {
        const extension = (file: File) => file.name.split(".").pop()?.toLowerCase().replace(/^jpeg$/, "jpg");
        const upload = await api<{ id: string; videoUpload: Upload; imageUpload: Upload }>(token!, "prepare-upload", { video: extension(video), image: extension(image) });
        const files = auth!.storage.from(bucket); const results = await Promise.all([files.uploadToSignedUrl(upload.videoUpload.path, upload.videoUpload.token, video), files.uploadToSignedUrl(upload.imageUpload.path, upload.imageUpload.token, image)]);
        if (results.some(result => result.error)) throw new Error("An upload failed. Check the files and try again."); id = upload.id; setUploaded({ id, video, image });
      }
      setBusy("Adding to queue..."); const result = await api<{ status?: string }>(token, "jobs", { id, role: direction, look, resolution, durationSeconds, startSeconds, consent, acknowledgeProfanity, acknowledgeNsfwPrompt, ...(people ? { targets: people.targets, onlyPerson: people.onlyPerson, askWhenUnsure: !people.renderAnyway } : {}) });
      if (result.status === "failed") { setUploaded(null); await refresh(); setError("Generation could not start. Your credit was returned."); return; }
      setActiveJobId(id); setConsent(false); setUploaded(null); setMessage(result.status === "submitting" ? "Confirming that your job was added to the queue." : "Your job was added to the generation queue."); await refresh();
    });
  }

  const heldCredits = dashboard?.jobs.filter(job => !job.moderation_reason && LEGACY_REVIEW_STATUSES.includes(job.status)).reduce((total, job) => total + job.credit_cost, 0) || 0;
  const creditCost = videoCreditCost(resolution, durationSeconds);
  const held = heldCredits > 0;
  // Signing back in, or the account's first answer is still on its way.
  const loading = !ready || Boolean(token && !dashboard);
  const nextStep = !video ? "Next: add a source video" : !image ? "Next: add a reference image"
    : !targets && !direction.trim() ? "Next: mark or describe the person to replace" : !consent ? "Next: confirm you have the rights" : "";
  const blocked = !dashboard?.accepted || (dashboard.credits + heldCredits < creditCost);
  const submitHint = loading ? "Checking account..." : !token || !dashboard ? "Sign in to generate" : held ? "Starting this closes the previous review job and returns its reserved credits" : dashboard.credits < creditCost ? `${creditCost} credits required` : nextStep || "Failed generations return all reserved credits";
  const clearDraft = () => { setVideo(null); setImage(null); setDirection(""); setLook(""); setAcknowledgedPrompt(""); setResolution("480p"); setDurationSeconds(6); setStartSeconds(0); setSourceDurationSeconds(null); setConsent(false); setPeople(null); setUploaded(null); setActiveJobId(""); setRestore(null); };

  return <div className={`app-shell${sidebarCollapsed ? " sidebar-collapsed" : ""}`}>
    <aside className="sidebar"><div className="sidebar-top"><Link className="brand" href="/" aria-label="Riborn home"><span className="brand-mark"><Icon name="brand" size={19} /></span><strong>Riborn.</strong></Link><button type="button" className="icon-button sidebar-toggle" aria-label={sidebarCollapsed ? "Expand navigation" : "Collapse navigation"} onClick={() => setSidebarCollapsed(value => !value)}><Icon name="panel" size={17} /></button></div>
      <nav aria-label="Workspace"><Link className={initialView === "studio" && !showReview ? "nav-active" : ""} href="/studio"><Icon name="sparkle" size={18} /><span>Create</span></Link><Link className={initialView === "history" && !showReview ? "nav-active" : ""} href="/history"><Icon name="history" size={18} /><span>History</span></Link><Link className={initialView === "pricing" && !showReview ? "nav-active" : ""} href="/pricing"><Icon name="credit" size={18} /><span>Pricing</span></Link>{dashboard?.admin && <button className={showReview ? "nav-active" : ""} onClick={() => setShowReview(value => !value)}><Icon name="shield" size={18} /><span>Moderation</span></button>}</nav>
      <nav className="sidebar-footer" aria-label="Support"><Link href="/terms"><Icon name="info" size={17} /><span>Terms</span></Link><Link href="/report"><Icon name="shield" size={17} /><span>Report misuse</span></Link></nav>
    </aside>
    <div className="app-content">
      <header className="topbar">
        <div className="studio-heading">
          <Link className="brand mobile-brand" href="/" aria-label="Riborn home">
            <span className="brand-mark"><Icon name="brand" size={17} /></span>
            <strong>Riborn</strong>
          </Link>
          <span className="eyebrow">RIBORN STUDIO</span><h1>{showReview ? "Moderation" : initialView === "history" ? "Creation history" : initialView === "pricing" ? "Pricing" : "Character swap"}</h1></div><div className="actions">{loading && <Skeleton width="7rem" height="2.25rem" className="skeleton-pill" />}{dashboard && <div className="balance" title="Available generation credits"><Icon name="credit" size={16} /><strong>{dashboard.credits}</strong><span>credits</span></div>}{token && dashboard?.payments && initialView !== "pricing" && <Link className="button-link" href="/pricing">Buy credits</Link>}{token ? <button className="account-button" disabled={Boolean(busy)} onClick={() => void perform("Signing out...", async () => { const { error: signOutError } = await auth!.auth.signOut(); if (signOutError) throw signOutError; clearDraft(); })}><span className="account-dot" /> Sign out</button> : ready && <><button onClick={() => openAuth("sign-in")}>Sign in</button><button className="primary compact" onClick={() => openAuth("sign-up")}>Get started</button></>}</div></header>
      <main className="workspace" id="workspace">
        {!authMode && (error || connectionError) && <div className="error notice connection-notice" role="alert"><span>{error || connectionError}</span>{connectionError && token && <button className="text-button" disabled={Boolean(busy)} onClick={() => void perform("Reconnecting...", async () => { await refresh(); setConnectionError(""); })}>Retry</button>}</div>}
        {message && <p className="notice success-notice" role="status">{message}</p>}
        {showReview && dashboard?.admin && token ? <><AppealQueue token={token} /><ReviewConsole token={token} onToast={setToast} /></> : initialView === "pricing" ? <PricingSection authenticated={Boolean(token)} loading={loading} balance={dashboard?.credits || 0} payments={Boolean(dashboard?.payments)} accepted={Boolean(dashboard?.accepted)} busy={busy} onAuth={() => openAuth("sign-up")} onBuy={pack => void perform("Opening checkout...", async () => { const result = await api<{ url: string }>(token!, "checkout", { pack }); window.location.assign(result.url); })} /> : initialView === "history" ? <HistoryPage loading={loading} dashboard={dashboard} token={token} busy={busy} onAuth={() => openAuth("sign-in")} onPerform={perform} onRefresh={refresh} onToast={setToast} /> : <>
          {dashboard && !dashboard.accepted ? <TermsGate token={token!} busy={busy} refresh={refresh} perform={perform} /> : <><div className="studio-hero"><span className="hero-pill"><i aria-hidden="true" />Character swap</span><h2 className="hero-title">Who will star <span>in this scene?</span></h2></div><section className="creation-layout" aria-label="Video creation workspace">
            <div className="creation-column"><div className="section-title"><div><span className="step">01</span><h2>Source motion</h2></div><p>Upload a source video with audio. Select its output length below the preview.</p></div>
              <form onSubmit={submit} aria-busy={Boolean(busy)}><div className="media-grid"><MediaPicker kind="video" file={video} disabled={Boolean(busy)} sourceDuration={sourceDurationSeconds || undefined} part={{ start: startSeconds, duration: durationSeconds }} onPartChange={part => { setStartSeconds(part.start); setDurationSeconds(part.duration); }} onChange={(file, duration) => { setVideo(file); setDirection(""); setAcknowledgedPrompt(""); setSourceDurationSeconds(duration || null); setStartSeconds(0); if (duration) setDurationSeconds(Math.max(MIN_VIDEO_DURATION_SECONDS, Math.min(Math.floor(duration), MAX_OUTPUT_DURATION_SECONDS))); setConsent(false); setUploaded(null); if (activeJob && ["completed", "failed"].includes(activeJob.status)) setActiveJobId(""); }} /><MediaPicker kind="image" file={image} disabled={Boolean(busy)} onChange={file => { setImage(file); setConsent(false); setUploaded(null); if (activeJob && ["completed", "failed"].includes(activeJob.status)) setActiveJobId(""); }} /></div>
                <div className="settings-row"><div className="setting-copy"><span className="step">02</span><div><h2>Output quality</h2><p>{durationSeconds} second clip</p></div></div><div className="output-settings"><fieldset className="resolution-options" disabled={Boolean(busy)}><legend className="sr-only">Output resolution</legend>{VIDEO_RESOLUTIONS.map(value => <label key={value} className={resolution === value ? "selected-option" : ""}><input type="radio" name="resolution" value={value} checked={resolution === value} onChange={() => setResolution(value)} /><span>{value}</span></label>)}</fieldset></div></div>
                <div className="advanced is-open"><div className="advanced-content"><fieldset className="people-field" disabled={Boolean(busy)}><legend>Who should be replaced?</legend><div className="pick-mode" role="radiogroup" aria-label="How to choose the person">{([["box", "Draw a box"], ["list", "Pick from list"]] as const).map(([value, label]) => <label key={value} className={pickMode === value ? "selected-option" : ""}><input type="radio" name="pick-mode" value={value} checked={pickMode === value} onChange={() => { setPeople(null); setPickMode(value); }} /><span>{label}</span></label>)}</div>{pickMode === "box" ? <BoxPicker video={video} startSeconds={startSeconds} durationSeconds={durationSeconds} disabled={Boolean(busy)} onChange={setPeople} restore={restoreMarks} /> : <><small>Tick every entry that shows the person to replace. People you leave unticked stay as they are.</small><PeoplePicker video={video} startSeconds={startSeconds} durationSeconds={durationSeconds} disabled={Boolean(busy)} onChange={setPeople} restore={restore} /></>}</fieldset><label>{targets ? "Describe the person (optional)" : "Describe the person"}<textarea name="role" rows={2} required={!targets} maxLength={MAX_CHARACTER_DIRECTION_LENGTH} placeholder="the lead dancer - person in a striped shirt" value={direction} onChange={event => { setDirection(event.currentTarget.value); setAcknowledgedPrompt(""); }} disabled={Boolean(busy)} /><small>{targets ? `Optional with ${pickMode === "box" ? "a box drawn" : "people ticked"} above. ` : `Use “role - appearance” when nobody is ${pickMode === "box" ? "marked" : "ticked"} above. `}Put what they wear after the dash, or it may show up in the result. {direction.length}/{MAX_CHARACTER_DIRECTION_LENGTH}</small></label><label>New character (optional)<textarea name="look" rows={2} maxLength={MAX_CHARACTER_LOOK_LENGTH} placeholder="wears a black leather jacket, blue jeans, short silver hair" value={look} onChange={event => { setLook(event.currentTarget.value); setAcknowledgedPrompt(""); }} disabled={Boolean(busy)} /><small>Change or fill in what your image shows. Say what you want to see, not what to leave out. Leave empty to match the image. {look.length}/{MAX_CHARACTER_LOOK_LENGTH}</small></label></div></div>
                {hasPromptWarning && <div className="notice prompt-warning">
                  <div role="status">
                    {hasNsfwTerms && <p>{NSFW_PROMPT_WARNING}</p>}
                    {hasProfanity && <p>{PROFANITY_WARNING}</p>}
                  </div>
                  <label className="check"><input type="checkbox" checked={!warningPending} disabled={Boolean(busy)} onChange={event => setAcknowledgedPrompt(event.currentTarget.checked ? promptText : "")} /><span>I understand and want to continue.</span></label>
                </div>}
                <label className="check consent"><input name="consent" type="checkbox" required={Boolean(token)} checked={consent} onChange={event => setConsent(event.currentTarget.checked)} disabled={Boolean(busy)} /><span>I have rights to these files and permission to use every identifiable person's likeness for this edit.</span></label>
                <div className="submit-bar"><div><span className="credit-cost"><Icon name="credit" size={15} /> Uses {creditCost} {creditCost === 1 ? "credit" : "credits"}</span><small>{submitHint}</small></div>{token || !ready ? <button className="primary generate-button" disabled={Boolean(busy || blocked || !video || !image || (!direction.trim() && !targets) || warningPending || !consent)}><Icon name="sparkle" size={17} /> {busy || "Generate video"}</button> : <button type="button" className="primary generate-button" onClick={() => openAuth("sign-in")}><Icon name="sparkle" size={17} /> Sign in to generate</button>}</div>
              </form></div>
            <OutputStage token={token} job={activeJob} source={video} busy={busy} perform={perform} onUseAgain={reuseJob} queue={loading ? <RenderQueue loading jobs={[]} onSelect={setActiveJobId} /> : token ? <RenderQueue jobs={dashboard?.jobs || []} activeId={activeJob?.id} onSelect={setActiveJobId} /> : null} />
          </section></>}
          <RecentCreations loading={loading} jobs={dashboard?.jobs || []} token={token} activeId={activeJob?.id} busy={busy} actions={{ useAgain: reuseJob, download: downloadJob, remove: deleteJob }} onSelect={id => { setActiveJobId(id); document.getElementById("output-preview")?.scrollIntoView({ behavior: "smooth", block: "start" }); }} />
        </>}
        <footer className="workspace-footer"><span><Icon name="shield" size={14} /> Private by default</span><span>New identity. Same performance.</span><nav className="footer-links" aria-label="Terms and safety"><Link href="/terms">Terms</Link><Link href="/report">Report misuse</Link></nav></footer>
      </main>
    </div>
    {authMode && <AuthDialog mode={authMode} busy={busy} configured={Boolean(auth)} ready={ready} error={error} onSubmit={submitAuth} onSwitch={openAuth} onClose={() => { setAuthMode(null); setError(""); }} />}
    <ToastHost toast={toast} onClose={() => setToast(null)} />
  </div>;
}

function PricingSection({ loading, authenticated, accepted, balance, payments, busy, onAuth, onBuy }: { loading: boolean; authenticated: boolean; accepted: boolean; balance: number; payments: boolean; busy: string; onAuth: () => void; onBuy: (pack: PackId) => void }) {
  const [resolution, setResolution] = useState<VideoResolution>("768p");
  const [duration, setDuration] = useState(12);
  const [videos, setVideos] = useState(5);
  const perVideo = videoCreditCost(resolution, duration);
  const total = perVideo * videos;

  return <section className="pricing-section" id="pricing" aria-labelledby="pricing-title">
    <div className="pricing-hero">
      <span className="pricing-pill">SIMPLE, FLEXIBLE PRICING</span>
      <h2 id="pricing-title">Create more. Pay only for what you use.</h2>
      <p>No subscriptions. No commitments. Credits that never expire.</p>
      <div className="pricing-balance"><span>Available balance</span><strong><Icon name="credit" size={17} /> {loading ? <Skeleton width="4.5rem" height=".9rem" /> : `${balance} credits`}</strong></div>
    </div>
    <div className="pricing-grid">
      {CREDIT_PACKS.map(pack => {
        return <article className={`pricing-card${pack.popular ? " featured" : ""}`} key={pack.name}>
          {pack.popular && <span className="pricing-badge">Most popular</span>}
          <span className="pricing-kicker">{pack.name}</span>
          <p className="pack-caption">{pack.caption}</p>
          <div className="pack-price"><strong>${pack.cents / 100}</strong><span>one-time</span></div>
          <div className="pack-credits"><strong>{pack.credits}</strong><span>credits</span></div>
          <p className="pack-value">Use across all resolutions</p>
          <ul>
            <li><Icon name="check" size={14} /> Up to {pack.credits} basic clips</li>
            <li><Icon name="check" size={14} /> All resolutions included</li>
            <li><Icon name="check" size={14} /> Credits never expire</li>
          </ul>
          {authenticated && !loading && payments && !accepted
            ? <Link className="button-link" href="/studio">Accept the terms to buy</Link>
            : <button className={pack.popular ? "primary" : ""} disabled={loading || Boolean(busy) || (authenticated && !payments)} onClick={() => authenticated ? onBuy(pack.id) : onAuth()}>{loading ? "Checking..." : busy || (!authenticated ? "Sign in to buy" : payments ? `Buy ${pack.credits} credits` : "Not available yet")}</button>}
        </article>;
      })}
    </div>
    <div className="pricing-assurances"><span><Icon name="shield" size={15} /> Secure payments</span><span><Icon name="check" size={15} /> Credits returned on failed renders</span><span><Icon name="credit" size={15} /> No expiry</span></div>
    <section className="credit-calculator" aria-labelledby="calculator-title">
      <div className="calculator-heading"><span className="pricing-pill">GENERATION ESTIMATE</span><h2 id="calculator-title">Estimate your generation cost</h2><p>Know exactly what your credits can create before making a purchase.</p></div>
      <div className="calculator-panel">
        <div className="calculator-fields">
          <fieldset><legend>Output resolution</legend><div className="calculator-options">{VIDEO_RESOLUTIONS.map(value => <label className={resolution === value ? "selected-option" : ""} key={value}><input type="radio" name="price-resolution" checked={resolution === value} onChange={() => setResolution(value)} /><span>{value}</span></label>)}</div></fieldset>
          <fieldset><legend>Video duration</legend><div className="calculator-options">{[6, 12, 15].map(value => <button type="button" className={duration === value ? "selected-option" : ""} onClick={() => setDuration(value)} key={value}>{value} sec</button>)}</div></fieldset>
          <label className="video-count">Number of videos<div><span>1</span><input type="range" min="1" max="20" value={videos} onChange={event => setVideos(Number(event.currentTarget.value))} /><span>20</span><strong>{videos}</strong></div></label>
        </div>
        <div className="calculator-result"><div><span>Credits per video</span><strong>{perVideo}</strong></div><div><span>Total credits required</span><strong>{total}</strong></div><div className="calculator-balance"><span>With your current balance</span>{loading ? <Skeleton width="12rem" height=".8rem" /> : <p>You can generate {Math.floor(balance / perVideo)} {Math.floor(balance / perVideo) === 1 ? "video" : "videos"} at these settings.</p>}{!loading && total > balance && <small>{total - balance} more credits needed for the estimate.</small>}</div></div>
      </div>
    </section>
  </section>;
}

function TermsGate({ token, busy, refresh, perform }: { token: string; busy: string; refresh: () => Promise<void>; perform: (label: string, task: () => Promise<void>) => Promise<void> }) {
  return <section className="terms-gate panel"><span className="eyebrow">ONE-TIME SETUP</span><h2>Confirm responsible use</h2><p>Your uploads stay private. Before creating, accept the beta terms and likeness rules.</p><form onSubmit={event => { event.preventDefault(); void perform("Saving...", async () => { await api(token, "accept-terms", { version: POLICY_VERSION, accept: true }); await refresh(); }); }}><label className="check"><input type="checkbox" required /><span>I accept the <Link href="/terms">beta terms and acceptable use rules</Link>.</span></label><button className="primary" disabled={Boolean(busy)}>{busy || "Accept and continue"}</button></form></section>;
}

function OutputStage({ token, job, source, busy, perform, onUseAgain, queue }: { token?: string; job?: Job; source: File | null; busy: string; perform: (label: string, task: () => Promise<void>) => Promise<void>; onUseAgain: (id: string) => void; queue?: ReactNode }) {
  const [sourceUrl, setSourceUrl] = useState(""); const sourceVideo = useRef<HTMLVideoElement>(null); const outputVideo = useRef<HTMLVideoElement>(null);
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    if (!job || !["submitting", "pending", "in_progress"].includes(job.status)) return;
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, [job?.id, job?.status]);
  useEffect(() => { if (!source) { setSourceUrl(""); return; } const objectUrl = URL.createObjectURL(source); setSourceUrl(objectUrl); return () => URL.revokeObjectURL(objectUrl); }, [source]);
  const available = Boolean(job?.status === "completed" && !job.revoked_at && !job.media_deleted_at && token); const processing = job && ["submitting", "pending", "in_progress"].includes(job.status);
  const lostAt = job?.status === "failed" ? lostPersonSeconds(job.target_error) : [];
  const generatedIn = job ? generationDuration(job) : null;
  const waitingFor = job && ["submitting", "pending"].includes(job.status) ? elapsed(job.created_at, now) : null;
  const generatingFor = job?.status === "in_progress" ? elapsed(job.started_at || job.created_at, now) : null;
  const syncPlay = async () => { if (!sourceVideo.current || !outputVideo.current) return; sourceVideo.current.currentTime = outputVideo.current.currentTime = 0; await Promise.allSettled([sourceVideo.current.play(), outputVideo.current.play()]); };
  return <aside className="output-column" id="output-preview"><div className="section-title output-title"><div><span className="step">03</span><h2>Output preview</h2></div>{job && <span className={`status-pill ${job.status}`}>{statusLabels[job.status] || job.status}</span>}</div>
    <div className={`output-stage${available ? " has-output" : ""}`}>{available ? <ResultPlayer token={token!} jobId={job!.id} videoRef={outputVideo} /> : processing ? <div className="processing-state"><span className="processing-orbit"><Icon name="sparkle" size={22} /></span><strong>{job.status === "submitting" ? "Adding your job to the queue" : job.status === "pending" ? "Waiting for an available worker" : "Your video is generating"}</strong><p>{job.status === "pending" ? `${job.queue_position ? `Queue position ${job.queue_position} · ` : ""}Waiting ${waitingFor}` : job.status === "in_progress" ? `Generation time ${generatingFor}` : `Queue request pending · ${waitingFor}`}</p><small>Queue position is based on active Riborn jobs and may change as workers become available.</small><div className="progress-track"><span /></div></div> : job?.status === "output_review" && job.moderation_reason ? <div className="empty-output failed-output"><Icon name="shield" size={25} /><strong>Video held for moderation</strong><p>{moderationMessage(job.moderation_reason)}</p><Link href="/history">View appeal options in History</Link></div> : job?.status === "failed" ? <div className="empty-output failed-output"><Icon name="warning" size={25} /><strong>{lostAt.length ? "We need one more box" : "Generation failed"}</strong><p>{job.submission_rejected ? "The render service could not start this request. Your credit was returned." : job.appeal_decision === "denied" ? "Appeal denied. Reserved credits were returned." : job.target_error || "Try again with the same or different media."}</p>{lostAt.length > 0 && !job.media_deleted_at && <button type="button" disabled={Boolean(busy)} onClick={() => onUseAgain(job.id)}>Add a box at {lostAt[0].toFixed(1)} s</button>}</div> : <div className="empty-output"><span className="play-mark"><Icon name="play" size={22} /></span><strong>Your creation appears here</strong><p>Add a source video and reference image, then generate.</p></div>}</div>
    {available && generatedIn && <div className="render-timing"><Icon name="check" size={14} /><span>Generated in {generatedIn}</span></div>}
    <div className="output-actions"><button disabled={!available || Boolean(busy)} onClick={() => available && void perform("Preparing download...", async () => { const result = await api<{ url: string }>(token!, "download", { id: job!.id }); window.location.assign(result.url); })}><Icon name="download" size={15} /> Download</button><button disabled={!available || !sourceUrl} onClick={() => void syncPlay()}><Icon name="compare" size={15} /> Sync compare</button>{job && !job.media_deleted_at && !ACTIVE_STATUSES.includes(job.status) && <button disabled={Boolean(busy)} onClick={() => onUseAgain(job.id)} title="Load this video, image and settings into the form"><Icon name="redo" size={15} /> Use again</button>}</div>
    {available && sourceUrl && <div className="comparison-strip"><div><span>Source</span><video ref={sourceVideo} src={sourceUrl} muted playsInline controls preload="metadata" onLoadedMetadata={event => showFirstFrame(event.currentTarget)} /></div><div><span>Output</span><small>Sync compare plays both from the start.</small></div></div>}
    {queue}
  </aside>;
}

const ACTIVE_STATUSES = ["submitting", "pending", "in_progress"];

function RenderQueue({ loading = false, jobs, activeId, onSelect }: { loading?: boolean; jobs: Job[]; activeId?: string; onSelect: (id: string) => void }) {
  const running = jobs.filter(job => ACTIVE_STATUSES.includes(job.status));
  const finished = jobs.filter(job => !ACTIVE_STATUSES.includes(job.status)).slice(0, Math.max(0, 3 - running.length));
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    if (!running.length) return;
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, [running.length]);
  const detail = (job: Job) => job.status === "in_progress" ? `Generating · ${elapsed(job.started_at || job.created_at, now)}`
    : ["pending", "submitting"].includes(job.status) ? `${job.queue_position ? `#${job.queue_position} in queue · ` : ""}waiting ${elapsed(job.created_at, now)}`
    : `${statusLabels[job.status] || job.status} · ${new Date(job.completed_at || job.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric" })}`;
  return <section className="render-queue" aria-label="Render queue">
    <div className="render-queue-head"><h3>Render queue</h3><span>{loading ? "" : running.length ? `${running.length} running` : "Idle"}</span></div>
    {loading ? <QueueSkeleton /> : !running.length && !finished.length ? <p className="render-queue-empty">Nothing rendering yet.</p> : <ul>
      {[...running, ...finished].map(job => <li key={job.id}><button type="button" className={job.id === activeId ? "is-current" : ""} onClick={() => onSelect(job.id)} aria-current={job.id === activeId ? "true" : undefined}>
        <span className={`status-dot ${job.status}`} aria-hidden="true" />
        <span className="render-queue-copy"><strong>{job.resolution} · {job.duration_seconds}s swap</strong><small>{detail(job)}</small></span>
        {ACTIVE_STATUSES.includes(job.status) && <span className="progress-track" aria-hidden="true"><span /></span>}
      </button></li>)}
    </ul>}
  </section>;
}

type CardActions = { useAgain: (id: string) => void; download: (id: string) => void; remove: (id: string) => void };
function RecentCreations({ loading, jobs, token, activeId, busy, actions, onSelect }: { loading: boolean; jobs: Job[]; token?: string; activeId?: string; busy: string; actions: CardActions; onSelect: (id: string) => void }) {
  const recent = jobs.slice(0, 6);
  return <section className="recent-section"><div className="recent-heading"><div><span className="eyebrow">LIBRARY</span><h2>Recent creations</h2></div><Link href="/history">View all <Icon name="arrow" size={15} /></Link></div>{loading ? <GallerySkeleton /> : !recent.length ? <div className="recent-empty"><Icon name="video" size={20} /><span>{token ? "Your latest generations will appear here." : "Sign in to see your creations."}</span></div> : <div className="creation-gallery">{recent.map(job => <CreationCard key={job.id} job={job} token={token} current={job.id === activeId} busy={busy} actions={actions} onSelect={onSelect} />)}</div>}</section>;
}
function CreationCard({ job, token, current, busy, actions, onSelect }: { job: Job; token?: string; current: boolean; busy: string; actions: CardActions; onSelect: (id: string) => void }) {
  const playable = Boolean(job.status === "completed" && !job.revoked_at && !job.media_deleted_at && token);
  return <article className={`creation-card${current ? " is-current" : ""}`}><button type="button" className="creation-thumb" onClick={() => onSelect(job.id)} aria-pressed={current} aria-label={`Show the ${job.resolution} creation from ${new Date(job.created_at).toLocaleDateString()} in the preview`}>{playable ? <ResultPlayer token={token!} jobId={job.id} compact /> : <div className={`thumb-placeholder ${job.status}`}><Icon name={job.status === "failed" ? "warning" : "sparkle"} size={19} /><span>{job.media_deleted_at ? "Files deleted" : job.revoked_at ? "Access removed" : statusLabels[job.status] || job.status}</span>{["pending", "submitting", "in_progress"].includes(job.status) && <div className="progress-track"><span /></div>}</div>}</button><div className="creation-meta"><div><strong>{job.resolution} character swap</strong><small>{new Date(job.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}</small></div><span className={`status-dot ${job.status}`} title={statusLabels[job.status]} /></div>{token && <div className="creation-actions">{!job.media_deleted_at && !ACTIVE_STATUSES.includes(job.status) && <button type="button" disabled={Boolean(busy)} onClick={() => actions.useAgain(job.id)} title="Load this video, image and settings into the form"><Icon name="redo" size={14} /> Use again</button>}{playable && <button type="button" className="icon-only" disabled={Boolean(busy)} onClick={() => actions.download(job.id)} aria-label="Download" title="Download"><Icon name="download" size={14} /></button>}{canDeleteVideo(job) && <button type="button" className="icon-only danger-button" disabled={Boolean(busy)} onClick={() => actions.remove(job.id)} aria-label="Delete" title="Delete"><Icon name="trash" size={14} /></button>}</div>}</article>;
}

function HistoryPage({ loading, dashboard, token, busy, onAuth, onPerform, onRefresh, onToast }: { loading: boolean; dashboard: Dashboard | null; token?: string; busy: string; onAuth: () => void; onPerform: (label: string, task: () => Promise<void>) => Promise<void>; onRefresh: () => Promise<void>; onToast: (toast: Toast) => void }) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [playing, setPlaying] = useState("");
  if (loading) return <HistorySkeleton />;
  if (!token || !dashboard) return <section className="history-empty panel"><Icon name="history" size={26} /><h2>Your creation history</h2><p>Sign in to access generated videos and file controls.</p><button className="primary" onClick={onAuth}>Sign in</button></section>;
  const selectable = dashboard.jobs.filter(job => canDeleteVideo(job));
  const downloadable = dashboard.jobs.filter(job => selected.has(job.id) && job.status === "completed" && !job.revoked_at && !job.media_deleted_at);
  const deletable = dashboard.jobs.filter(job => selected.has(job.id) && canDeleteVideo(job));
  const toggle = (id: string) => setSelected(current => {
    const next = new Set(current);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });
  const requestDelete = (jobs: Job[]) => onToast({
    text: jobs.length === 1 ? "Permanently delete this creation and its files?" : `Permanently delete ${jobs.length} creations and their files?`,
    tone: "warning",
    actionLabel: "Delete",
    onAction: () => void onPerform(`Deleting ${jobs.length} creation${jobs.length === 1 ? "" : "s"}...`, async () => {
      await Promise.all(jobs.map(job => api(token!, "delete-media", { id: job.id })));
      setSelected(new Set());
      await onRefresh();
      onToast({ text: `${jobs.length} creation${jobs.length === 1 ? "" : "s"} deleted.`, tone: "success" });
    }),
  });
  const downloadJobs = (jobs: Job[]) => void onPerform("Preparing downloads...", async () => {
    for (const job of jobs) {
      const result = await api<{ url: string }>(token!, "download", { id: job.id });
      const link = document.createElement("a");
      link.href = result.url;
      link.download = `riborn-${job.id.slice(0, 8)}.mp4`;
      link.rel = "noopener";
      document.body.appendChild(link);
      link.click();
      link.remove();
    }
    onToast({ text: `${jobs.length} download${jobs.length === 1 ? "" : "s"} started.`, tone: "success" });
  });

  return <section className="history-page">
    <div className="history-intro"><p>Manage generated videos, downloads, and who can see each video. Source files always stay private.</p><span>{dashboard.jobs.length} {dashboard.jobs.length === 1 ? "creation" : "creations"}</span></div>
    {!dashboard.jobs.length ? <div className="history-empty panel"><Icon name="video" size={26} /><h2>No creations yet</h2><p>Your generated videos will appear here.</p><Link className="button-link primary" href="/">Create a video</Link></div> : <>
      <div className="history-toolbar">
        <label className="history-select"><input type="checkbox" checked={selectable.length > 0 && selectable.every(job => selected.has(job.id))} onChange={event => setSelected(event.target.checked ? new Set(selectable.map(job => job.id)) : new Set())} /><span>Select all</span></label>
        {selected.size > 0 && <span>{selected.size} selected</span>}
        {selected.size > 0 && <div className="history-bulk-actions">
          <button disabled={Boolean(busy) || !downloadable.length} onClick={() => downloadJobs(downloadable)}><Icon name="download" size={15} /> Download ({downloadable.length})</button>
          <button className="danger-button" disabled={Boolean(busy) || !deletable.length} onClick={() => requestDelete(deletable)}>Delete ({deletable.length})</button>
        </div>}
      </div>
      <div className="history-list">{dashboard.jobs.map(job => {
        const canSelect = selectable.some(item => item.id === job.id);
        return <article key={job.id} className={`history-item${selected.has(job.id) ? " selected-history-item" : ""}${playing === job.id ? " is-playing" : ""}`}>
          <input className="history-checkbox" type="checkbox" aria-label={`Select ${job.resolution} creation from ${new Date(job.created_at).toLocaleString()}`} checked={selected.has(job.id)} disabled={!canSelect || Boolean(busy)} onChange={() => toggle(job.id)} />
          {job.status === "completed" && !job.revoked_at && !job.media_deleted_at ? <HistoryPreview token={token} jobId={job.id} open={playing === job.id} onOpen={() => setPlaying(job.id)} /> : <div className="history-preview"><div className={`thumb-placeholder ${job.status}`}><Icon name={job.status === "failed" ? "warning" : "sparkle"} size={20} /><span>{job.media_deleted_at ? "Files deleted" : job.revoked_at ? "Access removed" : statusLabels[job.status] || job.status}</span></div></div>}
          <div className="history-details"><div><span className={`status-pill ${job.status}`}>{job.media_deleted_at ? "Files deleted" : job.revoked_at ? "Access removed" : statusLabels[job.status] || job.status}</span>{job.is_public && !job.revoked_at && !job.media_deleted_at && <span className="status-pill completed">Public</span>}<h2>{job.resolution} character swap</h2><p>{new Date(job.created_at).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })} · {job.duration_seconds} s{job.start_seconds ? ` from ${Math.floor(job.start_seconds / 60)}:${String(job.start_seconds % 60).padStart(2, "0")}` : ""}</p>{(job.role || job.people_count > 0) && <p className="history-description" title={job.role}>{job.people_count > 0 && <span>{job.people_count} {job.people_count === 1 ? "person" : "people"} picked{job.role ? " · " : ""}</span>}{job.role}</p>}{job.status === "completed" && generationDuration(job) && <small>Generated in {generationDuration(job)}</small>}{job.status === "pending" && job.queue_position && <small>Queue position {job.queue_position}</small>}{job.status === "in_progress" && job.started_at && <small>Generating · started {new Date(job.started_at).toLocaleTimeString()}</small>}</div><button className="text-button reference-button" title={job.id} onClick={() => void onPerform("Copying reference...", async () => { await navigator.clipboard.writeText(job.id); onToast({ text: "Reference copied.", tone: "success" }); })}><Icon name="copy" size={14} /> {job.id.slice(0, 8)}</button></div>
          <div className="history-actions">{!job.media_deleted_at && <Link className="button-link reuse-link" href={`/studio?reuse=${job.id}`} title="Load this video, image and settings into the form"><Icon name="redo" size={15} /> Use again</Link>}{job.status === "completed" && !job.revoked_at && !job.media_deleted_at && <VisibilityAction job={job} token={token} busy={busy} onRefresh={onRefresh} onPerform={onPerform} onToast={onToast} />}{job.moderation_reason && <AppealAction job={job} token={token} busy={busy} onRefresh={onRefresh} onPerform={onPerform} />}{job.status === "completed" && !job.revoked_at && !job.media_deleted_at && <button disabled={Boolean(busy)} onClick={() => downloadJobs([job])}><Icon name="download" size={15} /> Download</button>}{canDeleteVideo(job) && <button className="danger-button" disabled={Boolean(busy)} onClick={() => requestDelete([job])}>Delete files</button>}</div>
        </article>;
      })}</div>
    </>}
  </section>;
}

function ToastHost({ toast, onClose }: { toast: Toast | null; onClose: () => void }) {
  const [acting, setActing] = useState(false);
  useEffect(() => {
    if (!toast || toast.actionLabel) return;
    const timer = window.setTimeout(onClose, 4200);
    return () => window.clearTimeout(timer);
  }, [toast, onClose]);
  if (!toast) return null;
  return <div className={`toast ${toast.tone || "success"}`} role={toast.tone === "error" ? "alert" : "status"}>
    <Icon name={toast.tone === "error" ? "warning" : toast.tone === "warning" ? "info" : "check"} size={17} />
    <span>{toast.text}</span>
    {toast.actionLabel && <div className="toast-actions"><button disabled={acting} onClick={onClose}>Cancel</button><button className="danger-button" disabled={acting} onClick={() => { setActing(true); void Promise.resolve(toast.onAction?.()).finally(() => { setActing(false); onClose(); }); }}>{acting ? "Working..." : toast.actionLabel}</button></div>}
    {!toast.actionLabel && <button className="icon-button" aria-label="Dismiss notification" onClick={onClose}><Icon name="close" size={15} /></button>}
  </div>;
}

function ResultPlayer({ token, jobId, compact = false, videoRef }: { token: string; jobId: string; compact?: boolean; videoRef?: RefObject<HTMLVideoElement | null> }) {
  const host = useRef<HTMLDivElement>(null);
  const own = useRef<HTMLVideoElement>(null);
  const video = videoRef ?? own;
  const relinked = useRef(false);
  const [near, setNear] = useState(false);
  const [source, setSource] = useState("");
  const [poster, setPoster] = useState("");
  const [shown, setShown] = useState(false);
  const [failure, setFailure] = useState("");
  const [attempt, setAttempt] = useState(0);
  // Long lists fetch a video only once it is about to scroll into view.
  useEffect(() => {
    if (!host.current || typeof IntersectionObserver === "undefined") { setNear(true); return; }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) { setNear(true); observer.disconnect(); }
    }, { rootMargin: "300px" });
    observer.observe(host.current);
    return () => observer.disconnect();
  }, []);
  useEffect(() => { relinked.current = false; }, [jobId]);
  useEffect(() => {
    if (!near) return;
    let active = true;
    setSource(""); setFailure(""); setShown(false);
    void api<{ url: string; poster: string | null }>(token, "playback", { id: jobId })
      .then(result => { if (active) { setPoster(result.poster || ""); setSource(result.url); } })
      .catch(cause => { if (active) setFailure(errorText(cause)); });
    return () => { active = false; };
  }, [near, token, jobId, attempt]);
  // Renders from before thumbnails were saved have no poster.
  useEffect(() => {
    if (source && !poster && video.current) showFirstFrame(video.current, 0, () => setShown(true));
  }, [source, poster, video]);
  // Links last five minutes: get one new link before showing an error.
  const onError = () => {
    if (relinked.current) { setSource(""); setFailure("Video could not be loaded."); return; }
    relinked.current = true;
    setAttempt(value => value + 1);
  };
  return <div ref={host} className={`result-player${compact ? " compact-player" : ""}`}>
    {source ? <video ref={video} controls={!compact} muted={compact} playsInline src={source} poster={poster || undefined}
      preload={compact && poster ? "none" : "metadata"} autoPlay={!compact && attempt > 0} className={compact && !poster && !shown ? "is-blank" : undefined}
      onLoadedData={() => { relinked.current = false; }} onError={onError} />
      : <div className="result-player-status">{failure || <><Skeleton className="skeleton-fill" /><span className="sr-only">Loading video</span></>}</div>}
    {source && compact && !poster && !shown && <span className="blank-mark"><Icon name="play" size={18} /></span>}
    {failure && !compact && <button type="button" className="text-button" onClick={() => { relinked.current = false; setAttempt(value => value + 1); }}>Reload video</button>}
  </div>;
}

/** A small still that opens into the full player when tapped. */
function HistoryPreview({ token, jobId, open, onOpen }: { token: string; jobId: string; open: boolean; onOpen: () => void }) {
  const video = useRef<HTMLVideoElement>(null);
  return <div className="history-preview">
    <ResultPlayer token={token} jobId={jobId} compact={!open} videoRef={video} />
    {!open && <button type="button" className="history-play" aria-label="Play video" onClick={() => {
      onOpen();
      // Within the tap, so Safari allows sound.
      if (video.current) { video.current.dataset.opened = "true"; video.current.muted = false; void video.current.play().catch(() => {}); }
    }}><Icon name="play" size={18} /></button>}
  </div>;
}

function AuthDialog({ mode, busy, configured, ready, error, onSubmit, onSwitch, onClose }: { mode: AuthMode; busy: string; configured: boolean; ready: boolean; error: string; onSwitch: (mode: AuthMode) => void; onSubmit: (event: FormEvent<HTMLFormElement>) => void; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null); const signingUp = mode === "sign-up"; useEffect(() => { dialog.current?.showModal(); }, []);
  return <dialog ref={dialog} className="signin panel" aria-labelledby="signin-title" onClose={onClose}><div className="section-head"><span className="brand"><span className="brand-mark"><Icon name="brand" size={19} /></span><strong>Riborn.</strong></span><button type="button" className="icon-button" aria-label="Close account dialog" onClick={() => dialog.current?.close()}><Icon name="close" /></button></div><span className="eyebrow">RIBORN ACCOUNT</span><h2 id="signin-title">{signingUp ? "Create your account" : "Welcome back"}</h2><p className="muted">{signingUp ? "Start creating with your email and password." : "Sign in to continue to your studio."}</p>{!configured ? <p className="notice">Accounts are unavailable until the studio is connected.</p> : <form onSubmit={onSubmit}><label>Email<input name="email" type="email" autoComplete="email" required autoFocus /></label><label>Password<input key={mode} name="password" type="password" autoComplete={signingUp ? "new-password" : "current-password"} minLength={signingUp ? 6 : undefined} required /></label><button className="primary" disabled={Boolean(busy || !ready)}>{busy || (signingUp ? "Create account" : "Sign in")}</button>{error && <p className="error" role="alert">{error}</p>}<button type="button" className="text-button" disabled={Boolean(busy)} onClick={() => onSwitch(signingUp ? "sign-in" : "sign-up")}>{signingUp ? "Already have an account? Sign in" : "New to Riborn? Create an account"}</button></form>}</dialog>;
}

function canDeleteVideo(job: Job) {
  return !job.media_deleted_at && (job.status === "completed" || job.status === "failed"
    || (job.status === "output_review" && Boolean(job.moderation_reason)));
}

function moderationMessage(reason: Job["moderation_reason"]) {
  return reason === "nsfw"
    ? "The visual scan flagged possible explicit nudity. You can ask for a manual review."
    : "The automatic scan could not verify this video. You can ask for a manual review.";
}

function AppealAction({ job, token, busy, onRefresh, onPerform }: {
  job: Job;
  token: string;
  busy: string;
  onRefresh: () => Promise<void>;
  onPerform: (label: string, task: () => Promise<void>) => Promise<void>;
}) {
  if (job.appeal_decision === "denied") return <p>Appeal denied. Reserved credits were returned.</p>;
  if (job.appeal_decision === "approved") return <p>Appeal approved.</p>;
  if (job.status !== "output_review") return null;
  if (job.appealed_at) return <p role="status">Appeal submitted. The video stays private until reviewed.</p>;
  return <details className="appeal-form">
    <summary>Appeal moderation hold</summary>
    <p>{moderationMessage(job.moderation_reason)}</p>
    <form onSubmit={event => {
      event.preventDefault();
      const reason = String(new FormData(event.currentTarget).get("reason") || "").trim();
      void onPerform("Submitting appeal...", async () => {
        await api(token, "appeal", { id: job.id, reason });
        await onRefresh();
      });
    }}>
      <label>Why should we review this video?<textarea name="reason" rows={3} required maxLength={1000} disabled={Boolean(busy)} /></label>
      <button className="primary" disabled={Boolean(busy)}>Submit appeal</button>
    </form>
  </details>;
}

/** Private by default; the owner confirms before anyone else can watch. */
function VisibilityAction({ job, token, busy, onRefresh, onPerform, onToast }: {
  job: Job;
  token: string;
  busy: string;
  onRefresh: () => Promise<void>;
  onPerform: (label: string, task: () => Promise<void>) => Promise<void>;
  onToast: (toast: Toast) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  if (job.moderation_reason && job.appeal_decision !== "approved") return <small>Flagged by the visual scan, so it stays private.</small>;
  const change = (isPublic: boolean) => void onPerform(isPublic ? "Making public..." : "Making private...", async () => {
    await api(token, "visibility", { id: job.id, public: isPublic, ...(isPublic ? { confirm: true } : {}) });
    await onRefresh();
    onToast({ text: isPublic ? "Public now. Anyone can watch it on Explore." : "Private again. Open links stop working within 5 minutes.", tone: "success" });
  });
  if (job.is_public) return <>
    <button type="button" disabled={Boolean(busy)} onClick={() => void onPerform("Copying link...", async () => { await navigator.clipboard.writeText(`${window.location.origin}/explore?v=${job.id}`); onToast({ text: "Link copied.", tone: "success" }); })}><Icon name="copy" size={15} /> Copy link</button>
    <button type="button" disabled={Boolean(busy)} onClick={() => change(false)}>Make private</button>
  </>;
  return <>
    <button type="button" disabled={Boolean(busy)} onClick={() => dialog.current?.showModal()}>Make public</button>
    <dialog ref={dialog} className="signin panel" aria-labelledby={`publish-${job.id}`}>
      <h2 id={`publish-${job.id}`}>Make this video public?</h2>
      <p>Anyone can watch it on the Explore page or with its link, even without an account. Your source video, picture and description stay private.</p>
      <form method="dialog" onSubmit={() => change(true)}>
        <label className="check consent"><input type="checkbox" required /><span>I have the rights to share this video, and every identifiable person in it is an adult who agreed to it being public.</span></label>
        <div className="actions"><button type="button" onClick={() => dialog.current?.close()}>Cancel</button><button className="primary">Make public</button></div>
      </form>
    </dialog>
  </>;
}

type PendingAppeal = { id: string; moderation_reason: Job["moderation_reason"]; appeal_text: string };

function AppealQueue({ token }: { token: string }) {
  const [appeals, setAppeals] = useState<PendingAppeal[] | null>(null);
  const [preview, setPreview] = useState<{ id: string; video: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const reload = useCallback(async () => {
    const data = await api<{ appeals: PendingAppeal[] }>(token, "appeals");
    setAppeals(data.appeals);
  }, [token]);
  useEffect(() => { void reload().catch(cause => setError(errorText(cause))); }, [reload]);
  async function act(task: () => Promise<void>) {
    setBusy(true);
    setError("");
    try { await task(); } catch (cause) { setError(errorText(cause)); } finally { setBusy(false); }
  }
  function decide(id: string, action: "approve" | "deny") {
    if (!window.confirm(action === "approve" ? "Release this video to its owner?" : "Deny this appeal and refund the reserved credits?")) return;
    void act(async () => {
      await api(token, "appeals", { id, action });
      setPreview(null);
      await reload();
    });
  }
  return <section className="panel appeal-queue" aria-labelledby="appeal-queue-title">
    <div className="section-head"><h2 id="appeal-queue-title">Video appeals</h2><button disabled={busy} onClick={() => void act(reload)}>Refresh appeals</button></div>
    {error && <p className="error" role="alert">{error}</p>}
    {appeals && !appeals.length && <p className="muted">No appeals awaiting review.</p>}
    <ul className="reports">{appeals?.map(appeal => <li key={appeal.id}>
      <strong>{appeal.moderation_reason === "nsfw" ? "Possible explicit nudity" : "Scan unavailable"}</strong>
      <p className="appeal-note">{appeal.appeal_text}</p>
      <small className="reference">{appeal.id}</small>
      <div className="actions">
        <button disabled={busy} onClick={() => void act(async () => {
          setPreview(null);
          const { video } = await api<{ video: string }>(token, "appeals", { id: appeal.id, action: "preview" });
          setPreview({ id: appeal.id, video });
        })}>Inspect video</button>
        <button disabled={busy || preview?.id !== appeal.id} onClick={() => decide(appeal.id, "approve")}>Approve appeal</button>
        <button className="danger-button" disabled={busy || preview?.id !== appeal.id} onClick={() => decide(appeal.id, "deny")}>Deny appeal</button>
      </div>
      {preview?.id === appeal.id && <div className="preview"><video controls playsInline src={preview.video} /></div>}
    </li>)}</ul>
  </section>;
}

function ReviewConsole({ token, onToast }: { token: string; onToast: (toast: Toast) => void }) {
  const [queue, setQueue] = useState<Review | null>(null); const [preview, setPreview] = useState<{ video: string } | null>(null); const [busy, setBusy] = useState(false); const [error, setError] = useState(""); const reload = useCallback(async () => setQueue(await api<Review>(token, "review")), [token]);
  useEffect(() => { void reload().catch(cause => setError(errorText(cause))); }, [reload]);
  async function act(task: () => Promise<void>) { setBusy(true); setError(""); try { await task(); } catch (cause) { setError(errorText(cause)); } finally { setBusy(false); } }
  return <section className="panel review-console"><div className="section-head"><div><span className="eyebrow">ADMIN</span><h2>Abuse reports</h2></div><button disabled={busy} onClick={() => void act(reload)}>Refresh</button></div>{error && <p className="error" role="alert">{error}</p>}{!queue?.reports.length && <p className="empty">No open reports.</p>}<ul className="reports">{queue?.reports.map(report => <li key={report.id}><strong>{report.email}</strong><p>{report.description}</p>{report.job_reference && <small className="reference">{report.job_reference}</small>}<div className="actions">{report.job_reference && report.status === "completed" && <><button disabled={busy} onClick={() => void act(async () => setPreview(await api<{ video: string }>(token, "review", { id: report.job_reference, action: "preview" })))}>Inspect</button>{!report.revoked_at && <button disabled={busy} onClick={() => void act(async () => { await api(token, "review", { id: report.job_reference, action: "revoke" }); setPreview(null); await reload(); onToast({ text: "Download access revoked.", tone: "success" }); })}>Revoke download</button>}</>}{report.owner_id && <button disabled={busy} onClick={() => onToast({ text: "Suspend this account and decline its queued jobs?", tone: "warning", actionLabel: "Suspend", onAction: () => act(async () => { await api(token, "suspend", { id: report.owner_id }); await reload(); onToast({ text: "Account suspended.", tone: "success" }); }) })}>Suspend account</button>}<button disabled={busy} onClick={() => void act(async () => { await api(token, "resolve-report", { id: report.id }); await reload(); onToast({ text: "Report marked resolved.", tone: "success" }); })}>Mark resolved</button></div></li>)}</ul>{preview && <div className="preview"><video controls src={preview.video} /></div>}</section>;
}
