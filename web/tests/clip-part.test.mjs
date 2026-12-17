import assert from "node:assert/strict";
import test from "node:test";
import { movePart } from "../lib/job-limits.ts";

test("point A and point B never make a part longer than 30 s, shorter than 3 s or outside the video", () => {
  // Dragging B out pushes A along at 30 s.
  assert.deepEqual(movePart("end", 50, 0, 30, 120), { start: 20, duration: 30 });
  // Dragging A toward B shortens the part; past B it pushes B along, 3 s ahead.
  assert.deepEqual(movePart("start", 10, 0, 30, 120), { start: 10, duration: 20 });
  assert.deepEqual(movePart("start", 40, 0, 30, 120), { start: 40, duration: 3 });
  // A handle cannot pass the other: the part keeps its 3 s minimum.
  assert.deepEqual(movePart("start", 29, 0, 30, 120), { start: 29, duration: 3 });
  assert.deepEqual(movePart("end", 1, 10, 20, 120), { start: 0, duration: 3 });
  // At the very end the part may be shorter than 30 s.
  assert.deepEqual(movePart("end", 500, 100, 20, 112), { start: 100, duration: 12 });
  assert.deepEqual(movePart("start", 115, 100, 12, 112), { start: 109, duration: 3 });
  // A video under 30 s is used whole.
  assert.deepEqual(movePart("end", 12, 0, 8, 12), { start: 0, duration: 12 });
});
