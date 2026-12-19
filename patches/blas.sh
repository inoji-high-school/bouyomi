#!/bin/bash
# Keep in sync with avx512_skx_fit in irodori-cpu's kernels/dispatch.cpp.
# A host must support all three extensions on every CPU to omit the BLAS backend.
set -eu
system=${1:-$(uname -s)}
machine=${2:-$(uname -m)}
info=${3:-/proc/cpuinfo}
if [[ $system == Linux && $machine == x86_64 && ${IRODORI_KERNELS:-} != openblas ]] &&
    [[ -r "$info" ]] && awk '
        /^processor[[:space:]]*:/ { cpus++ }
        /^flags[[:space:]]*:/ {
            if ($0 !~ /[[:space:]]avx512f([[:space:]]|$)/ ||
                $0 !~ /[[:space:]]avx512bw([[:space:]]|$)/ ||
                $0 !~ /[[:space:]]avx512vl([[:space:]]|$)/) exit 1
            flags++
        }
        END { if (!cpus || flags != cpus) exit 1 }
    ' "$info"; then
    echo OFF
else
    echo ON
fi
