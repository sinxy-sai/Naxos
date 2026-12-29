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

ROOT = Path(__file__).resolve().parents[1]
COMPILER = ROOT / "bootstrap" / "compiler.nax"


def decode(rows):
    """Adapt the experimental register format to the existing VM for tests."""
    functions = {}
    for index, line in enumerate(rows.decode().split("\n")[:-1], 1):
        token = Token("row", "", index, 1)
        if line.startswith("fn\t"):
            _, name, count, result, *types = line.split("\t")
            fn = Function(name, int(count), result, types, [], token)
            functions[name] = fn
            continue
        op, dst, args, data = line.split("\t", 3)
        dst = None if dst == "-1" else int(dst)
        args = tuple(map(int, args.split(","))) if args else ()
        if op in BRANCHES or op in ("getfield", "setfield"):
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
        elif op != "call":
            data = None
        fn.code.append(Instruction(token, op, dst, args, data))
    return Program("<bootstrap>", functions, set(), {})


def run_vm(program):
    out, err = io.BytesIO(), io.BytesIO()
    status = execute(program, io.BytesIO(), out, err)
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

    def test_reject_invalid_sources(self):
        path = self.tmp / "case.nax"
        for source in [
            "fn f<T,T>(x:T) {} fn main() {}",
            "fn f<T,U>(x:T) {} fn main() { f(1); }",
            "fn f<T,U>(x:T,y:U,z:U) {} fn main() { f(1,true,2); }",
            "fn main() { for i in 1..3 { i += 1; } }",
            "fn main() { for x in map[int]() {} }",
            "fn main() { let mut a = 1; a += true; }",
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

    @unittest.skipUnless(sys.platform == "linux" and platform.machine() == "x86_64"
                         and shutil.which(os.getenv("CLANG", "clang")),
                         "requires Linux x86-64 with Clang for the self-hosted build")
    def test_fixed_point(self):
        result = subprocess.run(["sh", "bootstrap/verify.sh", self.seed], cwd=ROOT,
                                capture_output=True, timeout=240)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(b"Generation 2 and 3 LLVM IR match", result.stdout)
        for path in (ROOT / "examples").glob("*.nax"):
            self.assertIn(run_vm(compile_source(path.read_text("utf-8")))[1], result.stdout)
