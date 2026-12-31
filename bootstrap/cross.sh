#!/bin/sh
set -eu
if [ "$#" != 5 ]; then
    echo "usage: sh bootstrap/cross.sh COMPILER FILE.nax TRIPLE SYSROOT OUTPUT" >&2
    exit 1
fi
: "${CLANG:=clang}"
case "$3" in
    aarch64-*-linux-*|x86_64-*-linux-*) ;;
    *) echo "expected 64-bit Linux target" >&2; exit 1 ;;
esac
case "$5" in *.nax|"$1"|"$2") echo "invalid output" >&2; exit 1 ;; esac
root=$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
"$1" c "$2" > "$temp/app.c" || { cat "$temp/app.c" >&2; exit 1; }
"$CLANG" --target="$3" --sysroot="$4" -std=c11 -pthread -I"$root/bootstrap" \
    -Wno-override-module "$temp/app.c" "$root/naxos/runtime.ll" -o "$temp/program"
mv "$temp/program" "$5"
