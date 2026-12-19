import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf
from expressions import (
    compare,
    label,
    normalize,
    pick_line,
    save,
    screen,
    shortlist,
    training_rows,
)


class TestExpressions(unittest.TestCase):
    def setUp(self):
        self.refs = [
            {
                "split": "select",
                "register": "高め",
                "range": "大きい",
                "hz": 330,
                "span": 10,
                "ripple": 0.5,
            }
        ]
        self.base = {
            "text": "そうなの",
            "seed": 4,
            "style": "soft, relaxed conversation",
            "hz": 270,
            "span": 7,
            "similarity": 0.94,
            "ripple": 0.55,
            "matches": True,
            "file": "base.mp3",
        }
        self.candidate = dict(
            self.base, style="cheerful", hz=320, span=9, file="new.mp3"
        )

    def test_round_numbers(self):
        self.assertEqual(normalize("二回戦"), normalize("2回戦"))
        self.assertNotEqual(normalize("12回戦"), normalize("2回戦"))
        self.assertNotEqual(normalize("二回戦"), normalize("三回戦"))

    def test_count_spelling_does_not_change_the_reading(self):
        self.assertEqual(normalize("二つも乗ってた！"), normalize("2つも乗ってた"))
        self.assertEqual(normalize("一つだけ"), normalize("ひとつだけ"))
        self.assertEqual(normalize("ふたつ"), normalize("2つ"))
        self.assertNotEqual(normalize("11つ"), normalize("1ひとつ"))
        self.assertEqual(normalize("あのー、えっと"), normalize("あの、えっと"))
        self.assertNotEqual(normalize("二つ"), normalize("3つ"))
        self.assertNotEqual(normalize("一緒"), normalize("1緒"))

    def test_people_count_preserves_the_reading_and_the_word(self):
        self.assertEqual(normalize("２人の名前"), normalize("ふたりの名前"))
        self.assertEqual(normalize("1人で"), normalize("ひとりで"))
        self.assertNotEqual(normalize("12人の名前"), normalize("1ふたりの名前"))
        self.assertNotEqual(normalize("2人前"), normalize("ふたり前"))
        self.assertNotEqual(normalize("感情を"), normalize("誕生を"))

    def test_single_item_count_keeps_its_geminate(self):
        self.assertEqual(normalize("最後の1個"), normalize("最後の一個"))
        self.assertEqual(
            normalize("最後の1個残ってた"), normalize("最後の一個、残ってた")
        )
        self.assertNotEqual(normalize("1個"), normalize("いちこ"))
        self.assertNotEqual(normalize("11個"), normalize("1いっこ"))

    def test_elongated_interjections_preserve_other_small_kana(self):
        self.assertEqual(normalize("ねぇ、さっきの話"), normalize("ねえ、さっきの話"))
        self.assertEqual(
            normalize("わぁ手紙が届いたよ"), normalize("わあ、手紙が届いたよ")
        )
        self.assertNotEqual(normalize("えっ"), normalize("え"))
        self.assertNotEqual(normalize("だよ"), normalize("だ"))
        self.assertNotEqual(normalize("ティー"), normalize("テイー"))

    def test_past_adjective_keeps_the_short_reading(self):
        self.assertEqual(normalize("欲しかった"), normalize("ほしかった"))
        self.assertNotEqual(normalize("欲しかった"), normalize("ほっしかった"))
        self.assertNotEqual(normalize("欲しかった"), normalize("ほしい"))

    def test_compare_readings_without_dropping_the_spoken_words(self):
        self.assertEqual(normalize("映画を観た。"), normalize("映画を見た"))
        self.assertNotEqual(normalize("さくらんぼ"), normalize("しゃくらんぼ"))
        self.assertNotEqual(normalize("一緒に観た"), normalize("一緒に観たい"))
        self.assertNotEqual(normalize("えっと、歩こう"), normalize("歩こう"))

    def test_candidate_must_improve_without_losing_voice_or_words(self):
        for k, v, reason in [
            ("matches", False, "transcript"),
            ("similarity", 0.90, "voice"),
            ("ripple", 1, "ripple"),
            ("hz", 180, "prosody"),
        ]:
            with self.subTest(k=k):
                scores, win = pick_line(
                    [self.base, {**self.candidate, k: v}], self.refs, "bright"
                )
                self.assertIsNone(win)
                self.assertIn(reason, scores[0]["reject"])

    def test_retry_only_for_unresolved_modes(self):
        plan = {
            "styles": {"bright": ["cheerful"], "animated": ["playful"]},
            "retry": {"bright": ["other"], "animated": ["expressive"]},
        }
        selected = [
            self.base,
            self.candidate,
            dict(self.candidate, style="playful", matches=False),
        ]
        _, winners, todo = shortlist(
            plan, self.refs, selected, [dict(self.candidate, style="expressive")]
        )
        self.assertEqual(todo, {"animated": ["expressive"]})
        self.assertEqual(winners, {"bright": "cheerful", "animated": "expressive"})

    def test_misaligned_comparison_is_an_error(self):
        with self.assertRaises(ValueError):
            compare(
                [self.base, dict(self.candidate, seed=2)],
                self.refs,
                "bright",
                "cheerful",
            )

    def test_overlapping_lines_rejected(self):
        with self.assertRaises(ValueError):
            screen(
                {"select": [["どうして？", 1]], "check": [["どうして", 2]]}, "neutral"
            )

    def test_label_excludes_held_out_and_does_not_infer_emotion_from_pitch(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data = []
            for i, f in enumerate((220, 280, 330, 420)):
                p = folder / f"{i}.wav"
                sf.write(
                    p, 0.2 * np.sin(np.arange(48000) * 2 * np.pi * f / 48000), 48000
                )
                data.append(
                    {
                        "audio": p.name,
                        "text": "そうなの",
                        "speaker": "a",
                        "group": "b" if i == 3 else "a",
                    }
                )
            data[0]["emotion"] = "calm"
            src = folder / "input.json"
            save(src, data)
            rows = label(src, {"b"}, folder)
            self.assertEqual(rows[-1]["register"], "高め")
            out = training_rows(rows)
            self.assertEqual(
                [r["text"] for r in out], ["[calm] そうなの", "そうなの", "そうなの"]
            )
            self.assertTrue(all(r["style_captions"] for r in out))
            save(src, [*data, dict(data[0], group="b")])
            with self.assertRaisesRegex(ValueError, "重複"):
                label(src, {"b"}, folder)
