"""Foreign calls require a trusted shared library supplied by the caller."""

import ctypes
from pathlib import Path

from .bytecode import Program

ABI = {"int": ctypes.c_int64, "float": ctypes.c_double, "void": None}


def load(program: Program, path: Path | None):
    if not program.externals:
        return {}
    if not path:
        raise ValueError("extern functions require --lib PATH to a trusted shared library")
    library = ctypes.CDLL(str(path.resolve(strict=True)))
    symbols = {}
    for name, (params, result) in program.externals.items():
        try:
            fn = library[name]
        except AttributeError as exc:
            raise ValueError(f"missing external function '{name}'") from exc
        fn.argtypes = [ABI[typ] for typ in params]
        fn.restype = ABI[result]
        symbols[name] = fn
    return symbols
