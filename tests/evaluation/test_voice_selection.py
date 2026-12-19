import unittest

from voice_selection import RATE, partition, select, voice_candidates


def clip(key, samples, *, sha=None, vector=None):
    return {
        "source": key,
        "clip": key + "/1.wav",
        "sha256": sha or key,
        "samples": samples,
        "hz": 240,
        "span": 4,
        "scores": {"Speech": 1},
        "vector": vector or [1.0, 0.0],
    }


def balanced(rows):
    return select(voice_candidates(rows))


class TestVoiceSelection(unittest.TestCase):
    def test_individual_registration_rounds_up_each_clip(self):
        rows = voice_candidates([clip("a", 60 * RATE + 1), clip("b", 60 * RATE - 1)])
        self.assertEqual(len(select(rows)), 2)
        self.assertEqual(len(select(rows, individual=True)), 1)
        exact = voice_candidates([clip("a", 60 * RATE), clip("b", 60 * RATE)])
        self.assertEqual(len(select(exact, individual=True)), 2)

    def test_interrupted_check_alone_cannot_supply_training_audio(self):
        with self.assertRaisesRegex(ValueError, "見本用"):
            partition([clip("c", 100)], {"c": "check"}, checked=["c"])

    def test_selection_keeps_pitch_range_under_limit_and_rejects_outlier(self):
        rows = [
            {
                "source": "solo.wav",
                "sha256": str(i),
                "samples": 9 * 48000,
                "vector": [1.0, 0.0],
                "hz": i + 180,
                "scores": {"Speech": 0.9},
            }
            for i in range(30)
        ]
        chosen = balanced(
            [*rows, rows[0], {**rows[1], "sha256": "other", "vector": [0.0, 1.0]}]
        )
        self.assertEqual(len(chosen), 13)
        self.assertEqual(len({r["sha256"] for r in chosen}), 13)
        self.assertNotIn("other", {r["sha256"] for r in chosen})
        self.assertLessEqual(sum(r["samples"] for r in chosen), 120 * 48000)
        self.assertTrue(any(r["hz"] > 202 for r in chosen))
        self.assertTrue(any(r["hz"] < 188 for r in chosen))
        with self.assertRaises(ValueError):
            balanced([])

    def test_selection_balances_recordings_and_pitch_by_seconds(self):
        rows = [
            {
                "source": name,
                "sha256": f"{name}-{i}",
                "samples": length * RATE,
                "hz": 200 + i,
                "vector": [1.0, 0.0],
                "scores": {"Speech": confidence},
            }
            for name, length, confidence in [
                ("a", 2, 0.95),
                ("b", 5, 0.9),
                ("c", 3, 0.85),
            ]
            for i in range(80)
        ]
        chosen = balanced(rows)
        seconds = [
            sum(r["samples"] for r in chosen if r["source"] == name) / RATE
            for name in "abc"
        ]
        for value in seconds:
            self.assertAlmostEqual(value, 40, delta=5)
        for band, expected in [("低め", 30), ("中間", 60), ("高め", 30)]:
            total = sum(r["samples"] for r in chosen if r["register"] == band)
            self.assertAlmostEqual(total / RATE, expected, delta=5)
        self.assertEqual(balanced(rows[::-1]), chosen)

    def test_one_pitch_band_and_short_supply_reuse_no_audio(self):
        row = {
            "source": "a",
            "samples": 8 * RATE,
            "hz": 250,
            "vector": [1.0, 0.0],
            "scores": {"Speech": 0.9},
        }
        rows = [dict(row, sha256=str(i)) for i in range(20)]
        other = dict(row, source="b", sha256="extra")
        duplicate = dict(rows[0], source="c")
        pool = [*rows, other, other, duplicate]
        chosen = balanced(pool)
        self.assertEqual(balanced(pool[::-1]), chosen)
        self.assertNotIn("c", {r["source"] for r in chosen})
        self.assertEqual(sum(r["samples"] for r in chosen), 120 * RATE)
        self.assertEqual(sum(r["source"] == "b" for r in chosen), 1)

    def test_roles_are_stable_and_check_does_not_choose_the_voice(self):
        rows = [
            clip("first", 500),
            clip("second", 300),
            clip("third", 200, vector=[0.0, 1.0]),
        ]
        chosen, sets, roles = partition(rows, {})
        self.assertEqual(
            roles, {"first": "train", "second": "select", "third": "check"}
        )
        self.assertEqual([x["source"] for x in chosen], ["first"])
        self.assertEqual(set(sets), {"select"})
        _, _, after = partition([*rows, clip("extra", 50)], roles)
        self.assertEqual(after, {**roles, "extra": "train"})
        with self.assertRaisesRegex(ValueError, "同じ発話"):
            partition([*rows, clip("copy", 100, sha="third")], roles)
        with self.assertRaisesRegex(ValueError, "見つかりません"):
            partition(rows[:2], roles)

    def test_all_matching_comparison_utterances_count(self):
        rows = [clip("train", 600), clip("check", 100)]
        rows.extend(clip("select", 100, sha=str(i)) for i in range(9))
        _, sets, _ = partition(rows, {k: k for k in ("train", "check", "select")})
        self.assertEqual(len(sets["select"]), 9)

    def test_single_source_waits_for_separate_references(self):
        a, b, c = clip("a", 200), clip("b", 300), clip("c", 400)
        _, sets, roles = partition([a], {})
        self.assertFalse(sets)
        _, _, roles = partition([a, b], roles)
        _, _, roles = partition([a, b, c], roles)
        self.assertEqual(roles, {"a": "train", "b": "select", "c": "check"})

    def test_next_recording_is_reserved_only_when_another_confirmation_is_due(self):
        previous = {"a": "train", "b": "select", "c": "check"}
        rows = [clip(k, n) for n, k in enumerate("abcde", 1)]
        _, _, roles = partition(rows, previous, checked=["c"], need_check=True)
        self.assertEqual(roles, {**previous, "d": "check", "e": "train"})
        _, _, roles = partition(rows, previous)
        self.assertEqual(roles, {**previous, "d": "train", "e": "train"})

    def test_a_batch_replenishes_used_confirmation_without_reassigning_any_input(self):
        previous = {"a": "train", "b": "select", "c": "check"}
        rows = [clip(k, n) for n, k in enumerate("abcde", 1)]
        _, _, roles = partition(rows, previous, checked=["c"])
        self.assertEqual(roles, {**previous, "d": "check", "e": "train"})
        _, _, roles = partition(rows[:4], previous, checked=["c"])
        self.assertEqual(roles["d"], "train")
        _, _, roles = partition(rows[:4], previous, checked=["c"], need_check=True)
        self.assertEqual(roles["d"], "check")
