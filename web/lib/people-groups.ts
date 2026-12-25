// Groups per-frame person detections from the browser scan into distinct people,
// and turns a chosen person into the compact hints the renderer matches against
// its own tracks. Pure functions: the browser part lives in app/people-scan.ts.

/** Normalized [x, y, width, height] within the video frame. */
export type Box = [number, number, number, number];
export type Sighting = { sample: number; t: number; box: Box; embedding: number[] };
export type Person = { id: number; sightings: Sighting[] };
/** One hint: [seconds, x, y, width, height], normalized to the frame. */
export type TargetHint = [number, number, number, number, number];

export const MAX_TARGETS = 10;
// Sightings spread over the whole part (people-scan.ts takes up to 120 samples), so the renderer can
// check each stretch of the person against its own tracks.
export const MAX_HINTS_PER_TARGET = 90;
// Two sightings in consecutive samples are the same person when their boxes overlap this much.
const CONTINUITY_IOU = 0.3;
// ...unless they look clearly different: at a cut, someone else can stand in the same place.
const CONTINUITY_LOOK = 0.5;
// Otherwise (after a cut or a gap) they are the same person when they look this alike.
const SAME_LOOK = 0.8;
// A person who vanishes (behind someone, or falling) and someone new who appears where they were, soon after,
// are the same person when the two are never seen at once and look at least this alike. A long hug can
// hide someone for a few seconds.
const REJOIN_SECONDS = 4;
const REJOIN_PADDING = 0.5;
const REJOIN_LOOK = 0.5;
const MIN_SIGHTINGS = 2;
const LARGE_AREA = 0.05;
const MAX_PEOPLE = 12;

export function iou(left: Box, right: Box) {
  const width = Math.min(left[0] + left[2], right[0] + right[2]) - Math.max(left[0], right[0]);
  const height = Math.min(left[1] + left[3], right[1] + right[3]) - Math.max(left[1], right[1]);
  if (width <= 0 || height <= 0) return 0;
  const shared = width * height;
  return shared / (left[2] * left[3] + right[2] * right[3] - shared);
}

function normalize(vector: number[]) {
  const length = Math.hypot(...vector) || 1;
  return vector.map(value => value / length);
}

function similarity(left: number[], right: number[]) {
  let total = 0;
  for (let index = 0; index < Math.min(left.length, right.length); index += 1) total += left[index] * right[index];
  return total;
}

/** Assign each frame's sightings to people, in sample order. */
export function groupSightings(frames: Sighting[][]): Person[] {
  type Track = Person & { look: number[]; sum: number[]; last: Sighting };
  const people: Track[] = [];
  for (const sightings of frames) {
    const pairs: { score: number; person: Track; sighting: Sighting }[] = [];
    for (const sighting of sightings) {
      for (const person of people) {
        const overlap = person.last.sample === sighting.sample - 1 ? iou(person.last.box, sighting.box) : 0;
        const alike = similarity(person.look, normalize(sighting.embedding));
        if (overlap >= CONTINUITY_IOU && alike >= CONTINUITY_LOOK) pairs.push({ score: 1 + overlap, person, sighting });
        else if (alike >= SAME_LOOK) pairs.push({ score: alike, person, sighting });
      }
    }
    pairs.sort((left, right) => right.score - left.score);
    const usedPeople = new Set<Track>();
    const usedSightings = new Set<Sighting>();
    for (const { person, sighting } of pairs) {
      if (usedPeople.has(person) || usedSightings.has(sighting)) continue;
      usedPeople.add(person);
      usedSightings.add(sighting);
      person.sightings.push(sighting);
      person.last = sighting;
      person.sum = person.sum.map((value, index) => value + (sighting.embedding[index] || 0));
      person.look = normalize(person.sum);
    }
    for (const sighting of sightings) {
      if (usedSightings.has(sighting)) continue;
      people.push({ id: people.length, sightings: [sighting], last: sighting, sum: [...sighting.embedding], look: normalize(sighting.embedding) });
    }
  }
  const kept = rejoin(people)
    .filter(person => person.sightings.length >= MIN_SIGHTINGS
      || person.sightings.some(({ box }) => box[2] * box[3] >= LARGE_AREA))
    .sort((left, right) => presence(right) - presence(left))
    .slice(0, MAX_PEOPLE)
    .sort((left, right) => left.sightings[0].t - right.sightings[0].t);
  return kept.map(({ id, sightings }) => ({ id, sightings }));
}

function grown([x, y, width, height]: Box): Box {
  return [x - width * REJOIN_PADDING, y - height * REJOIN_PADDING, width * (1 + 2 * REJOIN_PADDING), height * (1 + 2 * REJOIN_PADDING)];
}

/**
 * Join each person who stops being seen to the one who appears where they were, soon after. One body
 * looks quite different running, lying in a tackle and half hidden in a hug, so the look is only a
 * weak check here; what decides is that the two are never in the frame together.
 */
