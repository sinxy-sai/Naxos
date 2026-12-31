"""Exercise the Naxos compiler as a separate frontend and as its own input."""

import io
import os
import platform
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from naxos.bytecode import Function, Instruction, Program, BRANCHES
from naxos.compiler import compile_source
from naxos.lexer import Token, Diagnostic, string_value
from naxos.vm import execute
from naxos import ffi
from tests import foreign

ROOT = Path(__file__).resolve().parents[1]
COMPILER = ROOT / "bootstrap" / "compiler.nax"
HOST_SUPPORTED = (sys.platform == "linux" and platform.machine() == "x86_64"
                  and shutil.which(os.getenv("CLANG", "clang")))


def decode(rows):
    """Adapt the experimental register format to the existing VM for tests."""
    functions = {}
    externals = {}
    path = ""
    for index, line in enumerate(rows.decode().split("\n")[:-1], 1):
        if line.startswith("source\t"):
            path = bytes.fromhex(line.split("\t", 1)[1].replace("\\x", "")).decode()
            continue
        token = Token("row", "", index, 1, path)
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
        elif op not in ("call", "extern", "address"):
            data = None
        fn.code.append(Instruction(token, op, dst, args, data))
    return Program("<bootstrap>", functions, set(), externals)


def run_vm(program, lib=None):
    out, err = io.BytesIO(), io.BytesIO()
    status = execute(program, io.BytesIO(), out, err, externals=ffi.load(program, lib))
    return status, out.getvalue(), err.getvalue()


class BootstrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.tmp = Path(tmp.name)
        cls.seed = cls.tmp / ("seed.exe" if os.name == "nt" else "seed")
        subprocess.run([sys.executable, "-m", "naxos", "build", COMPILER, "-O1", "-o", cls.seed],
                       check=True, cwd=ROOT, timeout=180, stdout=subprocess.PIPE)

    def test_bytecode_in_existing_vm(self):
        for path in sorted((ROOT / "examples").glob("*.nax")):
            with self.subTest(path=path):
                reference = compile_source(path.read_text("utf-8"))
                rows = subprocess.check_output([self.seed, "bytecode", path], timeout=30)
                self.assertEqual(run_vm(decode(rows)), run_vm(reference))

    def test_relative_imports(self):
        path = self.tmp / "entry.nax"
        other = self.tmp / "lib.nax"
        other.write_text("fn answer() -> int { return 42; }")
        path.write_text('import "lib.nax"; import "./lib.nax"; fn main() { print(answer()); }')
        rows = subprocess.check_output([self.seed, "bytecode", path], timeout=30)
        self.assertEqual(run_vm(decode(rows)), (0, b"42\n", b""))
        other.write_text('import "./entry.nax";')
        result = subprocess.run([self.seed, "check", path], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"cyclic import", result.stdout)

    def test_bytecode_locations(self):
        src = self.tmp / "entry.nax"
        lib = self.tmp / "math helper.nax"
        src.write_text('import "math helper.nax"; fn main() { fail_here(); }')
        for expr, marker, reason in [
            ("print(4 / 0);", "/", "division by zero"),
            ("let mut x = 5; x %= 0;", "%=", "division by zero"),
            ("let a = ints(0); a[0] += 1;", "[", "index out of bounds"),
            ('let m = map[int](); print(m["k"]);', '["k"]', "missing map key"),
        ]:
            with self.subTest(expr=expr):
                line = "    /* 中文 😀 */ " + expr
                lib.write_text("fn fail_here() {\n" + line + "\n}", "utf-8")
                rows = subprocess.check_output([self.seed, "bytecode", src], timeout=30)
                col = line.rindex(marker) + 1
                # The bootstrap loader normalizes separators but preserves
                # the spelling of the input directory (including Windows 8.3 names).
                error = f"{lib.as_posix()}:2:{col}: runtime error: {reason}\n".encode()
                self.assertEqual(run_vm(decode(rows)), (70, b"", error))

    @unittest.skipUnless(HOST_SUPPORTED, "requires Linux x86-64 with Clang")
    def test_native_locations(self):
        src = self.tmp / "entry.nax"
        lib = self.tmp / "math helper.nax"
        src.write_text('import "math helper.nax"; fn main() { print(42); fail_here(); }')
        lib.write_text('fn fail_here() {\n  /* 中文 */ print(1 / zero());\n}\nfn zero() -> int { return 0; }',
                       "utf-8")
        exe = self.tmp / "native"
        subprocess.run(["sh", "bootstrap/build.sh", self.seed, src, exe], cwd=ROOT,
                       check=True, timeout=60)
        reference = subprocess.run([sys.executable, "-m", "naxos", "run", src], cwd=ROOT,
                                   capture_output=True, timeout=10)
        self.assertEqual(reference.returncode, 70)
        self.assertIn(b"math helper.nax:2:", reference.stderr)
        result = subprocess.run([exe], capture_output=True, timeout=10)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (reference.returncode, reference.stdout, reference.stderr))

    def test_reject_invalid_sources(self):
        path = self.tmp / "case.nax"
        for source in [
            "fn f<T,T>(x:T) {} fn main() {}",
            "fn f<T,U>(x:T) {} fn main() { f(1); }",
            "fn f<T,U>(x:T,y:U,z:U) {} fn main() { f(1,true,2); }",
            "fn main() { for i in 1..3 { i += 1; } }",
            "fn main() { for x in map[int]() {} }",
            "fn main() { let mut a = 1; a += true; }",
            "extern fn ffi_bad(x:str) -> str; fn main() {}",
            "extern fn ffi_bad<T>(x:int); fn main() {}",
            "extern fn ffi_bad(x:int, x:bool); fn main() {}",
            "extern fn ffi_bad(x:vec[int]); fn main() {}",
            "struct S { x: Missing } fn main() {}",
            "fn main() { if 1 {} }",
            "fn main() { let x = 0; x = 1; }",
            "fn main() { return; print(1); }",
            "fn main() { let x = true; let x = 2; }",
            "fn main() { print(9223372036854775808); }",
            "fn main() { push(vec[int](), false); }",
            "fn main() { let a = ints(3); print(a[false]); }",
            "fn main() { while false { let x = 1; } print(x); }",
            "fn main() { let x = print(1); }",
            "fn main() { continue; }",
            "fn main() -> int { if true { return 0; } }",
            "fn f<T>(a:T,b:T) {} fn main() { f(1,true); }",
        ]:
            with self.subTest(source=source):
                with self.assertRaises(Diagnostic):
                    compile_source(source)
                path.write_text(source, "utf-8")
                proc = subprocess.run([self.seed, "check", path], capture_output=True, timeout=10)
                self.assertEqual((proc.returncode, proc.stderr), (1, b""))
                self.assertIn(b"error:", proc.stdout)

    @unittest.skipUnless(HOST_SUPPORTED, "requires Linux x86-64 with Clang")
    def test_external_library(self):
        lib = foreign.build_library(self.tmp)
        src = self.tmp / "ffi.nax"
        src.write_text(foreign.SOURCE, "utf-8")
        rows = subprocess.check_output([self.seed, "bytecode", src], timeout=30)
        self.assertEqual(run_vm(decode(rows), lib), (0, foreign.EXPECTED, b""))
        exe = self.tmp / "app"
        build = ["sh", "bootstrap/build.sh", self.seed, src, exe]
        failed = subprocess.run(build, cwd=ROOT, capture_output=True, timeout=60)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn(b"--lib", failed.stderr)
        subprocess.run([*build, "--lib", lib], cwd=ROOT, check=True, timeout=60)
        self.assertEqual(subprocess.check_output([exe], timeout=10), foreign.EXPECTED)

    @unittest.skipUnless(HOST_SUPPORTED, "requires Linux x86-64 with Clang")
    def test_fixed_point(self):
        result = subprocess.run(["sh", "bootstrap/verify.sh", self.seed], cwd=ROOT,
                                capture_output=True, timeout=240)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(b"Generation 2 and 3 LLVM IR match", result.stdout)
        for path in (ROOT / "examples").glob("*.nax"):
            self.assertIn(run_vm(compile_source(path.read_text("utf-8")))[1], result.stdout)
