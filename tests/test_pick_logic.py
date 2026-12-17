"""The GPU-free half of our ComfyUI node that follows a picked person (comfy_nodes/character_replace_pick)."""

import importlib.util
import unittest
from pathlib import Path

import numpy as np

# Loaded by path: the package's __init__ needs ComfyUI and torch, which only the pod has.
_spec = importlib.util.spec_from_file_location(
    "pick_logic", Path(__file__).resolve().parent.parent / "comfy_nodes" / "character_replace_pick" / "pick_logic.py")
pick_logic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pick_logic)


def packed(masks):
    return np.packbits(masks, axis=-1, bitorder="little")


class PickLogicTest(unittest.TestCase):
    def test_tracking_starts_from_the_largest_sighting(self):
        hints = [[0.5, 0.1, 0.1, 0.2, 0.5], [2.0, 0.1, 0.1, 0.4, 0.8], [3.0, 0.1, 0.1, 0.4, 0.8]]
        self.assertEqual(pick_logic.seed_hint(hints), hints[1])
        self.assertEqual(pick_logic.hint_frame(hints[1], 100), 48)
        self.assertEqual(pick_logic.hint_frame([9.0, 0, 0, 1, 1], 100), 99)
        self.assertEqual(pick_logic.pixel_box(hints[1], 100, 50), {"x": 5.0, "y": 10.0, "width": 20.0, "height": 80.0})

    def test_the_two_directions_join_into_one_track_in_frame_order(self):
        frames = np.zeros((10, 8, 8), dtype=bool)
        for frame in range(10):
            frames[frame, frame % 8, 0] = True
        track = packed(frames)
        seed = 4
        backward = track[:seed + 1][::-1]
        forward = track[seed:]
        np.testing.assert_array_equal(pick_logic.join_directions(backward, forward), track)
        # Lost at once in one direction: only the seed frame on that side, then nothing.
        joined = pick_logic.join_directions(None, forward)
        self.assertEqual(joined.shape[0], 1 + forward.shape[0] - 1)
        self.assertIsNone(pick_logic.join_directions(None, None))

    def objects(self, frames, layout):
        """Packed [frames, objects, 16, 2]: layout maps object -> (first, last frame, left column)."""
        masks = np.zeros((frames, max(layout) + 1, 16, 16), dtype=bool)
        for number, (first, last, left) in layout.items():
            masks[first:last, number, 2:14, left:left + 4] = True
        return packed(masks)

    def test_the_picked_person_is_followed_onto_the_new_track_sam_starts_for_them(self):
        # SAM loses the pick (object 0) at frame 10 and starts object 2 for them where they were;
        # object 1, a teammate on screen the whole time, is never taken for them.
        objects = self.objects(30, {0: (0, 10, 2), 1: (0, 30, 3), 2: (14, 30, 3)})
        track = pick_logic.pick(objects)
        on = [bool(frame.any()) for frame in track]
        self.assertEqual(on, [True] * 10 + [False] * 4 + [True] * 16)
        np.testing.assert_array_equal(track[20], objects[20, 2])

    def test_a_new_track_far_away_or_too_late_does_not_continue_the_pick(self):
        for layout in ({0: (0, 10, 1), 1: (14, 30, 12)}, {0: (0, 10, 2), 1: (70, 80, 2)}):
            with self.subTest(layout=layout):
                track = pick_logic.pick(self.objects(80, layout))
                self.assertEqual(sum(bool(frame.any()) for frame in track), 10)

    def test_a_pick_hidden_briefly_keeps_its_own_track(self):
        objects = self.objects(30, {0: (0, 10, 2), 1: (12, 30, 2)})
        objects[15:30, 0] = objects[15:30, 1]
        objects[12:30, 1] = 0
        objects[12:30, 1, 2:14, 0] = 0b1111  # Someone else nearby appears while the pick is hidden.
        track = pick_logic.pick(objects)
        np.testing.assert_array_equal(track[20], objects[20, 0])
        self.assertFalse(track[12].any())

    @staticmethod
    def hint(frame, left):
        """A browser sighting of a person at `left` (as in objects()) at `frame`."""
        return [frame / pick_logic.FPS, left / 16, 2 / 16, 4 / 16, 12 / 16]

    def test_a_sighting_picks_the_person_up_again_wherever_sam_tracks_them(self):
        # Lost at frame 10; SAM finds them again much later, on the other side, as object 2.
        objects = self.objects(80, {0: (0, 10, 2), 1: (0, 80, 6), 2: (40, 80, 11)})
        track = pick_logic.pick(objects, [(60, self.hint(60, 11))])
        on = [bool(frame.any()) for frame in track]
        self.assertEqual(on, [True] * 10 + [False] * 30 + [True] * 40)
        np.testing.assert_array_equal(track[45], objects[45, 2])

    def test_a_track_that_drifts_onto_someone_else_stops_at_the_sighting_it_misses(self):
        # In a hug SAM's track of the pick slides onto the teammate on the right at frame 20,
        # while the pick, now object 2, stays on the left.
        objects = self.objects(60, {0: (0, 60, 2), 2: (20, 60, 2)})
        drifted = self.objects(60, {0: (20, 60, 11)})
        objects[20:, 0] = drifted[20:, 0]
        track = pick_logic.pick(objects, [(10, self.hint(10, 2)), (30, self.hint(30, 2))])
        np.testing.assert_array_equal(track[10], objects[10, 0])
        np.testing.assert_array_equal(track[30], objects[30, 2])
        np.testing.assert_array_equal(track[50], objects[50, 2])

    def test_a_sighting_holding_two_people_picks_neither(self):
        # In a tackle the browser's box at frame 30 holds the pick (object 0) and the tackler (object 1).
        objects = self.objects(60, {0: (0, 60, 2), 1: (20, 60, 4)})
        wide = [30 / pick_logic.FPS, 2 / 16, 2 / 16, 6 / 16, 12 / 16]
        track = pick_logic.pick(objects, [(30, wide)])
        np.testing.assert_array_equal(track[45], objects[45, 0])

    def test_a_pick_coming_out_from_behind_someone_is_continued(self):
        # SAM starts object 2 for the pick a few frames before it gives up on object 0.
        objects = self.objects(60, {0: (0, 20, 2), 1: (0, 60, 12), 2: (15, 60, 3)})
        track = pick_logic.pick(objects)
        self.assertTrue(all(frame.any() for frame in track))
        np.testing.assert_array_equal(track[40], objects[40, 2])

    def test_tracking_starts_again_only_over_the_gap_around_a_missed_sighting(self):
        masks = np.zeros((40, 16, 16), dtype=bool)
        masks[:10, 2:14, 2:6] = True
        masks[30:, 2:14, 2:6] = True
        track = packed(masks)
        hints = [self.hint(5, 2), self.hint(20, 2), self.hint(35, 2)]
        self.assertEqual(pick_logic.missed_hints(track, hints), [hints[1]])
        self.assertEqual(pick_logic.gap_around(track, 20), (10, 30))
        piece = packed(np.ones((20, 16, 16), dtype=bool))
        filled = pick_logic.fill_gap(track.copy(), piece, 10)
        self.assertTrue(all(frame.any() for frame in filled))
        np.testing.assert_array_equal(filled[5], track[5])
        # A run's anchors count from the sighting it starts at, in its own direction.
        self.assertEqual(pick_logic.run_anchors(hints, 40, 20, 10, 21, backward=True), [(0, hints[1])])
        self.assertEqual(pick_logic.run_anchors(hints, 40, 20, 20, 40, backward=False),
                         [(0, hints[1]), (15, hints[2])])

    def test_a_track_is_checked_against_the_browser_sightings_it_can_see(self):
        masks = np.zeros((48, 16, 16), dtype=bool)
        masks[:24, 2:14, 1:6] = True  # On the left for the first second.
        masks[24:36, 2:14, 10:15] = True  # Then on the right: drifted to someone else.
        track = packed(masks)
        left = [0.1, 0.06, 0.12, 0.32, 0.75]
        hints = [[0.5, *left[1:]], [1.25, *left[1:]], [1.75, *left[1:]]]
        # At 1.75 s the track shows no one: hidden, not counted against it.
        self.assertEqual(pick_logic.check(track, hints), {"hints": 3, "checked": 2, "inside": 1})

    def test_people_list_each_track_with_the_frames_it_is_on_screen(self):
        masks = np.zeros((20, 16, 16), dtype=bool)
        masks[2:8, 0:8, 0:8] = True
        masks[12:15, 0:8, 0:8] = True
        empty = np.zeros_like(masks)
        self.assertEqual(pick_logic.people([packed(masks), packed(empty)]), [
            {"track": 0, "start": 0, "end": 20, "role": 1, "pick": 1, "on": [[2, 8], [12, 15]], "area": 0.25},
            {"track": 1, "start": 0, "end": 20, "role": 1, "pick": 0, "on": [], "area": 0.0},
        ])


if __name__ == "__main__":
    unittest.main()
