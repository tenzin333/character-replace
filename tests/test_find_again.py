"""Finding a picked person again by their look (comfy_nodes/character_replace_pick/find_again.py)."""

import importlib
import sys
import types
import unittest
from pathlib import Path

import numpy as np

# The package's own __init__ needs ComfyUI and torch, which only the pod has.
_package = types.ModuleType("character_replace_pick_logic")
_package.__path__ = [str(Path(__file__).resolve().parent.parent / "comfy_nodes" / "character_replace_pick")]
sys.modules[_package.__name__] = _package
logic = importlib.import_module("character_replace_pick_logic.find_again")

GRASS = (0.2, 0.5, 0.2)
# Top to bottom: skin, shirt, shorts, socks.
BLUE_KIT = ((0.45, 0.3, 0.2), (0.1, 0.2, 0.6), (0.95, 0.95, 0.95), (0.8, 0.1, 0.1))
WHITE_KIT = ((0.8, 0.6, 0.5), (0.9, 0.9, 0.95), (0.05, 0.05, 0.05), (0.9, 0.9, 0.9))
# Partly like the blue kit: another shirt.
SIMILAR = (BLUE_KIT[0], (0.9, 0.6, 0.1), BLUE_KIT[2], BLUE_KIT[3])


def scene(frames, people):
    """The video, and SAM's packed tracks: people is a list of (first, last frame, left column, kit)."""
    video = np.empty((frames, 32, 64, 3), dtype=np.float32)
    video[:] = GRASS
    masks = np.zeros((frames, len(people), 32, 64), dtype=bool)
    for number, (first, last, left, kit) in enumerate(people):
        for band, colour in enumerate(kit):
            video[first:last, 4 + band * 6:10 + band * 6, left:left + 8] = colour
        masks[first:last, number, 4:28, left:left + 8] = True
    return video, np.packbits(masks, axis=-1, bitorder="little")


class FindAgainTest(unittest.TestCase):
    def find(self, people, frames=200, hints=(), split=0):
        """Person 0 is the pick; returns which frames the track shows, and the questions."""
        video, objects = scene(frames, people)
        runs = [(0, objects)] if not split else [(0, objects[:split + 1]), (split, objects[split:])]
        track, questions = logic.find_again(objects[:, 0].copy(), runs, video.__getitem__, hints)
        self.track, self.objects = track, objects
        return np.flatnonzero(track.reshape(frames, -1).any(axis=1)).tolist(), questions

    def test_the_pick_is_found_across_the_frame_after_a_cut(self):
        for split in (0, 20):
            with self.subTest(split=split):
                shown, questions = self.find([(0, 60, 2, BLUE_KIT), (100, 200, 50, BLUE_KIT), (100, 200, 20, WHITE_KIT)], split=split)
                self.assertEqual(shown, [*range(60), *range(100, 200)])
                self.assertEqual(questions, [])
                np.testing.assert_array_equal(self.track[150], self.objects[150, 1])

    def test_two_people_who_both_look_like_the_pick_are_a_question(self):
        shown, questions = self.find([(0, 60, 2, BLUE_KIT), (100, 200, 50, BLUE_KIT), (100, 200, 20, BLUE_KIT)])
        self.assertEqual(shown, list(range(60)))
        self.assertEqual(len(questions), 1)
        self.assertIn(questions[0], range(100, 200))

    def test_a_teammate_seen_beside_the_pick_makes_a_later_match_a_question(self):
        shown, questions = self.find([(0, 60, 2, BLUE_KIT), (0, 60, 30, BLUE_KIT), (100, 200, 50, BLUE_KIT)])
        self.assertEqual(shown, list(range(60)))
        self.assertEqual(len(questions), 1)

    def test_someone_only_partly_like_the_pick_is_a_question(self):
        shown, questions = self.find([(0, 60, 2, BLUE_KIT), (100, 200, 50, SIMILAR)])
        self.assertEqual(shown, list(range(60)))
        self.assertEqual(len(questions), 1)

    def test_no_question_when_the_pick_is_simply_off_screen(self):
        cases = (
            [(0, 60, 2, BLUE_KIT)],
            [(0, 60, 2, BLUE_KIT), (100, 200, 50, WHITE_KIT)],
            # The teammate was there all along: the same track, so known to be someone else.
            [(0, 60, 2, BLUE_KIT), (0, 200, 50, BLUE_KIT)],
            # On screen for under a second.
            [(0, 60, 2, BLUE_KIT), (100, 120, 50, SIMILAR)],
        )
        for people in cases:
            with self.subTest(people=people):
                self.assertEqual(self.find(people), (list(range(60)), []))

    def test_a_second_track_of_the_pick_themselves_is_not_someone_else(self):
        shown, questions = self.find([(0, 60, 2, BLUE_KIT), (30, 200, 2, BLUE_KIT)])
        self.assertEqual((shown, questions), (list(range(200)), []))

    def test_boxes_the_user_drew_decide(self):
        people = [(0, 60, 2, BLUE_KIT), (96, 200, 50, BLUE_KIT)]
        # Marked elsewhere at 5 s, so the look-alike is not them, and there is nothing left to ask.
        self.assertEqual(self.find(people, hints=[[1, 0.03, 0.1, 0.13, 0.8], [5, 0.3, 0.1, 0.13, 0.8]]), (list(range(60)), []))

    def test_at_most_three_questions_one_for_each_stretch(self):
        people = [(0, 60, 2, BLUE_KIT)] + [(100, 700, 50, SIMILAR)]
        video, objects = scene(700, people)
        for start in (200, 320, 440, 560):
            objects[start:start + 20, 0] = objects[30, 0]
            objects[start:start + 20, 1] = 0
        _, questions = logic.find_again(objects[:, 0].copy(), [(0, objects)], video.__getitem__)
        self.assertEqual(len(questions), 3)


if __name__ == "__main__":
    unittest.main()
