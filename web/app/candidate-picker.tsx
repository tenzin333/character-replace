"use client";

import { useEffect, useRef, useState } from "react";
import { matchTargets, onlyPersonSeen, targetHints, type TargetHint } from "../lib/people-groups";
import { PeopleSkeleton } from "./skeleton";
import { scanPeople, type ScanResult } from "./people-scan";

type Props = {
  video: File | null;
  /** The part of the video that will be rendered: only people seen in it are listed, with times counted from its start. */
  startSeconds: number;
  durationSeconds: number;
  disabled: boolean;
  /** The chosen people's hints, or null when nobody is chosen or the scan is unavailable. */
  onChange: (selection: PeopleSelection | null) => void;
  /** People picked in an earlier job on this same video file: ticked again after its first scan. */
  restore?: { video: File; targets: TargetHint[][] } | null;
};

/**
 * onlyPerson: the one chosen person is the only person seen at all in the rendered part.
 * renderAnyway: the user said to go on where the tracking is unsure, instead of being asked again.
 */
export type PeopleSelection = { targets: TargetHint[][]; onlyPerson: boolean; renderAnyway?: boolean };

type Scan =
  | { state: "idle" }
  | { state: "scanning"; progress: number }
  | ({ state: "done" } & ScanResult)
  | { state: "failed"; message: string };

// The part is scanned again once its handles stop moving for this long.
const RESCAN_DELAY_MS = 600;

function timecode(value: number) {
  const seconds = Math.floor(value);
  return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
}

export function PeoplePicker({ video, startSeconds, durationSeconds, disabled, onChange, restore }: Props) {
  const [scan, setScan] = useState<Scan>({ state: "idle" });
  const [selected, setSelected] = useState<number[]>([]);
  const [attempt, setAttempt] = useState(0);
  // Applied once, to the first finished scan of the restored file.
  const pending = useRef<Props["restore"]>(null);
  useEffect(() => { pending.current = restore ?? null; }, [restore]);

  useEffect(() => {
    setSelected([]);
    if (!video) { setScan({ state: "idle" }); return; }
    const controller = new AbortController();
    setScan({ state: "scanning", progress: 0 });
    const timer = setTimeout(() => {
      scanPeople(video, { start: startSeconds, length: durationSeconds }, progress => setScan({ state: "scanning", progress }), controller.signal)
        .then(result => {
          setScan({ state: "done", ...result });
          const saved = pending.current;
          if (saved && saved.video === video) {
            pending.current = null;
            setSelected(matchTargets(result.people.filter(person => person.firstSeconds <= durationSeconds), saved.targets));
          }
        })
        .catch(error => {
          if (controller.signal.aborted) return;
          setScan({ state: "failed", message: error instanceof Error ? error.message : "People detection is unavailable." });
        });
    }, RESCAN_DELAY_MS);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [video, attempt, startSeconds, durationSeconds]);

  const people = scan.state === "done" ? scan.people.filter(person => person.firstSeconds <= durationSeconds) : [];
  const chosen = people.filter(person => selected.includes(person.id));
  const hints = chosen.map(person => targetHints(person, durationSeconds)).filter(target => target.length);
  const onlyPerson = hints.length === 1 && scan.state === "done" && onlyPersonSeen(people.length, scan.others, durationSeconds);
  const key = JSON.stringify([hints, onlyPerson]);
  // Report only when the selection actually changes.
  useEffect(() => { onChange(hints.length ? { targets: hints, onlyPerson } : null); }, [key]); // eslint-disable-line react-hooks/exhaustive-deps

  function toggle(id: number) {
    setSelected(previous => previous.includes(id) ? previous.filter(value => value !== id) : [...previous, id]);
  }

  if (!video) return <p className="people-status">Add a source video to see the people in it.</p>;
  if (scan.state === "scanning" || scan.state === "idle") {
    return <div className="people-status" role="status">
      <span>Finding people on this device… {Math.round((scan.state === "scanning" ? scan.progress : 0) * 100)}%</span>
      <div className="progress-track determinate"><span style={{ width: `${Math.round((scan.state === "scanning" ? scan.progress : 0) * 100)}%` }} /></div>
      <PeopleSkeleton />
    </div>;
  }
  if (scan.state === "failed") {
    return <p className="people-status" role="status">{scan.message} Describe the person below instead. <button type="button" className="text-button" onClick={() => setAttempt(value => value + 1)}>Try again</button></p>;
  }
  if (!people.length) return <p className="people-status" role="status">No people were found in the selected part of the video. Describe the person below instead.</p>;
  return <div className="candidate-grid" role="group" aria-label="People found in the video">
    {people.map((person, index) =>
      <label key={person.id}>
        <img src={person.thumbnail} alt={`Person ${index + 1}, first seen at ${timecode(startSeconds + person.firstSeconds)}`} />
        <span><input type="checkbox" checked={selected.includes(person.id)} disabled={disabled} onChange={() => toggle(person.id)} />
          Person {index + 1} · {timecode(startSeconds + person.firstSeconds)}–{timecode(startSeconds + Math.min(person.lastSeconds, durationSeconds))}</span>
      </label>)}
  </div>;
}
