import unittest
from unittest.mock import patch

from studio import ROOT, run


class TestStudio(unittest.TestCase):
    @patch.dict("os.environ", BOUYOMI_SPEECH="/tmp/test speech")
    @patch("studio.os.execvp")
    def test_models_and_arguments_pass_through_without_shell(self, execute):
        for model in ("irodori-tts-mf", "/tmp/Drama-3-Japanese Q4_K.gguf"):
            argv = ["tts", model, "-o", "test.wav", "--", "[囁き]そばにいるよ。"]
            run(argv)
            execute.assert_called_with("/tmp/test speech", ["/tmp/test speech", *argv])

    @patch("studio.os.execvp")
    def test_pinned_tools_resolve_outside_cwd(self, execute):
        for cmd, file in (
            ("audit", "audit-take"),
            ("batch", "batch-tts"),
            ("assemble", "assemble-asmr"),
            ("make-voice", "make-voice"),
        ):
            run([cmd, "--help"])
            program, argv = execute.call_args.args
            self.assertEqual(program, "node")
            path = ROOT / f"vendor/japanese-tts-asmr/scripts/{file}.mjs"
            self.assertTrue(path.is_file())
            self.assertEqual(argv[1], str(path))
            self.assertEqual(argv[-1], "--help")
        with self.assertRaises(ValueError):
            run(["../other", "--help"])
