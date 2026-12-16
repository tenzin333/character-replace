"use client";

import { useState } from "react";

export type Candidate = {
  appearanceId: number;
  timestampSeconds: number;
  thumbnailUrl: string;
};

type Props = {
  analysisId: string;
  candidates: readonly Candidate[];
  onConfirm: (analysisId: string, appearanceIds: number[]) => Promise<void>;
};

export function CandidatePicker(props: Props) {
  return <Selection key={props.analysisId} {...props} />;
}

function Selection({ analysisId, candidates, onConfirm }: Props) {
  const [selected, setSelected] = useState<number[]>([]);
  const [previewId, setPreviewId] = useState<number>();
  const [phase, setPhase] = useState<"selecting" | "sending" | "confirmed">("selecting");
  const [error, setError] = useState("");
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

  return <section className="panel candidate-picker" aria-label="Target selection">
    <h2>Who should be replaced?</h2>
    {candidates.length ? <>
      <p>Select every appearance of the same person, then confirm once.</p>
      <div className="candidate-grid">
        {candidates.map(({ appearanceId, timestampSeconds, thumbnailUrl }, index) => {
          const seconds = Math.floor(timestampSeconds);
          const time = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
          return <label key={appearanceId}>
            <img src={thumbnailUrl} alt="" loading="lazy" />
            <span><input type="checkbox" checked={selected.includes(appearanceId)}
              disabled={locked} onChange={() => toggle(appearanceId)} />
              Appearance {index + 1} · {time}</span>
          </label>;
        })}
      </div>
      {preview && <img className="candidate-preview" src={preview.thumbnailUrl} alt="Larger preview of the last inspected appearance" />}
      {error && <p role="alert">{error}</p>}
      <button type="button" className="primary" disabled={locked || !selected.length} onClick={confirm}>
        {phase === "confirmed" ? "Selection confirmed" : phase === "sending" ? "Confirming…" : "Replace selected person"}
      </button>
    </> : <p role="status">No selectable appearances were found in this section.</p>}
  </section>;
}
