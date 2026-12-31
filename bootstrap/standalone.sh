#!/bin/sh
# Rebuild from the portable C snapshot without an installed Naxos or Python.
set -eu
if [ "$#" != 1 ]; then echo "usage: sh bootstrap/standalone.sh OUTPUT" >&2; exit 1; fi
case "$1" in
    /*) out=$1 ;;
    *) out=$PWD/$1 ;;
esac
case "$out" in *.c|*.h|*.nax|*.sh|*.ll) echo "invalid output" >&2; exit 1 ;; esac
cd "$(dirname "$0")/.."
: "${CLANG:=clang}" "${CC:=cc}"
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
"$CLANG" -Wno-override-module -c naxos/runtime.ll -o "$temp/runtime.o"
"$CC" -std=c11 -O0 bootstrap/stage0.c "$temp/runtime.o" -o "$temp/seed"
sh bootstrap/build.sh "$temp/seed" bootstrap/compiler.nax "$temp/gen1"
sh bootstrap/build.sh "$temp/gen1" bootstrap/compiler.nax "$temp/gen2"
cmp "$temp/gen1.ll" "$temp/gen2.ll"
mv "$temp/gen2" "$out"
echo "Verified self-hosted compiler: $out"
