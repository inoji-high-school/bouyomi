import argparse
import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from voices import add_voice_option, load_voice, set_default, voice_names


class VoiceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.enterContext(patch("voices.VOICES", self.folder))
        self.enterContext(patch("voices.OUTPUT", self.folder / "output"))
        (self.folder / "other.gguf").write_bytes(b"GGUF")

    def test_voice_is_discovered_without_a_profile(self):
        (self.folder / "other.gguf.sig").touch()
        (self.folder / "none.gguf").touch()
        (self.folder / "other.toml").write_text('style = "happy"')
        self.assertEqual(list(voice_names()), ["other"])
        self.assertEqual(load_voice("other").prefix, "[happy] ")
        (self.folder / "other.toml").unlink()
        (self.folder / "default.toml").write_text('style = "sad"')
        other = load_voice("other")
        self.assertEqual(other.prefix, "")
        self.assertEqual(other.whisper_prompt, "")
        self.assertEqual(other.file, self.folder / "other.gguf")
        self.assertEqual(other.references, self.folder / "output/other/references")
        self.assertEqual(other.output, self.folder / "output/other")

    def test_disable_default_prompts_per_length(self):
        path = self.folder / "other.toml"
        path.write_text("instructions = false")
        voice = load_voice("other")
        self.assertIsNone(voice.instructions)
        self.assertTrue(voice.long_instructions)
        path.write_text("instructions = false\nlong_instructions = false")
        self.assertIsNone(load_voice("other").long_instructions)

    def test_no_implicit_personal_voice(self):
        parser = argparse.ArgumentParser()
        add_voice_option(parser)
        for name in ("none", "default"):
            (self.folder / f"{name}.toml").write_text('style = "sad"')
            (self.folder / f"{name}.gguf").write_bytes(b"GGUF")
        model = parser.parse_args([]).voice
        self.assertEqual(model.name, "none")
        self.assertEqual(model.prefix, "")
        self.assertEqual(model.output, self.folder / "output")
        self.assertEqual(
            parser.parse_args(["--voice", "default"]).voice.prefix, "[sad] "
        )

    def test_first_registration_and_explicit_choice(self):
        (self.folder / "added.gguf").write_bytes(b"GGUF")

        def selected(*args):
            parser = argparse.ArgumentParser()
            add_voice_option(parser)
            return parser.parse_args(args).voice.name

        set_default("other", first_only=True)
        set_default("added", first_only=True)
        self.assertEqual(selected(), "other")
        self.assertEqual(selected("--voice", "added"), "added")
        self.assertEqual(selected(), "other")
        with self.assertRaises(ValueError):
            set_default("missing")
        self.assertEqual(selected(), "other")
        set_default("added")
        self.assertEqual(selected(), "added")
        (self.folder / "added.gguf").unlink()
        with patch("sys.stderr", StringIO()), self.assertRaises(SystemExit):
            selected()
        self.assertEqual(selected("--voice", "other"), "other")

    def test_invalid_voice_fails_instead_of_selecting_the_default(self):
        (self.folder / "default.gguf").write_bytes(b"GGUF")
        (self.folder / "pointer.gguf").write_text(
            "version https://git-lfs.github.com/spec/v1"
        )
        parser = argparse.ArgumentParser()
        add_voice_option(parser)
        for name in ["missing", "none", "pointer", "../other", "other.gguf", "a=b", ""]:
            with (
                self.subTest(name=name),
                patch("sys.stderr", StringIO()),
                self.assertRaises(SystemExit),
            ):
                parser.parse_args(["--voice", name])

    def test_voice_loads_pitch_reference(self):
        (self.folder / "other.toml").write_text("high_hz = 365.25")
        self.assertEqual(load_voice("other").high_hz, 365.25)

    def test_profile_cannot_redirect_files_or_inject_tags(self):
        for text in [
            'name = "other"',
            "instructions = 2",
            'style = "[calm]"',
            'unknown = "x"',
            "high_hz = true",
            "high_hz = nan",
            "high_hz = 0",
        ]:
            with self.subTest(text=text):
                (self.folder / "other.toml").write_text(text)
                with self.assertRaises(ValueError):
                    load_voice("other")
