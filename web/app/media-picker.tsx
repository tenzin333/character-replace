"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import { MAX_OUTPUT_DURATION_SECONDS, MAX_SOURCE_DURATION_SECONDS, MIN_VIDEO_DURATION_SECONDS, movePart } from "../lib/job-limits";
import { showFirstFrame } from "../lib/first-frame";
import { Icon } from "./icons";

const formats = {
  video: { label: "Source video", accept: ".mp4,.mov", extensions: ["mp4", "mov"], limit: 25, hint: "MP4 or MOV · up to 5 min and 25 MB" },
  image: { label: "Reference image", accept: ".jpg,.jpeg,.png,.webp", extensions: ["jpg", "jpeg", "png", "webp"], limit: 8, hint: "JPG, PNG or WebP · up to 8 MB" },
};

function timecode(value: number) {
  return Math.floor(value / 60) + ":" + String(value % 60).padStart(2, "0");
}

export function videoDuration(file: File) {
  return new Promise<number>((resolve, reject) => {
    const source = URL.createObjectURL(file);
    const media = document.createElement("video");
    const finish = () => {
      media.removeAttribute("src");
      media.load();
      URL.revokeObjectURL(source);
    };
    media.preload = "metadata";
    media.onloadedmetadata = () => {
      const duration = media.duration;
      finish();
      if (Number.isFinite(duration) && duration > 0) resolve(duration);
      else reject(new Error("Invalid video duration."));
    };
    media.onerror = () => {
      finish();
      reject(new Error("Video metadata could not be loaded."));
    };
    media.src = source;
  });
}

