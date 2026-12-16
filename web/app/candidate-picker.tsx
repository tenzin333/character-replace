"use client";

import { useState } from "react";

export type Candidate = {
  appearanceId: number;
  startSeconds: number;
  endSeconds: number;
  /** The analysis matched this appearance to the description; it starts selected. */
  suggested: boolean;
  thumbnailUrl: string;
};

type Props = {
  analysisId: string;
  candidates: readonly Candidate[];
  onConfirm: (analysisId: string, appearanceIds: number[]) => Promise<void>;
  onImageError?: () => void;
};

export function CandidatePicker(props: Props) {
  return <Selection key={props.analysisId} {...props} />;
}

function timecode(value: number) {
  const seconds = Math.floor(value);
  return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
}

function Selection({ analysisId, candidates, onConfirm, onImageError }: Props) {
  const [selected, setSelected] = useState<number[]>(
    () => candidates.filter(candidate => candidate.suggested).map(candidate => candidate.appearanceId),
  );
  const [previewId, setPreviewId] = useState<number>();
  const [phase, setPhase] = useState<"selecting" | "sending" | "confirmed">("selecting");
  const [error, setError] = useState("");
  const ordered = [...candidates].sort((left, right) => left.startSeconds - right.startSeconds || left.appearanceId - right.appearanceId);
  const preview = candidates.find(candidate => candidate.appearanceId === previewId);
  const locked = phase !== "selecting";

  function toggle(id: number) {
    setError("");
    setPreviewId(id);
    setSelected(previous => previous.includes(id)
      ? previous.filter(value => value !== id) : [...previous, id]);
  }

  async function confirm() {
    if (locked || !selected.length) return;
    setPhase("sending");
    setError("");
    try {
      await onConfirm(analysisId, selected);
      setPhase("confirmed");
    } catch (cause) {
      setPhase("selecting");
      setError(cause instanceof Error ? cause.message : "Could not confirm your selection. Try again.");
    }
  }

  return <section className="candidate-picker" aria-label="Target selection">
    <h2>Who should be replaced?</h2>
    {candidates.length ? <>
      <p>Select every appearance of the person to replace, then confirm once. Unselected people stay as they are.</p>
      <div className="candidate-grid">
        {ordered.map(({ appearanceId, startSeconds, endSeconds, suggested, thumbnailUrl }, index) =>
          <label key={appearanceId} onMouseEnter={() => setPreviewId(appearanceId)}>
            <img src={thumbnailUrl} alt={`Person ${index + 1}, on screen from ${timecode(startSeconds)} to ${timecode(endSeconds)}`} loading="lazy" onError={onImageError} />
            <span><input type="checkbox" checked={selected.includes(appearanceId)}
              disabled={locked} onChange={() => toggle(appearanceId)} onFocus={() => setPreviewId(appearanceId)} />
              {timecode(startSeconds)}–{timecode(endSeconds)}{suggested && <small className="candidate-match">Matches description</small>}</span>
          </label>)}
      </div>
      {preview && <img className="candidate-preview" src={preview.thumbnailUrl} alt="Larger preview of the last inspected person" />}
      {error && <p className="error" role="alert">{error}</p>}
      <button type="button" className="primary" disabled={locked || !selected.length} onClick={confirm}>
        {phase === "confirmed" ? "Selection confirmed" : phase === "sending" ? "Confirming…"
          : selected.length ? `Replace ${selected.length} selected ${selected.length === 1 ? "appearance" : "appearances"}` : "Select someone to replace"}
      </button>
    </> : <p role="status">No selectable people were found in this section.</p>}
  </section>;
}