function rejoin<T extends Person & { look: number[]; sum: number[]; last: Sighting }>(people: T[]): T[] {
  const samples = (person: T) => new Set(person.sightings.map(({ sample }) => sample));
  const groups = [...people];
  for (;;) {
    const pairs: { score: number; earlier: T; later: T }[] = [];
    for (const earlier of groups) {
      const seen = samples(earlier);
      for (const later of groups) {
        if (later === earlier) continue;
        const first = later.sightings[0];
        const gap = first.t - earlier.last.t;
        if (gap <= 0 || gap > REJOIN_SECONDS || later.sightings.some(({ sample }) => seen.has(sample))) continue;
        const alike = similarity(earlier.look, later.look);
        if (alike < REJOIN_LOOK || iou(grown(earlier.last.box), grown(first.box)) <= 0) continue;
        pairs.push({ score: alike - gap / REJOIN_SECONDS, earlier, later });
      }
    }
    if (!pairs.length) return groups;
    // The closest match joins first; one join per round keeps every pair one-to-one.
    pairs.sort((left, right) => right.score - left.score);
    const { earlier, later } = pairs[0];
    earlier.sightings.push(...later.sightings);
    earlier.sightings.sort((left, right) => left.sample - right.sample);
    earlier.last = earlier.sightings[earlier.sightings.length - 1];
    earlier.sum = earlier.sum.map((value, index) => value + (later.sum[index] || 0));
    earlier.look = normalize(earlier.sum);
    groups.splice(groups.indexOf(later), 1);
  }
}

function presence(person: Person) {
  return person.sightings.reduce((total, { box }) => total + box[2] * box[3], 0);
}

/** The sighting that makes the clearest picture: the largest one. */
export function bestSighting(person: Person) {
  return person.sightings.reduce((best, sighting) =>
    sighting.box[2] * sighting.box[3] > best.box[2] * best.box[3] ? sighting : best);
}

/** Up to MAX_HINTS_PER_TARGET sightings spread evenly over the part of the video that is rendered. */
export function targetHints(person: Person, durationSeconds: number): TargetHint[] {
  const inside = person.sightings.filter(sighting => sighting.t <= durationSeconds);
  const step = Math.max(1, inside.length / MAX_HINTS_PER_TARGET);
  const picked: Sighting[] = [];
  for (let position = 0; position < inside.length && picked.length < MAX_HINTS_PER_TARGET; position += step) {
    picked.push(inside[Math.floor(position)]);
  }
  const round = (value: number) => Math.round(value * 1000) / 1000;
  return picked.map(({ t, box }) => [round(t), ...box.map(round)] as TargetHint);
}

/** Server-side check of the hints a client sent; returns null when they are malformed. */
export function parseTargets(value: unknown, durationSeconds: number): TargetHint[][] | null {
  if (!Array.isArray(value) || !value.length || value.length > MAX_TARGETS) return null;
  const valid = value.every(target => Array.isArray(target) && target.length >= 1 && target.length <= MAX_HINTS_PER_TARGET
    && target.every(hint => Array.isArray(hint) && hint.length === 5
      && hint.every(number => typeof number === "number" && Number.isFinite(number))
      && hint[0] >= 0 && hint[0] <= durationSeconds
      && hint[1] >= 0 && hint[2] >= 0 && hint[3] > 0 && hint[4] > 0
      && hint[1] + hint[3] <= 1.001 && hint[2] + hint[4] <= 1.001));
  return valid ? value as TargetHint[][] : null;
}

// A saved hint matches a sighting within this many seconds of it.
const RESTORE_SECONDS = 0.5;
// A person matches a saved target when their boxes overlap the hints this much on average.
const RESTORE_IOU = 0.3;

/**
 * The ids of the people in a new scan who are the saved targets of an earlier job on the same video
 * and part, matched by where their boxes sit over time. Each person matches at most one target.
 */
export function matchTargets(people: Person[], targets: TargetHint[][]): number[] {
  const pairs: { score: number; person: number; target: number }[] = [];
  targets.forEach((hints, target) => {
    for (const person of people) {
      let total = 0;
      for (const [t, ...box] of hints) {
        let best = 0;
        for (const sighting of person.sightings) {
          if (Math.abs(sighting.t - t) <= RESTORE_SECONDS) best = Math.max(best, iou(sighting.box, box as Box));
        }
        total += best;
      }
      const score = hints.length ? total / hints.length : 0;
      if (score >= RESTORE_IOU) pairs.push({ score, person: person.id, target });
    }
  });
  pairs.sort((left, right) => right.score - left.score);
  const chosen = new Set<number>();
  const done = new Set<number>();
  for (const { person, target } of pairs) {
    if (chosen.has(person) || done.has(target)) continue;
    chosen.add(person);
    done.add(target);
  }
  return [...chosen];
}

/**
 * Whether the scan saw exactly one listed person and no one else in the rendered part, not even briefly
 * or small. Then the worker can skip its own people analysis; anything else seen keeps it.
 */
export function onlyPersonSeen(listed: number, others: number[], durationSeconds: number) {
  return listed === 1 && !others.some(t => t <= durationSeconds);
}
