"""Connect a trusted self-hosted Naxos frontend to the shared toolchain."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .bytecode import Function, Instruction, Program, BRANCHES
from .lexer import Token, Diagnostic, lex, string_value
from .packages import resolve, source_text


def decode(rows, paths=None, entry="<bootstrap>"):
    """Decode trusted compiler output, accepting legacy rows for differential tests."""
    enums = set()
    position = (1, 1)
    if paths is not None:
        if not rows.startswith(b"naxos\t1\n"):
            raise ValueError("unsupported bootstrap bytecode version")
        rows = rows.partition(b"\n")[2]
    functions = {}
    externals = {}
    path = ""
    for index, line in enumerate(rows.decode().split("\n")[:-1], 1):
        if line.startswith("enum\t"):
            enums.add(line.split("\t", 1)[1])
            continue
        if line.startswith("location\t"):
            position = tuple(map(int, line.split("\t")[1:]))
            continue
        if line.startswith("source\t"):
            path = bytes.fromhex(line.split("\t", 1)[1].replace("\\x", "")).decode()
            if paths is not None:
                path = paths[path]
            continue
        token = Token("row", "", *position, path)
        if line.startswith("foreign\t"):
            _, name, result, *params = line.split("\t")
            externals[name] = params, result
            continue
        if line.startswith("fn\t"):
            _, name, count, result, *types = line.split("\t")
            fn = Function(name, int(count), result, types, [], token)
            functions[name] = fn
            continue
        op, dst, args, row, column, data = line.split("\t", 5)
        token = Token("row", "", int(row), int(column), path)
        dst = None if dst == "-1" else int(dst)
        args = tuple(map(int, args.split(","))) if args else ()
        if op in BRANCHES or op in ("getfield", "setfield", "capture"):
            data = int(data)
        elif op == "const":
            typ = fn.types[dst]
            if typ == "str":
                data = string_value(Token("string", data, index, 1))
            elif typ == "bool":
                data = data == "true"
            elif typ == "float":
                data = float(data)
            else:
                data = int(data)
        elif op not in ("call", "extern", "address", "fork_join"):
            data = None
        fn.code.append(Instruction(token, op, dst, args, data))
    return Program(entry, functions, enums, externals)


def compile_with(seed, project, source):
    """Stage normalized UTF-8 input. Key import edges by original byte position."""
    compiler = seed.resolve(strict=True)
    routes, paths, names = [], {}, {}

    def stage(directory, path, text):
        real = Path(path).resolve()
        if real in names:
            return names[real]
        name = f"unit{len(names)}.nax"
        names[real] = name
        paths[name] = path
        project.sources[path] = text
        (directory / name).write_bytes(text.encode())
        if "import" in text:
            tokens = lex(text, path)
            starts = [0]
            for line in text.split("\n"):
                starts.append(starts[-1] + len(line) + 1)
            for prev, tok in zip(tokens, tokens[1:]):
                if prev.kind != "import" or tok.kind != "string":
                    continue
                spec = string_value(tok).decode()
                try:
                    child = resolve(real.parent, spec)
                    project.imports.setdefault(path, {})[spec] = child
                    target = names.get(child) or stage(directory, str(child), source_text(child))
                except (OSError, ValueError) as exc:
                    raise Diagnostic(tok, f"cannot import '{spec}': {exc}") from exc
                offset = len(text[:starts[tok.line-1] + tok.column-1].encode())
                routes.append(f"{name}:{offset}\t{target}\n")
        return name

    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        name = stage(directory, project.path, source)
        (directory / "graph").write_bytes("".join(routes).encode())
        proc = subprocess.run([compiler, "bridge", name, "graph"], cwd=tmp, capture_output=True)
        if proc.returncode:
            message = (proc.stdout + proc.stderr).decode("utf-8", "replace").strip()
            for unit, original in paths.items():
                message = message.replace(unit + ":", original + ":")
            raise ValueError(message or f"bootstrap compiler exited with {proc.returncode}")
        try:
            return decode(proc.stdout, paths, project.path)
        except (KeyError, TypeError, IndexError, ValueError) as exc:
            raise ValueError(f"invalid output from bootstrap compiler: {exc}") from exc
