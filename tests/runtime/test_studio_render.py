import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import soundfile as sf

from delivery import PROFILES, custom_profile
from studio import run
from studio_render import prepare


class TestStudioRender(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("voices.VOICES", self.root))
        (self.root / ".default").write_text("local")
        (self.root / "local.gguf").write_bytes(b"GGUF")

    def test_registered_voice_and_dictionary_with_explicit_overrides(self):
        script = {
            "lines": [
                {"id": "a", "text": "Codexです。"},
                {
                    "id": "b",
                    "text": "[soft inhale]",
                    "nonverbal": True,
                    "voice": "none",
                },
                {"id": "c", "text": "また明日。", "continue_from": "a", "speed": 0.87},
            ]
        }
        rows, _, _ = prepare(script, PROFILES["radio"], self.root, None)
        self.assertEqual(rows[0]["voice_file"], str(self.root / "local.gguf"))
        self.assertEqual(rows[0]["expected"], "コーデックスです。")
        self.assertIn("コーデックス", rows[0]["text"])
        self.assertEqual(rows[1]["text"], "[soft inhale]")
        self.assertNotIn("voice_file", rows[1])
        self.assertEqual(rows[1]["asr"], "haas-ja-v1.5")
        self.assertEqual(rows[2]["continue_from"], "a")
        self.assertEqual(rows[2]["speed"], 0.87)
        remote, _, _ = prepare(
            script, PROFILES["radio"], self.root, "http://localhost:1234"
        )
        self.assertEqual(remote[0]["voice"], "local")
        self.assertNotIn("voice_file", remote[0])
        self.assertNotIn("model", remote[0])

    def test_optional_model_uses_its_own_voice_and_controls(self):
        model = self.root / "Drama.gguf"
        model.touch()
        (self.root / "Drama.gguf.json").touch()
        for kind, marker in [("drama", "[囁き]"), ("v4", "👂")]:
            profile = custom_profile(
                {
                    "model": kind,
                    "base": "asmr",
                    "gguf": str(model),
                    "voice_file": "local.gguf",
                },
                self.root,
            )
            line = {"id": "first", "text": "Codexです。"}
            rows, _, _ = prepare({"lines": [line]}, profile, self.root, None)
            row = rows[0]
            self.assertEqual(row["model"], str(model))
            self.assertEqual(row["voice_file"], str(self.root / "local.gguf"))
            self.assertEqual(row["text"], marker + " コーデックスです。")
            self.assertEqual("speed" in row, kind == "v4")
            self.assertEqual("instructions" in row, kind == "v4")
            with self.assertRaises(ValueError):
                prepare(
                    {"lines": [{**line, "continue_from": "old"}]},
                    profile,
                    self.root,
                    None,
                )

    def test_drama_batch_converts_rate_without_changing_raw_take(self):
        output = self.root / "mixed"
        model = self.root / "drama.gguf"
        model.touch()
        (self.root / "drama.gguf.json").touch()
        profile = custom_profile({"model": "drama", "gguf": str(model)}, self.root)

        def batch(args, check, **kwargs):
            if "--out-dir" in args:
                takes = output / "takes"
                takes.mkdir()
                sf.write(takes / "1.wav", np.zeros(44100), 44100)

        with (
            patch("studio_render.resolve_profile", return_value=profile),
            patch("studio_render.subprocess.run", side_effect=batch),
        ):
            run(
                ["render", "--profile", "drama", "--out-dir", str(output), "おはよう。"]
            )
        self.assertEqual(sf.info(output / "takes/1.wav").samplerate, 44100)
        info = sf.info(output / "selected/1.wav")
        self.assertEqual((info.samplerate, info.frames), (48000, 48000))

    def test_mix_settings_reach_timeline(self):
        path = self.root / "script.json"
        path.write_text(
            json.dumps(
                {
                    "lines": [
                        {"id": "a", "text": "こんばんは。"},
                        {
                            "id": "b",
                            "text": "また明日。",
                            "crossfade_ms": 20,
                            "gain_db": -1,
                        },
                    ]
                }
            )
        )
        output = self.root / "result"

        def batch(args, check, **kwargs):
            if "--out-dir" in args:
                takes = output / "takes"
                takes.mkdir()
                for name in ("a", "b"):
                    sf.write(takes / f"{name}.wav", np.ones(4800) * 0.1, 48000)

        with patch("studio_render.subprocess.run", side_effect=batch):
            run(
                [
                    "render",
                    "--profile",
                    "radio",
                    "--script",
                    str(path),
                    "--out-dir",
                    str(output),
                ]
            )
        clip = json.loads((output / "timeline.json").read_text())["clips"][1]
        self.assertEqual(
            clip,
            {"id": "b", "file": "selected/b.wav", "crossfade_ms": 20, "gain_db": -1},
        )

    def test_rejected_batch_never_assembled(self):
        dest = self.root / "failed"
        with (
            patch(
                "studio_render.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "batch"),
            ) as execute,
            self.assertRaises(subprocess.CalledProcessError),
        ):
            run(
                [
                    "render",
                    "--profile",
                    "radio",
                    "--out-dir",
                    str(dest),
                    "こんにちは。",
                ]
            )
        self.assertEqual(execute.call_count, 1)
        self.assertFalse((dest / "master.wav").exists())
