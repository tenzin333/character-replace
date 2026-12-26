"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Icon } from "./icons";

type Clip = { id: string; title: string; copy: string; original: string };

const clips: Clip[] = [
  { id: "cat", title: "Ginger cat", copy: "A pet photo takes over a garage dance.", original: "garage-original" },
  { id: "statue", title: "Stone statue", copy: "Ancient marble works on its jab in the park.", original: "park-boxing-original" },
  { id: "ninja", title: "Anime ninja", copy: "A flat drawing keeps up with a breakdancer.", original: "breakdance-original" },
  { id: "astronaut", title: "Cartoon astronaut", copy: "One small step, then a run to the hoop.", original: "basketball-original" },
];

const file = (name: string, type: "mp4" | "webp") => `/showcase/${name}.${type}`;

/** Finished swaps with a before/after switch. Plays only while on screen, and never by itself under reduced motion. */
export function Showcase() {
  const [clip, setClip] = useState(clips[0]);
  const [before, setBefore] = useState(false);
  const [visible, setVisible] = useState(false);
  const [playing, setPlaying] = useState(false);
  const stage = useRef<HTMLDivElement>(null);
  const result = useRef<HTMLVideoElement>(null);
  const original = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    setPlaying(!window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting), { threshold: .25 });
    if (stage.current) observer.observe(stage.current);
    return () => observer.disconnect();
  }, []);

  // Only the video being shown plays; the switch hands the moment over so the move carries on.
  useEffect(() => {
    const shown = before ? original.current : result.current;
    const hidden = before ? result.current : original.current;
    hidden?.pause();
    if (!shown) return;
    if (visible && playing) shown.play().catch(() => { /* The browser refused autoplay; the poster stays. */ });
    else shown.pause();
  }, [clip, before, visible, playing]);

  function show(next: boolean) {
    if (next === before) return;
    const from = next ? result.current : original.current;
    const to = next ? original.current : result.current;
    if (from && to) to.currentTime = from.currentTime;
    setBefore(next);
  }

  return <section className="landing-showcase landing-wrap" id="showcase" aria-labelledby="showcase-title">
    <p className="landing-kicker"><span /> Made with Riborn</p>
    <h2 id="showcase-title">Same moves.<br />Different star.</h2>
    <div className="showcase-layout">
      <figure className="showcase-player">
        <div className="showcase-stage" ref={stage}>
          <video key={clip.id} ref={result} className={before ? "is-hidden" : ""} src={file(clip.id, "mp4")} poster={file(clip.id, "webp")}
            width={960} height={536} muted loop playsInline preload="none" aria-hidden={before} aria-label={`${clip.title}, AI-generated video`} />
          <video key={`${clip.id}-original`} ref={original} className={before ? "" : "is-hidden"} src={file(clip.original, "mp4")} poster={file(clip.original, "webp")}
            width={960} height={540} muted loop playsInline preload={visible ? "auto" : "none"} aria-hidden={!before} aria-label="Original video of the dancer" />
          <span className="showcase-tag">{before ? "Original video" : "AI-generated"}</span>
          <button type="button" className="showcase-play" onClick={() => setPlaying(value => !value)} aria-label={playing ? "Pause video" : "Play video"}>
            {playing ? <span className="showcase-pause" aria-hidden="true" /> : <Icon name="play" size={18} />}
          </button>
        </div>
        <figcaption>
          <div><strong>{clip.title}</strong><span>{clip.copy}</span></div>
          <div className="showcase-switch" role="group" aria-label="Compare with the original">
            <button type="button" aria-pressed={before} onClick={() => show(true)}>Before</button>
            <button type="button" aria-pressed={!before} onClick={() => show(false)}>After</button>
          </div>
        </figcaption>
      </figure>
      <div className="showcase-side">
        <ul className="showcase-list" aria-label="Example swaps">
          {clips.map(item => <li key={item.id}>
            <button type="button" aria-pressed={item.id === clip.id} onClick={() => { setClip(item); setBefore(false); }}>
              <img src={file(item.id, "webp")} width={960} height={536} alt="" loading="lazy" />
              <span>{item.title}</span>
            </button>
          </li>)}
        </ul>
        <Link className="landing-button" href="/studio">Make your own<Icon name="arrow" size={17} /></Link>
      </div>
    </div>
  </section>;
}
