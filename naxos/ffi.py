"""Foreign calls require a trusted shared library supplied by the caller."""

import ctypes
from pathlib import Path

from .bytecode import Program

ABI = {"int": ctypes.c_int64, "float": ctypes.c_double, "bool": ctypes.c_int32, "void": None}


def invoke(symbol, signature, values):
    params, result = signature
    args = []
    for typ, value in zip(params, values):
        if typ == "str":
            # ctypes keeps the backing bytes alive for the duration of the call.
            args.extend((bytes(value), len(value)))
        else:
            args.append(value)
    value = symbol(*args)
    return bool(value) if result == "bool" else value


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
        args = []
        for typ in params:
            if typ == "str":
                args.extend((ctypes.c_char_p, ctypes.c_int64))
            else:
                args.append(ABI[typ])
        fn.argtypes = args
        fn.restype = ABI[result]
        symbols[name] = fn
    return symbols
