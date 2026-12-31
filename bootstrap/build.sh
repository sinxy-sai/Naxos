#!/bin/sh
# With a seed executable this path needs only the Naxos sources, Clang,
# a POSIX C toolchain and the shared runtime. No Python or llvmlite.
set -eu
if [ "$#" != 3 ] && [ "$#" != 5 ]; then
    echo "usage: $0 COMPILER SOURCE.nax OUTPUT [--lib PATH]" >&2
    exit 1
fi
root=$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)
compiler=$1
src=$2
out=$3
shift 3
ffi=
if [ "$#" = 2 ]; then
    if [ "$1" != --lib ] || [ ! -f "$2" ]; then
        echo "expected --lib PATH to a trusted library" >&2
        exit 1
    fi
    ffi=-DNX_LINK_FFI
    case "$2" in
        /*) set -- "$2" ;;
        *) set -- "$PWD/$2" ;;
    esac
fi
case "$out" in
    *.nax|"$compiler"|"$src") echo "refusing to replace input" >&2; exit 1 ;;
esac
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
if ! "$compiler" c "$src" > "$dir/program.c"; then
    cat "$dir/program.c" >&2
    exit 1
fi
# Read from stdin for stable module names in the fixed-point comparison.
: "${CLANG:=clang}" "${CC:=cc}"
"$CLANG" -x c -std=c11 $ffi -I"$root/bootstrap" -O0 -g0 -S -emit-llvm - \
    < "$dir/program.c" -o "$dir/program.ll"
"$CLANG" -Wno-override-module -c "$dir/program.ll" -o "$dir/program.o"
"$CLANG" -Wno-override-module -c "$root/naxos/runtime.ll" -o "$dir/runtime.o"
"$CC" -pthread "$dir/program.o" "$dir/runtime.o" "$@" -o "$dir/program"
mv "$dir/program.ll" "$out.ll"
mv "$dir/program" "$out"
