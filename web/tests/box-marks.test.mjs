import assert from "node:assert/strict";
import test from "node:test";
import { addMark, dragBox, frameTime, MAX_MARKS, marksAt, marksToTargets, restoredMarks, screenBox } from "../lib/box-marks.ts";
import { parseTargets } from "../lib/people-groups.ts";

const close = (actual, expected) => actual.forEach((value, index) => assert.ok(Math.abs(value - expected[index]) < 1e-9, `${actual} vs ${expected}`));

test("a drag maps to the video picture, not the letterbox around it", () => {
  // A 4:3 video shown in a 16:9 element: 600 px wide picture, centered with 100 px bars each side.
  const element = { width: 800, height: 450 };
  const video = { width: 640, height: 480 };
  close(dragBox({ x: 400, y: 225 }, { x: 250, y: 0 }, element, video), [0.25, 0, 0.25, 0.5]);
  // Dragging into the bars clamps to the picture's edge.
  close(dragBox({ x: 0, y: 0 }, { x: 160, y: 450 }, element, video), [0, 0, 0.1, 1]);
  // And the box is drawn back where it was dragged.
  assert.deepEqual(screenBox([0.25, 0, 0.25, 0.5], element, video), { left: 250, top: 0, width: 150, height: 225 });
});

test("a click or a sliver is not a box", () => {
  const size = { width: 100, height: 100 };
  assert.equal(dragBox({ x: 10, y: 10 }, { x: 11, y: 60 }, size, size), null);
  assert.equal(dragBox({ x: 10, y: 10 }, { x: 10, y: 10 }, size, size), null);
  assert.equal(dragBox({ x: 10, y: 10 }, { x: 60, y: 60 }, size, { width: 0, height: 0 }), null);
});

test("marks snap to the frames the worker loads and stay inside the part", () => {
  assert.equal(frameTime(1.01, 6), 24 / 24);
  assert.equal(frameTime(-1, 6), 0);
  assert.equal(frameTime(6, 6), 143 / 24);
});

test("redrawing at the same moment replaces the mark; other moments add checkpoints in time order", () => {
  let marks = addMark([], { t: 2, box: [0.1, 0.1, 0.2, 0.2] });
  marks = addMark(marks, { t: 0.5, box: [0.5, 0.1, 0.2, 0.2] });
  marks = addMark(marks, { t: 2.1, box: [0.3, 0.1, 0.2, 0.2] });
  assert.deepEqual(marks.map(mark => mark.t), [0.5, 2.1]);
  assert.deepEqual(marksAt(marks, 2).map(mark => mark.t), [2.1]);
  for (let t = 3; t < 3 + MAX_MARKS; t += 1) marks = addMark(marks, { t, box: [0, 0, 0.5, 0.5] });
  assert.equal(marks.length, MAX_MARKS);
});

test("marks become one target the server accepts, even at the frame edge", () => {
  const targets = marksToTargets([
    { t: 1, box: [0.12345, 0.2, 0.3, 0.4] },
    { t: 4.5, box: [0.6667, 0.0004, 0.3333, 0.9996] },
    { t: 9, box: [0.1, 0.1, 0.2, 0.2] },
  ], 6);
  assert.equal(targets.length, 1);
  assert.deepEqual(targets[0][0], [1, 0.123, 0.2, 0.3, 0.4]);
  assert.equal(targets[0].length, 2, "a mark past the part is dropped");
  assert.deepEqual(parseTargets(targets, 6), targets);
  assert.equal(marksToTargets([], 6), null);
});

test("a drawn target is shown again on reuse; a scanned one is left to the list", () => {
  const drawn = [[[1, 0.1, 0.2, 0.3, 0.4]]];
  assert.deepEqual(restoredMarks(drawn), [{ t: 1, box: [0.1, 0.2, 0.3, 0.4] }]);
  assert.deepEqual(restoredMarks([drawn[0], drawn[0]]), []);
  assert.deepEqual(restoredMarks([Array(MAX_MARKS + 1).fill(drawn[0][0])]), []);
  assert.deepEqual(restoredMarks(null), []);
});
