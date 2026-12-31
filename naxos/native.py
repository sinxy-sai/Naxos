"""Host LLVM optimization, ORC JIT, object emission and native linking."""

import ctypes
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from llvmlite import binding as llvm

from .bytecode import Program
from .llvm_backend import Module, WINDOWS


def linker() -> str:
    if override := os.environ.get("CC"):
        return override
    for name in ("gcc", "clang", "cc"):
        if path := shutil.which(name):
            return path
    raise RuntimeError("AOT linking requires gcc, clang or cc on PATH (or set CC)")


class NativeCode:
    def __init__(self, program: Program, opt: int = 2, debug=False, unit=None, target_triple=None):
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            raise RuntimeError("the native runtime requires a 64-bit host")
        llvm.initialize_native_target()
        llvm.initialize_native_asmprinter()
        triple = target_triple or llvm.get_process_triple()
        if target_triple:
            llvm.initialize_all_targets()
            llvm.initialize_all_asmprinters()
            parts = llvm.get_triple_parts(triple)
            if parts.Arch not in ("x86_64", "aarch64") or parts.OS != "linux":
                raise ValueError("cross emission requires x86_64 or aarch64 Linux")
        target = llvm.Target.from_triple(triple)
        self.machine = target.create_target_machine(opt=opt, reloc="pic", codemodel="small")
        self.module = Module(program, triple, str(self.machine.target_data), debug, unit).linked()
        with (
            llvm.create_pipeline_tuning_options(speed_level=opt) as tuning,
            llvm.create_pass_builder(self.machine, tuning) as builder,
            builder.getModulePassManager() as passes,
        ):
            passes.run(self.module, builder)
        self.module.verify()

    def jit(self, argv=(), externals=None) -> int:
        llvm.check_jit_execution()
        # Let ORC choose its JIT memory model. The small code model used for
        # AOT cannot always reach the Windows CRT from the JIT's address.
        with llvm.create_lljit_compiler() as jit:
            library = llvm.JITLibraryBuilder().add_ir(self.module).export_symbol("main")
            if WINDOWS:
                # Resolve the C runtime explicitly on Windows. ORC may also
                # emit a stack probe for large functions at -O0.
                kernel = ctypes.WinDLL("kernel32")
                for name in ("CreateThread", "WaitForSingleObject", "CloseHandle"):
                    library.import_symbol(name, ctypes.cast(getattr(kernel,name), ctypes.c_void_p).value)
                crt = ctypes.CDLL("ucrtbase")
                for name in (
                    "_setmode", "_read", "_write", "memcpy", "memcmp", "memmove",
                    "strlen", "fopen", "fclose", "fread", "fwrite", "ferror", "memchr",
                    "memset", "malloc", "calloc", "free",
                ):
                    address = ctypes.cast(getattr(crt, name), ctypes.c_void_p).value
                    library.import_symbol(name, address)
                # _snprintf is a legacy CRT export, not part of the UCRT API.
                legacy = ctypes.CDLL("msvcrt")
                library.import_symbol("_snprintf", ctypes.cast(legacy._snprintf, ctypes.c_void_p).value)
                ntdll = ctypes.CDLL("ntdll")
                if hasattr(ntdll, "__chkstk"):
                    address = ctypes.cast(getattr(ntdll, "__chkstk"), ctypes.c_void_p).value
                    library.import_symbol("__chkstk", address)
            else:
                library.add_current_process()
            for name, symbol in (externals or {}).items():
                library.import_symbol(name, ctypes.cast(symbol, ctypes.c_void_p).value)
            # Keep the tracker alive throughout the native call.
            with library.link(jit, "naxos") as tracker:
                args = [b"naxos", *(arg.encode() for arg in argv)]
                array = (ctypes.c_char_p * (len(args) + 1))(*args, None)
                entry = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_char_p))
                return entry(tracker["main"])(len(args), array)

    def emit(self, kind: str) -> bytes:
        if kind == "llvm":
            return str(self.module).encode()
        if kind == "asm":
            return self.machine.emit_assembly(self.module).encode()
        if kind == "obj":
            return self.machine.emit_object(self.module)
        raise ValueError(kind)

    def build(self, output: Path, lib: Path | None = None):
        link_objects(output, [self.emit("obj")], lib)


def link_objects(output, objects, lib=None):
    driver = linker()
    output = output.absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as folder:
        paths = []
        for i, data in enumerate(objects):
            obj = Path(folder) / f"unit{i}.o"
            obj.write_bytes(data)
            paths.append(str(obj))
        exe = Path(folder) / ("program.exe" if WINDOWS else "program")
        libraries = [str(lib.resolve(strict=True))] if lib else []
        if not WINDOWS:
            libraries.append("-pthread")
        result = subprocess.run([driver, *paths, *libraries, "-o", str(exe)], capture_output=True)
        if result.returncode:
            message = result.stderr.decode(errors="replace").strip()
            raise RuntimeError(f"link failed with {driver}\n{message}")
        exe.replace(output)
