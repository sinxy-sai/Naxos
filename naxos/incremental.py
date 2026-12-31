"""Opt-in executable stamps and integrity-checked per-source object files."""

from hashlib import sha256
from importlib.resources import files
import json
from pathlib import Path
import platform
from tempfile import NamedTemporaryFile
import os


def fingerprint(sources, opt, debug):
    import llvmlite
    from .native import linker

    key = [list(sources.items()), opt, debug, platform.platform(), llvmlite.__version__,
           linker(), os.getcwd()]
    digest = sha256(json.dumps(key).encode())
    for file in sorted(files("naxos").iterdir(), key=lambda item: item.name):
        if file.name.endswith((".ll", ".py")):
            digest.update(file.read_bytes())
    return digest.hexdigest()


def stamp(output: Path, key: str, *, save=False) -> bool:
    path = output.with_name(output.name + ".nax-build")
    if not output.is_file():
        return False
    data = f"{key} {sha256(output.read_bytes()).hexdigest()}\n"
    if not save:
        return path.is_file() and path.read_bytes() == data.encode()
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data.encode())
    Path(tmp.name).replace(path)
    return True


def build(program, output, opt, debug):
    """Revalidate all sources. Cache machine code by lowered unit and imported ABI."""
    from .native import NativeCode, link_objects

    directory = output.with_name(output.name + ".nax-objects")
    directory.mkdir(parents=True, exist_ok=True)
    compiler = fingerprint({}, opt, debug)
    units = {}
    for fn in program.functions.values():
        units.setdefault(fn.token.path, []).append(fn)
    objects = []
    for path, functions in units.items():
        callees = {i.data for fn in functions for i in fn.code if i.op in ("call", "address", "fork_join")}
        imports = []
        for name in sorted(callees):
            fn = program.functions[name]
            imports.append((name, fn.types[:fn.arity], fn.result))
        abi = (program.limits, sorted(program.enums), imports, program.path, path == program.path)
        key = sha256(repr((compiler, abi, functions)).encode()).hexdigest()
        obj = directory / (sha256(path.encode()).hexdigest() + ".o")
        metadata = obj.with_suffix(".o.nax-build")
        if obj.is_file() and metadata.is_file():
            data = obj.read_bytes()
            if metadata.read_text("ascii", errors="replace") == key + " " + sha256(data).hexdigest():
                print(f"reuse {path}")
                objects.append(data)
                continue
        print(f"compile {path}")
        data = NativeCode(program, opt, debug, unit=path).emit("obj")
        for dest, payload in [(obj, data), (metadata, (key + " " + sha256(data).hexdigest()).encode())]:
            with NamedTemporaryFile(dir=directory, delete=False) as tmp:
                tmp.write(payload)
            Path(tmp.name).replace(dest)
        objects.append(data)
    link_objects(output, objects)
