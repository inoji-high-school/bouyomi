"""Check a single standard take using a local Japanese transcription."""

import json
import os
import sys
from datetime import UTC, datetime

import haas
from pronunciation import reading_key

MODEL = "openai/whisper-small"
REVISION = "973afd24965f72e36ca33b3055d56a652f456b4d"
MAX_SAMPLES = 30 * 48000


def load_transcriber(vocabulary, *, local_model=None, prefer_haas=False):
    if prefer_haas and local_model is None:
        backend = os.getenv("BOUYOMI_ASR", "auto")
        if backend not in {"auto", "haas", "whisper"}:
            raise ValueError(
                "BOUYOMI_ASR は auto / haas / whisper から選んでください。"
            )
        if backend == "haas" or (
            backend == "auto" and (haas.MODEL.is_symlink() or haas.MODEL.exists())
        ):
            return haas.transcribe

    from scipy.signal import resample_poly

    try:
        import torch
        from transformers import WhisperForConditionalGeneration, WhisperProcessor
    except ModuleNotFoundError as exc:
        if exc.name not in {"torch", "transformers"}:
            raise
        raise RuntimeError(
            "--check-reading は開発用です。./setup.sh --dev を実行し、"
            "README.md の「読み間違いを調べる」に従ってください。"
        ) from exc

    source = MODEL if local_model is None else local_model
    revision = REVISION if local_model is None else "main"
    try:
        processor = WhisperProcessor.from_pretrained(
            source, revision=revision, local_files_only=True
        )
        model = WhisperForConditionalGeneration.from_pretrained(
            source,
            revision=revision,
            local_files_only=True,
            use_safetensors=True,
            dtype=torch.float32,
        ).eval()
    except OSError as exc:
        if local_model is not None:
            raise RuntimeError(f"音声認識モデルを読み込めません。{source}") from exc
        raise RuntimeError(
            f"{MODEL} を読み込めません。通常の読み上げでは --check-reading を外してください。"
            "品質検証で使う場合は README.md の「読み間違いを調べる」を確認してください。"
        ) from exc
    # Prompting with the full script can hide missing words.
    prompt = (
        processor.get_prompt_ids(vocabulary, return_tensors="pt")
        if vocabulary
        else None
    )

    @torch.inference_mode()
    def transcribe(audio):
        inputs = processor(
            resample_poly(audio, 1, 3),
            sampling_rate=16000,
            return_tensors="pt",
            return_attention_mask=True,
        )
        tokens = model.generate(
            **inputs,
            language="ja",
            task="transcribe",
            do_sample=False,
            prompt_ids=prompt,
        )
        return processor.batch_decode(
            tokens, skip_special_tokens=True, clean_up_tokenization_spaces=False
        )[0].strip()

    return transcribe


def check_reading(line, spoken, audio, seed, retry, transcribe, log, *, audit=None):
    """Only replace a suspected misreading when the entire second take matches."""
    expected = reading_key(spoken)
    if not expected or len(audio) > MAX_SAMPLES:
        print(
            "読みを照合できません。文字がないか、区間が30秒を超えています。",
            file=sys.stderr,
        )
        return audio, seed
    heard = transcribe(audio)
    if reading_key(heard) == expected:
        return audio, seed

    new_seed = (seed + 10007) % 2**53
    candidate = retry(new_seed)
    issue = audit(candidate) if audit else None
    second = (
        transcribe(candidate) if not issue and len(candidate) <= MAX_SAMPLES else None
    )
    accepted = (
        second is not None
        and reading_key(second) == expected
        and 0.8 * len(audio) <= len(candidate) <= 1.2 * len(audio)
    )
    record = {
        "time": datetime.now(UTC).isoformat(),
        "text": line,
        "spoken": spoken,
        "seed": seed,
        "heard": heard,
        "retry_seed": new_seed,
        "retry_heard": second,
        "accepted": accepted,
    }
    if issue:
        record["retry_issue"] = issue
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    result = "読み直しを採用" if accepted else "元の音声を維持"
    print(f"音声認識と原稿に差がありました。{result}（記録先 {log}）", file=sys.stderr)
    return (candidate, new_seed) if accepted else (audio, seed)
