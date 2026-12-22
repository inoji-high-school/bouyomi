import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np
import soundfile as sf

from delivery import custom_profile, resolve_profile
from direction import Direction, mood, targets
from radio import RATE, analyze, measure
from speak import directed_lines, phrasing, render
from studio_engine import StudioEngine
from voices import Voice


def tone(hz):
    part = 0.2 * np.sin(2 * np.pi * hz * np.arange(RATE // 2) / RATE)
    return np.concatenate([part, np.zeros(14400), part, np.zeros(4800)]).astype(
        "float32"
    )


class TestRadio(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.data = self.root / "profile.json"
        self.goal = {
            "hz": 220,
            "span": 0,
            "silence": 0.23,
            "rate": 6,
            "gap": 0.32,
            "contour": [0] * 6,
        }
        self.data.write_text(json.dumps({"overall": self.goal}))

    def test_source_audio_and_no_transcripts_in_result(self):
        manifest = self.root / "clips.jsonl"
        sf.write(self.root / "sample.wav", tone(220), RATE)
        sample = {"path": "sample.wav", "reading_text": "きょうははれ"}
        manifest.write_text(
            "\n".join(
                json.dumps(x)
                for x in [sample] * 3 + [{"split": "test"}, {"status": "held"}]
            )
        )
        result = self.root / "out.json"
        analyze([str(manifest), "-o", str(result)])
        row = targets(result)["overall"]
        self.assertEqual(row["count"], 3)
        self.assertAlmostEqual(row["hz"], 220, delta=2)
        self.assertAlmostEqual(row["gap"], 0.30, delta=0.03)
        self.assertNotIn("sample", result.read_text())
        self.assertNotIn("reading_text", result.read_text())
        self.assertIsNone(measure(np.zeros(RATE), "はい"))

    def test_measured_pause_includes_quiet_edges_but_manual_padding_is_literal(self):
        from prosody import pauses

        profile = custom_profile({"measurements": str(self.data)}, self.root)
        pcm = np.pad(tone(220)[: RATE // 2], (4800, 4800))
        engine = Mock(rate=RATE)
        engine.speak.return_value = ((pcm * 32768).astype("<i2").tobytes(), None)
        for manual, expected in [(False, 32), (True, 50)]:
            folder = self.root / str(manual)
            director = Direction(profile, folder)
            lines = ["はい。", "次です。"]
            plan = director.plan(lines, phrasing(None, 1, 2), 1.0, manual=manual)
            dest = self.root / f"{manual}.wav"
            render(
                lines,
                plan,
                1.0,
                dest,
                voice=Voice("none"),
                shared_engine=engine,
                direction=director,
                repair_pauses=True,
            )
            audio, _ = sf.read(dest)
            self.assertEqual(pauses(audio), [[60, 60 + expected]])
            timeline = json.loads((folder / "timeline.json").read_text())
            self.assertEqual(timeline["clips"][1]["gap_ms"], (expected - 20) * 10)

    def test_measured_takes_repair_noise_before_selection_and_keep_edges(self):
        lines = ["はい。", "次です。"]
        for decoder in ("fast-24k", "dena-768"):
            with self.subTest(decoder=decoder):
                folder = self.root / decoder
                director = Direction(
                    custom_profile(
                        {"measurements": str(self.data), "candidates": 2}, self.root
                    ),
                    folder,
                )
                plan = director.plan(lines, phrasing(None, 1, 2), 1.0)
                pcm = np.pad(tone(220), (4800, 0))
                burst = slice(144 * 240, 147 * 240)
                if decoder == "fast-24k":
                    pcm[burst] = 0.02
                engine = Mock(rate=RATE)
                engine.speak.return_value = (
                    (pcm * 32768).astype("<i2").tobytes(),
                    None,
                )
                render(
                    lines,
                    plan,
                    1.0,
                    self.root / f"{decoder}.wav",
                    voice=Voice("none"),
                    shared_engine=engine,
                    direction=director,
                    repair_pauses=True,
                    decoder=decoder,
                )
                self.assertEqual(engine.speak.call_count, 4)
                for call in engine.speak.call_args_list:
                    if decoder == "fast-24k":
                        self.assertNotIn("repair_pauses", call.kwargs)
                    else:
                        self.assertEqual(call.kwargs["repair_pauses"], "keep")
                for name in ("1-1", "1-2", "2-1", "2-2", "selected-1", "selected-2"):
                    audio, rate = sf.read(folder / f"{name}.wav")
                    self.assertEqual(rate, RATE)
                    self.assertEqual(len(audio), len(pcm))
                    self.assertLess(np.max(np.abs(audio[burst])), 0.001)

    def test_ending_group_needs_five_recordings_and_keeps_text_private(self):
        sf.write(self.root / "clip.wav", tone(220), RATE)
        manifest = self.root / "clips.jsonl"
        rows = ["ひみつですよ。"] * 5 + ["ほかです。"] * 4
        manifest.write_text(
            "\n".join(json.dumps({"path": "clip.wav", "reading_text": t}) for t in rows)
        )
        result = self.root / "ends.json"
        analyze([str(manifest), "-o", str(result)])
        groups = targets(result)
        self.assertEqual(groups["ending:ですよ"]["count"], 5)
        self.assertNotIn("ending:です", groups)
        self.assertNotIn("ひみつ", str(groups))

    def test_measured_compaction_preserves_breath_and_manual_timing(self):
        self.data.write_text(json.dumps({"overall": {**self.goal, "gap_count": 8}}))
        director = Direction(
            custom_profile(
                {"measurements": str(self.data), "compact_pauses": True}, self.root
            ),
            None,
        )
        lines = ["こんにちは。"]
        plan = phrasing(None, 1, 1)
        signal = tone(220)[: RATE // 2]
        breath = np.full(RATE // 10, 0.003, dtype="float32")
        x = np.concatenate([signal, breath, np.zeros(RATE, dtype="float32"), signal])
        director.plan(lines, plan, 1)
        y = director.compact(0, x)
        self.assertEqual(len(y), RATE + round(0.32 * RATE))
        np.testing.assert_array_equal(
            y[: len(signal) + len(breath)], x[: len(signal) + len(breath)]
        )
        np.testing.assert_array_equal(y[-len(signal) :], signal)
        director.plan(lines, plan, 1, manual=True)
        np.testing.assert_array_equal(director.compact(0, x), x)
        with self.assertRaises(ValueError):
            custom_profile({"compact_pauses": True}, self.root)

    def test_v4_keeps_short_greeting_with_following_sentence(self):
        self.assertEqual(
            directed_lines("こんばんは。今日は帰り道に寄りました。では。", v4=True),
            ["こんばんは、今日は帰り道に寄りました。", "では。"],
        )
        self.assertEqual(
            directed_lines("こんばんは。\n今日は晴れ。", v4=True),
            ["こんばんは。", "今日は晴れ。"],
        )
        self.assertEqual(
            directed_lines("え？そうなんですか。", v4=True),
            ["え？", "そうなんですか。"],
        )

    @patch(
        "haas.transcribe",
        side_effect=[
            "こんばんは。今日はいい天気ですね。あ。",
            "こんばんは。今日はいい天気ですね。",
        ],
    )
    def test_verified_reading_beats_small_extra_syllable(self, recognize):
        director = Direction(
            custom_profile(
                {
                    "measurements": str(self.data),
                    "verify_reading": True,
                    "candidates": 2,
                },
                self.root,
            ),
            None,
        )
        text = "こんばんは。今日はいい天気ですね。"
        director.plan([text], phrasing(None, 42, 1), 1)
        exact = tone(330)
        chosen, _, _ = director.choose(0, text, tone(220), 42, lambda **kw: exact, 1)
        self.assertIs(chosen, exact)

    @patch("haas.transcribe", side_effect=[[(0.64, "はい")], [(1.3, "はい")]])
    def test_v4_avoids_extra_voice_after_recognized_word(self, recognize):
        director = Direction(
            custom_profile(
                {
                    "model": "v4",
                    "verify_reading": True,
                    "measurements": str(self.data),
                    "candidates": 2,
                },
                self.root,
            ),
            None,
        )
        director.plan(["はい。"], phrasing(None, 42, 1), 1)
        clean = tone(310)
        chosen, _, _ = director.choose(
            0, "はい。", tone(220), 42, lambda **kw: clean, 1
        )
        self.assertIs(chosen, clean)
        self.assertIn("有声音", director.rows[0]["issue"])
        self.assertIsNone(director.rows[1]["issue"])

    def test_custom_configuration_and_validation(self):
        folder = self.root / "config"
        folder.mkdir()
        (folder / "local.toml").write_text(
            'profile="show"\n[profiles.show]\nmodel="mf"\nmeasurements="../profile.json"\ncandidates=3'
        )
        profile = resolve_profile(self.root, "show")
        self.assertEqual(profile.model, "mf")
        self.assertEqual(profile.candidates, 3)
        self.assertEqual(targets(profile.measurements)["overall"], self.goal)
        for invalid in (
            {"base": "none"},
            {"scopes": ["slow", "fast"]},
            {"speed": 0},
            {"model": "drama"},
            {"model": "v4", "voice": "test"},
            {"candidates": True},
            {"foo": 5},
        ):
            with self.assertRaises(ValueError):
                custom_profile(invalid, folder)

    def test_context_and_explicit_plan(self):
        director = Direction(
            custom_profile({"measurements": str(self.data)}, self.root), None
        )
        lines = ["元気ですか？", "思わず笑っちゃった。", "ほっとした。"]
        plan = phrasing(None, 10, 3)
        updated = director.plan(lines, plan, 0.95)
        self.assertEqual(updated.pauses[1], round(0.32 * 1.3 * RATE))
        self.assertEqual(director.events, ["", "soft breathy chuckle", ""])
        self.assertIn("問い", updated.instructions[1])
        self.assertEqual(mood("悲しくて笑っちゃった。")[2], "")
        self.assertIs(director.plan(lines, plan, 0.95, manual=True), plan)
        self.assertFalse(any(director.events))

    def test_breath_tag_does_not_count_as_a_long_spoken_line(self):
        self.data.write_text(json.dumps({"overall": {**self.goal, "breath_p90": 0.2}}))
        director = Direction(
            custom_profile({"measurements": str(self.data)}, self.root), None
        )
        for previous, expected in [
            ("<soft>[soft inhalation]……[soft exhale]……</soft>", ""),
            ("長いお話です。" * 6, "soft inhale"),
        ]:
            director.plan([previous, "それでは。"], phrasing(None, 42, 2), 1.0)
            self.assertEqual(director.events[1], expected)

    def test_best_take_and_studio_output(self):
        folder = self.root / "studio"
        director = Direction(
            custom_profile(
                {"measurements": str(self.data), "candidates": 2}, self.root
            ),
            folder,
        )
        director.plan(["こんばんは。"], phrasing(None, 42, 1), 0.95)
        first = tone(330)
        second = tone(220)
        selected, seed, _ = director.choose(
            0, "こんばんは。", first, 42, lambda **kw: second, 0.95
        )
        self.assertIs(selected, second)
        self.assertNotEqual(seed, 42)
        director.save(0, selected, 4800)
        director.finish()
        clip = json.loads((folder / "timeline.json").read_text())["clips"][0]
        self.assertEqual(clip["gap_ms"], 100)
        self.assertTrue((folder / clip["file"]).is_file())
        self.assertTrue(json.loads((folder / "takes.json").read_text())[1]["selected"])

    @patch("haas.transcribe", side_effect=["こんばんは", "まったく違う"])
    def test_reading_outweighs_pitch_match(self, recognize):
        profile = custom_profile(
            {"verify_reading": True, "candidates": 2, "measurements": str(self.data)},
            self.root,
        )
        director = Direction(profile, None)
        director.plan(["こんばんは。"], phrasing(None, 42, 1), 0.95)
        _, seed, _ = director.choose(
            0, "こんばんは。", tone(330), 42, lambda **kw: tone(220), 0.95
        )
        self.assertEqual(seed, 42)
        self.assertEqual(recognize.call_count, 2)

    def test_studio_backend_translates_v5_controls(self):
        gguf = self.root / "optional.gguf"
        gguf.touch()
        (self.root / "optional.gguf.json").touch()
        for model, expected in [
            ("drama", "[囁き] [ため息]はい。"),
            ("v4", "👂 😮‍💨はい。"),
        ]:
            engine = StudioEngine(
                custom_profile({"model": model, "gguf": str(gguf)}, self.root)
            )

            def create(cmd, check):
                sf.write(cmd[cmd.index("-o") + 1], tone(230), 24000)

            with patch("studio_engine.subprocess.run", side_effect=create) as run:
                pcm, _ = engine.speak(
                    "<whisper>[warm] [soft sigh]はい。</whisper>",
                    "none",
                    speed=1,
                    seed=1,
                )
                cmd = run.call_args.args[0]
                self.assertEqual(cmd[-1], expected)
                self.assertEqual("--speed" in cmd, model == "v4")
                self.assertEqual(len(pcm), len(tone(230)) * 4)
