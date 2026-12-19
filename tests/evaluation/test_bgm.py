import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import train_voice as train
from source_audio import RATE, Preparation


def scores(speech=0.9, music=0):
    return {"Speech": speech, "Music": music, "Singing": 0, "Laughter": 0}


def clip(n, seconds=10, source="clean"):
    return {
        "source": source,
        "sha256": str(n),
        "samples": seconds * RATE,
        "hz": 210,
        "scores": scores(),
        "vector": [1.0, 0.0],
    }


class TestBackgroundMusic(unittest.TestCase):
    def test_sufficient_clean_speech_never_opens_second_pass(self):
        for length in (120, 121, 130):
            rows = [clip(i) for i in range(12)]
            if length > 120:
                rows.append(clip(12, length - 120, "other"))
            with patch.object(train, "separated_clips") as recover:
                train.supplement(rows, {}, None, Preparation(), None, bool)
                recover.assert_not_called()

    def test_top_up_keeps_clean_clips_and_holds_out_comparison_file(self):
        rows = [clip(i) for i in range(11)] + [clip(12, 2, "comparison"), clip(0)]

        def results(*args):
            self.assertEqual(args[-2], {"comparison"})
            yield dict(clip(0), separated=True)
            yield dict(clip(13), separated=True, vector=[0.0, 1.0])
            yield dict(clip(14, 6, "mix"), separated=True)
            yield dict(clip(15, 5, "mix"), separated=True)
            yield dict(clip(16, 4, "mix"), separated=True)
            self.fail("should stop immediately at 120 seconds")

        with patch.object(train, "separated_clips", results):
            train.supplement(rows, {}, None, Preparation(), None, bool)
        chosen, sets = train.split_recordings(rows)
        self.assertEqual(sets["select"][0]["source"], "comparison")
        self.assertEqual(sum(r["samples"] for r in chosen), 120 * RATE)
        self.assertEqual(
            [r["sha256"] for r in chosen if r.get("separated")], ["14", "16"]
        )

    def test_continuous_audio_is_rechecked_and_cached_without_changing_source(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.wav"
            path.write_bytes(b"input")
            sources = [(path, 5, 0)]
            cache = Path(tmp) / "cache"

            def decode(source, dest, denoise):
                np.full(16 * RATE, 0.1, dtype="float32").tofile(dest)

            with (
                patch.object(train, "decode", decode),
                patch.object(train, "Classifier") as classifier,
                patch.object(train, "try_features", return_value={"hz": 210}),
                patch.object(train, "VocalSeparator") as separator,
            ):
                classifier.return_value.classify.side_effect = [
                    scores(music=0.5),
                    scores(music=0.3),
                    scores(music=0.3),
                    scores(),
                ]
                classifier.return_value.embedding.return_value = [1.0, 0.0]
                separator.return_value.side_effect = lambda x: x * 0.5
                rows, _ = train.analyze_recordings(sources, Preparation(), cache)
                self.assertEqual(len(rows), 1)
                self.assertTrue(rows[0]["separated"])
                self.assertEqual(rows[0]["start"], 8)
                self.assertEqual(
                    train.analyze_recordings(sources, Preparation(), cache)[0], rows
                )
                separator.assert_called_once()
                self.assertEqual(separator.return_value.call_count, 2)
                self.assertEqual(path.read_bytes(), b"input")

    def test_music_alone_and_uninterrupted_speech_do_not_trigger_separation(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "audio"
            source.write_bytes(b"input")

            def decode(source, dest, denoise):
                np.full(16 * RATE, 0.1, dtype="float32").tofile(dest)

            with (
                patch.object(train, "decode", decode),
                patch.object(train, "Classifier") as classifier,
                patch.object(train, "VocalSeparator") as separator,
            ):
                classifier.return_value.classify.side_effect = [
                    scores(0, 0.9),
                    scores(),
                ]
                rows, _ = train.analyze_recordings(
                    [(source, 5, 0)], Preparation(), Path(tmp)
                )
                self.assertFalse(rows)
                separator.assert_not_called()
