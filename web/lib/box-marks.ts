// Boxes the user draws on paused frames of the source video, around the one person to replace.
// Each mark is sent as a TargetHint, exactly like a sighting from the people scan, so the worker's
// SAM 3.1 tracking starts from the largest mark and checks that its track lies in every other one.
// Pure functions: the drawing part lives in app/box-picker.tsx.
import type { Box, TargetHint } from "./people-groups";

export type Mark = { t: number; box: Box };
type Size = { width: number; height: number };
type Point = { x: number; y: number };

/** More checkpoints add little: one mark starts the tracking, a few more catch it switching person. */
export const MAX_MARKS = 8;
// A box narrower or shorter than this share of the frame is a stray click, not a person.
const MIN_SIDE = 0.03;
// A new mark this close in time to an old one redraws it instead of adding a checkpoint.
const SAME_MOMENT_SECONDS = 0.25;
// The worker loads the part at this rate and reads each mark at the nearest frame (worker/target_selection.py).
const FRAMES_PER_SECOND = 24;

/** Where the video picture sits inside its element, which shows it whole (object-fit: contain). */
export function pictureArea(element: Size, video: Size) {
  if (!element.width || !element.height || !video.width || !video.height) return null;
  const scale = Math.min(element.width / video.width, element.height / video.height);
  const width = video.width * scale;
  const height = video.height * scale;
  return { left: (element.width - width) / 2, top: (element.height - height) / 2, width, height };
}

/**
 * The normalized box a drag from start to end draws, both in element pixels, clamped to the picture.
 * Null when the drag is too small to be a person.
 */
export function dragBox(start: Point, end: Point, element: Size, video: Size): Box | null {
  const area = pictureArea(element, video);
  if (!area) return null;
  const clamp = (value: number) => Math.min(1, Math.max(0, value));
  const x0 = clamp((Math.min(start.x, end.x) - area.left) / area.width);
  const x1 = clamp((Math.max(start.x, end.x) - area.left) / area.width);
  const y0 = clamp((Math.min(start.y, end.y) - area.top) / area.height);
  const y1 = clamp((Math.max(start.y, end.y) - area.top) / area.height);
  if (x1 - x0 < MIN_SIDE || y1 - y0 < MIN_SIDE) return null;
  return [x0, y0, x1 - x0, y1 - y0];
}

/** A box in element pixels, to draw a mark over the picture. */
export function screenBox(box: Box, element: Size, video: Size) {
  const area = pictureArea(element, video);
  if (!area) return null;
  return {
    left: area.left + box[0] * area.width, top: area.top + box[1] * area.height,
    width: box[2] * area.width, height: box[3] * area.height,
  };
}

/** The time (seconds from the part's start) the worker will read: the nearest frame it loads. */
export function frameTime(seconds: number, durationSeconds: number) {
  const last = Math.max(0, Math.ceil(durationSeconds * FRAMES_PER_SECOND) - 1);
  return Math.min(last, Math.max(0, Math.round(seconds * FRAMES_PER_SECOND))) / FRAMES_PER_SECOND;
}

/** The marks with this one added, in time order; it replaces a mark at the same moment. */
export function addMark(marks: Mark[], mark: Mark): Mark[] {
  const kept = marks.filter(other => Math.abs(other.t - mark.t) >= SAME_MOMENT_SECONDS);
  if (kept.length >= MAX_MARKS) return marks;
  return [...kept, mark].sort((left, right) => left.t - right.t);
}

/** The marks the user is looking at: those drawn at (about) this moment. */
export function marksAt(marks: Mark[], seconds: number) {
  return marks.filter(mark => Math.abs(mark.t - seconds) < SAME_MOMENT_SECONDS);
}

/** The one target sent to the worker, or null without marks. */
export function marksToTargets(marks: Mark[], durationSeconds: number): TargetHint[][] | null {
  const round = (value: number) => Math.round(value * 1000) / 1000;
  const hints = marks
    .filter(mark => mark.t >= 0 && mark.t <= durationSeconds)
    .map(({ t, box }) => {
      const [x, y] = box.map(round);
      // Rounding must not push the box past the frame edge, which the server rejects.
      return [round(t), x, y, Math.min(round(box[2]), round(1 - x)), Math.min(round(box[3]), round(1 - y))] as TargetHint;
    })
    .filter(([, , , width, height]) => width > 0 && height > 0);
  return hints.length ? [hints] : null;
}

/** Earlier marks to show again on a reused job: only a saved target that was drawn, not scanned. */
export function restoredMarks(targets: TargetHint[][] | null | undefined): Mark[] {
  if (!targets || targets.length !== 1 || targets[0].length > MAX_MARKS) return [];
  return targets[0].map(([t, ...box]) => ({ t, box: box as Box }));
}
