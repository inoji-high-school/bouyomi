"""Expose the pinned Japanese TTS tools without loading Node for normal speech."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = {
    "batch": "batch-tts.mjs",
    "audit": "audit-take.mjs",
    "assemble": "assemble-asmr.mjs",
    "make-voice": "make-voice.mjs",
}
HELP = """bouyomi studio COMMAND [OPTIONS]

  tts MODEL -o FILE TEXT     speech.cpp で合成（Irodori v4・v5、Drama の GGUF）
  serve MODEL               speech.cpp の HTTP サーバーを起動
  render TEXT --out-dir DIR  辞書と登録声を使い、検査から結合まで実行
  batch SCRIPT --out-dir DIR 候補の保存、読み直し、前の音声の引き継ぎ
  audit WAV_OR_DIR          音声や非言語音の検査
  assemble TIMELINE --out WAV クリップをつないで仕上げる
  make-voice                参照音声から声を作る

各コマンドの --help で指定方法を確認できます。docs/studio.md を参照してください。"""


def tool_command(argv):
    command, *args = argv
    local = ROOT / "bin/haas/speech"
    speech = os.environ.get("BOUYOMI_SPEECH") or (
        str(local) if local.is_file() else "speech"
    )
    if command in ("tts", "serve"):
        program = speech
        args.insert(0, command)
    elif command in TOOLS:
        program = "node"
        script = ROOT / "vendor/japanese-tts-asmr/scripts" / TOOLS[command]
        if command != "assemble":
            args = ["--speech", speech, *args]
        args.insert(0, str(script))
    else:
        raise ValueError(HELP)
    return [program, *args]


def master(folder):
    subprocess.run(
        tool_command(
            [
                "assemble",
                str(folder / "timeline.json"),
                "--out",
                str(folder / "master.wav"),
                "--timeline",
                str(folder / "positions.json"),
            ]
        ),
        check=True,
        stdout=sys.stderr,
    )


def run(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(HELP)
        return
    if argv[0] == "render":
        from studio_render import render

        render(argv[1:])
        return
    command = tool_command(argv)
    program = command[0]
    try:
        os.execvp(program, command)
    except FileNotFoundError as exc:
        raise RuntimeError(
            f"{program} が見つかりません。docs/studio.md を確認してください。"
        ) from exc
