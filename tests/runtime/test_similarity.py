import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

import numpy as np
import soundfile as sf
import torch

from similarity import (
    MODEL,
    MODEL_FILES,
    REVISION,
    Speaker,
    load_speaker,
    prepare_model,
    read_audio,
)


class SimilarityTests(unittest.TestCase):
    def test_setup_downloads_only_for_incomplete_cache(self):
        with (
            patch("huggingface_hub.try_to_load_from_cache") as cached,
            patch("huggingface_hub.hf_hub_download") as download,
        ):
            cached.return_value = "/cached/file"
            prepare_model()
            download.assert_not_called()
            cached.side_effect = ["/cached/config", "/cached/processor", None]
            prepare_model()
            self.assertEqual(
                download.call_args_list,
                [call(MODEL, name, revision=REVISION) for name in MODEL_FILES],
            )

    def test_cosine_is_averaged_over_references(self):
        speaker = Speaker.__new__(Speaker)
        speaker.references = torch.eye(2)
        speaker.embedding = Mock(return_value=torch.tensor([1.0, 0.0]))
        self.assertEqual(speaker.score(np.ones(48000)), 0.5)

    def test_precomputed_reference_vectors_are_checked_and_never_encoded_twice(self):
        with (
            patch("transformers.WavLMForXVector.from_pretrained") as model,
            patch("transformers.Wav2Vec2FeatureExtractor.from_pretrained"),
            patch.object(
                Speaker, "embedding", return_value=torch.tensor([1.0, 0.0])
            ) as encode,
        ):
            model.return_value.eval.return_value.config.xvector_output_dim = 2
            speaker = Speaker(vectors=[[1.0, 0.0], [0.0, 1.0]])
            encode.assert_not_called()
            self.assertEqual(speaker.score(np.ones(48000)), 0.5)
            for vectors in ([], [[1.0]], [[0.0, 0.0]], [[float("nan"), 0.0]]):
                with self.assertRaises(ValueError):
                    Speaker(vectors=vectors)

    def test_rejects_silence_and_short_or_invalid_signal(self):
        speaker = Speaker.__new__(Speaker)
        for x in [np.zeros(48000), np.ones(100), np.full(48000, np.nan)]:
            with self.assertRaises(ValueError):
                speaker.embedding(x)

    def test_empty_references_and_audio_format(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            with self.assertRaises(ValueError):
                load_speaker(path)
            for shape, rate in [((48000, 2), 48000), ((48000,), 16000)]:
                sf.write(path / "bad.wav", np.zeros(shape), rate)
                with self.assertRaises(ValueError):
                    read_audio(path / "bad.wav")

    def test_windows_cover_entire_file_without_a_short_tail(self):
        speaker = Speaker.__new__(Speaker)
        speaker.references = torch.eye(2)
        speaker.score = Mock(side_effect=[0.6, 0.8])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "speech.wav"
            sf.write(path, np.full(480001, 0.1), 48000)
            result = speaker.score_file(path)
        self.assertEqual(
            [len(c.args[0]) for c in speaker.score.call_args_list], [240001, 240000]
        )
        self.assertAlmostEqual(result["similarity"], 0.7)
