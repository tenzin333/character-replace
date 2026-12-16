import unittest

from worker.render_strategy import (
    StrategySelectionFailed, confirmed_render_strategy, select_render_strategy, selection_candidates,
)


class RenderStrategyTests(unittest.TestCase):
    def test_confirmed_selection_can_pick_an_unmatched_later_appearance(self):
        analysis = {
            "frames": 60, "tracks": "h3_montage_people_1_.npz",
            "people": [
                {"track": 3, "start": start, "end": end, "on": [[start, end]],
                 "role": pick, "pick": pick, "area": .25, "image": image}
                for start, end, pick, image in [
                    (0, 30, 1, "a.jpg"), (30, 60, 0, "b.jpg"),
                ]
            ],
        }
        self.assertEqual([p["image"] for p in selection_candidates(analysis)], ["a.jpg", "b.jpg"])
        strategy = confirmed_render_strategy(analysis, [1])
        self.assertEqual(strategy.labels, ({"track": 3, "start": 30, "end": 60, "role": 1},))
        for invalid in ([], [-1], [2], [True]):
            with self.subTest(invalid=invalid), self.assertRaises(StrategySelectionFailed):
                confirmed_render_strategy(analysis, invalid)

    def test_single_meaningful_person_uses_simple_mode(self):
        decision = select_render_strategy({
            "frames": 144,
            "tracks": "h3_montage_people_1_.npz",
            "people": [{
                "track": 0,
                "start": 0,
                "end": 144,
                "role": 1,
                "pick": 1,
                "on": [[0, 144]],
                "area": 0.45,
                "image": "person-0.jpg",
            }],
        })

        self.assertEqual(decision.mode, "simple")
        self.assertEqual(decision.reason, "one meaningful person")
        self.assertEqual(decision.labels, ())

    def test_clear_target_among_multiple_people_uses_advanced_mode(self):
        decision = select_render_strategy({
            "frames": 144,
            "tracks": "h3_montage_people_2_.npz",
            "people": [
                {
                    "track": 0, "start": 0, "end": 144, "role": 1, "pick": 1,
                    "on": [[0, 144]], "area": 0.31, "image": "target.jpg",
                },
                {
                    "track": 1, "start": 20, "end": 100, "role": 0, "pick": 0,
                    "on": [[20, 100]], "area": 0.22, "image": "other.jpg",
                },
            ],
        })

        self.assertEqual(decision.mode, "advanced")
        self.assertEqual(decision.reason, "one target among multiple people")

    def test_fragmented_target_uses_montage_with_saved_track_labels(self):
        decision = select_render_strategy({
            "frames": 240,
            "tracks": "h3_montage_people_3_.npz",
            "people": [
                {
                    "track": 2, "start": 0, "end": 95, "role": 1, "pick": 1,
                    "on": [[0, 80]], "area": 0.28, "image": "target-a.jpg",
                },
                {
                    "track": 7, "start": 120, "end": 240, "role": 1, "pick": 1,
                    "on": [[135, 240]], "area": 0.35, "image": "target-b.jpg",
                },
                {
                    "track": 4, "start": 20, "end": 220, "role": 0, "pick": 0,
                    "on": [[20, 220]], "area": 0.19, "image": "other.jpg",
                },
            ],
        })

        self.assertEqual(decision.mode, "montage")
        self.assertEqual(decision.reason, "target continues across separate tracks")
        self.assertEqual(decision.tracks, "h3_montage_people_3_.npz")
        self.assertEqual(decision.labels, (
            {"track": 2, "start": 0, "end": 80, "role": 1},
            {"track": 7, "start": 135, "end": 240, "role": 1},
        ))

    def test_short_role_matching_tracklets_bridge_target_track_handoffs(self):
        decision = select_render_strategy({
            "frames": 552,
            "tracks": "h3_montage_people_00001_.npz",
            "people": [
                {
                    "track": 0, "start": 0, "end": 552, "role": 1, "pick": 1,
                    "on": [[0, 98]], "area": 0.2096,
                },
                {
                    "track": 11, "start": 0, "end": 552, "role": 1, "pick": 0,
                    "on": [[95, 102]], "area": 0.1713,
                },
                {
                    "track": 12, "start": 0, "end": 552, "role": 1, "pick": 1,
                    "on": [[102, 186]], "area": 0.1906,
                },
                {
                    "track": 17, "start": 0, "end": 552, "role": 1, "pick": 0,
                    "on": [[184, 187]], "area": 0.1628,
                },
                {
                    "track": 18, "start": 0, "end": 552, "role": 1, "pick": 0,
                    "on": [[187, 188], [189, 190]], "area": 0.1499,
                },
            ],
        })

        self.assertEqual(decision.mode, "montage")
        self.assertEqual(
            [(label["track"], label["start"], label["end"]) for label in decision.labels],
            [
                (0, 0, 98),
                (12, 102, 186),
                (11, 95, 102),
                (17, 184, 187),
                (18, 187, 188),
                (18, 189, 190),
            ],
        )

    def test_overlapping_target_matches_are_rejected_instead_of_replacing_both(self):
        analysis = {
            "frames": 144,
            "tracks": "h3_montage_people_4_.npz",
            "people": [
                {
                    "track": 1, "start": 0, "end": 144, "role": 1, "pick": 1,
                    "on": [[0, 144]], "area": 0.30, "image": "candidate-a.jpg",
                },
                {
                    "track": 2, "start": 30, "end": 120, "role": 1, "pick": 1,
                    "on": [[30, 120]], "area": 0.25, "image": "candidate-b.jpg",
                },
            ],
        }

        with self.assertRaisesRegex(StrategySelectionFailed, "matched the target at the same time"):
            select_render_strategy(analysis)

    def test_multiple_people_without_a_target_match_are_rejected(self):
        analysis = {
            "frames": 144,
            "tracks": "h3_montage_people_5_.npz",
            "people": [
                {
                    "track": 1, "start": 0, "end": 144, "role": 0, "pick": 0,
                    "on": [[0, 144]], "area": 0.30, "image": "candidate-a.jpg",
                },
                {
                    "track": 2, "start": 30, "end": 120, "role": 0, "pick": 0,
                    "on": [[30, 120]], "area": 0.25, "image": "candidate-b.jpg",
                },
            ],
        }

        with self.assertRaisesRegex(StrategySelectionFailed, "could not identify the requested person"):
            select_render_strategy(analysis)

    def test_single_detected_person_must_still_match_the_requested_role(self):
        with self.assertRaisesRegex(StrategySelectionFailed, "could not identify the requested person"):
            select_render_strategy({
                "frames": 144,
                "people": [{
                    "track": 1, "start": 0, "end": 144, "role": 0, "pick": 0,
                    "on": [[0, 144]], "area": 0.30,
                }],
            })

    def test_a_known_but_unreplaceable_appearance_stops_a_partial_render(self):
        with self.assertRaisesRegex(StrategySelectionFailed, "could not be reliably replaced"):
            select_render_strategy({
                "frames": 144,
                "people": [
                    {
                        "track": 1, "start": 0, "end": 100, "role": 1, "pick": 1,
                        "on": [[0, 100]], "area": 0.30,
                    },
                    {
                        "track": 2, "start": 120, "end": 144, "role": 1, "pick": 0,
                        "on": [[120, 144]], "area": 0.01,
                    },
                ],
            })


if __name__ == "__main__":
    unittest.main()
