"use client";

import { useEffect, useRef, useState } from "react";
import { Icon } from "./icons";

/** A real swap: the source video left of the handle, the result right of it, both at the same moment. */
export function HeroCompare() {
  const [split, setSplit] = useState(50);
  const [playing, setPlaying] = useState(false);
  const [visible, setVisible] = useState(true);
  const stage = useRef<HTMLDivElement>(null);
  const source = useRef<HTMLVideoElement>(null);
  const result = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    setPlaying(!window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting));
    if (stage.current) observer.observe(stage.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const videos = [source.current, result.current];
    if (!(playing && visible)) { videos.forEach(video => video?.pause()); return; }
    videos.forEach(video => void video?.play().catch(() => { /* The browser refused autoplay; the posters stay. */ }));
    // Two videos drift apart, and one may start later: pull the source back to the result.
    const timer = window.setInterval(() => {
      const from = result.current, to = source.current;
      if (!from || !to || from.seeking || to.seeking || from.readyState < 2 || to.readyState < 2) return;
      const gap = Math.abs(from.currentTime - to.currentTime);
      if (gap > .06 && gap < from.duration - .3) to.currentTime = from.currentTime;
    }, 250);
    return () => window.clearInterval(timer);
  }, [playing, visible]);

  return <figure className="landing-demo">
    <div className="hero-compare" ref={stage}>
      <video ref={result} src="/showcase/statue.mp4" poster="/showcase/statue.webp" width={960} height={536}
        muted loop playsInline preload="auto" aria-label="AI-generated video of a stone statue shadow boxing in a park" />
      <video ref={source} src="/showcase/park-boxing-original.mp4" poster="/showcase/park-boxing-original.webp" width={960} height={536}
        muted loop playsInline preload="auto" aria-label="Original video of a man shadow boxing in a park"
        style={{ clipPath: `inset(0 ${100 - split}% 0 0)` }} />
      <span className="hero-compare-line" style={{ left: `${split}%` }} aria-hidden="true"><span><Icon name="compare" size={21} /></span></span>
      <input type="range" min="0" max="100" value={split} aria-label="Drag to compare the original with the swap"
        aria-valuetext={`${split}% original`} onChange={event => setSplit(Number(event.currentTarget.value))} />
      <span className="showcase-tag" style={{ opacity: split > 22 ? 1 : 0 }}>Original</span>
      <span className="showcase-tag hero-compare-after" style={{ opacity: split < 74 ? 1 : 0 }}>AI-generated</span>
      <button type="button" className="showcase-play" onClick={() => setPlaying(value => !value)} aria-label={playing ? "Pause video" : "Play video"}>
        {playing ? <span className="showcase-pause" aria-hidden="true" /> : <Icon name="play" size={18} />}
      </button>
    </div>
    <figcaption><Icon name="compare" size={15} /> Made with Riborn. Drag to compare.</figcaption>
  </figure>;
}
