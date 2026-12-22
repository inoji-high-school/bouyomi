#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
blas=$(bash patches/blas.sh)
version=0.2.1
src="build/irodori-cpu-$version"
release="build/release-$version"
mkdir -p build bin
tar -xzf "vendor/irodori-cpu-$version.tar.gz" -C build
patch -d "$src" -p1 -F0 < patches/blas.patch
cp patches/blas.cpp "$src/src/kernels/"
patch -d "$src" -p1 -F0 < patches/retake.patch
patch -d "$src" -p1 -F0 < patches/decoder.patch
patch -d "$src" -p1 -F0 < patches/stream.patch
patch -d "$src" -p1 -F0 < patches/packed-int8.patch
patch -d "$src" -p1 -F0 < patches/pdd.patch
patch -d "$src" -p1 -F0 < patches/conditions.patch
patch -d "$src" -p1 -F0 < patches/worker.patch
patch -d "$src" -p1 -F0 < patches/resident-cancel.patch
patch -d "$src" -p1 -F0 < patches/speaker-rope.patch
patch -d "$src" -p1 -F0 < patches/voice-kv.patch
patch -d "$src" -p1 -F0 < patches/blas-check.patch
patch -d "$src" -p1 -F0 < patches/voice-batch.patch
patch -d "$src" -p1 -F0 < patches/quiet-frame.patch
patch -d "$src" -p1 -F0 < patches/text-pack.patch
patch -d "$src" -p1 -F0 < patches/time-conditions.patch
patch -d "$src" -p1 -F0 < patches/duration-conditions.patch
patch -d "$src" -p1 -F0 < patches/text-tiles.patch
patch -d "$src" -p1 -F0 < patches/dit-workspace.patch
patch -d "$src" -p1 -F0 < patches/file-gain.patch
patch -d "$src" -p1 -F0 < patches/model-download.patch
if [[ -f "$release/CMakeCache.txt" ]]; then
    cache_dir=$(sed -n 's/^CMAKE_CACHEFILE_DIR:INTERNAL=//p' "$release/CMakeCache.txt" | head -n 1)
    if [[ "$cache_dir" != "$PWD/$release" ]]; then
        echo "CMake キャッシュの場所が現在のフォルダと違うため、$release を作り直します（記録: ${cache_dir:-不明}）" >&2
        rm -rf "$release"
    fi
fi
cmake=(uv tool run --from cmake==4.5.1 cmake)
"${cmake[@]}" -S "$src" -B "$release" -DCMAKE_BUILD_TYPE=Release -DIRODORI_USE_BLAS="$blas"
"${cmake[@]}" --build "$release" -j "${CMAKE_BUILD_PARALLEL_LEVEL:-6}" --target kernels-check irodori-cpu
"$release/kernels-check"
install -m 755 "$release/irodori-cpu" bin/irodori-cpu
if [[ ${1:-} != --build-only ]]; then
    if [[ ! -f models/pdd4.gguf || ! -f models/dena-768.gguf ]]; then
        bin/irodori-cpu pull irodori-tts-v5-pdd4
    fi
fi
