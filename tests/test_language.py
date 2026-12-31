"""Frontend and VM tests run with the Python standard library alone."""

import io
from pathlib import Path
import re
import unittest
from tempfile import TemporaryDirectory
from naxos import packages
from naxos.project import Project
from naxos.compiler import compile_project

from naxos.bytecode import HEAP_LIMIT, INPUT_LIMIT
from naxos.compiler import compile_source
from naxos.lexer import Diagnostic, lex, string_value
from naxos.vm import execute


def interpret(source, data=b""):
    program = compile_source(source, "case.nax")
    out, err = io.BytesIO(), io.BytesIO()
    status = execute(program, io.BytesIO(data), out, err)
    return status, out.getvalue(), err.getvalue()


class FrontendTests(unittest.TestCase):
    def test_tokens_and_positions(self):
        tokens = lex('/* a\n/* b */ c */ fn foo(x: int) -> bool { // a\n return x != 0; }')
        self.assertEqual((tokens[0].line, tokens[0].column), (2, 14))
        self.assertEqual([t.kind for t in tokens], [
            "fn", "name", "(", "name", ":", "int", ")", "->", "bool", "{",
            "return", "name", "!=", "number", ";", "}", "eof",
        ])
        self.assertEqual((tokens[10].line, tokens[10].column), (3, 2))

    def test_escapes(self):
        token = lex(r'"中\n\r\t\0\"\\"')[0]
        self.assertEqual(string_value(token), '中\n\r\t\0"\\'.encode())

    def test_diagnostics(self):
        cases = [
            ("", "missing entry"),
            ("fn f() {}", "missing entry"),
            ("fn main(a: int) {}", "main must"),
            ("fn main() -> bool { return true; }", "main must"),
            ("fn main() {} fn main() {}", "already defined"),
            ("fn main() {} fn read() {}", "already defined"),
            ("fn main() {} fn f(x: int, x: int) {}", "duplicate binding"),
            ("fn main() {} fn f() -> int { if true { return 1; } }", "not all paths"),
            ("fn main() { print(1) }", "expected ';'"),
            ("fn main() { let x: float = 1; }", "expected float"),
            ("extern fn ffi_bad(x:str) -> str; fn main() {}", "supported C ABI"),
            ("extern fn ffi_bad(x:[int]); fn main() {}", "supported C ABI"),
            ("extern fn bad(); fn main() {}", "ffi_ name"),
            ("fn main() { let x: Unknown = 1; }", "expected a type"),
            ("fn main() { print(1.0 + 1); }", "expected float"),
            ("fn main() { let x = vec[int](); push(x, true); }", "expected int"),
            ("fn main() { let x = map[int](); x[0] = 42; }", "expected str"),
            ("fn main() { pop(ints(1)); }", "expected a vector"),
            ("enum A { B } fn main() { print(A.B == 0); }", "expected A"),
            ("enum A { B, B } fn main() {}", "duplicate member"),
            ("struct S { x: int } fn main() { S(1).x = true; }", "expected int"),
            ("struct S { x: int } fn main() { S(1).y = 1; }", "unknown field"),
            ("fn f<T>(a:T,b:T) {} fn main() { f(1,true); }", "expected int"),
            ("fn main() { 1 = 2; }", "invalid assignment"),
            ("fn main() { 1 + 2; }", "function call or assignment"),
            ("fn main() { let x = 1; x = 2; }", "immutable"),
            ("fn main() { let x = true; let x = 2; }", "duplicate binding"),
            ("fn main() { if true { let x = 1; } print(x); }", "unknown variable"),
            ("fn main() { let y = x; }", "unknown variable"),
            ("fn main() { let mut a = 1; a = false; }", "expected int"),
            ("fn main() { let x: str = 0; }", "expected str"),
            ("fn main() { if 1 {} }", "expected bool"),
            ("fn main() { break; }", "outside loop"),
            ("fn main() { continue; }", "outside loop"),
            ("fn main() { return; print(1); }", "unreachable"),
            ("fn main() { return 1; }", "void function"),
            ("fn main() -> int { return; }", "return value"),
            ('fn main() -> int { return "0"; }', "expected int"),
            ("fn main() { let x = print(1); }", "no value"),
            ("fn main() { foo(); }", "unknown function"),
            ("fn main() { print(); }", "expects 1"),
            ("fn main() { print(true + 1); }", "expected int"),
            ("fn main() { print(1 == true); }", "expected int"),
            ('fn main() { "hello"[1] = 65; }', "found str"),
            ('fn main() { print(1[0]); }', "expected"),
            ("fn main() { print(ints(1) == ints(1)); }", "expected"),
            ("fn main() { print(9223372036854775808); }", "out of range"),
            ("fn main() { print(-99999999999999999999); }", "out of range"),
            ("fn main() { @ }", "unexpected character"),
            ('fn main() { print("a); }', "unterminated string"),
            (r'fn main() { print("\q"); }', "unknown escape"),
            ("/* nested /* comment */", "unterminated block"),
        ]
        for source, error in cases:
            with self.subTest(source=source), self.assertRaisesRegex(Diagnostic, error):
                compile_source(source)

    def test_project_recovery(self):
        project = Project("entry.nax", recover=True)
        program = "fn bad() { let x = ; } fn a() { foo(); } fn main() { print(x); }"
        project.load(program, project.path, imports=False)
        compile_project(project)
        self.assertEqual([e.token.text for e in project.errors], [";", "foo", "x"])

    def test_lock_is_relocatable(self):
        def snapshot(base):
            entry, dep = base / "main.nax", base / "lib.nax"
            sources = {str(entry): "fn main() {}", str(dep): "fn foo() {}"}
            return packages.snapshot(entry, sources, {str(entry): {"lib.nax": dep}})

        with TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            self.assertEqual(snapshot(base / "first"), snapshot(base / "second"))

    def test_local_dependency(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "naxos.json").write_text('{"dependencies":{"lib":"vendor"}}')
            self.assertEqual(packages.resolve(root, "@lib/x.nax"), root / "vendor" / "x.nax")
            with self.assertRaisesRegex(ValueError, "invalid package"):
                packages.resolve(root, "@lib/../x.nax")

    def test_source_diagnostic(self):
        src = "fn main() {\n    print(x);\n}"
        with self.assertRaises(Diagnostic) as raised:
            compile_source(src)
        self.assertEqual(raised.exception.render("demo.nax", src),
                         "demo.nax:2:11: error: unknown variable 'x'\n    print(x);\n          ^")

    def test_bytecode_has_resolved_jumps(self):
        program = compile_source("fn main() { while true { if false { break; } continue; } }")
        code = program.functions["main"].code
        for inst in code:
            if inst.op in ("jump", "br_true", "br_false"):
                self.assertIn(inst.data, range(len(code)))
        self.assertIn("jump @0", program.listing())


