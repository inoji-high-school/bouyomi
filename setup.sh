#!/bin/bash
set -euo pipefail
umask 077
caller_path=$PATH
existing_command=$(type -P bouyomi || true)
cd "$(dirname "$0")"
local_bin="$HOME/.local/bin"
export PATH="$PATH:$local_bin"
export CMAKE_BUILD_PARALLEL_LEVEL="${CMAKE_BUILD_PARALLEL_LEVEL:-4}"

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

usage='使い方: ./setup.sh [--dev | --voice ID | --model-release OWNER/REPO@TAG | --check | --help]'
initial_voice=
model_release=
if [[ ${1:-} == --model-release ]]; then
    [[ $# == 2 && -n $2 ]] || fail "$usage"
    model_release=$2
    set --
fi
if [[ ${1:-} == --voice ]]; then
    [[ $# == 2 && $2 =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ && $2 != none ]] || fail "$usage"
    initial_voice=$2
    if [[ ! -f "voices/$initial_voice.gguf" && ! -d "recordings/$initial_voice" ]]; then
        fail "recordings/$initial_voice/ に登録する声の録音を置いてください。"
    fi
    set -- --dev
fi
(( $# <= 1 )) || fail "$usage"
case "${1:-}" in
    --help|-h)
        printf '%s\n' \
            './setup.sh          recordings/default/ の音源を初回に登録し、試し読み' \
            'セットアップ後は bouyomi で読み上げ。必要なら uv tool update-shell で PATH を設定' \
            './setup.sh --voice ID  recordings/ID/ から声を登録。最初の声を既定に設定' \
            './setup.sh --model-release OWNER/REPO@TAG  登録声 default の専用 RF を取得（off で解除）' \
            './setup.sh --dev    読み上げに加えてテストと評価用のパッケージを導入' \
            './setup.sh --check  OS・依存ツール・再ビルドの要否だけを確認（変更なし）' \
            'Ubuntu 24.04 では不足パッケージを apt-get で導入します（一般ユーザーの場合のみ sudo）。' \
            '初回は PDD 4（約1.76 GB）と読み辞書を取得します。PDD 2、MF、RF は使うときに自動取得します。' \
            'output/<ボイス名>/references/select/ に比較用 WAV があれば WavLM も取得します。' \
            'Studio、Node.js、speech.cpp、Irodori v4、Drama-3-Japanese は任意です。この処理では取得しません。' \
            'Haas・Whisper は読み間違いを検証するときだけ別途取得します。詳しくは docs/setup.md を参照してください。'
        exit 0 ;;
    ''|--dev|--check) ;;
    *) fail "$usage" ;;
esac

blas=$(bash patches/blas.sh)
missing=()
case "$(uname -s)" in
    Linux)
        # shellcheck source=/dev/null
        source /etc/os-release
        [[ "$ID" == ubuntu && "${VERSION_ID:-}" == 24.04 ]] ||
            fail 'Linux の自動セットアップは Ubuntu 24.04 が対象です。'
        packages=(git openssh-client curl ca-certificates build-essential patch
                  python3-dev ffmpeg libsndfile1)
        if [[ -n $model_release && $model_release != off ]] && ! command -v gh >/dev/null; then
            packages+=(gh)
        fi
        if [[ $blas == ON ]]; then
            packages+=(libopenblas-dev)
        fi
        for pkg in "${packages[@]}"; do
            if [[ $(dpkg-query -W -f='${db:Status-Status}' "$pkg" 2>/dev/null) != installed ]]; then
                missing+=("$pkg")
            fi
        done
        if (( ${#missing[@]} )); then
            printf 'Ubuntu で不足しているパッケージ: %s\n' "${missing[*]}"
        fi
        ;;
    Darwin)
        export PATH="/opt/homebrew/opt/ffmpeg@8/bin:$PATH"
        xcode-select -p >/dev/null || fail 'xcode-select --install を実行してください。'
        for tool in ffmpeg ffprobe; do
            command -v "$tool" >/dev/null || fail 'brew install ffmpeg@8 を実行してください。'
        done
        ;;
    *) fail 'Ubuntu 24.04 または macOS で実行してください。' ;;
esac

uv_bin=$(command -v uv) || fail 'uv が見つかりません。https://docs.astral.sh/uv/getting-started/installation/ から導入し、再実行してください。'
uv --version

if (( ${#missing[@]} )); then
    [[ ${1:-} != --check ]] || exit 1
    apt_command=(apt-get)
    if [[ $(id -u) != 0 ]]; then
        command -v sudo >/dev/null || fail "管理者に次のパッケージの導入を依頼してください。 ${missing[*]}"
        apt_command=(sudo apt-get)
    fi
    if ! "${apt_command[@]}" update || ! "${apt_command[@]}" install -y --no-remove "${missing[@]}"; then
        fail "Ubuntu の依存パッケージを導入できませんでした。上の apt-get のエラーと README.md を確認してください。不足分: ${missing[*]}"
    fi
fi

engine=bin/irodori-cpu
needs_build() {
    local version src input dependencies linked
    [[ -x "$engine" ]] || return 0
    if ! version=$("$engine" --version 2>&1); then
        printf '%s\n' "$version" >&2
        if [[ $blas == ON && $version == *libopenblas.so* ]]; then
            fail 'OpenBLAS を読み込めません。README.md の「途中で止まったら」を確認してください。'
        fi
        return 0
    fi
    src=${version/irodori-cpu /irodori-cpu-}
    [[ -f "vendor/$src.tar.gz" && -f "build/$src/skills/irodori-cpu/scripts/irodori_worker.py" ]] || return 0
    if [[ $(uname -s) == Linux ]]; then
        # Inspect the binary in use, even if a previous build stopped after configuration.
        dependencies=$(LC_ALL=C readelf -d "$engine") || return 0
        linked=OFF
        if [[ $dependencies == *libopenblas.so* ]]; then
            linked=ON
        fi
        [[ $linked == "$blas" ]] || return 0
    fi
    for input in build.sh patches/blas.sh vendor/irodori-cpu-*.tar.gz patches/blas.cpp patches/*.patch; do
        [[ -f "$input" && ! "$input" -nt "$engine" ]] || return 0
    done
    return 1
}

if needs_build; then
    rebuild=yes
    echo 'irodori-cpu のビルドが必要です。'
else
    rebuild=no
    echo 'ビルド済みの irodori-cpu を使います。'
fi

if [[ ${1:-} == --check ]]; then
    echo 'セットアップの前提条件を確認しました。'
    exit 0
fi

check_audio() {
    ffprobe -v error -select_streams a:0 -show_entries stream=codec_name,sample_rate,channels,duration \
        -of default=noprint_wrappers=1 "$1" |
        awk -v expected="$2" -F= '
            $1 == "codec_name"  {codec = ($2 == expected)}
            $1 == "sample_rate" {rate = ($2 == 48000)}
            $1 == "channels"    {mono = ($2 == 1)}
            $1 == "duration"    {duration = $2 + 0}
            END {exit !(codec && rate && mono && duration > 0)}
        ' ||
        fail "テスト音声の形式または長さを確認できませんでした。$1"
}

mkdir -p voices recordings/default

compare=no
for recording in output/*/references/select/*.wav; do
    if [[ -f "$recording" ]]; then
        compare=yes
        break
    fi
done

if [[ ${1:-} == --dev ]]; then
    echo '開発用に読み上げとテスト・評価の環境を用意します。'
    groups=(--group dev)
else
    echo '普段の読み上げ環境を用意します。'
    groups=(--no-dev)
    if [[ $compare == yes ]]; then
        groups+=(--group match)
    fi
fi
# The offline launcher always uses this checkout's environment.
export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
if ! uv sync --locked --inexact "${groups[@]}"; then
    fail 'Python と依存パッケージの準備に失敗しました。上のエラーと README.md の「途中で止まったら」を確認してください。'
fi
if [[ $rebuild == yes ]]; then
    echo '音声合成エンジンをビルドします。初回は数分かかることがあります。'
    ./build.sh --build-only
fi
echo '読み上げモデルを確認し、足りないファイルをダウンロードします。'
"$engine" --version
.venv/bin/python -I src/speech_models.py

if [[ $compare == yes ]]; then
    uv run --no-sync python -I src/similarity.py
fi
if (( $# == 0 )) && [[ ! -f voices/default.gguf ]]; then
    count=$(.venv/bin/python -I bench/source_audio.py recordings/default)
    if (( count > 0 )); then
        initial_voice=default
    fi
fi
if [[ -n "$initial_voice" ]]; then
    if [[ -f "voices/$initial_voice.gguf" ]]; then
        ./bouyomi set-default --if-unset "$initial_voice"
    else
        uv run --locked --dev bench/train_voice.py "$initial_voice"
    fi
fi
unset BOUYOMI_SETUP_RF
if [[ -n $model_release ]]; then
    if [[ $model_release == off ]]; then
        BOUYOMI_SETUP_RF=off
    else
        [[ -f voices/default.gguf && $(cat voices/.default) == default ]] ||
            fail '登録声 default を既定にしてから実行してください。'
        command -v gh >/dev/null || fail 'GitHub CLI (gh) が必要です。'
        BOUYOMI_SETUP_RF=$(.venv/bin/python -I src/private_model.py prepare "$model_release")
    fi
    export BOUYOMI_SETUP_RF
fi
echo '標準・高速で試し読みします。'
audio=$(./bouyomi --profile standard 'こんにちは。今日もいい天気ですね。')
check_audio "$audio" mp3
tmp=$(mktemp -d)
trap 'rm -f "$tmp/test.wav" "$tmp/resident.wav"; rmdir "$tmp"' EXIT
./bouyomi --profile standard --fast --seed 75275 'こんにちは。' --format wav -o "$tmp/test.wav" >/dev/null
check_audio "$tmp/test.wav" pcm_s16le
if [[ -n $model_release ]]; then
    .venv/bin/python -I src/private_model.py activate "$BOUYOMI_SETUP_RF"
    unset BOUYOMI_SETUP_RF
fi
echo '標準・高速で試し読みできました。'
# 常駐ワーカーは起動したままのプロセスなので、エンジンやコードを更新しても
# 自分では入れ替わらない。動いていたら必ず止め、自動常駐が有効で turbo 用の
# モデルが手元にある場合は新しい版で起動し直して確認する。モデルがない場合は
# 取得せず、止めたままにする（次の --turbo で新しい版が起動する）。
resident_status=$(./bouyomi resident status)
if [[ "$resident_status" != *停止中* ]]; then
    ./bouyomi resident restart ||
        fail '常駐ワーカーを入れ替えられませんでした。合成が終わってから ./setup.sh をもう一度実行してください。'
    if [[ -f output/.resident && -f models/pdd2.gguf ]]; then
        ./bouyomi --turbo --seed 75275 'こんにちは。' --format wav -o "$tmp/resident.wav" >/dev/null
        check_audio "$tmp/resident.wav" pcm_s16le
        echo '常駐ワーカーを新しい版で起動し直しました。'
    else
        echo '常駐ワーカーを停止しました。次の --turbo で新しい版が起動します。'
    fi
fi
echo '--turbo 用のモデルがない場合、初回に約1.76 GB を追加で取得します。追加取得を避けるには --turbo --pdd 4 を使えます。'
command_path=${existing_command:-"$local_bin/bouyomi"}
if [[ -z "$existing_command" && ! -e "$command_path" && ! -L "$command_path" ]]; then
    mkdir -p "$local_bin"
    ln -s "$(pwd -P)/bouyomi" "$command_path"
fi
if [[ ! "$command_path" -ef ./bouyomi ]]; then
    printf '別の bouyomi があるため %s は変更しません。このフォルダでは ./bouyomi を使ってください。\n' "$command_path" >&2
elif [[ ":$caller_path:" != *":$local_bin:"* && -z "$existing_command" ]]; then
    if PATH="$caller_path" UV_TOOL_BIN_DIR="$local_bin" "$uv_bin" tool update-shell; then
        echo '新しいターミナルで bouyomi が使えます。'
    else
        echo 'シェルの設定に ~/.local/bin を追加してください。' >&2
    fi
    echo '今のターミナルで使うには、次を実行してください。'
    echo "export PATH=\"\$HOME/.local/bin:\$PATH\""
else
    echo "bouyomi を使えます。$command_path"
fi
printf 'セットアップが完了しました。テスト音声: %s\n' "$audio"
