"""Opt-in, whole-program build stamps. Never load code from a cache."""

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
