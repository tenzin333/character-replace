"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Icon } from "./icons";

const formats = {
  video: { label: "Source video", accept: ".mp4,.mov", extensions: ["mp4", "mov"], limit: 25, hint: "MP4 or MOV · up to 5 min and 25 MB" },
  image: { label: "Reference image", accept: ".jpg,.jpeg,.png,.webp", extensions: ["jpg", "jpeg", "png", "webp"], limit: 8, hint: "JPG, PNG or WebP · up to 8 MB" },
};
const MAX_VIDEO_DURATION_SECONDS = 5 * 60;

function videoDuration(file: File) {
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

export function MediaPicker({ kind, file, onChange, disabled, sourceDuration, selectedDuration, onDurationChange }: {
  kind: keyof typeof formats;
  file: File | null;
  onChange: (file: File | null, durationSeconds?: number) => void;
  disabled: boolean;
  sourceDuration?: number;
  selectedDuration?: number;
  onDurationChange?: (durationSeconds: number) => void;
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
      if (duration > MAX_VIDEO_DURATION_SECONDS) {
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

  const durationLimit = sourceDuration
    ? Math.max(3, Math.min(300, Math.floor(sourceDuration)))
    : 300;
  function changeDuration(value: number) {
    const next = Math.max(3, Math.min(durationLimit, value));
    onDurationChange?.(next);
    if (videoPreview.current) videoPreview.current.currentTime = Math.min(next, videoPreview.current.duration || next);
  }

  return <div className="media-field" role="group" aria-labelledby={`${kind}-label`} aria-busy={validating}>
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
            ? <video ref={videoPreview} src={preview} controls playsInline preload="metadata" aria-label="Source video preview" onError={() => setPreviewFailed(true)} />
            : <img src={preview} alt="Selected reference preview" onError={() => setPreviewFailed(true)} />)}
          {previewFailed && <div className="preview-note"><Icon name={kind} size={24} /><span>Preview unavailable in this browser</span></div>}
        </div>
        {kind === "video" && sourceDuration && selectedDuration && onDurationChange && <div className="clip-trimmer">
          <div className="trim-header"><span>Clip length</span><strong>{selectedDuration} sec</strong></div>
          <div className="trim-track" style={{ "--selected-percent": `${selectedDuration / durationLimit * 100}%` } as CSSProperties}>
            <input type="range" min="3" max={durationLimit} step="1" value={selectedDuration}
              disabled={disabled} aria-label="Output clip duration in seconds"
              onChange={event => changeDuration(Number(event.currentTarget.value))} />
          </div>
          <div className="trim-scale"><span>0 sec</span><span>{durationLimit} sec available</span></div>
          <small>The output uses the first {selectedDuration} seconds of this preview. Long clips are generated in context-linked 15-second chunks.</small>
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
