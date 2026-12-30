"""End-to-end tests. Require llvmlite and a native linker driver."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from naxos.lexer import Diagnostic, lex
from naxos.parser import Parser
from tests.trees import tree

ROOT = Path(__file__).resolve().parents[1]
MODES = ("vm", "jit", "aot")


def invoke(*args, data=b""):
    result = subprocess.run(
        [sys.executable, "-m", "naxos", *map(str, args)], cwd=ROOT,
        input=data, capture_output=True, timeout=60,
    )
    return result.returncode, result.stdout, result.stderr


class BackendTests(unittest.TestCase):
    maxDiff = 4096

    def setUp(self):
        folder = TemporaryDirectory(prefix="naxos tests ")
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.src = self.tmp / "case.nax"

    def compare(self, source, expected, *, data=b"", opt=2, status=0, stderr=b""):
        self.src.write_text(source, encoding="utf-8")
        for mode in MODES:
            with self.subTest(mode=mode, opt=opt):
                actual = invoke("run", self.src, "--mode", mode, f"-O{opt}", data=data)
                self.assertEqual(actual, (status, expected, stderr))

    def test_signed_arithmetic(self):
        source = """
        fn main() -> int {
            let min = -9223372036854775808;
            print(-7 / 3);
            print(7 / -3);
            print(-7 % -3);
            print(7 % -3);
            print(min / -1);
            print(min % -1);
            print(-min);
            print(9223372036854775807 + 1);
            print(min - 1);
            print(4611686018427387904 * 4);
            print(text(min));
            return -1;
        }
        """
        minimum = b"-9223372036854775808\n"
        want = (b"-2\n-2\n-1\n1\n" + minimum + b"0\n" + minimum * 2 +
                b"9223372036854775807\n0\n" + minimum)
        for opt in (0, 3):
            self.compare(source, want, opt=opt, status=255)

    def test_functions_and_control_flow(self):
        source = """
        fn main() -> int {
            print(even(9));
            print(odd(9));
            print(true || noisy());
            print(false && noisy());
            print(false || (true && !noisy()));
            let mut i = 0;
            while i < 4 {
                i = i + 1;
                let mut j = 0;
                while true {
                    j = j + 1;
                    if j == 2 { continue; }
                    if j == 4 { break; }
                    write(i * 10 + j);
                }
                print("");
            }
            return 42;
        }
        fn noisy() -> bool { write("called "); return false; }
        fn even(n: int) -> bool { if n == 0 { return true; } return odd(n - 1); }
        fn odd(n: int) -> bool { if n == 0 { return false; } else { return even(n - 1); } }
        """
        self.compare(source, b"false\ntrue\ntrue\nfalse\ncalled true\n1113" +
                     b"\n2123\n3133\n4143\n", opt=1, status=42)

    def test_strings_io_and_arrays(self):
        source = r'''
        fn array(n: int) -> [int] { return ints(n); }
        fn set(a: [int], i: int, x: int) { a[i] = x; }
        fn middle(s: str) -> str { return slice(s, 1, len(s) - 1); }
        fn main() {
            let a = array(3);
            let b = a;
            set(b, 2, -123);
            print(a[0]);
            print(a[2]);
            print(len(a));
            print(len(ints(0)));
            let s = read();
            print(s);
            print(len(s));
            print(middle(s) == "你\0好");
            print(s[1]);
            print("ab" != "abc");
            print("ab" == "ac");
            print(slice(s, 1, 1) == "");
            print("n=" + text(a[2]) + "!");
            print("a\"b\\c\r\t");
            print(len(read()));
        }
        '''
        data = "<你\0好>".encode()
        want = b'0\n-123\n3\n0\n' + data + b'\n9\ntrue\n228\ntrue\nfalse\ntrue\nn=-123!\na"b\\c\r\t\n0\n'
        self.compare(source, want, data=data)

    def test_gc(self):
        source = """
        struct Node { children: vec[Node], name: str }
        fn make() -> Node {
            let n = Node(vec[Node](), slice("abcdef"+text(42), 1, 8));
            push(n.children, n);
            return n;
        }
        fn collect_in_child() {
            let mut i = 0;
            while i < 30 {
                let t = ints(500000);
                i = i + 1;
            }
            collect();
        }
        fn main() {
            let m = map[Node]();
            m[text(123)] = make();
            collect_in_child();
            print(m["123"].children[0].name);
            let v = vec[str]();
            push(v, text(42));
            print(pop(v));
            collect();
        }
        """
        self.compare(source, b"bcdef42\n42\n")

    def test_files_and_arguments(self):
        self.src.write_text(r'''
        fn main() {
            print(argc());
            write_file(arg(0), "hello\0");
            append_file(arg(0), arg(1));
            print(read_file(arg(0)));
        }
        ''')
        for mode in MODES:
            file = self.tmp / f"file {mode}"
            result = invoke("run", self.src, "--mode", mode, "--", file, "--option")
            self.assertEqual(result, (0, b"2\nhello\0--option\n", b""))
            self.assertEqual(file.read_bytes(), b"hello\0--option")

    @unittest.skipIf(os.name == "nt", "Unix shared library fixture")
    def test_external_library(self):
        lib = self.tmp / "test.so"
        subprocess.run([os.getenv("CC", "cc"), "-shared", "-fPIC", "-xc", "-o", str(lib), "-"],
                       input=b"double ffi_sum(long long x, double y) { return x+y; }", check=True)
        self.src.write_text("extern fn ffi_sum(x:int, y:float) -> float; "
                            "fn main() { print(ffi_sum(2, 3.5)); }")
        self.assertIn(b"--lib", invoke("run", self.src)[2])
        for mode in MODES:
            self.assertEqual(invoke("run", self.src, "--mode", mode, "--lib", lib),
                             (0, b"5.5\n", b""))

    def test_containers(self):
        source = r'''
        fn id<T>(v:T) -> T { return v; }
        fn main() {
            let m = map[vec[str]]();
            let a = vec[str]();
            let mut i = 0;
            while i < 100 {
                push(a, text(i));
                m[text(i)] = a;
                i = i + 1;
            }
            m["0"] = vec[str]();
            push(m["0"], "ok");
            print(pop(m["0"]));
            print(pop(m["99"]));
            print(len(a));
            print(len(m));
            print(has(m, "0\0"));
            print(id(-2.25) / 1.5);
            print(id(a[5]));
            print(1.0 < 2.0);
        }
        '''
        self.compare(source, b"ok\n99\n99\n100\nfalse\n-1.5\n5\ntrue\n")

    def test_loop_and_assignment_order(self):
        source = """
        fn index() -> int { write("I"); return 0; }
        fn update(a:[int]) -> int { write("U"); a[0] = 100; return 2; }
        fn limit() -> int { write("L"); return 3; }
        fn main() {
            let a = ints(1);
            a[0] = 10;
            a[index()] += update(a);
            for x in a { print(x); }
            let mut v = vec[int]();
            push(v, 1);
            push(v, 2);
            let alias = v;
            for x in v {
                v = vec[int]();
                push(alias, 99);
                write(x);
            }
            for i in 0..limit() {
                for j in 0..4 {
                    if j == 1 { continue; }
                    if j == 2 { break; }
                    write(i);
                }
            }
            let mut x = 12;
            x -= 2;
            x *= 5;
            x /= 3;
            x %= 5;
            print(x);
            let mut s = "a";
            s += "b";
            print(s);
        }
        """
        self.compare(source, b"IU12\n12L0121\nab\n")

    def test_argument_order(self):
        source = """
        fn next(a: [int]) -> int { a[0] = a[0] + 1; return a[0]; }
        fn join(a: int, b: int) -> int { return a * 10 + b; }
        fn main() {
            let n = ints(1);
            print(join(next(n), next(n)));
            print(n[0] + next(n));
        }
        """
        self.compare(source, b"12\n5\n")

    def test_runtime_errors(self):
        cases = [
            ("arg(0)", "arg", "argument out of bounds"),
            (r'read_file("a\0b")', "read_file", "file read error"),
            ("pop(vec[int]())", "pop", "pop from empty vector"),
            ('map[int]()["a"]', '["a"]', "missing map key"),
            ("1.0 / 0.0", "/", "division by zero"),
            ("1 / 0", "/", "division by zero"),
            ("3 % 0", "%", "division by zero"),
            ("ints(-1)", "ints", "negative array length"),
            ("ints(9223372036854775807)", "ints", "heap limit exceeded"),
            ("ints(1)[-1]", "[", "index out of bounds"),
            ('"x"[1]', "[", "index out of bounds"),
            ('slice("xy", 1, 0)', "slice", "slice out of bounds"),
        ]
        for expr, mark, reason in cases:
            line = f"    let value = {expr};"
            source = 'fn main() { print("first"); fail(); print(9); }\nfn fail() {\n' + line + "\n}"
            col = line.index(mark) + 1
            error = f"{self.src}:3:{col}: runtime error: {reason}\n".encode()
            with self.subTest(expr=expr):
                self.compare(source, b"first\n", status=70, stderr=error)

    def test_recursion_limit(self):
        source = "fn main() { main(); }"
        error = f"{self.src}:1:13: runtime error: call depth limit exceeded\n".encode()
        self.compare(source, b"", status=70, stderr=error)

    def test_all_examples(self):
        examples = {
            "generics.nax": "7\nupdated\n42\n",
            "loops.nax": "46\n2\n",
            "types.nax": "3\n",
            "hello.nax": "你好，Naxos!\n42\n",
            "primes.nax": "2\n3\n5\n7\n11\n13\n17\n19\n23\n29\n31\n37\n41\n43\n47\n",
            "fibonacci.nax": "".join(f"fib({i}) = {x}\n" for i, x in enumerate(
                [0, 1, 1, 2, 3, 5, 8, 13, 21, 34, 55])),
        }
        for file, want in examples.items():
            with self.subTest(file=file):
                self.compare((ROOT / "examples" / file).read_text("utf-8"), want.encode())

    def test_bootstrap_lexer_on_itself(self):
        source = (ROOT / "bootstrap" / "lexer.nax").read_text("utf-8")
        source += (ROOT / "bootstrap" / "scan.nax").read_text("utf-8")
        source += '/* 注释 /* 内部 */ */ "你好\\n\\t\\\\\\"" // EOF'
        data = source.encode()
        starts = [0]
        for line in source.splitlines(keepends=True):
            starts.append(starts[-1] + len(line.encode()))
        rows = []
        lines = source.split("\n")
        for token in lex(source)[:-1]:
            prefix = lines[token.line - 1][:token.column - 1]
            offset = starts[token.line - 1] + len(prefix.encode())
            rows.append(f"{offset}\t{token.kind}\t{token.text}\n".encode())
        self.bootstrap("lexer", data, b"".join(rows))

    def bootstrap(self, name, data, expected, status=0):
        for mode in MODES:
            with self.subTest(mode=mode, program=name):
                result = invoke("run", ROOT / "bootstrap" / f"{name}.nax", "--mode", mode, data=data)
                self.assertEqual(result, (status, expected, b""))

    def test_bootstrap_parser(self):
        paths = sorted((ROOT / "examples").glob("*.nax")) + sorted((ROOT / "bootstrap").glob("*.nax"))
        source = "\n".join(path.read_text("utf-8") for path in paths)
        source += "\nextern fn ffi_test(x: float) -> int;"
        self.bootstrap("parser", source.encode(), tree(source))

    def test_bootstrap_errors(self):
        cases = [('lexer', '/* 中文 */\n  /* 三 */ "\\q"'),
                 ('lexer', '/* 😀 */ 假'), ('lexer', '/* a /* b */'), ('lexer', '"a\\'),
                 ('parser', 'fn f() { print(1) }')]
        for name, source in cases:
            with self.subTest(source=source), self.assertRaises(Diagnostic) as caught:
                Parser(source).parse()
            error = caught.exception
            want = f"{error.token.line}:{error.token.column}: error: {error.message}\n"
            self.bootstrap(name, source.encode(), want.encode(), status=1)

    def test_import_graph(self):
        lib = self.tmp / "lib.nax"
        lib.write_text('fn value() -> int { return 42; }', "utf-8")
        (self.tmp / "naxos.json").write_text('{"dependencies":{"util":"."}}')
        (self.tmp / "wrapper.nax").write_text('import "lib.nax"; fn call() { print(value()); }')
        src = 'import "wrapper.nax"; import "@util/lib.nax"; fn main() { call(); }'
        self.compare(src, b"42\n")
        lib.write_text('fn value() -> int { return 1 / 0; }')
        self.compare(src, b"", status=70,
                     stderr=f"{lib.resolve()}:1:30: runtime error: division by zero\n".encode())
        for source, error in [('import "case.nax";', b"cyclic import"),
                              ('import "missing.nax";', b"cannot import"),
                              ('fn main() {}', b"entry file"),
                              ('fn value() -> int { return x; }', b"unknown variable")]:
            lib.write_text(source)
            status, out, err = invoke("check", self.src)
            self.assertEqual((status, out), (1, b""))
            self.assertIn(b"lib.nax:1:", err)
            self.assertIn(error, err)

    def test_dependency_lock(self):
        self.src.write_text('import "@lib/api.nax"; fn main() { print(answer()); }')
        manifest = self.tmp / "naxos.json"
        manifest.write_text('{"dependencies":{"lib":"vendor"}}')
        lib = self.tmp / "vendor"
        lib.mkdir()
        (lib / "api.nax").write_text('import "value.nax"; fn answer() -> int { return value(); }')
        dep = lib / "value.nax"
        dep.write_text("fn value() -> int { return 42; }")
        lock = self.src.with_suffix(".nax.lock")
        self.assertIn(b"cannot read dependency lock", invoke("check", self.src, "--locked")[2])
        self.assertEqual(invoke("pkg", "lock", self.src)[0], 0)
        saved = lock.read_bytes()
        self.assertIn(b"vendor/value.nax", saved)
        self.assertNotIn(str(self.tmp).encode(), saved)
        self.src.write_text('import "@lib/api.nax"; fn main() { print(answer() + 1); }')
        for mode in MODES:
            self.assertEqual(invoke("run", self.src, "--locked", "--mode", mode), (0, b"43\n", b""))
        self.assertEqual(invoke("pkg", "lock", self.src)[0], 0)
        self.assertEqual(lock.read_bytes(), saved)
        self.assertEqual(invoke("emit", self.src, "-o", lock)[0], 1)
        dep.write_text("fn value() -> int { return 43; }")
        for command in ("run", "build", "check", "emit"):
            status, out, err = invoke(command, self.src, "--locked")
            self.assertEqual((status, out), (1, b""))
            self.assertIn(b"vendor/value.nax", err)
        self.assertEqual(lock.read_bytes(), saved)
        self.assertEqual(invoke("pkg", "lock", self.src)[0], 0)
        self.assertEqual(invoke("run", self.src, "--locked"), (0, b"44\n", b""))
        lib.rename(self.tmp / "alternate")
        manifest.write_text('{"dependencies":{"lib":"alternate"}}')
        self.assertIn(b"lock mismatch", invoke("check", self.src, "--locked")[2])
        lock.write_text("garbage")
        self.assertIn(b"cannot read dependency lock", invoke("check", self.src, "--locked")[2])

    def test_debug_and_incremental(self):
        self.src.write_text('import "foo.nax"; fn main() { foo(); }')
        lib = self.tmp / "foo.nax"
        lib.write_text("fn foo() { print(3); }")
        status, out, err = invoke("emit", self.src, "--kind", "llvm", "-g", "-O0")
        self.assertEqual((status, err), (0, b""))
        self.assertIn(b"!DILocation", out)
        self.assertIn(b"foo.nax", out)
        exe = self.tmp / ("inc.exe" if os.name == "nt" else "inc")
        args = ("build", self.src, "-o", exe, "--incremental", "-g")
        self.assertEqual(invoke(*args)[0], 0)
        self.assertIn(b"up to date", invoke(*args)[1])
        lib.write_text("fn foo() { print(4); }")
        self.assertNotIn(b"up to date", invoke(*args)[1])
        self.assertEqual(subprocess.check_output([exe]), b"4\n")

    def test_standalone_build(self):
        self.src.write_text("fn main() -> int { print(7); return 23; }", "utf-8")
        exe = self.tmp / "output" / ("demo.exe" if os.name == "nt" else "demo")
        status, _, err = invoke("build", self.src, "-o", exe)
        self.assertEqual((status, err), (0, b""))
        self.src.unlink()
        result = subprocess.run([str(exe)], cwd=exe.parent, capture_output=True, timeout=10)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (23, b"7\n", b""))

    def test_emit_and_check(self):
        self.src.write_text("fn main() { print(7); }", "utf-8")
        self.assertEqual(invoke("check", self.src)[0], 0)
        for kind, marker in [("bytecode", b"print r"), ("llvm", b"define i32 @main"), ("asm", b"main")]:
            status, output, error = invoke("emit", self.src, "--kind", kind, "-O0")
            self.assertEqual((status, error), (0, b""))
            self.assertIn(marker, output)
        obj = self.tmp / "test.o"
        self.assertEqual(invoke("emit", self.src, "--kind", "obj", "-o", obj)[0], 0)
        self.assertGreater(obj.stat().st_size, 100)

    def test_cli_errors_and_protection(self):
        self.src.write_text("fn main() { print(1); }", "utf-8")
        original = self.src.read_bytes()
        self.assertEqual(invoke("build", self.src, "-o", self.src)[0], 1)
        self.assertEqual(invoke("emit", self.src, "-o", self.src)[0], 1)
        self.assertEqual(self.src.read_bytes(), original)
        self.assertIn(b".nax extension", invoke("run", "bad.txt")[2])
        self.src.write_text("fn main() { print(z); }", "utf-8")
        status, out, err = invoke("run", self.src)
        self.assertEqual((status, out), (1, b""))
        self.assertIn(b"1:19: error: unknown variable 'z'", err)


if __name__ == "__main__":
    unittest.main()
