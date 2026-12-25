import assert from "node:assert/strict";
import test from "node:test";
import { matchTargets, targetHints } from "../lib/people-groups.ts";

const sighting = (t, x) => ({ sample: t * 4, t, box: [x, 0.2, 0.2, 0.6], embedding: [1] });
const left = { id: 0, sightings: [0, 1, 2].map(t => sighting(t, 0.1)) };
const right = { id: 1, sightings: [0, 1, 2].map(t => sighting(t, 0.6)) };

test("people saved on an earlier job are ticked again on a fresh scan of the same part", () => {
  // A rescan sees the same people with slightly moved boxes and new ids.
  const rescanLeft = { id: 5, sightings: [0.1, 1.1, 2.1].map(t => sighting(t, 0.12)) };
  const rescanRight = { id: 7, sightings: [0.1, 1.1, 2.1].map(t => sighting(t, 0.58)) };
  assert.deepEqual(matchTargets([rescanLeft, rescanRight], [targetHints(right, 3)]), [7]);
  assert.deepEqual(matchTargets([rescanLeft, rescanRight], [targetHints(left, 3), targetHints(right, 3)]).sort(), [5, 7]);
});

test("nobody is ticked when no one stands where the saved person stood", () => {
  const elsewhere = { id: 2, sightings: [0, 1, 2].map(t => sighting(t, 0.75)) };
  assert.deepEqual(matchTargets([elsewhere], [targetHints(left, 3)]), []);
});
