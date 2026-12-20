"""Command line driver. The frontend and VM can run without LLVM installed."""

import argparse
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory

from . import __version__
from .compiler import compile_source
from .lexer import Diagnostic
from .vm import execute

EXE = ".exe" if os.name == "nt" else ""


def arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="naxos", description="Naxos language tools")
    parser.add_argument("--version", action="version", version=f"Naxos {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="check syntax and types without executing")
    run = commands.add_parser("run", help="execute a program")
    run.add_argument("--mode", choices=("vm", "jit", "aot"), default="vm")
    build = commands.add_parser("build", help="link a native executable (AOT)")
    emit = commands.add_parser("emit", help="inspect bytecode or LLVM output")
    emit.add_argument("--kind", choices=("bytecode", "llvm", "asm", "obj"), default="bytecode")
    for cmd in (check, run, build, emit):
        cmd.add_argument("source", type=Path, metavar="FILE.nax")
    for cmd in (run, build, emit):
        cmd.add_argument("-O", type=int, choices=range(4), default=2, help="LLVM optimization level (default 2)")
    for cmd in (build, emit):
        cmd.add_argument("-o", "--output", type=Path, help="output file")
    return parser


def native(program, opt):
    try:
        from .native import NativeCode
    except ImportError as exc:
        raise RuntimeError(
            f'cannot load llvmlite ({exc}). Run python -m pip install "llvmlite>=0.47,<0.48"'
        ) from exc
    return NativeCode(program, opt)


def dispatch(args) -> int:
    path = args.source
    if path.suffix != ".nax":
        raise ValueError("source file must have the .nax extension")
    source = path.read_text(encoding="utf-8-sig")
    try:
        program = compile_source(source, str(path))
    except Diagnostic as exc:
        print(exc.render(str(path), source), file=sys.stderr)
        return 1
    if args.command == "check":
        print(f"{path}: OK")
        return 0
    if args.command == "run":
        if args.mode == "vm":
            return execute(program, sys.stdin.buffer, sys.stdout.buffer, sys.stderr.buffer)
        code = native(program, args.O)
        if args.mode == "jit":
            return code.jit()
        with TemporaryDirectory() as folder:
            exe = Path(folder) / ("program" + EXE)
            code.build(exe)
            return subprocess.run([str(exe)]).returncode

    output = args.output
    if args.command == "build":
        output = output or path.with_suffix(EXE)
        if EXE and not output.suffix:
            output = output.with_suffix(EXE)
    if output and (output.suffix.lower() == ".nax" or output.resolve() == path.resolve()
                   or (output.exists() and output.samefile(path))):
        raise ValueError("refusing to overwrite a Naxos source file")
    if args.command == "build":
        native(program, args.O).build(output)
        print(output)
        return 0
    if args.kind == "obj" and output is None:
        raise ValueError("emit --kind obj requires -o FILE")
    data = (program.listing().encode() if args.kind == "bytecode"
            else native(program, args.O).emit(args.kind))
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
    else:
        sys.stdout.buffer.write(data)
    return 0


def main(argv=None) -> int:
    args = arguments().parse_args(argv)
    try:
        return dispatch(args)
    except RecursionError:
        print("naxos: source nesting exceeds the frontend limit", file=sys.stderr)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"naxos: {exc}", file=sys.stderr)
    return 1
