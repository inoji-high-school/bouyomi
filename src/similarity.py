"""Compare speech with local reference recordings using WavLM speaker embeddings."""

import sys
from importlib.util import find_spec

import numpy as np
import soundfile as sf

MODEL = "microsoft/wavlm-base-plus-sv"
REVISION = "feb593a6c23c1cc3d9510425c29b0a14d2b07b1e"
MODEL_FILES = ("config.json", "preprocessor_config.json", "pytorch_model.bin")


def model_cached():
    if find_spec("huggingface_hub") is None:
        return False
    from huggingface_hub import try_to_load_from_cache

    return all(
        isinstance(try_to_load_from_cache(MODEL, name, revision=REVISION), str)
        for name in MODEL_FILES
    )


def prepare_model():
    if model_cached():
        return
    from huggingface_hub import hf_hub_download

    print("声の比較に使う WavLM を取得します。", flush=True)
    for name in MODEL_FILES:
        hf_hub_download(MODEL, name, revision=REVISION)


def read_audio(path):
    audio, rate = sf.read(path, dtype="float32")
    if audio.ndim != 1 or rate != 48000:
        raise ValueError(f"48 kHz、モノラルの音声を指定してください。{path}")
    return audio


def load_speaker(path, *, optional=False, executor=None):
    files = sorted(f for f in path.glob("*.wav") if f.is_file())
    if not files:
        if optional:
            return None
        raise ValueError(f"比較に使う録音がありません。{path}")
    if not model_cached():
        message = "声の比較に使う WavLM がありません。"
        if not optional:
            raise ValueError(
                message
                + "README の「録音と比較して読み上げる場合」を確認してください。"
            )
        print(
            message + "今回は比較を省きます。./setup.sh で取得できます。",
            file=sys.stderr,
        )
        return None
    if executor is not None:
        return executor.submit(Speaker, files)
    return Speaker(files)


class Speaker:
    def __init__(self, files=(), *, vectors=None):
        import torch
        from torchaudio.transforms import Resample
        from transformers import Wav2Vec2FeatureExtractor, WavLMForXVector

        self.files = files
        self.to_16k = Resample(48000, 16000, dtype=torch.float32)
        self.processor = Wav2Vec2FeatureExtractor.from_pretrained(
            MODEL, revision=REVISION, local_files_only=True
        )
        self.model = WavLMForXVector.from_pretrained(
            MODEL, revision=REVISION, local_files_only=True
        ).eval()
        if vectors is None:
            self.references = torch.stack(
                [self.embedding(read_audio(path)) for path in self.files]
            )
        else:
            # The recording classifier already normalized each WavLM vector.
            references = torch.as_tensor(vectors, dtype=torch.float32)
            if (
                files
                or references.ndim != 2
                or len(references) == 0
                or references.shape[1] != self.model.config.xvector_output_dim
                or not torch.allclose(
                    references.norm(dim=1), torch.ones(len(references))
                )
            ):
                raise ValueError("比較用の話者の特徴を確認してください。")
            self.references = references

    def embedding(self, x):
        import torch

        if len(x) < 48000 or not np.isfinite(x).all() or np.max(np.abs(x)) < 0.006:
            raise ValueError("比較には発声を含む1秒以上の音声が必要です。")
        with torch.inference_mode():
            samples = self.to_16k(torch.from_numpy(x)).numpy()
            inputs = self.processor(samples, sampling_rate=16000, return_tensors="pt")
            vector = self.model(**inputs).embeddings[0]
            if not torch.isfinite(vector).all() or vector.norm() == 0:
                raise ValueError("話者の特徴を抽出できません。")
            return torch.nn.functional.normalize(vector, dim=0)

    def scores(self, x):
        return self.references @ self.embedding(x)

    def score(self, x):
        return self.scores(x).mean().item()

    def score_file(self, path):
        x = read_audio(path)
        # Bound the model's attention memory and avoid a tiny last fragment.
        parts = np.array_split(x, max(1, (len(x) + 479999) // 480000))
        values = [self.score(part) for part in parts]
        return {
            "file": str(path),
            "model": MODEL,
            "revision": REVISION,
            "references": len(self.references),
            "seconds": len(x) / 48000,
            "similarity": float(np.mean(values)),
            "windows": values,
        }


if __name__ == "__main__":
    prepare_model()
