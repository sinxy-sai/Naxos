#!/bin/sh
# Run from the repository root after building generation 1.
set -eu
seed=$1
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
src=bootstrap/compiler.nax
bootstrap/build.sh "$seed" "$src" "$dir/gen2"
bootstrap/build.sh "$dir/gen2" "$src" "$dir/gen3"
cmp "$dir/gen2.ll" "$dir/gen3.ll"
echo "Generation 2 and 3 LLVM IR match"
for program in examples/*.nax "$src"; do
    "$seed" bytecode "$program" > "$dir/reference"
    for compiler in "$dir/gen2" "$dir/gen3"; do
        "$compiler" bytecode "$program" > "$dir/result"
        cmp "$dir/reference" "$dir/result"
        if [ "$program" != "$src" ]; then
            bootstrap/build.sh "$compiler" "$program" "$dir/example"
            "$dir/example" > "$compiler.out"
        fi
    done
    if [ "$program" != "$src" ]; then
        cmp "$dir/gen2.out" "$dir/gen3.out"
        cat "$dir/gen2.out"
    fi
    echo "Verified $program"
done
