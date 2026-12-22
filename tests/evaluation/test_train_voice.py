import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import soundfile as sf
import train_voice as train

from voices import Voice


class TestTrainVoice(unittest.TestCase):
    def test_first_registration_uses_default_then_versions_duplicates(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(train, "VOICES", Path(tmp)),
            patch.object(train, "OUTPUT", Path(tmp)),
        ):
            self.assertEqual(train.next_version("default"), "default")
            (Path(tmp) / "default.gguf").write_bytes(b"GGUF")
            self.assertEqual(train.next_version("default"), "default-v2")

    def test_registration_reuses_standard_model(self):
        with (
            TemporaryDirectory() as temp,
            patch.object(train.speak, "ROOT", Path(temp)),
            patch("speech_models.pull", return_value="standard.gguf") as pull,
            patch.object(train.subprocess, "run") as launch,
        ):
            root = Path(temp)
            signal = 0.2 * np.sin(2 * np.pi * 260 * np.arange(96000) / 48000)
            sf.write(root / "clip.wav", signal, 48000)
            clip = {
                "clip": "clip.wav",
                "source": "demo",
                "samples": 96000,
                "register": "中間",
                "hz": 260,
                "span": 1.0,
            }
            train.write_reference(root, root, [clip], {})
            pull.assert_called_once_with(root, "pdd4")
            self.assertEqual(
                launch.call_args.args[0][1:4], ["voice", "--model", "standard.gguf"]
            )

    def test_fixed_voice_uses_new_recordings_only_for_measurement(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / "default.gguf"
            original.write_bytes(b"GGUF-existing")
            x = 0.2 * np.sin(2 * np.pi * 260 * np.arange(96000) / 48000)
            sf.write(root / "clip.wav", x, 48000)
            chosen = [
                {
                    "clip": "clip.wav",
                    "source": "episode",
                    "samples": len(x),
                    "register": "中間",
                    "hz": 260,
                    "span": 1.0,
                }
            ]
            with patch.object(train.subprocess, "run") as launch:
                result = train.write_reference(
                    root, root, chosen, {}, fixed_voice=original
                )
            launch.assert_not_called()
            self.assertEqual(result["target_hz"], 260)
            self.assertEqual(result["seconds"], 2.0)
            self.assertEqual(result["thump_clips"], 0)
            self.assertEqual(result["high_floor_clips"], 0)
            self.assertEqual(
                json.loads((root / "selection.json").read_text())[0]["thumps"], []
            )
            self.assertEqual((root / "voice.gguf").read_bytes(), b"GGUF-existing")
            self.assertEqual(original.read_bytes(), b"GGUF-existing")

    def test_sustained_highs_ignore_short_bursts_and_gain(self):
        x = np.arange(train.RATE) / train.RATE
        voice = 0.1 * np.sin(2 * np.pi * 260 * x)
        hiss = np.random.default_rng(42).normal(scale=0.002, size=len(x))
        noisy = voice + hiss
        self.assertGreater(train.high_floor_db(noisy), train.HIGH_FLOOR_DB)
        self.assertAlmostEqual(
            train.high_floor_db(noisy), train.high_floor_db(0.2 * noisy)
        )
        self.assertLess(
            train.high_floor_db(voice + hiss * (x < 0.2)), train.HIGH_FLOOR_DB
        )
        self.assertIsNone(train.high_floor_db(np.zeros_like(voice)))

    def test_registration_prefers_clean_tie_only_when_room_is_limited(self):
        rows = [
            {
                "source": "episode",
                "sha256": f"{i:02}",
                "samples": 10 * train.RATE,
                "vector": [1.0, 0.0],
                "hz": 240,
                "scores": {"Speech": 1},
                "high_floor_db": -40 if i == 0 else -60,
            }
            for i in range(13)
        ]
        base, _ = train.split_recordings(rows)
        self.assertTrue(any(train.sustained_highs(r) for r in base))
        preferred, _ = train.split_recordings(rows, Path("."))
        self.assertEqual(len(preferred), 12)
        self.assertFalse(any(train.sustained_highs(r) for r in preferred))
        limited, _ = train.split_recordings(rows[:12], Path("."))
        self.assertEqual(limited, train.split_recordings(rows[:12])[0])
        rows[-1]["samples"] = 9 * train.RATE
        self.assertEqual(train.split_recordings(rows, Path("."))[0], limited)
        rows[-1]["samples"] = 10 * train.RATE
        rows[-1]["vector"] = [0.0, 1.0]
        self.assertEqual(train.split_recordings(rows, Path("."))[0], limited)

    def test_boundaries_keep_hesitation_but_split_long_silence(self):
        second = np.ones(48000, dtype="float32") * 0.1
        x = np.r_[second, np.zeros(9600), second, np.zeros(24000), second]
        self.assertEqual(list(train.intervals(x)), [(0, 110400), (125760, len(x))])
        self.assertFalse(list(train.intervals(np.zeros(48000))))
        self.assertFalse(list(train.intervals(np.tile(second, 11))))

    def test_adaptive_splits_over_background_without_removing_hesitation(self):
        word = np.full(48000, 0.3, dtype="float32")
        quiet = np.full(48000, 0.012, dtype="float32")
        x = np.r_[quiet, word, quiet[:9600], word, quiet, word, quiet]
        self.assertEqual(list(train.intervals(x)), [(0, len(x))])
        self.assertEqual(
            list(train.intervals(x, adaptive=True)), [(44160, 158400), (197760, 254400)]
        )
        self.assertFalse(list(train.intervals(np.tile(quiet, 15), adaptive=True)))

    def test_recording_exclusion_needs_persistent_loud_background(self):
        noisy = np.tile(np.repeat(np.array([0.03, 0.2], dtype="float32"), 480), 1500)
        quiet = np.multiply(noisy, 0.1)
        clear = np.tile(np.repeat(np.array([0.015, 0.4], dtype="float32"), 480), 1500)
        self.assertFalse(train.recording_quality(np.tile(noisy, 2))["excluded"])
        self.assertFalse(
            train.recording_quality(np.r_[noisy, quiet, clear, noisy])["excluded"]
        )
        self.assertEqual(
            train.recording_quality(np.r_[noisy, quiet, noisy]),
            {"windows": 3, "noisy_windows": 2, "excluded": True},
        )

    def test_noisy_recording_skips_cached_clips_and_heavy_analysis(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "bad.wav"
            source.write_bytes(b"bad")
            cache = root / "cache"
            folder = cache / train.hashlib.sha256(b"bad").hexdigest()
            folder.mkdir(parents=True)
            train.save(folder / "clips.json", [{"clip": "old.wav"}])

            def decode(_src, dest, _denoise):
                np.full(90 * train.RATE, 0.05, dtype="float32").tofile(dest)

            with (
                patch.object(train, "decode", side_effect=decode) as decoder,
                patch.object(train, "diarize") as diarize,
                patch.object(train, "Classifier") as classifier,
            ):
                for _ in range(2):
                    rows, quality = train.analyze(
                        source,
                        cache,
                        classifier,
                        train.Preparation(diarize=True, adaptive=True),
                    )
                    self.assertEqual(rows, [])
                    self.assertTrue(quality["excluded"])
                decoder.assert_called_once()
                diarize.assert_not_called()
                classifier.assert_not_called()
            self.assertEqual(source.read_bytes(), b"bad")

    def test_contrast_is_relative_to_each_utterance(self):
        clean = np.r_[np.full(12000, 0.001), np.full(36000, 0.1)]
        self.assertAlmostEqual(train.clip_levels(clean)[1], 40, places=3)
        self.assertAlmostEqual(train.clip_levels(clean * 0.1)[1], 40, places=3)
        self.assertEqual(train.clip_levels(np.ones(48000))[1], 0)

    def test_limit_covers_the_recording_without_repeating_phrases(self):
        self.assertEqual(train.spread(iter(range(10)), 3), [1, 5, 8])
        self.assertEqual(train.spread(iter([1, 2]), 3), [1, 2])
        self.assertEqual(list(train.spread(iter(range(10)), None)), list(range(10)))
        self.assertEqual(train.spread(iter([]), 2), [])

    def test_noise_only_source_cannot_become_a_voice(self):
        with (
            TemporaryDirectory() as temp,
            patch.object(train, "OUTPUT", Path(temp)),
            patch.object(
                train, "analyze", return_value=([{"clip": "noise.wav"}], None)
            ),
            patch.object(train, "read_audio", return_value=np.full(48000, 0.012)),
            patch.object(train.subprocess, "run") as encoder,
        ):
            with self.assertRaisesRegex(ValueError, "28 dB"):
                train.train(
                    "test", [(Path("a.mkv"), 1, 1)], train.Preparation(adaptive=True)
                )
            encoder.assert_not_called()

    def test_high_floor_rejects_even_high_contrast_clip(self):
        clip = np.r_[np.full(12000, 0.012), np.full(36000, 0.6)]
        self.assertGreater(train.clip_levels(clip)[1], 28)
        with (
            patch.object(train, "analyze", return_value=([{"clip": "bad.wav"}], None)),
            patch.object(train, "read_audio", return_value=clip),
            patch.object(train, "select") as select,
        ):
            with self.assertRaisesRegex(ValueError, "実効値"):
                train.train(
                    "test", [(Path("test.wav"), 1, 1)], train.Preparation(adaptive=True)
                )
            select.assert_not_called()

    def test_background_music_excludes_speech(self):
        scores = {"Music": 0.01, "Speech": 0.99, "Laughter": 0, "Singing": 0}
        self.assertTrue(train.is_speech(scores))
        self.assertFalse(train.is_speech({**scores, "Music": 0.7}))

    def test_split_keeps_files_disjoint_and_ignores_duplicates_and_other_voices(self):
        rows = [
            {
                "source": name,
                "sha256": f"{name}-{i}",
                "samples": train.RATE,
                "hz": 210 + i,
                "scores": {"Speech": 0.98},
                "vector": [1.0, 0.0],
            }
            for name, count in zip("abc", (9, 8, 4))
            for i in range(count)
        ]
        pool = rows + [
            dict(rows[0], source="duplicate"),
            dict(rows[1], source="other", sha256="bad", vector=[0.0, 1.0]),
        ]
        chosen, sets = train.split_recordings(pool)
        self.assertEqual(train.split_recordings(pool[::-1]), (chosen, sets))
        self.assertEqual({r["source"] for r in chosen}, {"a"})
        self.assertEqual([r["source"] for r in sets["select"]], ["b"] * 6)
        self.assertEqual([r["source"] for r in sets["check"]], ["c"] * 2)
        self.assertEqual(train.split_recordings(rows[:9])[1], {})
        self.assertEqual(set(train.split_recordings(rows[:17])[1]), {"select"})

    def test_summary_has_fixed_size_without_source_names_or_trials(self):
        result = {
            "voice": "demo",
            "seconds": 120,
            "source_count": 1000,
            "recordings": {"private.mp3": {"excluded": True}},
            "source_seconds": {f"private-{i}.mp3": 1 for i in range(120)},
            "register_seconds": {"中間": 120},
            "trials": [{"text": "private"}],
        }
        self.assertEqual(
            train.summary(result),
            "demo  120.00秒  採用音源 120/1000  低め 0.0秒 / 中間 120.0秒 / 高め 0.0秒  背景音で除外 1本",
        )

    @patch.object(train.speak, "worker")
    def test_prompts_reach_render_and_closest_takes_win(self, worker):
        prompts = []

        def render(lines, plan, speed, wav, **options):
            (prompt,) = plan.instructions
            prompts.append(prompt)
            hz = 220 if "低め" in prompt else 300
            sf.write(
                wav, np.sin(2 * np.pi * hz * np.arange(96000) / 48000) * 0.1, 48000
            )

        with TemporaryDirectory() as root, patch.object(train.speak, "render", render):
            result = train.tune(Voice("test"), Path(root), (220, 0), high_hz=250)
        worker.assert_called_once()
        worker.return_value.close.assert_called_once()
        self.assertEqual(len(set(prompts)), 3)
        self.assertIn("低め", result["instructions"])

    @patch.object(train.speak, "worker")
    def test_timing_preserves_pitch_and_checks_suggestion_like_other_prompts(
        self, worker
    ):
        with (
            TemporaryDirectory() as root,
            patch.object(train, "sample"),
            patch.object(train, "read_audio", return_value=np.zeros(48000)),
            patch.object(
                train,
                "try_features",
                side_effect=[
                    {
                        "seconds": 1,
                        "span": 0,
                        "hz": hz,
                        "ripple": 0.2,
                        "high_share": 0.1,
                    }
                    for hz in [220, 330, 220, 220]
                    for _ in range(2)
                ],
            ),
            patch.object(
                train, "pause_seconds", side_effect=[0, 0, 0.2, 0.2, 0, 0, 0.15, 0.15]
            ),
        ):
            result = train.tune(
                Voice("test"),
                Path(root),
                (220, 0),
                high_hz=250,
                pause_target=0.2,
                suggestion="一息ついて話す。",
            )
        self.assertEqual(result["instructions"], "一息ついて話す。")
        self.assertEqual(result["preview"], "trial-3-0.wav")
        self.assertEqual(len(result["trials"]), 4)

    @patch.object(train.speak, "worker")
    def test_stages_reuse_the_voice_without_source_audio(self, worker):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "recordings/test"
            source.mkdir(parents=True)
            for name in "abcde":
                (source / f"{name}.wav").touch()

            def analyze(_path, cache, *args):
                if _path.name == "d.wav":
                    return [], None
                cache.mkdir(parents=True, exist_ok=True)
                sf.write(cache / "clip.wav", np.zeros(48000), 48000)
                return [
                    {
                        "clip": "clip.wav",
                        "sha256": "a.wav" if _path.name == "e.wav" else _path.name,
                        "samples": 48000,
                        "vector": [1.0],
                        "scores": {"Speech": 1},
                        "hz": 220,
                        "span": 0,
                    }
                ], None

            def encode(cmd, **kwargs):
                self.assertEqual(cmd[1:4], ["voice", "--model", "pdd4.gguf"])
                cmd[-1].write_bytes(b"GGUFdemo")

            with (
                patch("voices.OUTPUT", root),
                patch("voices.VOICES", root),
                patch.object(train, "RECORDINGS", root / "recordings"),
                patch.object(train, "OUTPUT", root),
                patch.object(train, "VOICES", root),
                patch.object(train, "analyze", side_effect=analyze) as analysis,
                patch.object(
                    train.speak.speech_models, "resolve", return_value=("pdd4.gguf", [])
                ),
                patch.object(train.subprocess, "run", side_effect=encode) as encoder,
                patch.object(train, "sample") as sample,
                patch.object(train, "read_audio", return_value=np.zeros(48000)),
                patch.object(
                    train,
                    "try_features",
                    return_value={
                        "hz": 220,
                        "span": 0,
                        "seconds": 1,
                        "ripple": 0.2,
                        "high_share": 0.1,
                        "p90_hz": 240,
                    },
                ),
            ):
                train.train("test", train.snapshot(source), train.Preparation())
                self.assertEqual((root / ".default").read_text().strip(), "test")
                sample.assert_called_once()
                first = next((root / "test/training").glob("run-*"))
                self.assertEqual(
                    json.loads((first / "result.json").read_text())["source_roles"],
                    {
                        "a.wav": "check",
                        "b.wav": "select",
                        "c.wav": "reference",
                        "d.wav": "no_clip",
                        "e.wav": "unused",
                    },
                )
                (source / "a.wav").unlink()
                with self.assertRaises(ValueError):
                    train.advance(first, 3, None)
                train.advance(first, 2, "ためらい")
                second = next(f for f in first.parent.glob("run-*") if f != first)
                report = json.loads((second / "result.json").read_text())
                self.assertEqual(
                    report["trials"][-1]["instructions"],
                    "落ち着いた声で、少したどたどしく話す。",
                )
                third = train.advance(second, 3, None)
                for run in (first, second, third):
                    version = json.loads((run / "result.json").read_text())["voice"]
                    for role in ("select", "check"):
                        files = list(
                            (root / version / "references" / role).glob("*.wav")
                        )
                        self.assertEqual(len(files), 1)
                        self.assertEqual(sf.info(files[0]).frames, 48000)
                encoder.assert_called_once()
                self.assertEqual(analysis.call_count, 5)
                for name in ["test", "test-v2", "test-v3"]:
                    self.assertEqual((root / f"{name}.gguf").read_bytes(), b"GGUFdemo")
                    self.assertEqual(train.load_voice(name).high_hz, 240)
                    self.assertEqual(
                        train.load_voice(name).instructions, Voice("test").instructions
                    )

    def test_promotion_requires_similarity_and_two_improvements(self):
        old = {
            "similarity": 0.96,
            "delivery_error": 2,
            "pause_error": 0.1,
            "ripple": 0.4,
            "max_ripple": 0.55,
            "high_excess": 0.1,
        }
        self.assertTrue(train.rejections(old, old))
        self.assertTrue(train.rejections(old, dict(old, similarity=0.98, ripple=0.3)))
        better = dict(old, delivery_error=np.float64(1.5), ripple=0.3)
        self.assertEqual(train.rejections(old, better), [])
        for key in ("ripple", "max_ripple", "high_excess"):
            bad = dict(better, pause_error=0.05)
            bad[key] = old[key] + 0.01
            self.assertIn(key, train.rejections(old, bad))
        self.assertTrue(train.rejections(old, dict(better, similarity=0.95)))

    @patch.object(train.speak, "worker")
    def test_tune_skips_closest_prompt_when_one_line_is_too_high(self, worker):
        values = [
            {"hz": hz, "span": 0, "seconds": 1, "ripple": 0.3, "high_share": high}
            for hz, high in [
                (270, 0.05),
                (270, 0.1),
                (220, 0.05),
                (220, 0.4),
                (230, 0.1),
                (230, 0.05),
            ]
        ]
        with (
            TemporaryDirectory() as root,
            patch.object(train, "sample"),
            patch.object(train, "read_audio", return_value=np.zeros(48000)),
            patch.object(train, "try_features", side_effect=values),
        ):
            result = train.tune(Voice("test"), Path(root), (220, 0), high_hz=310)
        self.assertEqual(result["preview"], "trial-2-0.wav")
        self.assertEqual(result["trials"][1]["rejected"], ["high_excess"])

    @patch.object(train.speak, "worker")
    def test_bright_tuning_changes_only_calls_and_tests_unseen_lines(self, worker):
        v = Voice("demo", instructions="普段の声。", high_hz=360)
        calls = []

        def render(lines, plan, speed, wav, **kw):
            calls.append((lines[0], plan.instructions[0], speed, kw))
            hz = 280 if "笑いながら" in plan.instructions[0] else 250
            sf.write(
                wav, np.sin(2 * np.pi * hz * np.arange(48000) / 48000) * 0.1, 48000
            )

        with TemporaryDirectory() as tmp, patch.object(train.speak, "render", render):
            result = train.tune(
                v,
                Path(tmp),
                (280, 0),
                high_hz=360,
                bright=True,
                suggestion=train.GOALS["明るめ"],
            )
            self.assertEqual(result["instructions"], v.instructions)
            self.assertIn("笑いながら", result["bright_instructions"])
            root = Path(tmp)
            run = root / "run"
            run.mkdir()
            (run / "voice.gguf").write_bytes(b"GGUF")
            with (
                patch("voices.VOICES", root),
                patch.object(train, "VOICES", root),
                patch.object(train, "summary", return_value="demo"),
            ):
                train.install(v, run, dict(result, stage=2))
                saved = train.load_voice("demo")
            self.assertEqual(saved.expressive, v.expressive)
            self.assertEqual(saved.bright_prompt, result["bright_instructions"])
            seen = {c[0] for c in calls}
            calls.clear()
            ref = {
                "bright_target": (280, 0),
                "target_hz": 280,
                "target_span": 0,
                "target_pause": 0,
                "high_hz": 360,
            }
            with patch.object(train, "Speaker") as speaker:
                speaker.score.return_value = 0.95
                report = train.evaluate(
                    saved, speaker, ref, Path(tmp), "current", bright=True
                )
            self.assertEqual(len(report["takes"]), 5)
            self.assertFalse(seen.intersection(c[0] for c in calls))
            self.assertEqual(
                {c[1] for c in calls}, {v.instructions, saved.bright_prompt}
            )
            for _, _, speed, kw in calls:
                self.assertTrue(kw["bright"])
                self.assertTrue(kw["check_articulation"])
                self.assertEqual(kw["style"], "[excited, playful] ")
                self.assertEqual(speed, 1.04)

    def test_bright_comparison_matches_cli_for_voice_without_reference_pitch(self):
        with (
            patch.object(train.speak, "render") as render,
            patch.object(train.speak, "finish_single_voice") as finish,
        ):
            train.sample(
                Voice("test"),
                "呼びかける。",
                "こんにちは！",
                7,
                Path("unused.wav"),
                bright=True,
            )
            self.assertIsNone(render.call_args.args[1].instructions)
            self.assertFalse(render.call_args.kwargs["check_articulation"])
            self.assertFalse(render.call_args.kwargs["bright"])
            finish.assert_not_called()

    def test_comparison_promotes_then_retains_and_preserves_best_on_error(self):
        with (
            TemporaryDirectory() as temp,
            patch("voices.VOICES", Path(temp)),
            patch.object(train, "prepare_model"),
            patch.object(train, "Speaker") as speaker,
            patch.object(train, "evaluate") as evaluate,
        ):
            root = Path(temp)
            first = root / "first"
            first.mkdir()
            train.save(first / "result.json", {"references": {}})
            train.save(first / "selection.json", [{"samples": 48000}])
            sf.write(
                first / "reference.wav",
                np.sin(2 * np.pi * 220 * np.arange(48000) / 48000),
                48000,
            )

            def score(name, error):
                return {
                    "voice": name,
                    "takes": [{"file": "sample.wav"}],
                    "metrics": {
                        "similarity": 0.96,
                        "delivery_error": error,
                        "pause_error": error,
                        "ripple": 0.3,
                        "max_ripple": 0.35,
                        "high_excess": 0.1,
                    },
                }

            current = Voice("current")
            current.file.write_bytes(b"GGUFbase")
            for name, error in [("better", 0.05), ("worse", 0.2), ("failed", None)]:
                folder = root / name
                folder.mkdir()
                train.save(folder / "result.json", {"voice": name})
                (root / f"{name}.gguf").write_bytes(b"GGUF" + name.encode())
                if name == "worse":
                    train.save(
                        first / "result.json",
                        {"references": {"select": [{}], "check": [{}]}},
                    )
                    for role in ("select", "check"):
                        path = first / "references" / role
                        path.mkdir(parents=True)
                        (path / "001.wav").touch()
                if error is None:
                    evaluate.side_effect = ValueError("missing pitch")
                    with self.assertRaises(ValueError):
                        train.compare(first, folder, current)
                else:
                    evaluate.side_effect = [
                        score(current.name, 0.1),
                        score(name, error),
                    ]
                    train.compare(first, folder, current)
                if name == "worse":
                    speaker.assert_called_with([first / "references/select/001.wav"])
                current = train.best_voice(root, "current")
                self.assertEqual(current.name, "better")

    def test_only_identical_voice_and_settings_share_samples(self):
        with TemporaryDirectory() as temp, patch("voices.VOICES", Path(temp)):
            a, b = Voice("a"), Voice("b")
            a.file.write_bytes(b"GGUFone")
            b.file.write_bytes(b"GGUFtwo")
            self.assertFalse(train.same_synthesis(a, b))
            b.file.write_bytes(a.file.read_bytes())
            self.assertFalse(
                train.same_synthesis(a, Voice("b", instructions="別の話し方"))
            )
            self.assertTrue(train.same_synthesis(a, b))
            root = Path(temp)
            (root / "current-0.wav").write_bytes(b"audio")
            old = {"takes": [{"file": "current-0.wav"}], "metrics": {"similarity": 0.9}}
            new = train.reuse_evaluation(old, "b", root)
            self.assertEqual((root / new["takes"][0]["file"]).read_bytes(), b"audio")
            self.assertEqual(old["takes"][0]["file"], "current-0.wav")
            self.assertEqual(new["metrics"], old["metrics"])

    def test_growth_reuses_successful_voice_settings(self):
        with (
            TemporaryDirectory() as temp,
            patch.object(train, "OUTPUT", Path(temp)),
            patch("voices.VOICES", Path(temp)),
            patch.object(train, "train") as build,
            patch.object(train, "advance"),
            patch.object(train, "snapshot", return_value=[]),
            patch.object(train, "compare") as compare,
        ):
            root = Path(temp) / "demo/training"
            root.mkdir(parents=True)
            train.save(root / "best.json", {"voice": "demo-v4"})
            (Path(temp) / "demo-v4.gguf").write_bytes(b"GGUFtest")
            (Path(temp) / "demo-v4.toml").write_text('instructions = "ゆっくり話す。"')
            train.grow("demo", [], train.Preparation(), None)
            self.assertEqual(
                build.call_args.kwargs["template"].instructions, "ゆっくり話す。"
            )
            self.assertEqual(compare.call_args.args[2].name, "demo-v4")

    def test_watch_waits_for_stable_files_and_skips_completed_input(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "recordings/test"
            source.mkdir(parents=True)
            (source / "a.MP3").write_bytes(b"audio")
            (source / "notes.txt").touch()
            (root / "test/training").mkdir(parents=True)

            def tick(_):
                nonlocal ticks
                ticks += 1
                if ticks == 1 and not run.called:
                    (source / "a.MP3").write_bytes(b"longer")
                if ticks == 4:
                    raise StopIteration

            with (
                patch("voices.OUTPUT", root),
                patch.object(train, "OUTPUT", root),
                patch.object(train, "RECORDINGS", root / "recordings"),
                patch.object(train, "train") as run,
                patch("sys.argv", ["train_voice.py", "test", "--watch"]),
                patch.object(train.time, "sleep", tick),
            ):
                for _ in range(2):
                    ticks = 0
                    with self.assertRaises(StopIteration):
                        train.main()
            run.assert_called_once_with(
                "test", train.snapshot(source), train.Preparation()
            )
            state = json.loads(
                (root / "test/training/watched-solo-raw.json").read_text()
            )
            self.assertEqual(len(state), 1)
            self.assertEqual(state[0][:2], ["a.MP3", 6])