class VMTests(unittest.TestCase):
    def test_documented_programs(self):
        root = Path(__file__).resolve().parents[1]
        expected = {
            "README.md": ["你好，Naxos!\n42\n"],
            "docs/syntax.md": [
                "sum = 45\n", "inner\n4\n3\n", "negative\nzero\npositive\n",
                "5\n65\n你\nfalse\n", "0\n42\n", "3\n", "42\n",
            ],
        }
        for path, outputs in expected.items():
            doc = (root / path).read_text(encoding="utf-8")
            programs = re.findall(r"```naxos\n(.*?)```", doc, re.S)
            self.assertEqual(len(programs), len(outputs))
            for src, output in zip(programs, outputs):
                with self.subTest(path=path, output=output):
                    self.assertEqual(interpret(src, b"1a2b3"), (0, output.encode(), b""))

    def test_for_scope_and_assignment(self):
        source = """
        fn main() {
            let i = "outer";
            let mut total = 0;
            for i in -2..3 { total += i * i; }
            for j in 3..0 { total += 10; }
            print(total);
            print(i);
        }
        """
        self.assertEqual(interpret(source), (0, b"10\nouter\n", b""))
        for stmt, error in [
            ("for i in 0..1 { i += 1; }", "immutable"),
            ("for i in 0..1 {} print(i);", "unknown variable"),
            ("for i in 0..1 { let i = 0; }", "duplicate binding"),
            ("for i in true..3 {}", "expected int"),
            ("for i in false {}", "expected a range"),
            ("let mut x = true; x += true;", "expected int"),
            ("let mut x = 1.5; x %= 1.5;", "expected int"),
        ]:
            with self.subTest(stmt=stmt), self.assertRaisesRegex(Diagnostic, error):
                compile_source("fn main() {" + stmt + "}")

    def test_multiple_type_parameters(self):
        program = """
        fn first<A,B>(y:B,x:A) -> A { let result:A=x; return result; }
        fn forward<T,U>(a:T,b:U) -> T { return first(b,a); }
        fn main() { print(forward(42,true)); print(forward(false,1)); print(forward(0,true)); }
        """
        self.assertEqual(interpret(program), (0, b"42\nfalse\n0\n", b""))
        self.assertEqual(set(compile_source(program).functions),
                         {"main", "first<int,bool>", "first<bool,int>",
                          "forward<int,bool>", "forward<bool,int>"})
        for src, error in [
            ("fn f<A,A>(a:A) {} fn main() {}", "duplicate generic"),
            ("fn f<A,B>(a:A) {} fn main() { f(1); }", "cannot infer 'B'"),
            ("fn f<A,B>(a:A,b:B,c:B) {} fn main() { f(1,true,1); }", "expected bool"),
            ("fn f<A,B>(a:A,b:B) {} fn main() { f(1); }", "expects 2"),
        ]:
            with self.subTest(src=src), self.assertRaisesRegex(Diagnostic, error):
                compile_source(src)

    def test_specializations(self):
        program = "fn id<T>(a:T) -> T { return a; } fn main() { print(id(1)); print(id(true)); }"
        self.assertEqual(interpret(program), (0, b"1\ntrue\n", b""))
        self.assertEqual(set(compile_source(program).functions), {"main", "id<int>", "id<bool>"})

    def test_precedence(self):
        program = """
        fn main() {
            print(2 + 3 * 4);
            print((2 + 3) * 4);
            print(12 / 3 / 2);
            print(1 + 3 <= 4 == true);
            print(!true && true || false);
            print(true || false && false);
        }
        """
        self.assertEqual(interpret(program), (0, b"14\n20\n2\ntrue\nfalse\ntrue\n", b""))

    def test_immutable_copy_and_shadowing(self):
        program = """
        fn main() {
            let mut x = 2;
            let y = x;
            x = 3;
            if x == 3 { let x = x + 39; print(x); }
            print(x);
            print(y);
        }
        """
        self.assertEqual(interpret(program), (0, b"42\n3\n2\n", b""))

    def test_vm_call_stack(self):
        source = """
        fn count(n: int) -> int {
            if n == 0 { return 0; }
            return count(n - 1) + 1;
        }
        fn main() { print(count(254)); }
        """
        self.assertEqual(interpret(source), (0, b"254\n", b""))
        self.assertIn(b"call depth limit", interpret(source.replace("254", "255"))[2])

    def test_gc(self):
        src = "fn main() { let a = vec[str](); push(a, text(42)); collect(); print(a[0]); }"
        self.assertEqual(interpret(src), (0, b"42\n", b""))

    def test_resource_limits(self):
        source = f"fn main() {{ ints({HEAP_LIMIT // 8}); }}"
        self.assertIn(b"heap limit exceeded", interpret(source)[2])
        self.assertIn(b"input limit exceeded", interpret("fn main() { read(); }", b"x" * (INPUT_LIMIT + 1))[2])

    def test_loop_register_reuse(self):
        src = """
        fn main() -> int {
            let mut i = 0;
            while i < 10000 { i = i + 1; }
            return i;
        }
        """
        self.assertEqual(interpret(src), (16, b"", b""))


if __name__ == "__main__":
    unittest.main()

    def test_task_suspension_and_cache(self):
        program = """
        async fn label<T>(x:T)->T { write(1); yield; write(2); return x; }
        fn main() {
            let task=label("ok");
            print(task.poll().tag);
            collect();
            print(await task);
            print(await task);
        }
        """
        self.assertEqual(interpret(program),(0,b"11\n2ok\nok\n",b""))
