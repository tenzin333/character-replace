"use client";

import { useEffect, useRef, useState, type PointerEvent } from "react";
import {
  addMark, dragBox, frameTime, MAX_MARKS, marksAt, marksToTargets, screenBox, type Mark,
} from "../lib/box-marks";
import type { Box } from "../lib/people-groups";
import { showFirstFrame } from "../lib/first-frame";
import type { PeopleSelection } from "./candidate-picker";

type Props = {
  video: File | null;
  /** The part of the video that will be rendered; marks are timed from its start, as the worker's frames are. */
  startSeconds: number;
  durationSeconds: number;
  disabled: boolean;
  onChange: (selection: PeopleSelection | null) => void;
  /** Marks from an earlier job on this same video file, shown again once; ask: moments where that job lost the person. */
  restore?: { video: File; marks: Mark[]; ask?: number[] } | null;
};

type Drag = { start: { x: number; y: number }; end: { x: number; y: number } };

function seconds(value: number) {
  return value.toFixed(1) + " s";
}

/** Draw a box around the person to replace on a paused frame; optionally mark them again at other moments. */
export function BoxPicker({ video, startSeconds, durationSeconds, disabled, onChange, restore }: Props) {
  const player = useRef<HTMLVideoElement>(null);
  const layer = useRef<HTMLDivElement>(null);
  const [source, setSource] = useState("");
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [element, setElement] = useState({ width: 0, height: 0 });
  // Seconds from the part's start.
  const [time, setTime] = useState(0);
  const [marks, setMarks] = useState<Mark[]>([]);
  const [ask, setAsk] = useState<number[]>([]);
  const [renderAnyway, setRenderAnyway] = useState(false);
  const [drag, setDrag] = useState<Drag | null>(null);
  const pending = useRef<Props["restore"]>(null);
  useEffect(() => { pending.current = restore ?? null; }, [restore]);

  useEffect(() => {
    if (!video) { setSource(""); return; }
    const url = URL.createObjectURL(video);
    setSource(url);
    return () => URL.revokeObjectURL(url);
  }, [video]);

  // A new video or part invalidates every mark: their times and boxes belong to the old frames.
  useEffect(() => {
    const saved = pending.current;
    let moments: number[] = [];
    if (saved && saved.video === video) {
      pending.current = null;
      setMarks(saved.marks.filter(mark => mark.t <= durationSeconds));
      moments = (saved.ask ?? []).filter(moment => moment <= durationSeconds);
    } else {
      setMarks([]);
    }
    setAsk(moments);
    setRenderAnyway(false);
    const at = moments.length ? frameTime(moments[0], durationSeconds) : 0;
    setTime(at);
    if (player.current) player.current.currentTime = startSeconds + at;
  }, [video, startSeconds, durationSeconds]);

  useEffect(() => {
    const node = layer.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) =>
      setElement({ width: entry.contentRect.width, height: entry.contentRect.height }));
    observer.observe(node);
    return () => observer.disconnect();
  }, [source]);

  const key = JSON.stringify(marks);
  useEffect(() => {
    const targets = marksToTargets(marks, durationSeconds);
    onChange(targets ? { targets, onlyPerson: false, renderAnyway } : null);
  }, [key, durationSeconds, renderAnyway]); // eslint-disable-line react-hooks/exhaustive-deps

  function seek(value: number) {
    const at = frameTime(value, durationSeconds);
    setTime(at);
    if (player.current) {
      player.current.pause();
      player.current.currentTime = startSeconds + at;
    }
  }

  function point(event: PointerEvent<HTMLDivElement>) {
    const area = event.currentTarget.getBoundingClientRect();
    return { x: event.clientX - area.left, y: event.clientY - area.top };
  }

  function finish() {
    if (!drag) return;
    const box = dragBox(drag.start, drag.end, element, size);
    setDrag(null);
    if (box) setMarks(current => addMark(current, { t: time, box }));
  }

  if (!video) return <p className="people-status">Add a source video to mark the person in it.</p>;
  const visible = marksAt(marks, time);
  const draft = drag && dragBox(drag.start, drag.end, element, size);
  const draw = (box: Box) => screenBox(box, element, size);
  const full = marks.length >= MAX_MARKS && !visible.length;

  return <div className="box-picker">
    {ask.length > 0 && <div className="notice box-ask" role="status">
      <p>We lost them here. If you can see them, drag a box around them. A box where they come back into view works best.</p>
      <div className="box-list">{ask.map(moment => <button key={moment} type="button" className="text-button" disabled={disabled}
        onClick={() => seek(moment)}>Go to {seconds(moment)}{marks.some(mark => Math.abs(mark.t - moment) < 1) ? " (marked)" : ""}</button>)}</div>
      <label className="check"><input type="checkbox" checked={renderAnyway} disabled={disabled}
        onChange={event => setRenderAnyway(event.currentTarget.checked)} /><span>They aren&apos;t there. Generate without asking again.</span></label>
    </div>}
    <div className="box-stage">
      <video ref={player} src={source || undefined} muted playsInline preload="auto" aria-label="Source video frame to mark"
        onLoadedMetadata={event => {
          const media = event.currentTarget;
          setSize({ width: media.videoWidth, height: media.videoHeight });
          showFirstFrame(media, startSeconds + time);
        }}
        onTimeUpdate={event => {
          const at = event.currentTarget.currentTime - startSeconds;
          if (!event.currentTarget.paused) {
            if (at >= durationSeconds) { event.currentTarget.pause(); seek(durationSeconds); return; }
            setTime(Math.max(0, at));
          }
        }} />
      <div ref={layer} className={`box-layer${disabled || full ? " is-locked" : ""}`} role="application"
        aria-label="Drag a box around the person to replace"
        onPointerDown={event => {
          if (disabled || full || event.button !== 0) return;
          player.current?.pause();
          setTime(current => frameTime(current, durationSeconds));
          event.currentTarget.setPointerCapture(event.pointerId);
          const at = point(event);
          setDrag({ start: at, end: at });
        }}
        onPointerMove={event => { if (drag) setDrag({ ...drag, end: point(event) }); }}
        onPointerUp={finish}
        onPointerCancel={() => setDrag(null)}>
        {visible.map(mark => {
          const area = draw(mark.box);
          return area && <span key={mark.t} className="box-mark" style={area}><b>Replace</b></span>;
        })}
        {draft && (() => { const area = draw(draft); return area && <span className="box-mark is-draft" style={area} />; })()}
      </div>
    </div>
    <div className="box-controls">
      <button type="button" disabled={disabled} onClick={() => {
        const media = player.current;
        if (!media) return;
        if (media.paused) {
          if (time >= durationSeconds - 0.05) seek(0);
          void media.play();
        } else seek(media.currentTime - startSeconds);
      }}>Play / pause</button>
      <input type="range" min="0" max={durationSeconds} step={1 / 24} value={time} disabled={disabled}
        aria-label="Moment to mark, in seconds from the start of the part" onChange={event => seek(Number(event.currentTarget.value))} />
      <span className="box-time">{seconds(time)}</span>
    </div>
    <small>
      {marks.length
        ? "Optional: mark them again where someone touches or passes in front of them. Each extra box is a checkpoint; if the tracking switches person there, nothing wrong is rendered."
        : "Pause on a frame where the person is clearly visible and drag a tight box around them. They are followed through the whole part, before and after this moment."}
    </small>
    {marks.length > 0 && <ul className="box-list" aria-label="Marked moments">
      {marks.map((mark, index) => <li key={mark.t}>
        <button type="button" className="text-button" disabled={disabled} onClick={() => seek(mark.t)}>
          {index === 0 && marks.length === 1 ? "Marked" : `Mark ${index + 1}`} at {seconds(mark.t)}
        </button>
        <button type="button" className="text-button" disabled={disabled} aria-label={`Remove the mark at ${seconds(mark.t)}`}
          onClick={() => setMarks(current => current.filter(other => other !== mark))}>Remove</button>
      </li>)}
    </ul>}
    {full && <small>Up to {MAX_MARKS} marks. Remove one to mark another moment.</small>}
  </div>;
}
