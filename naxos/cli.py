"""Command line driver. The frontend and VM can run without LLVM installed."""

import argparse
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory

from . import __version__
from .compiler import compile_project
from .bytecode import Limits
from .project import Project
from . import packages, incremental, ffi, optimizer, bootstrap
from .lexer import Diagnostic
from .vm import execute

EXE = ".exe" if os.name == "nt" else ""


def arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="naxos", description="Naxos language tools")
    parser.add_argument("--version", action="version", version=f"Naxos {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    host = commands.add_parser("host", help="build the optional system library")
    host.add_argument("-o", "--output", type=Path, required=True)
    lint = commands.add_parser("lint", help="check lexical bindings")
    lint.add_argument("source", type=Path)
    doc = commands.add_parser("doc", help="generate Markdown API documentation")
    doc.add_argument("source", type=Path)
    doc.add_argument("-o", "--output", type=Path)
    fmt = commands.add_parser("fmt", help="format a source file or directory")
    fmt.add_argument("source", type=Path)
    fmt.add_argument("--check", action="store_true", help="report files without changing them")
    commands.add_parser("repl", help="start an interactive VM session")
    commands.add_parser("dap", help="serve VM Debug Adapter Protocol over stdio")
    commands.add_parser("lsp", help="serve Language Server Protocol over stdio")
    pkg = commands.add_parser("pkg", help="manage local and Git dependencies in naxos.json")
    actions = pkg.add_subparsers(dest="action", required=True)
    actions.add_parser("init")
    actions.add_parser("list")
    actions.add_parser("fetch", help="restore Git dependencies at their pinned commits")
    actions.add_parser("update", help="resolve Git constraints again")
    lock = actions.add_parser("lock", help="pin resolved imports for an entry file")
    lock.add_argument("source", type=Path, metavar="FILE.nax")
    actions.add_parser("remove").add_argument("name")
    add = actions.add_parser("add")
    add.add_argument("name")
    add.add_argument("folder")
    add.add_argument("--version", help="Git release constraint e.g. ^1.2.3, ~1.2.3 or 1.2.3")
    test = commands.add_parser("test", help="discover *_test.nax files and run test_* functions")
    test.add_argument("source", type=Path, nargs="?", default=Path("."))
    test.add_argument("--mode", choices=("vm", "jit", "aot"), default="vm")
    check = commands.add_parser("check", help="check syntax and types without executing")
    run = commands.add_parser("run", help="execute a program")
    run.add_argument("--mode", choices=("vm", "jit", "aot"), default="vm")
    build = commands.add_parser("build", help="link a native executable (AOT)")
    build.add_argument("--incremental", action="store_true", help="reuse unchanged executable")
    emit = commands.add_parser("emit", help="inspect bytecode or LLVM output")
    emit.add_argument("--target", help="64-bit Linux LLVM target triple")
    emit.add_argument("--kind", choices=("bytecode", "nxb", "ssa", "llvm", "asm", "obj"), default="bytecode")
    for cmd in (check, run, build, emit, lock, test):
        cmd.add_argument("--bootstrap", type=Path, metavar="COMPILER",
                         help="use a trusted self-hosted compiler for typed bytecode")
    for cmd in (check, run, build, emit):
        cmd.add_argument("source", type=Path, metavar="FILE.nax")
        cmd.add_argument("--locked", action="store_true", help="require matching FILE.nax.lock")
    for cmd in (run, build):
        cmd.add_argument("--lib", type=Path, help="trusted shared library for extern functions")
    for cmd in (run, build, emit):
        cmd.add_argument("--heap-limit", type=int, default=Limits.heap, help="logical heap bytes")
        cmd.add_argument("--input-limit", type=int, default=Limits.input, help="bytes per read")
        cmd.add_argument("--max-depth", type=int, default=Limits.depth, help="call frames")
        cmd.add_argument("-O", type=int, choices=range(4), default=2, help="LLVM optimization level (default 2)")
    for cmd in (build, emit):
        cmd.add_argument("-g", "--debug", action="store_true", help="include source locations")
        cmd.add_argument("-o", "--output", type=Path, help="output file")
    return parser


def native(program, opt, debug=False, target=None):
    try:
        from .native import NativeCode
    except ImportError as exc:
        raise RuntimeError(
            f'cannot load llvmlite ({exc}). Run python -m pip install "llvmlite>=0.47,<0.48"'
        ) from exc
    return NativeCode(program, opt, debug, target_triple=target)


def run_tests(path, mode, compiler=None):
    files = sorted(path.rglob("*_test.nax")) if path.is_dir() else [path]
    failed = 0
    total = 0
    for file in files:
        if file.suffix != ".nax":
            raise ValueError("expected a .nax test file")
        source = file.read_text("utf-8-sig")
        project = Project(str(file))
        try:
            project.load(source, str(file), imports=True)
        except Diagnostic as exc:
            print(exc.render(exc.token.path, project.sources[exc.token.path]), file=sys.stderr)
            failed += 1
            continue
        for fn in project.functions:
            name = fn.token.text
            if not name.startswith("test_") or fn.token.path != str(file):
                continue
            total += 1
            if fn.params or fn.generics or fn.result != "bool":
                print(f"{file} {name} must take no arguments and return bool", file=sys.stderr)
                failed += 1
                continue
            wrapper = "\nfn main() -> int { if " + name + "() { return 0; } return 1; }"
            status = dispatch(argparse.Namespace(command="run", source=file, mode=mode,
                                                 locked=False, lib=None, O=1, argv=[],
                                                 bootstrap=compiler, test_source=source + wrapper))
            print(f"{file} {name} {'FAIL' if status else 'ok'}", flush=True)
            failed += int(bool(status))
    print(f"{total} tests, {failed} failures")
    return int(bool(failed) or total == 0)


def dispatch(args) -> int:
    if args.command == "host":
        from importlib.resources import as_file, files
        from .native import linker
        with as_file(files("naxos").joinpath("host.c")) as src:
            # Windows loads explicit DLLs without searching the compiler's PATH.
            # Link MinGW TLS support into the library so ctypes needs no sidecars.
            flags = ["-static", "-static-libgcc"] if os.name == "nt" else []
            return subprocess.call([linker(), "-std=c11", "-shared", *flags, "-O2", "-fPIC",
                                    str(src), "-o", str(args.output),
                                    *(["-lws2_32"] if os.name == "nt" else [])])
    if args.command in ("lint", "doc"):
        from .inspection import inspect_files
        return inspect_files(args)
    if args.command == "fmt":
        from .formatter import format_files
        return format_files(args.source, args.check)
    if args.command == "dap":
        from .debugger import serve
        return serve(sys.stdin.buffer, sys.stdout.buffer)
    if args.command == "lsp":
        from .lsp import serve
        return serve(sys.stdin.buffer, sys.stdout.buffer)
    if args.command == "repl":
        from .repl import repl
        return repl()
    if args.command == "test":
        return run_tests(args.source, args.mode, args.bootstrap)
    if args.command == "pkg" and args.action != "lock":
        packages.manage(args.action, getattr(args, "name", None), getattr(args, "folder", None),
                        getattr(args, "version", None))
        return 0
    path = args.source
    if args.command == "run" and path.suffix == ".nxb":
        from . import image
        if args.mode != "vm" or args.lib or args.bootstrap or args.locked:
            raise ValueError("NXB v1 requires plain VM execution")
        with path.open("rb") as stream:
            program = image.loads(stream.read(image.MAX_SIZE+64))
        # CLI settings can tighten but never weaken limits embedded in an image.
        program.limits = Limits(min(program.limits.heap,args.heap_limit),
                                min(program.limits.input,args.input_limit),
                                min(program.limits.depth,args.max_depth))
        return execute(program, sys.stdin.buffer, sys.stdout.buffer, sys.stderr.buffer, args.argv)
    if path.suffix != ".nax":
        raise ValueError("source file must have the .nax extension")
    project = Project(str(path), recover=args.command == "check")
    try:
        source = getattr(args, "test_source", None) or path.read_text("utf-8-sig")
        if args.bootstrap:
            try:
                program = bootstrap.compile_with(args.bootstrap, project, source)
            except ValueError:
                if not project.recover:
                    raise
                # Recover additional diagnostics only on rejected input.
                project = Project(str(path), recover=True)
                project.load(source, str(path), imports=True)
                compile_project(project)
                if not project.errors:
                    raise
        else:
            project.load(source, str(path), imports=True)
            program = compile_project(project)
    except Diagnostic as exc:
        project.errors.append(exc)
    if project.errors:
        for exc in project.errors:
            print(exc.render(exc.token.path, project.sources[exc.token.path]), file=sys.stderr)
        return 1
    if args.command == "pkg" or args.locked:
        lock = path.with_suffix(".nax.lock")
        snapshot = packages.snapshot(path, project.sources, project.imports)
        if args.command == "pkg":
            packages.write_lock(lock, snapshot)
            print(lock)
            return 0
        packages.verify_lock(lock, snapshot)
    if args.command == "check":
        print(f"{path}: OK")
        return 0
    if hasattr(args, "heap_limit"):
        program.limits = Limits(args.heap_limit, args.input_limit, args.max_depth)
    if args.O:
        program = optimizer.optimize(program, args.O)
    if args.command in ("run", "build") and program.externals and not args.lib:
        raise ValueError("extern functions require --lib PATH to a trusted shared library")
    if args.command == "run":
        if args.mode == "vm":
            return execute(program, sys.stdin.buffer, sys.stdout.buffer, sys.stderr.buffer,
                           args.argv, ffi.load(program, args.lib))
        code = native(program, args.O)
        if args.mode == "jit":
            return code.jit(args.argv, ffi.load(program, args.lib))
        with TemporaryDirectory() as folder:
            exe = Path(folder) / ("program" + EXE)
            code.build(exe, args.lib)
            env = None
            if os.name == "nt" and args.lib:
                env = os.environ.copy()
                env["PATH"] = str(args.lib.resolve().parent) + os.pathsep + env.get("PATH", "")
            return subprocess.run([str(exe), *args.argv], env=env).returncode

    output = args.output
    if args.command == "build":
        output = output or path.with_suffix(EXE)
        if EXE and not output.suffix:
            output = output.with_suffix(EXE)
    if output and output.resolve().name.lower().endswith(".nax.lock"):
        raise ValueError("refusing to overwrite a Naxos dependency lock")
    if output and (output.suffix.lower() == ".nax" or output.resolve() == path.resolve()
                   or (output.exists() and any(output.samefile(src) for src in project.sources))):
        raise ValueError("refusing to overwrite a Naxos source file")
    if args.command == "build":
        key = None
        if args.incremental and not args.lib:
            key = incremental.fingerprint(project.sources, args.O, args.debug) + repr(program.limits)
            if args.bootstrap:
                from hashlib import sha256
                key += sha256(args.bootstrap.read_bytes()).hexdigest()
            if incremental.stamp(output, key):
                print(f"{output}: up to date")
                return 0
        if key:
            incremental.build(program, output, args.O, args.debug)
        else:
            native(program, args.O, args.debug).build(output, args.lib)
        if args.incremental and not args.lib:
            incremental.stamp(output, key, save=True)
        print(output)
        return 0
    if args.kind in ("obj", "nxb") and output is None:
        raise ValueError(f"emit --kind {args.kind} requires -o FILE")
    if args.target and args.kind not in ("llvm", "asm", "obj"):
        raise ValueError("--target requires LLVM, assembly or object emission")
    from . import ssa, image
    data = (image.dumps(program) if args.kind == "nxb"
            else ssa.listing(program).encode() if args.kind == "ssa"
            else program.listing(args.debug).encode() if args.kind == "bytecode"
            else native(program, args.O, args.debug, args.target).emit(args.kind))
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
    else:
        sys.stdout.buffer.write(data)
    return 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    index = argv.index("--") if argv[:1] == ["run"] and "--" in argv else len(argv)
    args = arguments().parse_args(argv[:index])
    args.argv = argv[index + 1:]
    try:
        return dispatch(args)
    except RecursionError:
        print("naxos: source nesting exceeds the frontend limit", file=sys.stderr)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"naxos: {exc}", file=sys.stderr)
    return 1