export function MediaPicker({ kind, file, onChange, disabled, sourceDuration, part, onPartChange }: {
  kind: keyof typeof formats;
  file: File | null;
  onChange: (file: File | null, durationSeconds?: number) => void;
  disabled: boolean;
  sourceDuration?: number;
  /** The part of the video to render: from A (start) for duration seconds. */
  part?: { start: number; duration: number };
  onPartChange?: (part: { start: number; duration: number }) => void;
}) {
  const props = formats[kind];
  const input = useRef<HTMLInputElement>(null);
  const videoPreview = useRef<HTMLVideoElement>(null);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState("");
  const [previewFailed, setPreviewFailed] = useState(false);
  const [validating, setValidating] = useState(false);

  useEffect(() => {
    if (!file) return;
    const objectUrl = URL.createObjectURL(file);
    setPreview(objectUrl);
    setPreviewFailed(false);
    return () => URL.revokeObjectURL(objectUrl);
  }, [file]);

  async function choose(candidate?: File) {
    if (!candidate || disabled || validating) return;
    const extension = candidate.name.split(".").pop()?.toLowerCase();
    if (!extension || !props.extensions.includes(extension)) {
      setError(`Choose a supported file. ${props.hint}.`);
      return;
    }
    if (!candidate.size || candidate.size > props.limit * 1024 ** 2) {
      setError(`Choose a non-empty file up to ${props.limit} MB.`);
      return;
    }
    if (kind !== "video") {
      setError("");
      onChange(candidate);
      return;
    }

    setValidating(true);
    setError("");
    try {
      const duration = await videoDuration(candidate);
      if (duration > MAX_SOURCE_DURATION_SECONDS) {
        setError("Choose a source video that is 5 minutes or shorter.");
      } else if (duration < 3) {
        setError("Choose a source video that is at least 3 seconds long.");
      } else {
        onChange(candidate, duration);
      }
    } catch {
      setError("We could not read this video's duration. Try another MP4 or MOV file.");
    } finally {
      setValidating(false);
    }
  }

  const total = sourceDuration
    ? Math.max(MIN_VIDEO_DURATION_SECONDS, Math.min(MAX_SOURCE_DURATION_SECONDS, Math.floor(sourceDuration)))
    : MAX_SOURCE_DURATION_SECONDS;
  function movePoint(handle: "start" | "end", value: number) {
    if (!part) return;
    const next = movePart(handle, value, part.start, part.duration, total);
    onPartChange?.(next);
    // Show the frame at the handle that moved.
    const at = handle === "start" ? next.start : next.start + next.duration;
    if (videoPreview.current) videoPreview.current.currentTime = Math.min(at, videoPreview.current.duration || at);
  }

  return <div className={`media-field${file ? " is-filled" : ""}`} role="group" aria-labelledby={`${kind}-label`} aria-busy={validating}>
    <div className="media-label"><h3 id={`${kind}-label`}>{props.label}</h3>{file && <span className="selected"><Icon name="check" size={14} /> Selected</span>}</div>
    <input className="sr-only" tabIndex={-1} aria-label={`Choose ${props.label.toLowerCase()}`} type="file" accept={props.accept}
      ref={input} disabled={disabled || validating} onChange={event => {
        void choose(event.currentTarget.files?.[0]);
        event.currentTarget.value = "";
      }} />
    <div className={`dropzone${dragging ? " is-dragging" : ""}${file ? " has-media" : ""}`}
      onDragOver={event => { event.preventDefault(); if (!disabled && !validating) setDragging(true); }}
      onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false); }}
      onDrop={event => { event.preventDefault(); setDragging(false); void choose(event.dataTransfer.files[0]); }}>
      {file ? <>
        <div className="media-preview">
          {preview && !previewFailed && (kind === "video"
            ? <video ref={videoPreview} src={preview} controls playsInline preload="metadata" aria-label="Source video preview"
              onLoadedMetadata={event => showFirstFrame(event.currentTarget, part?.start)} onError={() => setPreviewFailed(true)} />
            : <img src={preview} alt="Selected reference preview" onError={() => setPreviewFailed(true)} />)}
          {previewFailed && <div className="preview-note"><Icon name={kind} size={24} /><span>Preview unavailable in this browser</span></div>}
        </div>
        {kind === "video" && sourceDuration && part && onPartChange && <div className="clip-trimmer">
          <div className="trim-header"><span>Part to use · {timecode(part.start)} – {timecode(part.start + part.duration)}</span><strong>{part.duration} sec</strong></div>
          <div className="trim-track range-pair" style={{
            "--start-percent": `${part.start / total * 100}%`, "--end-percent": `${(part.start + part.duration) / total * 100}%`,
          } as CSSProperties}>
            <input type="range" min="0" max={total} step="1" value={part.start}
              disabled={disabled} aria-label="Start of the part (point A), in seconds"
              onChange={event => movePoint("start", Number(event.currentTarget.value))} />
            <input type="range" min="0" max={total} step="1" value={part.start + part.duration}
              disabled={disabled} aria-label="End of the part (point B), in seconds"
              onChange={event => movePoint("end", Number(event.currentTarget.value))} />
          </div>
          <div className="trim-scale"><span>0:00</span><span>{timecode(total)}</span></div>
          <small>Drag A and B to choose the part to swap, up to {MAX_OUTPUT_DURATION_SECONDS} seconds. Only that part is generated.</small>
        </div>}
        <div className="file-bar">
          <div className="file-info"><strong title={file.name}>{file.name}</strong><small>{(file.size / 1024 ** 2).toFixed(1)} MB</small></div>
          <button type="button" className="text-button" disabled={disabled} onClick={() => input.current?.click()}>Replace</button>
          <button type="button" className="icon-button" disabled={disabled} aria-label={`Remove ${props.label.toLowerCase()}`}
            onClick={() => { onChange(null); setPreview(""); setError(""); }}><Icon name="close" size={17} /></button>
        </div>
      </> : <button type="button" className="drop-action" disabled={disabled || validating} onClick={() => input.current?.click()}>
        <span className="media-symbol"><Icon name={kind} size={24} /></span>
        <strong>{validating ? "Checking video..." : `Choose ${kind === "video" ? "video" : "image"}`}</strong>
        <span>{validating ? "Reading duration" : "or drop it here"}</span>
        <small>{props.hint}</small>
      </button>}
    </div>
    {error && <p className="field-error" role="alert">{error}</p>}
  </div>;
}
