import json
import signal
import subprocess
import unittest
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from speak import (
    ROOT,
    Phrasing,
    StreamWorker,
    encode_mp3,
    float_samples,
    main,
    ordered_pcm,
    output_path,
    phrasing,
    render,
    sentence_input,
    split_text,
    stream_audio,
    stream_segments,
    worker,
)
from voices import Voice


def pcm_reply(pcm):
    import numpy as np

    def speak(text, voice, *, on_chunk=None, **options):
        if on_chunk is None:
            return pcm, None
        values = np.frombuffer(pcm, "<i2").astype("float32")
        if options.get("repair_pauses") == "trim":
            ramp = np.linspace(0, 1, 240)
            values[:240] *= ramp
            values[-240:] *= ramp[::-1]
        adjusted = np.floor(values * options["file_gain"]).astype("<i2").tobytes()
        for start in range(0, len(adjusted), 96000):
            on_chunk(adjusted[start : start + 96000])
        return b"", None

    return speak


class TestSpeech(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("voices.VOICES", Path(folder)))
        self.profile = self.enterContext(
            patch("speak.default_profile", return_value="standard")
        )

    def test_old_voice_settings_do_not_direct_default_speech(self):
        voice = Voice("default")
        voice.file.write_bytes(b"GGUF")
        voice.file.with_name(".default").write_text("default")
        config = voice.file.with_suffix(".toml")
        legacy = (
            'style = "calm"\ninstructions = "低く。"\nlong_instructions = "静かに。"'
        )
        config.write_text(legacy)
        with patch("speak.worker") as worker, patch("speak.os.chdir"):
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.side_effect = pcm_reply(b"\x00\x10" * 4800)
            for i, flags in enumerate(
                (
                    [],
                    ["--turbo"],
                    ["--voice", "default", "--turbo"],
                    ["--instructions", "明るく。", "--style", "happy"],
                )
            ):
                target = voice.file.with_name(f"sample{i}.wav")
                lines = ["あ" * 49, "い" * 50]
                argv = ["bouyomi", *flags, "\n".join(lines), "-o", str(target)]
                with self.subTest(flags=flags), patch("sys.argv", argv):
                    engine.speak.reset_mock()
                    main()
                    self.assertEqual(engine.speak.call_count, 2)
                    for line, call in zip(
                        lines, engine.speak.call_args_list, strict=True
                    ):
                        if "--instructions" in flags:
                            self.assertEqual(call.args, ("[happy] " + line, "default"))
                            self.assertEqual(call.kwargs["instructions"], "明るく。")
                        else:
                            self.assertEqual(call.args, (line, "default"))
                            self.assertNotIn("instructions", call.kwargs)
        self.assertEqual(config.read_text(), legacy)

    def test_turbo_stream_ignores_saved_prompts_on_the_selected_default(self):
        voice = Voice("demo")
        voice.file.write_bytes(b"GGUF")
        voice.file.with_name(".default").write_text("demo")
        voice.file.with_suffix(".toml").write_text(
            'style = "calm"\ninstructions = "静かに。"'
        )
        engine = Mock(rate=48000)
        engine.speak.return_value = (b"\x01\x00", None)
        with (
            patch("sys.argv", ["bouyomi", "--turbo", "--stream"]),
            patch("sys.stdin", StringIO("こんにちは。")),
            patch("sys.stdout") as output,
            patch("speak.worker", return_value=engine),
            patch("speak.os.chdir"),
        ):
            output.isatty.return_value = False
            output.buffer = BytesIO()
            main()
        self.assertEqual(engine.speak.call_args.args, ("こんにちは。", "demo"))
        self.assertNotIn("instructions", engine.speak.call_args.kwargs)
        self.assertEqual(output.buffer.getvalue(), b"\x01\x00")

    def test_private_pdd_stream_selects_fast_decoder_and_respects_explicit_style(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.ROOT", Path(tmp)),
            patch("speak.os.chdir"),
            patch.dict("sys.modules", irodori_worker=Mock()) as modules,
        ):
            voice = Voice("default")
            voice.file.write_bytes(b"GGUF")
            model = Path(tmp) / "models/pdd2-test.gguf"
            model.parent.mkdir()
            model.write_bytes(b"model")
            model.with_suffix(".json").write_text('{"mean":3,"weights":{}}')
            (model.parent / "default-rf.gguf").symlink_to(model.name)
            launch = modules["irodori_worker"].Worker
            engine = launch.return_value
            engine.rate = 48000
            samples = (1, 4096, -4096, 0)
            pcm = b"".join(v.to_bytes(2, "little", signed=True) for v in samples)
            engine.speak.return_value = (pcm, None)
            line = "それで、ふたりでさんぽにいった。"
            for flags in ([], ["--turbo"], ["--style", "happy"]):
                with (
                    self.subTest(flags=flags),
                    patch(
                        "sys.argv",
                        ["bouyomi", "--voice", "default", "--stream", *flags],
                    ),
                    patch("sys.stdin", StringIO(line)),
                    patch("sys.stdout") as output,
                ):
                    output.isatty.return_value = False
                    output.buffer = BytesIO()
                    main()
                    command = launch.call_args.args[0]
                    self.assertEqual(
                        command[2:5],
                        [str(model.resolve()), "--codec-decoder", "fast-24k"],
                    )
                    self.assertIn("int8", command)
                    expected = (
                        "[happy] " + line
                        if "--style" in flags
                        else line.replace("ふたり", "[excited, pitch lifts]ふたり")
                    )
                    self.assertEqual(engine.speak.call_args.args, (expected, "default"))
                    # Standard streaming applies the file gain. Turbo streams raw samples.
                    gain = 1 if "--turbo" in flags else 10 ** (-3.5 / 20)
                    expected_pcm = b"".join(
                        int(v * gain // 1).to_bytes(2, "little", signed=True)
                        for v in samples
                    )
                    self.assertEqual(output.buffer.getvalue(), expected_pcm)

    def test_plain_private_pdd_keeps_standard_and_turbo_text_unmarked(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.ROOT", Path(tmp)),
            patch("speak.os.chdir"),
            patch("irodori_worker.Worker") as launch,
        ):
            Voice("default").file.write_bytes(b"GGUF")
            model = Path(tmp) / "models/pdd2-test-plain.gguf"
            model.parent.mkdir()
            model.write_bytes(b"model")
            (model.parent / "default-rf.gguf").symlink_to(model.name)
            engine = launch.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x01\x00" * 4, None)
            line = "それで、ふたりでさんぽにいった。"
            for flags in ([], ["--turbo"]):
                with (
                    self.subTest(flags=flags),
                    patch(
                        "sys.argv",
                        ["bouyomi", "--voice", "default", "--stream", *flags],
                    ),
                    patch("sys.stdin", StringIO(line)),
                    patch("sys.stdout") as output,
                ):
                    output.isatty.return_value = False
                    output.buffer = BytesIO()
                    main()
                    command = launch.call_args.args[0]
                    self.assertEqual(
                        command[2:5],
                        [str(model.resolve()), "--codec-decoder", "fast-24k"],
                    )
                    self.assertIn("int8", command)
                    self.assertEqual(engine.speak.call_args.args, (line, "default"))
                    self.assertNotIn("instructions", engine.speak.call_args.kwargs)

    def test_registered_default_uses_installed_rf_unless_model_is_explicit(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.ROOT", Path(tmp)),
            patch("speak.os.chdir"),
            patch("speak.finish_single_voice"),
            patch("speech_models.pull", return_value="stock.gguf"),
            patch.dict("sys.modules", irodori_worker=Mock()) as modules,
        ):
            voice = Voice("default")
            voice.file.write_bytes(b"GGUF")
            model = Path(tmp) / "models/default-rf.gguf"
            model.parent.mkdir()
            model.write_bytes(b"test")
            launch = modules["irodori_worker"].Worker
            engine = launch.return_value
            engine.rate = 48000
            engine.speak.side_effect = pcm_reply(b"\x00\x10" * 4800)
            for i, flags in enumerate(([], ["--turbo"], ["--pdd", "4"], ["--rf"])):
                output = str(Path(tmp) / f"{i}.wav")
                with (
                    self.subTest(flags=flags),
                    patch(
                        "sys.argv",
                        [
                            "bouyomi",
                            "--voice",
                            "default",
                            *flags,
                            "こんにちは。",
                            "-o",
                            output,
                        ],
                    ),
                ):
                    main()
                    command = launch.call_args.args[0]
                    self.assertEqual(
                        command[2], str(model.resolve()) if i < 2 else "stock.gguf"
                    )
                    if i < 2:
                        self.assertNotIn("--codec-decoder", command)
                        self.assertNotIn("--steps", command)
                    self.assertTrue(Path(output).is_file())

    def test_float_samples_matches_every_pcm16_value(self):
        import numpy as np

        values = np.arange(-32768, 32768, dtype="<i2")
        expected = values.astype(np.float32) / 32768
        for pcm in (values.tobytes(), bytearray(values.tobytes())):
            samples = float_samples(pcm)
            np.testing.assert_array_equal(samples, expected, strict=True)
            self.assertTrue(samples.flags.writeable)

    def test_cli_starts_engine_during_preparation_and_closes_on_import_failure(self):
        started, preparing = Event(), Event()
        engine = Mock(rate=48000)
        engine.speak.return_value = (bytes([1, 0]) * 4800, None)

        def preload():
            preparing.set()
            self.assertTrue(started.wait(5))
            raise ImportError("missing resampler")

        def launch(
            voice,
            *,
            decoder,
            pdd,
            fast,
            threads,
            turbo,
            resident,
            pack_int8,
            parallel,
            rf,
            private_model,
        ):
            self.assertIsNone(private_model)
            self.assertFalse(rf)
            self.assertEqual(pdd, 4)
            self.assertIsNone(decoder)
            started.set()
            self.assertTrue(preparing.wait(5))
            return engine

        with TemporaryDirectory() as temp:
            path = Path(temp) / "failed.wav"
            with (
                patch("speak.worker", side_effect=launch),
                patch("speak._prepare_reading", side_effect=preload),
                patch("speak.os.chdir"),
                patch(
                    "sys.argv",
                    [
                        "bouyomi",
                        "--no-match",
                        "--mode",
                        "gentle",
                        "ねえ。",
                        "-o",
                        str(path),
                    ],
                ),
                self.assertRaisesRegex(ImportError, "missing resampler"),
            ):
                main()
            engine.close.assert_called_once_with()
            engine.speak.assert_called_once()
            self.assertFalse(path.exists())

    @patch("speech_models.pull", return_value="mf.gguf")
    def test_worker_uses_model_without_loading_local_files(self, pull):
        launch = Mock()
        with patch.dict("sys.modules", irodori_worker=Mock(Worker=launch)):
            worker(Voice("none"), pdd=None)
        self.assertNotIn("--add-voice", launch.call_args.args[0])

    @patch("speech_models.pull", return_value="mf.gguf")
    def test_worker_registers_each_voice_before_synthesizing(self, pull):
        launch = Mock()
        with (
            TemporaryDirectory() as tmp,
            patch("voices.VOICES", Path(tmp)),
            patch.dict("sys.modules", irodori_worker=Mock(Worker=launch)),
        ):
            voices = [Voice("first"), Voice("second")]
            for voice in voices:
                voice.file.write_bytes(b"GGUF")
            worker(*voices, pdd=None)
            command = launch.call_args.args[0]
            registrations = [
                command[i + 1] for i, v in enumerate(command) if v == "--add-voice"
            ]
            self.assertEqual(registrations, [f"{v.name}={v.file}" for v in voices])
            self.assertNotIn("--decoder", command)

    @patch("speech_models.pull", return_value="mf.gguf")
    def test_optional_decoder_installs_once_and_preserves_base_model(self, pull):
        launch = Mock()
        with (
            TemporaryDirectory() as tmp,
            patch("speak.ROOT", Path(tmp)),
            patch.dict("sys.modules", irodori_worker=Mock(Worker=launch)),
            patch("speech_models.subprocess.run") as install,
        ):
            voice = Mock(name="test")
            worker(voice, pdd=None, decoder="dena-768")
            self.assertEqual(
                install.call_args.args[0][-2:],
                [Path(tmp) / "patches/decoder.py", "768"],
            )
            folder = Path(tmp) / "models"
            folder.mkdir()
            for variant in ("dena-768", "dena-384"):
                model = folder / f"{variant}.gguf"
                model.touch()
                worker(voice, pdd=None, decoder=variant)
                self.assertEqual(
                    launch.call_args.args[0][1:5],
                    ["worker", "mf.gguf", "--decoder", str(model)],
                )

            install.assert_called_once()

    @patch("speech_models.pull", return_value="pdd4.gguf")
    def test_pdd_selects_trained_steps_and_light_decoder(self, pull):
        launch = Mock()
        with (
            TemporaryDirectory() as tmp,
            patch("speak.ROOT", Path(tmp)),
            patch.dict("sys.modules", irodori_worker=Mock(Worker=launch)),
        ):
            v = Mock()
            folder = Path(tmp) / "models"
            folder.mkdir()
            worker(v, pdd=4, decoder="dena-768")
            self.assertEqual(
                launch.call_args.args[0][2:5],
                ["pdd4.gguf", "--codec-decoder", "w768-48k"],
            )
            worker(v, turbo=True, pdd=4, decoder="dena-384")
            self.assertEqual(
                launch.call_args.args[0][2:5],
                ["pdd4.gguf", "--codec-decoder", "w384-48k"],
            )
            pull.assert_called_with(Path(tmp), "pdd4")
            pull.reset_mock()
            for steps, decoder in [(4, "dena-768"), (2, "dena-384")]:
                model = folder / f"pdd{steps}.gguf"
                model.touch()
                light = folder / f"{decoder}.gguf"
                light.touch()
                worker(v, pdd=steps, decoder=decoder)
                cmd = launch.call_args.args[0]
                self.assertEqual(cmd[2:5], [str(model), "--decoder", str(light)])
                self.assertNotIn("--steps", cmd)

            pull.assert_not_called()

    @patch("speech_models.pull", side_effect=lambda root, variant: f"{variant}.gguf")
    def test_fast_decoder_uses_runtime_weights_without_dena_files(self, pull):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.ROOT", Path(tmp)),
            patch.dict("sys.modules", irodori_worker=Mock()) as modules,
        ):
            folder = Path(tmp) / "models"
            folder.mkdir()
            local = folder / "pdd2.gguf"
            local.touch()
            for steps, model in [(2, str(local)), (4, "pdd4.gguf"), (None, "mf.gguf")]:
                worker(Voice("none"), pdd=steps, decoder="fast-24k")
                cmd = modules["irodori_worker"].Worker.call_args.args[0]
                self.assertEqual(cmd[2:5], [model, "--codec-decoder", "fast-24k"])
                self.assertNotIn("--decoder", cmd)
            self.assertEqual(pull.call_count, 2)

    def test_fast_keeps_four_steps_and_disables_pause_retries(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.worker") as launch,
            patch("speak.os.chdir"),
            patch("speak.finish_single_voice"),
            patch("reread.shorter_pause_take") as retry,
        ):
            engine = launch.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x00\x10" * 4800, None)
            path = Path(tmp) / "fast.wav"
            with patch(
                "sys.argv",
                ["bouyomi", "--fast", "--threads", "2", "あ" * 35, "-o", str(path)],
            ):
                main()
            self.assertEqual(
                launch.call_args.kwargs,
                {
                    "fast": True,
                    "turbo": False,
                    "resident": False,
                    "pack_int8": False,
                    "parallel": 1,
                    "threads": 2,
                    "decoder": None,
                    "pdd": 4,
                    "rf": False,
                    "private_model": None,
                },
            )
            self.assertEqual(engine.speak.call_args.kwargs["speed"], 0.95)
            retry.assert_not_called()
            self.assertTrue(path.is_file())

    def test_previous_is_just_the_last_untrimmed_take_and_pronounced_text(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.worker") as launch,
            patch("speak.os.chdir"),
            patch("speak.finish_single_voice"),
        ):
            engine = launch.return_value
            engine.rate = 48000
            clips = [bytes([0, i]) * 4800 for i in (1, 2, 3)]
            engine.speak.side_effect = [(pcm, None) for pcm in clips]
            path = Path(tmp) / "continued.wav"
            with patch(
                "sys.argv",
                ["bouyomi", "--continue-lines", "≠ME。\n次。\n最後。", "-o", str(path)],
            ):
                main()
            requests = engine.speak.call_args_list
            self.assertNotIn("previous", requests[0].kwargs)
            self.assertEqual(
                requests[1].kwargs["previous"], ("ノットイコールミー。", clips[0])
            )
            self.assertEqual(requests[2].kwargs["previous"], ("次。", clips[1]))

    def test_balanced_uses_packed_four_steps_and_preserves_worker_timing(self):
        import wave

        with (
            TemporaryDirectory() as tmp,
            patch("speak.worker") as launch,
            patch("speak.finish_single_voice") as finish,
            patch("speak.os.chdir"),
        ):
            engine = launch.return_value
            engine.rate = 48000
            # The worker has already cropped against the unmodified signal.
            clip = b"\x00\x10" * 4800 + bytes(2 * 9600)
            engine.speak.return_value = (clip, None)
            path = Path(tmp) / "balanced.wav"
            with patch(
                "sys.argv",
                [
                    "bouyomi",
                    "--balanced",
                    "--decoder",
                    "dena-768",
                    "声。\n次。",
                    "-o",
                    str(path),
                ],
            ):
                main()
            self.assertTrue(launch.call_args.kwargs["pack_int8"])
            self.assertTrue(launch.call_args.kwargs["fast"])
            self.assertEqual(launch.call_args.kwargs["pdd"], 4)
            self.assertFalse(launch.call_args.kwargs["turbo"])
            finish.assert_called_once()
            self.assertEqual(
                [r.kwargs["repair_pauses"] for r in engine.speak.call_args_list],
                ["trim", "trim"],
            )
            with wave.open(str(path)) as f:
                self.assertEqual(
                    f.getnframes(), len(clip) + sum(phrasing(None, None, 2).pauses)
                )

    def test_fast_repair_reaches_saved_audio_without_worker_repair(self):
        import numpy as np
        import soundfile as sf

        with (
            TemporaryDirectory() as tmp,
            patch("speak.worker") as launch,
            patch("speak.finish_single_voice"),
            patch("speak.os.chdir"),
        ):
            engine = launch.return_value
            engine.rate = 48000
            pcm = np.full((80, 240), 8, dtype="<i2")
            pcm[:10] = 4000
            pcm[32:35] = 600
            engine.speak.return_value = (pcm.tobytes(), None)
            for i, flags in enumerate(
                (
                    [],
                    ["--balanced"],
                    ["--balanced", "--decoder", "fast-24k"],
                    ["--repair-pauses", "--decoder", "fast-24k"],
                )
            ):
                path = Path(tmp) / f"fast-{i}.wav"
                with patch(
                    "sys.argv",
                    ["bouyomi", *flags, "--seed", "42", "声。", "-o", str(path)],
                ):
                    main()
                self.assertNotIn("repair_pauses", engine.speak.call_args.kwargs)
                samples, rate = sf.read(path, dtype="int16")
                self.assertEqual(rate, 48000)
                self.assertEqual(samples.size, pcm.size)
                self.assertGreater(samples[0], 2000)
                self.assertEqual(samples[32 * 240], samples[20 * 240])

    def test_default_uses_balanced_and_full_selects_float_standard(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.worker") as launch,
            patch("speak.finish_single_voice") as finish,
            patch("speak.os.chdir"),
        ):
            engine = launch.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x00\x10" * 4800, None)
            for i, (flags, fast, endings) in enumerate(
                [
                    ([], True, True),
                    (["--balanced"], True, True),
                    (["--full"], False, False),
                ]
            ):
                launch.reset_mock()
                finish.reset_mock()
                path = Path(tmp) / f"default-{i}.wav"
                with patch(
                    "sys.argv", ["bouyomi", *flags, "声。\n次。", "-o", str(path)]
                ):
                    main()
                self.assertEqual(launch.call_args.kwargs["fast"], fast)
                self.assertEqual(launch.call_args.kwargs["pack_int8"], fast)
                self.assertEqual(launch.call_args.kwargs["pdd"], 4)
                self.assertFalse(launch.call_args.kwargs["turbo"])
                self.assertEqual(finish.call_args.kwargs["endings"], endings)

    def test_single_turbo_repair_preserves_the_whole_reply(self):
        engine = Mock(rate=48000)
        engine.speak.side_effect = pcm_reply(b"\x00\x10" * 4800)
        with TemporaryDirectory() as tmp:
            duration = render(
                ["声。"],
                Phrasing([42], [0, 0]),
                1.0,
                Path(tmp) / "clip.wav",
                voice=Voice("demo"),
                shared_engine=engine,
                turbo=True,
                decoder="dena-768",
                repair_pauses=True,
            )
            self.assertEqual(duration, 0.1)
            self.assertEqual(engine.speak.call_args.kwargs["repair_pauses"], "keep")

    def test_speed_and_continuation_reject_incompatible_requests(self):
        for flags in (
            ["--balanced", "--turbo"],
            ["--balanced", "--decoder", "dena-384"],
            ["--turbo", "--decoder", "fast-24k"],
            ["--retake", "--decoder", "fast-24k"],
            ["--match", "--decoder", "fast-24k"],
            ["--balanced", "--full"],
            ["--balanced", "--pdd", "2"],
            ["--balanced", "--mf"],
            ["--balanced", "--fast"],
            ["--repair-pauses", "--continue-lines"],
            ["--repair-pauses", "--retake"],
            ["--fast", "--mf"],
            ["--continue-lines", "--fast"],
            ["--continue-lines", "--pdd", "2"],
            ["--fast", "--match"],
            ["--threads", "0"],
            ["--fast", "--print-reading"],
        ):
            with (
                self.subTest(flags=flags),
                patch("sys.argv", ["bouyomi", *flags, "声。"]),
                self.assertRaises(SystemExit) as err,
            ):
                main()
            self.assertEqual(err.exception.code, 2)

    def test_muse_worker_uses_two_threads_and_explicit_precision(self):
        launch = Mock()
        with (
            TemporaryDirectory() as tmp,
            patch("speak.ROOT", Path(tmp)),
            patch.dict("sys.modules", irodori_worker=Mock(Worker=launch)),
            patch("speak.sys.platform", "linux"),
            patch("speak.os.uname", return_value=Mock(machine="x86_64")),
            patch("speak.os.process_cpu_count", return_value=4),
        ):
            folder = Path(tmp) / "models"
            folder.mkdir()
            for model in ("pdd4", "dena-768"):
                (folder / f"{model}.gguf").touch()
            for fast, threads, expected in [
                (False, None, ["f32", "--threads", "2"]),
                (True, 4, ["int8", "--threads", "4"]),
            ]:
                worker(Mock(), fast=fast, threads=threads)
                self.assertEqual(launch.call_args.args[0][-3:], expected)

    def test_explicit_resident_passes_each_model_and_precision(self):
        launch = Mock()
        with (
            TemporaryDirectory() as tmp,
            patch("speak.ROOT", Path(tmp)),
            patch.dict("sys.modules", irodori_worker=Mock(Worker=launch)),
            patch("resident.acquire") as acquire,
        ):
            folder = Path(tmp) / "models"
            folder.mkdir()
            for stem in ("pdd4", "pdd2", "dena-768", "dena-384"):
                (folder / f"{stem}.gguf").touch()
            for flags, steps, precision in [
                ({}, 4, "f32"),
                ({"fast": True}, 4, "int8"),
                ({"turbo": True}, 2, "int8"),
            ]:
                with self.subTest(flags=flags):
                    worker(Mock(), resident=True, **flags)
                    command = acquire.call_args.args[0]
                    self.assertIn(str(folder / f"pdd{steps}.gguf"), command)
                    self.assertEqual(
                        command[command.index("--precision") + 1], precision
                    )
            launch.assert_not_called()

    def test_resident_on_only_applies_automatically_to_turbo(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.worker") as launch,
            patch("speak.finish_single_voice") as finish,
            patch("speak.os.chdir"),
            patch("speak.ROOT", Path(tmp)),
        ):
            (Path(tmp) / "output").mkdir()
            (Path(tmp) / "output/.resident").touch()
            launch.return_value.rate = 48000
            launch.return_value.speak.side_effect = pcm_reply(bytes([1, 0]) * 4800)
            for i, (flags, keep) in enumerate(
                [
                    ([], False),
                    (["--fast"], False),
                    (["--balanced"], False),
                    (["--turbo"], True),
                    (["--resident"], True),
                    (["--balanced", "--resident"], True),
                ]
            ):
                path = Path(tmp) / f"resident-{i}.wav"
                with (
                    self.subTest(flags=flags),
                    patch("sys.argv", ["bouyomi", *flags, "声。", "-o", str(path)]),
                ):
                    finish.reset_mock()
                    main()
                    self.assertEqual(launch.call_args.kwargs["resident"], keep)
                    if "--balanced" in flags:
                        finish.assert_called_once_with(
                            finish.call_args.args[0], endings=True
                        )
                    elif "--turbo" not in flags:
                        finish.assert_called_once()

    def test_turbo_reply_matches_file_gain_without_loading_audio_packages(self):
        import array
        import wave

        engine = Mock(rate=48000)
        engine.speak.side_effect = pcm_reply(
            array.array("h", range(-32768, 32768)).tobytes() * 4
        )
        with TemporaryDirectory() as d:
            path = Path(d) / "voice.wav"
            plan = Phrasing([23], [480, 960], ["ゆっくり"], [0.88])

            def save(turbo):
                return render(
                    ["声。"],
                    plan,
                    1.0,
                    path,
                    voice=Voice("demo"),
                    shared_engine=engine,
                    pronounce=lambda _: "こえ。",
                    turbo=turbo,
                    style="[happy] ",
                )

            seconds = save(False)
            with wave.open(str(path)) as audio:
                expected = audio.readframes(audio.getnframes())
            path.unlink()
            with patch.dict("sys.modules", {"numpy": None, "soundfile": None}):
                self.assertEqual(save(True), seconds)
            with wave.open(str(path)) as audio:
                self.assertEqual(audio.readframes(audio.getnframes()), expected)
            plain, turbo = engine.speak.call_args_list
            self.assertEqual(plain.args, turbo.args)
            options = dict(turbo.kwargs)
            self.assertTrue(callable(options.pop("on_chunk")))
            self.assertEqual(options.pop("file_gain"), 10 ** (-3.5 / 20))
            self.assertEqual(options, plain.kwargs)

    def test_repaired_turbo_lines_match_fades_and_gaps_without_audio_imports(self):
        import array

        engine = Mock(rate=48000)
        # The last fade starts before the one-second chunk boundary.
        pcm = array.array("h", range(-24060, 24060)).tobytes()
        engine.speak.side_effect = pcm_reply(pcm)
        with TemporaryDirectory() as d:

            def save(turbo):
                dest = Path(d) / f"{turbo}.wav"
                duration = render(
                    ["一つ。", "二つ。"],
                    Phrasing([42, 43], [17, 121, 52]),
                    1.0,
                    dest,
                    voice=Voice("demo"),
                    shared_engine=engine,
                    pronounce=lambda line: line,
                    turbo=turbo,
                    decoder="dena-768",
                    repair_pauses=True,
                )
                return duration, dest.read_bytes()

            expected = save(False)
            with patch.dict("sys.modules", {"numpy": None, "soundfile": None}):
                self.assertEqual(save(True), expected)
            calls = engine.speak.call_args_list[-2:]
            self.assertEqual([c.kwargs["seed"] for c in calls], [42, 43])
            for call in calls:
                self.assertEqual(call.kwargs["repair_pauses"], "trim")
                self.assertEqual(call.kwargs["file_gain"], 10 ** (-3.5 / 20))

    def test_missing_turbo_model_explains_retry_and_alternative(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.ROOT", Path(tmp)),
            patch.dict("sys.modules", irodori_worker=Mock()),
            patch(
                "speech_models.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "pull"),
            ) as run,
            self.assertRaisesRegex(
                RuntimeError, "ネット接続.*同じコマンド.*--turbo --pdd 4"
            ),
        ):
            worker(Voice("none"), turbo=True, resident=True)
        self.assertEqual(run.call_args.args[0][1:], ["pull", "irodori-tts-v5-pdd2"])
        self.assertEqual(run.call_args.kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)

    @patch("speech_models.pull", return_value="pdd2.gguf")
    def test_turbo_uses_resident_int8_two_step_and_small_decoder(self, pull):
        launch = Mock()
        with (
            TemporaryDirectory() as tmp,
            patch("speak.ROOT", Path(tmp)),
            patch.dict("sys.modules", irodori_worker=Mock(Worker=launch)),
        ):
            folder = Path(tmp) / "models"
            folder.mkdir()
            worker(Mock(), turbo=True)
            self.assertEqual(
                launch.call_args.args[0][2:5],
                ["pdd2.gguf", "--codec-decoder", "fast-24k"],
            )
            pull.assert_called_once_with(Path(tmp), "pdd2")
            pull.reset_mock()
            for name in ("pdd2", "dena-384"):
                (folder / f"{name}.gguf").touch()
            worker(Mock(), turbo=True)
            pull.assert_not_called()
            cmd = launch.call_args.args[0]
            self.assertEqual(
                cmd[2:5],
                [str(folder / "pdd2.gguf"), "--codec-decoder", "fast-24k"],
            )
            self.assertEqual(cmd[cmd.index("--precision") + 1], "int8")
            self.assertTrue(launch.call_args.kwargs["pack_int8"])

    def test_parallel_pcm_orders_interleaved_answers_and_bounds_pending_lines(self):
        process = Mock(
            stdin=StringIO(),
            stdout=StringIO(
                '{"type":"chunk","seq":0,"id":"1","pcm":"AgA="}\n'
                '{"type":"end","id":"1","samples":1}\n'
                '{"type":"chunk","seq":0,"id":"0","pcm":"AQA="}\n'
                '{"type":"end","id":"0","samples":1}\n'
                '{"type":"error","id":"2","error":{"message":"停止"}}\n'
            ),
        )
        requests = [
            (text, "demo", {"seed": i}) for i, text in enumerate(["一", "二", "三"])
        ]
        results = ordered_pcm(process, requests, 2)
        self.assertEqual(next(results), b"\1\0")
        self.assertEqual(len(process.stdin.getvalue().splitlines()), 2)
        self.assertEqual(next(results), b"\2\0")
        self.assertEqual(
            [
                json.loads(line)["seed"]
                for line in process.stdin.getvalue().splitlines()
            ],
            [0, 1, 2],
        )
        with self.assertRaisesRegex(ValueError, "3区間目.*停止"):
            next(results)

    def test_parallel_pcm_rejects_short_output(self):
        process = Mock(
            stdin=StringIO(),
            stdout=StringIO(
                '{"type":"chunk","seq":0,"id":"0","pcm":"AQA="}\n'
                '{"type":"end","id":"0","samples":2}\n'
            ),
        )
        with self.assertRaisesRegex(RuntimeError, "不完全"):
            next(ordered_pcm(process, [("一", "demo", {})], 2))

    def test_four_step_turbo_keeps_light_decoder_and_fast_output(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.ROOT", Path(tmp)),
            patch("speak.os.chdir"),
            patch("speak.finish_single_voice") as finish,
            patch.dict("sys.modules", irodori_worker=Mock()) as modules,
        ):
            models = Path(tmp) / "models"
            models.mkdir()
            for name in ("pdd4", "dena-384"):
                (models / f"{name}.gguf").touch()
            launch = modules["irodori_worker"].Worker
            engine = launch.return_value
            engine.rate = 48000
            engine.speak.side_effect = pcm_reply(b"\x00\x10" * 4800)
            path = Path(tmp) / "four.wav"
            with patch(
                "sys.argv",
                [
                    "bouyomi",
                    "--turbo",
                    "--pdd",
                    "4",
                    "--repair-pauses",
                    "声。",
                    "-o",
                    str(path),
                ],
            ):
                main()
            cmd = launch.call_args.args[0]
            self.assertEqual(
                cmd[2:5],
                [str(models / "pdd4.gguf"), "--codec-decoder", "fast-24k"],
            )
            self.assertTrue(launch.call_args.kwargs["pack_int8"])
            self.assertNotIn("repair_pauses", engine.speak.call_args.kwargs)
            self.assertTrue(path.is_file())
            finish.assert_not_called()

    def test_stream_first_only_splits_at_the_first_unquoted_boundary(self):
        start = "「え。」ってね。"
        rest = "次。もう少し。"
        text = start + rest + "\n最後。終わり。"
        stream = StringIO(text)
        segments = stream_segments(stream, False, first_only=True)
        self.assertEqual(next(segments), (start, len(start)))
        self.assertEqual(stream.tell(), len(start))
        self.assertEqual(
            list(segments), [(rest, len(start + rest)), ("最後。終わり。", len(text))]
        )
        self.assertEqual(
            list(stream_segments(StringIO(text[len(start) :]), False)),
            [(rest, len(rest)), ("最後。終わり。", len(text) - len(start))],
        )

    def test_stream_first_respects_a_newline_before_the_first_period(self):
        self.assertEqual(
            list(sentence_input(StringIO("\n最初\n次。続き。"), first_only=True)),
            [(1, "最初"), (4, "次。続き。")],
        )

    def test_sentence_input_needs_no_lookahead_after_a_full_stop(self):
        source = StringIO("あの……ね、そうなの。まだだよ")
        it = sentence_input(source)
        self.assertEqual(next(it), (0, "あの……ね、そうなの。"))
        self.assertEqual(source.tell(), len("あの……ね、そうなの。"))
        self.assertEqual(list(it), [(len("あの……ね、そうなの。"), "まだだよ")])

    def test_sentence_input_keeps_quotes_and_expressions_together(self):
        lines = [
            "あの「『本当。』って何？」って。",
            "えっ！？　3.14です（たぶん。）。",
            '“そう。”とか"へえ。"って。',
            "次へ",
        ]
        self.assertEqual(
            [text for _, text in sentence_input(StringIO("".join(lines) + "\n"))], lines
        )
        self.assertEqual(
            list(sentence_input(StringIO("「途中\n。。次の行。続き"))),
            [(0, "「途中"), (6, "次の行。"), (10, "続き")],
        )

    def test_stream_resume_after_automatic_split_and_repeated_phrases(self):
        phrase = "あ" * 50 + "。"
        text = " 🐈。\n  " + phrase + "  " + phrase + "  \n"
        for sentences in (False, True):
            segments = list(stream_segments(StringIO(text), sentences))
            self.assertEqual(segments, [("🐈。", 3), (phrase, 57), (phrase, 110)])
            self.assertEqual(
                list(stream_segments(StringIO(text[57:]), sentences)), [(phrase, 53)]
            )

    def test_stream_termination_closes_worker_and_restores_handler(self):
        before = signal.getsignal(signal.SIGTERM)
        engine = Mock(rate=48000)

        def cancel(*args, **kwargs):
            handler = signal.getsignal(signal.SIGTERM)
            assert callable(handler)
            handler(signal.SIGTERM, None)

        engine.speak.side_effect = cancel
        with (
            patch("sys.argv", ["bouyomi", "--stream", "--fast"]),
            patch("sys.stdin", StringIO("こんにちは。")),
            patch("sys.stdout") as output,
            patch("speak.worker", return_value=engine),
            self.assertRaises(SystemExit) as stopped,
        ):
            output.isatty.return_value = False
            main()
        self.assertEqual(stopped.exception.code, 143)
        engine.close.assert_called_once()
        self.assertEqual(signal.getsignal(signal.SIGTERM), before)

    def test_stream_writes_pcm_before_requesting_the_next_line(self):
        engine = Mock(rate=48000)
        engine.speak.side_effect = [(b"\x01\x00", None), (b"\x02\x00", None)]
        sink = BytesIO()

        def lines():
            yield "こんにちは。\n"
            self.assertEqual(sink.getvalue(), b"\x01\x00")
            yield "\n"
            yield "明日も。\n"

        stream_audio(
            engine,
            Voice("demo"),
            lambda s: s.replace("明日", "あした"),
            lines(),
            sink,
            turbo=True,
        )
        self.assertEqual(sink.getvalue(), b"\x01\x00\x02\x00")
        self.assertEqual(engine.speak.call_args.args, ("あしたも。", "demo"))
        self.assertEqual(engine.speak.call_args.kwargs["seed"], 75276)
        self.assertEqual(engine.speak.call_args.kwargs["speed"], 0.95)

    def test_turbo_stream_without_default_prompt_respects_explicit_instructions(self):
        engine = Mock(rate=48000)
        engine.speak.return_value = (b"\x01\x00", None)
        voice = Voice("demo", instructions=None, long_instructions=None)
        stream_audio(engine, voice, str, ["声。"], BytesIO(), turbo=True)
        self.assertEqual(engine.speak.call_args.args, ("声。", "demo"))
        self.assertNotIn("instructions", engine.speak.call_args.kwargs)
        stream_audio(
            engine, voice, str, ["声。"], BytesIO(), turbo=True, instructions="明るく。"
        )
        self.assertEqual(engine.speak.call_args.kwargs["instructions"], "明るく。")

    def test_stream_chunks_flush_before_end_and_report_only_complete_segments(self):
        sink, progress = BytesIO(), StringIO()
        engine = Mock(rate=48000)

        def reply(text, voice, on_chunk, **options):
            on_chunk(b"\0\0")
            self.assertEqual(sink.getvalue(), b"\0\0")
            self.assertEqual(progress.getvalue(), "")
            on_chunk(b"\1\0" * 2)
            return b"", None

        engine.speak.side_effect = reply
        stream_audio(
            engine,
            Voice("demo"),
            str,
            ["声。"],
            sink,
            turbo=True,
            chunks=True,
            progress=progress,
        )
        self.assertEqual(sink.getvalue(), b"\0\0" + b"\1\0" * 2)
        self.assertEqual(
            json.loads(progress.getvalue().removeprefix("bouyomi.segment "))[
                "end_frame"
            ],
            3,
        )

        def fail(text, voice, on_chunk, **options):
            on_chunk(b"\1\0")
            return None, {"message": "停止"}

        engine.speak.side_effect = fail
        with self.assertRaisesRegex(ValueError, "停止"):
            stream_audio(
                engine,
                Voice("demo"),
                str,
                ["声。"],
                sink,
                turbo=True,
                chunks=True,
                progress=progress,
            )
        self.assertEqual(len(progress.getvalue().splitlines()), 1)

    def test_stream_progress_tracks_written_frames_and_resume_seed(self):
        engine = Mock(rate=48000)
        engine.speak.return_value = (b"\x01\x00" * 3, None)
        progress = StringIO()
        stream_audio(
            engine,
            Voice("demo"),
            str,
            ["声。", "", "続き。"],
            BytesIO(),
            turbo=True,
            seed=0,
            progress=progress,
        )
        self.assertEqual(
            [
                json.loads(line.removeprefix("bouyomi.segment "))
                for line in progress.getvalue().splitlines()
            ],
            [
                {"segment": 1, "seed": 0, "end_frame": 3, "end_char": 2},
                {"segment": 2, "seed": 1, "end_frame": 6, "end_char": 5},
            ],
        )
        self.assertEqual(engine.speak.call_args.kwargs["seed"], 1)
        sink = Mock()
        sink.write.return_value = 6
        sink.flush.side_effect = BrokenPipeError
        with self.assertRaises(BrokenPipeError):
            stream_audio(
                engine,
                Voice("demo"),
                str,
                ["声。"],
                sink,
                turbo=True,
                progress=progress,
            )
        self.assertEqual(len(progress.getvalue().splitlines()), 2)

    def test_quality_stream_returns_worker_before_waiting_for_next_line(self):
        engine = Mock(rate=48000)
        engine.speak.return_value = (b"\x01\x00" * 4800, None)
        sink = BytesIO()

        def source():
            yield "明日。"
            engine.close.assert_called_once()
            self.assertEqual(len(sink.getvalue()), 9600)
            yield "続き。"

        with (
            patch("speak.finish_single_voice") as finish,
            patch("speak._prepare_reading") as prepare,
        ):
            stream_audio(
                StreamWorker(lambda: engine),
                Voice("demo"),
                lambda s: s.replace("明日", "あした"),
                source(),
                sink,
            )
        prepare.assert_called_once_with()
        self.assertEqual(finish.call_count, 2)
        self.assertEqual(engine.close.call_count, 2)
        self.assertEqual(engine.speak.call_args_list[0].args[0], "あした。")
        self.assertEqual(engine.speak.call_args.kwargs["seed"], 75276)

    def test_stream_rejects_empty_audio_and_incompatible_cli_settings(self):
        engine = Mock(rate=48000)
        engine.speak.return_value = (b"\0\0", None)
        with self.assertRaisesRegex(RuntimeError, "空"):
            stream_audio(engine, Voice("demo"), str, ["声。"], BytesIO(), turbo=True)
        for flags in (
            ["--stream", "--mf"],
            ["--parallel", "2", "声。"],
            ["--turbo", "--parallel", "2", "--stream"],
            ["--turbo", "--parallel", "2", "--resident", "声。"],
            ["--stream", "--stream-chunks"],
            ["--turbo", "--stream-chunks", "声。"],
            ["--stream-progress", "声。"],
            ["--stream", "--seed", "-1"],
            ["--mf", "--resident", "声。"],
            ["--print-reading", "--resident", "声。"],
            ["--stream-sentences", "--stream"],
            ["--stream-sentences", "--play"],
            ["--turbo", "--stream", "--play"],
            ["--turbo", "--decoder", "dena-768", "声。"],
            ["--turbo", "--auto-pauses", "声。"],
        ):
            with (
                self.subTest(flags=flags),
                patch("sys.argv", ["bouyomi", *flags]),
                self.assertRaises(SystemExit) as err,
            ):
                main()
            self.assertEqual(err.exception.code, 2)

    def test_pdd_never_calls_meanflow_retake(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.worker") as launch,
            patch("reread.restore_articulation") as retry,
            patch("speak.finish_single_voice"),
            patch("speak.os.chdir"),
        ):
            engine = launch.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x00\x10" * 4800, None)
            for steps in (2, 4):
                with patch(
                    "sys.argv",
                    [
                        "bouyomi",
                        "--pdd",
                        str(steps),
                        "-o",
                        str(Path(tmp) / f"{steps}.wav"),
                        "ねえ。",
                    ],
                ):
                    main()
                self.assertNotIn("steps", engine.speak.call_args.kwargs)
                self.assertEqual(launch.call_args.kwargs["pdd"], steps)
            retry.assert_not_called()
            for flag in ("--match", "--retake", "--steady"):
                with (
                    patch("sys.argv", ["bouyomi", "--pdd", "4", flag, "ねえ。"]),
                    self.assertRaises(SystemExit),
                ):
                    main()

    def test_explicit_mf_steps_preserve_direction_and_do_not_enable_pdd(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.worker") as launch,
            patch("speak.finish_single_voice"),
            patch("speak.os.chdir"),
        ):
            plan = Path(tmp) / "plan.json"
            plan.write_text(
                '{"seeds":[78],"pauses":[0,0],"speeds":[0.98],"instructions":["ささやく"]}'
            )
            engine = launch.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x00\x10" * 4800, None)
            for steps in (4, 6):
                args = [
                    "bouyomi",
                    "--mf",
                    "--mf-steps",
                    str(steps),
                    "--decoder",
                    "dena-768",
                    "--no-match",
                    "--phrasing",
                    str(plan),
                    "-o",
                    str(Path(tmp) / f"{steps}.wav"),
                    "ねえ。",
                ]
                with patch("sys.argv", args):
                    main()
                self.assertIsNone(launch.call_args.kwargs["pdd"])
                self.assertEqual(launch.call_args.kwargs["decoder"], "dena-768")
                opts = engine.speak.call_args.kwargs
                self.assertEqual(
                    (opts["steps"], opts["seed"], opts["speed"], opts["instructions"]),
                    (steps, 78, 0.98, "ささやく"),
                )
            self.assertEqual(engine.speak.call_count, 2)
            for flags in ([], ["--pdd", "4"], ["--mf", "--steady"]):
                with (
                    patch("sys.argv", ["bouyomi", "--mf-steps", "6", *flags, "ねえ。"]),
                    self.assertRaises(SystemExit),
                ):
                    main()
            self.assertEqual(launch.call_count, 2)

    def test_bright_retries_use_same_seed_and_save_only_the_selected_reading(self):
        import numpy as np
        import soundfile as sf

        from .signals import tone

        with (
            TemporaryDirectory() as d,
            patch("voices.VOICES", Path(d)),
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
        ):
            root = Path(d)
            (root / "test.gguf").write_bytes(b"GGUF")
            (root / "test.toml").write_text("high_hz = 380.0")
            engine = worker.return_value
            engine.rate = 48000
            original, better = tone(0.5, 400), tone(0, 375)
            engine.speak.side_effect = [
                ((x * 32768).astype("<i2").tobytes(), None)
                for x in (original, original, better)
            ]
            output = root / "bright.wav"
            with patch(
                "sys.argv",
                [
                    "bouyomi",
                    "--mode",
                    "bright",
                    "--voice",
                    "test",
                    "--seed",
                    "51",
                    "えーっ！",
                    "-o",
                    str(output),
                ],
            ):
                main()
            calls = engine.speak.call_args_list
            self.assertEqual([c.kwargs["seed"] for c in calls], [51] * 3)
            self.assertEqual(len({c.args[0] for c in calls}), 3)
            self.assertEqual(
                [c.kwargs["instructions"] for c in calls],
                [Voice("test").expressive] * 3,
            )
            self.assertTrue(all("steps" not in c.kwargs for c in calls))
            audio, _ = sf.read(output)
            self.assertGreater(np.corrcoef(audio, better)[0, 1], 0.99)

    def test_reading_preview_needs_no_audio_models(self):
        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("similarity.load_speaker") as speaker,
            patch("speak.load_transcriber") as transcriber,
        ):
            path = Path(d) / "words.json"
            path.write_text('{"≠ME":"ノイミー"}', encoding="utf-8")
            for flags, expected in [
                ([], "ノットイコールミー\nユーチューブ"),
                (["--no-dictionary"], "≠ME\nYouTube"),
                (["--dictionary", str(path)], "ノイミー\nユーチューブ"),
            ]:
                argv = ["bouyomi", "--print-reading", *flags, "≠ME\nYouTube"]
                with (
                    patch("sys.argv", argv),
                    patch("sys.stdout", new_callable=StringIO) as out,
                ):
                    main()
                self.assertEqual(out.getvalue(), expected + "\n")
            worker.assert_not_called()
            speaker.assert_not_called()
            transcriber.assert_not_called()

    def test_dictionary_reaches_worker_and_retry_keeps_direction(self):
        import numpy as np

        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
            patch("speak.load_transcriber") as load,
            patch("speak.finish_single_voice"),
        ):
            load.return_value.side_effect = ["違います", "Not Equal Me", "ユーチューブ"]
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.return_value = (
                np.full(24000, 5000, dtype="<i2").tobytes(),
                None,
            )
            dest = Path(d) / "speech.wav"
            log = Path(d) / "reading-errors.jsonl"
            argv = [
                "bouyomi",
                "--no-match",
                "--check-reading",
                "--seed",
                "20",
                "≠ME\nYouTube",
                "-o",
                str(dest),
            ]
            with (
                patch("sys.argv", argv),
                patch("voices.OUTPUT", Path(d)),
            ):
                main()
            first, retry, other = engine.speak.call_args_list
            self.assertTrue(first.args[0].endswith("ノットイコールミー"))
            self.assertEqual(first.args, retry.args)
            self.assertEqual(retry.kwargs, {**first.kwargs, "seed": 10027})
            self.assertTrue(other.args[0].endswith("ユーチューブ"))
            self.assertEqual(other.kwargs["seed"], 21)
            self.assertTrue(json.loads(log.read_text(encoding="utf-8"))["accepted"])

    def test_reject_conflicting_reading_options(self):
        for flags in (
            ["--print-reading", "--play"],
            ["--no-dictionary", "--dictionary", "custom.json"],
            ["--check-reading", "--mode", "bright"],
            ["--check-reading", "--print-reading"],
            ["--check-reading", "--score", "test.wav"],
        ):
            args = ["bouyomi", *flags]
            if "--score" not in flags:
                args.append("≠ME")
            with (
                self.subTest(flags=flags),
                patch("sys.argv", args),
                self.assertRaises(SystemExit),
            ):
                main()

    def test_default_pause_adjustment_reuses_voice_seed_and_speed(self):
        import numpy as np

        samples = (5000 * np.sin(2 * np.pi * 270 * np.arange(48000) / 48000)).astype(
            "<i2"
        )

        def take(pause, last=270):
            end = (5000 * np.sin(2 * np.pi * last * np.arange(48000) / 48000)).astype(
                "<i2"
            )
            return (samples.tobytes() + bytes(2 * pause) + end.tobytes(), None)

        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
            patch("similarity.load_speaker") as speaker,
            patch("matching.refine", side_effect=lambda x, *_: (x, [])) as refine,
        ):
            speaker.return_value.result.return_value.score_file.return_value = {
                "similarity": 0.94,
                "references": 2,
            }
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.side_effect = [take(36000, 180), take(18000), take(20000, 180)]
            args = [
                "bouyomi",
                "あ" * 30,
                "--match",
                "-o",
                str(Path(d) / "out.wav"),
            ]
            with patch("sys.argv", args):
                main()
            first, retry, expressive = engine.speak.call_args_list
            self.assertNotIn("instructions", first.kwargs)
            for call in (retry, expressive):
                self.assertEqual(first.args, call.args)
                self.assertEqual(
                    call.kwargs,
                    dict(first.kwargs, instructions=call.kwargs["instructions"]),
                )
            self.assertEqual(
                len({c.kwargs.get("instructions") for c in (first, retry, expressive)}),
                3,
            )
            self.assertEqual(len(refine.call_args.args[0]), 116000)
            self.assertEqual(
                refine.call_args.args[1].keywords["instructions"],
                expressive.kwargs["instructions"],
            )

    def test_auto_pauses_respects_length_opt_out_and_custom_direction(self):
        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
            patch("reread.shorter_pause_take", return_value=None) as compare,
        ):
            worker.return_value.rate = 48000
            worker.return_value.speak.return_value = (b"\x00\x10" * 4800, None)
            for length, flags, calls in [
                (38, [], 0),
                (38, ["--balanced"], 0),
                (29, ["--full"], 0),
                (30, ["--full"], 1),
                (49, ["--full"], 1),
                (50, ["--full"], 0),
                (38, ["--auto-pauses"], 1),
                (40, ["--no-auto-pauses"], 0),
                (42, ["--style", "calm"], 0),
                (45, ["--steady"], 0),
            ]:
                compare.reset_mock()
                argv = [
                    "bouyomi",
                    "あ" * length,
                    "--no-match",
                    "-o",
                    str(Path(d) / f"{length}-{'-'.join(flags)}.wav"),
                ]
                with (
                    self.subTest(flags=flags, length=length),
                    patch("sys.argv", [*argv, *flags]),
                ):
                    main()
                self.assertEqual(compare.call_count, calls)

    def test_explicit_auto_pauses_rejects_incompatible_options(self):
        for option in [
            ["--style", "calm"],
            ["--steady"],
            ["--phrasing", "absent.json"],
            ["--focus", "ranges.json", "--match"],
        ]:
            with (
                self.subTest(option=option),
                patch("sys.argv", ["bouyomi", "あ", "--auto-pauses", *option]),
                self.assertRaises(SystemExit),
            ):
                main()

    def test_standard_reading_recovers_missing_consonant_breaks(self):
        import numpy as np
        import soundfile as sf

        time = np.arange(96000) / 48000
        hz = 205 + 40 * np.sin(2 * np.pi * time)
        blurred = (5500 * np.sin(2 * np.pi * np.cumsum(hz) / 48000)).astype("<i2")
        clear = blurred.copy()
        clear[44500:49500] = 0
        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
        ):
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.side_effect = [
                (blurred.tobytes(), None),
                (clear.tobytes(), None),
            ]
            dest = Path(d) / "speech.wav"
            argv = [
                "bouyomi",
                "--mf",
                "手紙を書き終えたよ。",
                "--no-match",
                "--seed",
                "8",
                "-o",
                str(dest),
            ]
            with patch("sys.argv", argv):
                main()
            saved, rate = sf.read(dest)
            self.assertEqual((rate, len(saved)), (48000, len(clear)))
            np.testing.assert_array_equal(saved[45000:49000], 0)
            first, retry = engine.speak.call_args_list
            self.assertEqual(first.args, retry.args)
            self.assertEqual(first.kwargs["steps"], 6)
            self.assertEqual(retry.kwargs, dict(first.kwargs, steps=8))

            plan = Path(d) / "plan.json"
            plan.write_text('{"seeds":[8],"pauses":[0,0]}')
            engine.speak.reset_mock()
            engine.speak.side_effect = [(blurred.tobytes(), None)]
            argv = [
                "bouyomi",
                "--mf",
                "手紙を書き終えたよ。",
                "--no-match",
                "--phrasing",
                str(plan),
                "-o",
                str(Path(d) / "custom.wav"),
            ]
            with patch("sys.argv", argv):
                main()
            engine.speak.assert_called_once()
            self.assertNotIn("steps", engine.speak.call_args.kwargs)

    def test_default_reproduces_soft_take_and_scales_to_the_script(self):
        expected = Phrasing(
            [75275, 76276, 75277, 75278, 75279, 75280, 75281],
            [4800, 12000, 13440, 12960, 16800, 20640, 22560, 10560],
        )
        self.assertEqual(phrasing(None, None, 7), expected)
        single = phrasing(None, None, 1)
        self.assertEqual(single.seeds, [75275])
        self.assertEqual(single.pauses, [4800, 10560])
        short = phrasing(None, None, 2)
        self.assertEqual(short.seeds, [75275, 76276])
        self.assertEqual(short.pauses, [4800, 12000, 10560])
        long = phrasing(None, None, 9)
        self.assertEqual(long.seeds, expected.seeds + [75282, 75283])
        self.assertEqual(long.pauses, expected.pauses[:-1] + [12000, 13440, 10560])

    def test_voice_controls_worker_settings_and_selection_recordings(self):
        with (
            TemporaryDirectory() as d,
            patch("voices.VOICES", Path(d)),
            patch("voices.OUTPUT", Path(d) / "output"),
            patch("similarity.model_cached", return_value=True),
            patch("similarity.Speaker") as speaker,
            patch("matching.refine", side_effect=lambda x, *_: (x, [])),
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
        ):
            root = Path(d)
            (root / "demo.gguf").write_bytes(b"GGUF")
            (root / "demo.toml").write_text(
                'style = "calm"\ninstructions = "自然に。"\nlong_instructions = "ゆっくり。"\n'
            )
            for folder in ("none/references/select", "demo/references/check"):
                directory = root / "output" / folder
                directory.mkdir(parents=True)
                (directory / "ref.wav").touch()
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x00\x10" * 4800, None)
            argv = ["bouyomi", "--mf", "--voice", "demo", "ねえ。\n" + "あ" * 50, "-o"]
            with patch("sys.argv", [*argv, str(root / "first.wav")]):
                main()
            speaker.assert_not_called()
            self.assertEqual(worker.call_args.args[0].file, root / "demo.gguf")
            first, second = engine.speak.call_args_list
            self.assertEqual(first.args, ("[calm] ねえ。", "demo"))
            self.assertEqual(first.kwargs["instructions"], "自然に。")
            self.assertEqual(second.args[1], "demo")
            self.assertEqual(second.kwargs["instructions"], "ゆっくり。")
            refs = root / "output/demo/references/select"
            refs.mkdir()
            (refs / "ref.wav").touch()
            speaker.return_value.score_file.return_value = {
                "similarity": 1,
                "references": 1,
            }
            with patch("sys.argv", [*argv, str(root / "second.wav")]):
                main()
            speaker.assert_called_once_with([refs / "ref.wav"])

    def test_mf_continues_without_comparison(self):
        with (
            TemporaryDirectory() as d,
            patch("voices.OUTPUT", Path(d)),
            patch("similarity.model_cached", return_value=False) as cached,
            patch("similarity.Speaker") as speaker,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
        ):
            worker.return_value.rate = 48000
            worker.return_value.speak.return_value = (b"\x00\x10" * 4800, None)
            refs = Path(d) / "none/references/select"
            for name in ("missing", "empty", "no-model", "disabled"):
                if name == "empty":
                    refs.mkdir(parents=True)
                if name == "no-model":
                    (refs / "reference.wav").touch()
                flags = ["--no-match"] if name == "disabled" else []
                dest = Path(d) / f"{name}.wav"
                with (
                    self.subTest(name=name),
                    patch(
                        "sys.argv",
                        ["bouyomi", "--mf", "あのね。", *flags, "-o", str(dest)],
                    ),
                    patch("sys.stderr", new_callable=StringIO) as err,
                ):
                    main()
                    self.assertTrue(dest.is_file())
                    self.assertEqual("WavLM" in err.getvalue(), name == "no-model")
            cached.assert_called_once()
            speaker.assert_not_called()

    def test_worker_overlaps_reference_loading_and_failure_never_publishes(self):
        ready, started = Event(), Event()

        def load(files):
            ready.set()
            self.assertTrue(started.wait(5))
            raise ValueError("参照音声を読み込めません。")

        def generate(*args, **kwargs):
            self.assertTrue(ready.wait(5))
            started.set()
            return b"\x00\x10" * 4800, None

        with (
            TemporaryDirectory() as folder,
            patch("similarity.model_cached", return_value=True),
            patch("similarity.Speaker", side_effect=load),
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
        ):
            root = Path(folder)
            (root / "reference.wav").touch()
            dest = root / "test.wav"
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.side_effect = generate
            with (
                patch(
                    "sys.argv",
                    [
                        "bouyomi",
                        "--mf",
                        "--reference-dir",
                        folder,
                        "あのね。",
                        "-o",
                        str(dest),
                    ],
                ),
                self.assertRaisesRegex(ValueError, "参照音声"),
            ):
                main()
            engine.close.assert_called_once()
            self.assertFalse(dest.exists())

    def test_explicit_comparison_requires_recordings_and_model(self):
        with (
            TemporaryDirectory() as d,
            patch("voices.OUTPUT", Path(d)),
            patch("similarity.model_cached", return_value=False),
        ):
            for args in (
                ["--match", "あのね。"],
                ["--polish", "あのね。"],
                ["--score", "speech.wav"],
                ["--mf", "--reference-dir", d, "あのね。"],
            ):
                with (
                    self.subTest(args=args),
                    patch("sys.argv", ["bouyomi", *args]),
                    self.assertRaisesRegex(ValueError, "比較に使う録音"),
                ):
                    main()
            (Path(d) / "none/references/select").mkdir(parents=True)
            (Path(d) / "none/references/select" / "reference.wav").touch()
            with (
                patch("sys.argv", ["bouyomi", "--match", "あのね。"]),
                self.assertRaisesRegex(ValueError, "WavLM"),
            ):
                main()

    def test_mf_keeps_one_voice_even_when_matching(self):
        import numpy as np

        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("voices.OUTPUT", Path(d)),
            patch("similarity.model_cached", return_value=True),
            patch("similarity.Speaker") as speaker,
            patch("matching.refine", side_effect=lambda x, *_: (x, [])),
            patch("speak.os.chdir"),
        ):
            (Path(d) / "none/references/select").mkdir(parents=True)
            (Path(d) / "none/references/select" / "reference.wav").touch()
            speaker.return_value.score.return_value = 1.0
            speaker.return_value.score_file.return_value = {
                "similarity": 1,
                "references": 1,
            }
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.return_value = (
                (4000 * np.sin(2 * np.pi * 270 * np.arange(60000) / 48000))
                .astype("<i2")
                .tobytes(),
                None,
            )
            dest = Path(d) / "speech.wav"
            with patch(
                "sys.argv", ["bouyomi", "--mf", "あのね。\nやった！", "-o", str(dest)]
            ):
                main()
            speaker.assert_called_once_with(
                [Path(d) / "none/references/select/reference.wav"]
            )
            self.assertEqual(
                [c.args[1] for c in engine.speak.call_args_list],
                ["none", "none"],
            )
            for request in engine.speak.call_args_list:
                self.assertEqual(request.kwargs["speed"], 0.95)
                self.assertEqual(request.kwargs["steps"], 6)
                self.assertNotIn("instructions", request.kwargs)
            self.assertTrue(dest.is_file())

            # Explicit time ranges refer to the original four-step take.
            focus = Path(d) / "focus.json"
            focus.write_text("[[1, 0.1, 0.2, 0.5, 0.6]]")
            engine.speak.reset_mock()
            dest = Path(d) / "focus.wav"
            argv = ["bouyomi", "あのね。", "--match", "--focus", str(focus)]
            with patch("sys.argv", [*argv, "-o", str(dest)]):
                main()
            engine.speak.assert_called_once()
            self.assertNotIn("steps", engine.speak.call_args.kwargs)

    def test_default_omits_prompts_at_both_lengths_and_keeps_speed(self):
        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
        ):
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x00\x10" * 4800, None)
            dest = Path(d) / "speech.wav"
            text = "あ" * 49 + "\n" + "あ" * 50
            argv = ["bouyomi", text, "--no-match", "-o", str(dest)]
            with patch("sys.argv", argv):
                main()
            short, long = engine.speak.call_args_list
            self.assertEqual(
                [short.kwargs["speed"], long.kwargs["speed"]], [0.95, 0.95]
            )
            self.assertNotIn("instructions", short.kwargs)
            self.assertNotIn("instructions", long.kwargs)

    def test_gentle_keeps_the_voice_and_can_replay_the_listening_example(self):
        with (
            TemporaryDirectory() as temp,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
            patch("similarity.load_speaker") as speaker,
            patch("speak.finish_single_voice") as finish,
        ):
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x00\x10" * 4800, None)
            for args, seed, speed in [
                ([], 813420, 1.0),
                (["--seed", "75", "--speed", "1.02"], 75, 1.02),
            ]:
                dest = Path(temp) / f"{seed}.wav"
                argv = [
                    "bouyomi",
                    "ねえ。\nうん。",
                    "--mode",
                    "gentle",
                    *args,
                    "-o",
                    str(dest),
                ]
                with self.subTest(args=args), patch("sys.argv", argv):
                    engine.speak.reset_mock()
                    finish.reset_mock()
                    main()
                    first, second = engine.speak.call_args_list
                    self.assertEqual(first.args, ("ねえ。", "none"))
                    for idx, call in enumerate([first, second]):
                        self.assertNotIn("steps", call.kwargs)
                        self.assertEqual(call.kwargs["seed"], seed + idx)
                        self.assertEqual(call.kwargs["speed"], speed)
                        self.assertEqual(
                            call.kwargs["instructions"],
                            "ゆっくり、やさしく話す。",
                        )
                    finish.assert_called_once()
                    speaker.assert_not_called()

    def test_gentle_requires_an_explicit_voice_prompt(self):
        with (
            TemporaryDirectory() as temp,
            patch("voices.VOICES", Path(temp)),
            patch("sys.stderr", StringIO()) as error,
            patch(
                "sys.argv",
                ["bouyomi", "--voice", "other", "--mode", "gentle", "ねえ。"],
            ),
        ):
            (Path(temp) / "other.gguf").write_bytes(b"GGUF")
            with self.assertRaises(SystemExit):
                main()
            self.assertIn("gentle_instructions", error.getvalue())

    def test_first_take_respects_speed_and_custom_readings(self):
        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
        ):
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x00\x10" * 4800, None)
            path = Path(d) / "plan.json"
            path.write_text('{"seeds":[7],"pauses":[0,0]}')
            for name, options, speed, guided in [
                ("plain", [], 0.95, False),
                ("directed", ["--instructions", "明るく。"], 0.93, True),
                ("original", ["--speed", "1.0"], 1.0, False),
                ("speed", ["--speed", "0.87"], 0.87, False),
                ("plan", ["--phrasing", str(path)], 0.93, False),
                ("style", ["--style", "gentle"], 0.93, False),
                ("mode", ["--mode", "bright"], 0.93, False),
            ]:
                dest = Path(d) / f"{name}.wav"
                argv = [
                    "bouyomi",
                    "もしもし。",
                    "--no-match",
                    *options,
                    "-o",
                    str(dest),
                ]
                with self.subTest(name=name), patch("sys.argv", argv):
                    engine.speak.reset_mock()
                    main()
                    engine.speak.assert_called_once()
                    options_sent = engine.speak.call_args.kwargs
                    self.assertEqual(options_sent["speed"], speed)
                    self.assertEqual("instructions" in options_sent, guided)
                    self.assertNotIn("steps", options_sent)

    def test_standard_audio_controls_high_flutter_with_or_without_matching(self):
        import numpy as np
        import parselmouth
        import soundfile as sf

        rate = 48000
        t = np.arange(rate) / rate
        phase = 0.65 * np.sin(2 * np.pi * 22 * t)
        low = 4000 * np.sin(2 * np.pi * 210 * t + phase)
        high = 4000 * np.sin(2 * np.pi * 370 * t + phase)
        pcm = np.r_[low, np.zeros(12000), high].astype("<i2")
        with (
            TemporaryDirectory() as d,
            patch("voices.VOICES", Path(d)),
            patch("speak.worker") as worker,
            patch("similarity.load_speaker") as speaker,
            patch("matching.refine", side_effect=lambda x, *_: (x, [])),
            patch("speak.os.chdir"),
        ):
            (Path(d) / "trained.gguf").write_bytes(b"GGUF")
            (Path(d) / "trained.toml").write_text(
                'high_hz = 420.0\ninstructions = "いつもの声で。"'
            )
            speaker.return_value.result.return_value.score_file.return_value = {
                "similarity": 1,
                "references": 1,
            }
            engine = worker.return_value
            engine.rate = rate
            engine.speak.return_value = pcm.tobytes(), None
            for name, flags in [
                ("default", ["--full"]),
                ("offline", ["--full", "--no-match"]),
                ("explicit", ["--mode", "bright"]),
                ("trained", ["--mode", "bright", "--voice", "trained"]),
            ]:
                dest = Path(d) / f"{name}.wav"
                with patch("sys.argv", ["bouyomi", "あれ？", *flags, "-o", str(dest)]):
                    main()
                audio, sr = sf.read(dest)
                self.assertEqual(sr, rate)
                if name == "trained":
                    self.assertEqual(
                        engine.speak.call_args.kwargs["instructions"], "いつもの声で。"
                    )
                start = 0 if name in ("explicit", "trained") else 4800
                speech = audio[start : start + len(pcm)]
                expected = np.floor(pcm.astype(float) * 10 ** (-3.5 / 20)) / 32768
                np.testing.assert_allclose(
                    speech[:-rate], expected[:-rate], atol=1 / 32768
                )
                pitch = parselmouth.Sound(speech[-rate:], rate).to_pitch_ac()
                hz = pitch.selected_array["frequency"]
                self.assertAlmostEqual(np.mean(hz), 370, delta=1)
                if name == "explicit":
                    self.assertGreater(np.std(hz), 7)
                else:
                    self.assertLess(np.std(hz), 4)

    def test_phrasing(self):
        normal = phrasing(None, 5, 2)
        self.assertEqual(normal.seeds, [5, 6])
        self.assertEqual(normal.pauses, [0, 14400, 0])
        with TemporaryDirectory() as d:
            path = Path(d) / "timing.json"
            path.write_text('{"seeds":[5,1006],"pauses":[0.1,0.47,0.22]}')
            plan = phrasing(path, 5, 2)
            self.assertEqual(plan.seeds, [5, 1006])
            self.assertEqual(plan.pauses, [4800, 22560, 10560])
            for bad in [
                '{"seeds":[5,6],"pauses":[0,0.3]}',
                '{"seeds":[5],"pauses":[0,0.3,0]}',
                '{"seeds":[true,6],"pauses":[0,0.3,0]}',
                '{"seeds":[5,6],"pauses":[0,-1,0]}',
                '{"seeds":[5,6],"pauses":[0,NaN,0]}',
                '{"seeds":[5,6],"pauses":[0,0.3,0],"unknown":[]}',
            ]:
                path.write_text(bad)
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    phrasing(path, 5, 2)

    def test_line_directions_reach_worker_and_round_trip(self):
        with TemporaryDirectory() as d, patch("speak.worker") as worker:
            path = Path(d) / "timing.json"
            path.write_text(
                '{"seeds":[5,6],"pauses":[0,0.3,0],'
                '"instructions":["遠くの人に呼びかける。",null],"speeds":[null,1.15]}'
            )
            plan = phrasing(path, None, 2)
            path.write_text(json.dumps(plan.as_json()))
            self.assertEqual(phrasing(path, None, 2), plan)
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x00\x10" * 48000, None)
            render(
                ["おーい！", "急いで！"],
                plan,
                0.97,
                Path(d) / "speech.wav",
                voice=Voice("demo"),
            )
            first, second = engine.speak.call_args_list
            self.assertEqual([first.args[1], second.args[1]], ["demo", "demo"])
            self.assertEqual(
                first.kwargs,
                {
                    "seed": 5,
                    "speed": 0.97,
                    "instructions": "遠くの人に呼びかける。",
                },
            )
            self.assertEqual(second.kwargs, {"seed": 6, "speed": 1.15})

    def test_cli_overrides_and_resets_delivery_per_segment(self):
        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
        ):
            path = Path(d) / "directions.json"
            path.write_text(
                json.dumps(
                    {
                        "seeds": [11, 12, 13],
                        "pauses": [0, 0, 0, 0],
                        "styles": ["gentle, breathy", None, None],
                        "scopes": [["whisper", "slow"], [], None],
                        "instructions": ["小声で。", None, None],
                    }
                )
            )
            self.assertEqual(
                phrasing(path, None, 3).as_json(), json.loads(path.read_text())
            )
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x00\x10" * 4800, None)
            with patch(
                "sys.argv",
                [
                    "bouyomi",
                    "ねえ。\n聞いて。\n秘密だよ。",
                    "--style",
                    "calm",
                    "--scope",
                    "soft",
                    "--instructions",
                    "自然に。",
                    "--phrasing",
                    str(path),
                    "-o",
                    str(Path(d) / "speech.wav"),
                ],
            ):
                main()
            calls = engine.speak.call_args_list
            self.assertEqual(
                [call.args[0] for call in calls],
                [
                    "<whisper><slow>[gentle, breathy] ねえ。</slow></whisper>",
                    "[calm] 聞いて。",
                    "<soft>[calm] 秘密だよ。</soft>",
                ],
            )
            self.assertEqual(
                [call.kwargs["instructions"] for call in calls],
                ["小声で。", "自然に。", "自然に。"],
            )

    def test_stream_closes_scopes_for_each_segment(self):
        engine = Mock(rate=48000)
        engine.speak.return_value = (b"\x00\x10" * 4800, None)
        stream_audio(
            engine,
            Voice("demo", style="warm"),
            str,
            ["ねえ。\n", "またね。"],
            BytesIO(),
            turbo=True,
            scopes=["soft", "slow"],
            instructions="静かに。",
        )
        self.assertEqual(
            [call.args[0] for call in engine.speak.call_args_list],
            [
                "<soft><slow>[warm] ねえ。</slow></soft>",
                "<soft><slow>[warm] またね。</slow></soft>",
            ],
        )
        self.assertEqual(engine.speak.call_args.kwargs["instructions"], "静かに。")

    def test_profile_is_independent_of_model(self):
        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
        ):
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x00\x10" * 4800, None)
            for name, options in [
                ("radio", []),
                ("rf", ["--rf", "--cfg-scale-tag", "6"]),
                ("asmr", ["--profile", "asmr"]),
            ]:
                if name != "asmr":
                    options.extend(["--profile", "radio"])
                with patch(
                    "sys.argv",
                    [
                        "bouyomi",
                        "ねえ。",
                        *options,
                        "-o",
                        str(Path(d) / (name + ".wav")),
                    ],
                ):
                    main()
                request = engine.speak.call_args
                self.assertEqual(worker.call_args.kwargs["rf"], name == "rf")
                self.assertEqual(worker.call_args.kwargs["fast"], name != "rf")
                self.assertNotIn("steps", request.kwargs)
                self.assertEqual(
                    request.kwargs.get("cfg_scale_tag"), 6 if name == "rf" else None
                )
                if name == "asmr":
                    self.assertTrue(request.args[0].startswith("<whisper>"))
                else:
                    self.assertNotIn("whisper", request.args[0])
                    self.assertIn("ラジオ", request.kwargs["instructions"])

    def test_only_audited_audio_is_passed_to_continuation(self):
        accepted = b"\x00\x10" * 24000 + bytes(9600)
        with TemporaryDirectory() as d, patch("speak.worker") as worker:
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.side_effect = [
                (bytes(48000), None),
                (accepted, None),
                (accepted, None),
            ]
            render(
                ["ねえ。", "またね。"],
                phrasing(None, 5, 2),
                0.95,
                Path(d) / "result.wav",
                voice=Voice("demo"),
                audit_takes=True,
                continue_lines=True,
            )
            first, retry, following = engine.speak.call_args_list
            self.assertEqual([first.kwargs["seed"], retry.kwargs["seed"]], [5, 6])
            self.assertEqual(following.kwargs["previous"], ("ねえ。", accepted))

    def test_failed_audit_does_not_publish_audio(self):
        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
        ):
            target = Path(d) / "failed.wav"
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\x00\x10" * 24000, None)
            with (
                patch(
                    "sys.argv",
                    ["bouyomi", "ねえ。", "--audit-takes", "-o", str(target)],
                ),
                self.assertRaises(RuntimeError),
            ):
                main()
            self.assertEqual(engine.speak.call_count, 3)
            self.assertFalse(target.exists())

    def test_config_applies_to_plain_speech_but_explicit_direction_wins(self):
        self.profile.return_value = "radio"
        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
        ):
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\\x00\\x10" * 4800, None)
            for n, (flags, expected) in enumerate(
                [
                    ([], "[conversational, relaxed, warm] ねえ。"),
                    (["--profile", "standard"], "ねえ。"),
                    (["--profile", "soft"], "<soft>[warm, gentle] ねえ。</soft>"),
                    (["--style", "happy"], "[happy] ねえ。"),
                    (["--mode", "calm"], "[soft, low pitch] ねえ。"),
                ]
            ):
                with (
                    self.subTest(flags=flags),
                    patch(
                        "sys.argv",
                        ["bouyomi", *flags, "ねえ。", "-o", str(Path(d) / f"{n}.wav")],
                    ),
                ):
                    main()
                    self.assertEqual(engine.speak.call_args.args[0], expected)
            self.profile.assert_called_once()

    def test_caption_replaces_default_voice_and_rf_controls_reach_engine(self):
        with (
            TemporaryDirectory() as d,
            patch("speak.worker") as worker,
            patch("speak.os.chdir"),
            patch("voices.default_voice", return_value=Voice("demo")),
        ):
            engine = worker.return_value
            engine.rate = 48000
            engine.speak.return_value = (b"\\x00\\x10" * 4800, None)
            with patch(
                "sys.argv",
                [
                    "bouyomi",
                    "--rf",
                    "--voice-caption",
                    "低い声",
                    "--cfg-min-t",
                    "0.4",
                    "--cfg-scale-voice-caption",
                    "3.1",
                    "--cfg-guidance-mode",
                    "alternating",
                    "ねえ。",
                    "-o",
                    str(Path(d) / "a.wav"),
                ],
            ):
                main()
            call = engine.speak.call_args
            self.assertEqual(call.args[1], "none")
            self.assertEqual(call.kwargs["voice_caption"], "低い声")
            self.assertEqual(call.kwargs["cfg_min_t"], 0.4)
            self.assertEqual(call.kwargs["cfg_scale_voice_caption"], 3.1)
            self.assertEqual(call.kwargs["cfg_guidance_mode"], "alternating")

    def test_invalid_cli_directions(self):
        for flags in (
            ["--rf", "--balanced"],
            ["--rf", "--cfg-min-t-tag", "1.1"],
            ["--rf", "--cfg-scale-voice-caption", "1"],
            ["--rf", "--speaker-kv-max-layers", "3"],
            ["--rf", "--cfg-min-t", "0.7", "--cfg-max-t", "0.3"],
            ["--voice-caption", " ", "--mf"],
            ["--voice-caption", "低い声", "--mf"],
            ["--cfg-scale-tag", "7"],
            ["--rf", "--cfg-scale-tag", "nan"],
            ["--rf", "--cfg-scale-speaker", "3"],
            ["--audit-takes", "--turbo"],
            ["--scope", "fast", "--scope", "slow"],
            ["--instructions", " "],
            ["--instructions", "明るく。", "--steady"],
            ["--scope", "soft", "--print-reading"],
        ):
            with (
                self.subTest(flags=flags),
                patch("sys.argv", ["bouyomi", "声。", *flags]),
                self.assertRaises(SystemExit) as error,
            ):
                main()
            self.assertEqual(error.exception.code, 2)

    def test_invalid_line_directions(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "timing.json"
            for key, values in [
                ("styles", [None, [], [1], ["[gentle]"], ["<soft>"], [" "]]),
                (
                    "scopes",
                    [
                        None,
                        [],
                        ["soft"],
                        [["loud"]],
                        [["fast", "slow"]],
                        [["soft", "soft"]],
                        [[{}]],
                    ],
                ),
                ("instructions", [None, [], "明るく", [1], ["  "], ["a\x00b"]]),
                ("speeds", [None, [], "1", [False], [0], [-1], [float("nan")]]),
            ]:
                for value in values:
                    path.write_text(
                        json.dumps({"seeds": [5], "pauses": [0, 0], key: value})
                    )
                    with (
                        self.subTest(key=key, value=value),
                        self.assertRaises(ValueError),
                    ):
                        phrasing(path, None, 1)

    def test_output_format(self):
        self.assertRegex(
            output_path(None, None).name, r"^bouyomi-\d{8}-\d{6}-\d{6}\.mp3$"
        )
        self.assertEqual(output_path(None, "wav").suffix, ".wav")
        with TemporaryDirectory() as d:
            base = Path(d) / "声"
            self.assertEqual(output_path(base, None), base.with_suffix(".mp3"))
            self.assertEqual(output_path(base, "wav"), base.with_suffix(".wav"))
            self.assertEqual(output_path(base.with_suffix(".WAV"), None).suffix, ".WAV")
            for ext, fmt in [(".ogg", None), (".mp3", "wav"), (".wav", "mp3")]:
                with self.assertRaises(ValueError):
                    output_path(base.with_suffix(ext), fmt)

    def test_turbo_direct_mp3_matches_wav_encoding(self):
        import array

        with (
            TemporaryDirectory() as tmp,
            patch("speak.worker") as launch,
            patch("speak.os.chdir"),
        ):
            engine = launch.return_value
            engine.rate = 48000
            engine.speak.side_effect = pcm_reply(
                array.array("h", range(-25000, 25000)).tobytes()
            )
            for name, text, flags in (
                ("single", "おはよう。", []),
                ("multi", "一つ。\n二つ。", ["--repair-pauses"]),
            ):
                dest = Path(tmp) / f"{name}.wav"
                cmd = ["bouyomi", "--turbo", *flags, text, "-o"]
                with patch("sys.argv", cmd + [str(dest)]):
                    main()
                expected = encode_mp3(dest).read_bytes()
                direct = Path(tmp) / f"{name}-direct.mp3"
                with (
                    patch("sys.argv", cmd + [str(direct)]),
                    patch("speak.encode_mp3", side_effect=AssertionError),
                ):
                    main()
                self.assertEqual(direct.read_bytes(), expected)

    def test_turbo_does_not_publish_partial_mp3_on_synthesis_error(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.worker") as launch,
            patch("speak.os.chdir"),
        ):
            dest = Path(tmp) / "aborted.mp3"
            engine = launch.return_value
            engine.rate = 48000

            def failed(*args, on_chunk, **kwargs):
                on_chunk(b"\x01\x00" * 48000)
                return None, {"message": "中断"}

            engine.speak.side_effect = failed
            with (
                patch("sys.argv", ["bouyomi", "--turbo", "一つ。", "-o", str(dest)]),
                self.assertRaisesRegex(ValueError, "中断"),
            ):
                main()
            self.assertFalse(dest.exists())

    def test_turbo_checks_encoder_exit_before_publishing_mp3(self):
        with (
            TemporaryDirectory() as tmp,
            patch("speak.worker") as launch,
            patch("speak.os.chdir"),
            patch("speak.subprocess.Popen") as start,
        ):
            dest = Path(tmp) / "failed.mp3"
            engine = launch.return_value
            engine.rate = 48000
            engine.speak.side_effect = pcm_reply(b"\x00\x10" * 4800)
            encoder = start.return_value.__enter__.return_value
            encoder.returncode = 7
            with (
                patch("sys.argv", ["bouyomi", "--turbo", "声。", "-o", str(dest)]),
                self.assertRaises(subprocess.CalledProcessError) as error,
            ):
                main()
            self.assertEqual(error.exception.returncode, 7)
            self.assertFalse(dest.exists())

    def test_mp3_round_trip(self):
        import numpy as np
        import soundfile as sf

        with TemporaryDirectory() as d:
            path = Path(d) / "音声.wav"
            wave = 0.25 * np.sin(np.arange(48000) * (2 * np.pi * 440 / 48000))
            sf.write(path, wave, 48000)
            mp3 = encode_mp3(path)
            self.assertEqual(sf.info(mp3).format, "MP3")
            audio, rate = sf.read(mp3)
            self.assertEqual(rate, 48000)
            self.assertEqual(audio.shape, wave.shape)
            self.assertGreater(np.corrcoef(audio, wave)[0, 1], 0.99)
            self.assertLess(mp3.stat().st_size, path.stat().st_size / 3)

    def test_dialogue(self):
        text = "あの、「本当ですか？」って。\n\n  そうなんですよ。"
        self.assertEqual(
            list(split_text(text)), ["あの、「本当ですか？」って。", "そうなんですよ。"]
        )

    def test_long(self):
        line = "今日は晴れですね。" * 30
        parts = list(split_text(line))
        self.assertTrue(all(len(part) <= 100 for part in parts))
        self.assertEqual("".join(parts), line)
        with self.assertRaises(ValueError):
            list(split_text("あ" * 101))

    def test_amount_is_never_split_at_a_thousands_separator(self):
        for comma in (",", "，"):
            prefix = "あ" * 76 + "、"
            amount = "合計は2" + comma + "980円です"
            line = prefix + amount + "ね" * 22
            self.assertEqual(list(split_text(line)), [prefix, line[len(prefix) :]])
            with self.assertRaises(ValueError):
                list(split_text("あ" * 98 + "2" + comma + "980円です。"))

    def test_short_command_outside_checkout(self):
        with TemporaryDirectory() as d:
            command = Path(d) / "bouyomi"
            command.symlink_to(ROOT / "bouyomi")
            help_text = subprocess.check_output([command, "--help"], cwd=d, text=True)
            self.assertIn("bouyomi ", help_text.splitlines()[0])
            script = Path(d) / "script.txt"
            script.write_text("≠MEの曲を聴きました。", encoding="utf-8")
            result = subprocess.check_output(
                [command, "--print-reading", "-f", script.name], cwd=d, text=True
            )
            self.assertEqual(result.strip(), "ノットイコールミーの曲を聴きました。")

    def test_overwrite_and_invalid_input(self):
        with TemporaryDirectory() as d:
            old = Path(d) / "old.wav"
            old.write_bytes(b"original")
            directions = Path(d) / "directions.json"
            directions.write_text(
                '{"seeds":[5],"pauses":[0,0],"instructions":["小さな声で。"]}'
            )
            for opts in [
                ["x", "--phrasing", str(directions), "--steady"],
                ["test", "-o", str(old)],
                ["test", "--format", "wav", "-o", str(old.with_suffix(".mp3"))],
                ["--score", str(old), "--format", "mp3"],
                ["  "],
                ["x", "--mode", "unknown"],
                ["x", "--mode", "gentle", "--steady"],
                ["x", "--mode", "gentle", "--phrasing", str(directions)],
                ["--score", str(old), "--mode", "gentle"],
                ["x", "--mode", "calm", "--style", "gentle"],
                ["--score", str(old), "--mode", "bright"],
                ["x", "--style", "   "],
                ["x", "--style", "[cheerful]"],
                ["--score", str(old), "--style", "cheerful"],
                ["x", "--speed", "nan"],
                ["x", "--seed", "-1"],
                ["x", "--seed", "123", "--phrasing", "timing.json"],
                ["--score", str(old), "--phrasing", "timing.json"],
                ["x", "--smooth", "--retake"],
                ["x", "--focus", "ranges.json"],
                ["x", "--match", "--smooth"],
                ["--score", str(old), "--play"],
                ["--score", str(old), "--no-match"],
                ["x", "--no-match", "--focus", "ranges.json"],
                ["--score", str(old), "--retake"],
                ["--score", str(old), "--polish"],
            ]:
                r = subprocess.run(
                    [ROOT / "bouyomi", *opts],
                    check=False,
                    cwd=d,
                    capture_output=True,
                )
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(b"bouyomi:", r.stderr)
            self.assertEqual(old.read_bytes(), b"original")
