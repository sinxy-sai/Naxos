"""Resolve names, check types and lower syntax to typed register bytecode."""

from dataclasses import dataclass, field

from . import ast
from .bytecode import Function, Instruction, Program
from .lexer import Diagnostic, Token
from .project import Project

# Each parameter position lists its accepted types.
BUILTINS = {
    "print": ((("int", "str", "bool"),), "void"),
    "write": ((("int", "str", "bool"),), "void"),
    "len": ((("str", "[int]"),), "int"),
    "ints": ((("int",),), "[int]"),
    "slice": ((("str",), ("int",), ("int",)), "str"),
    "text": ((("int",),), "str"),
    "read": ((), "str"),
}


@dataclass
class Binding:
    reg: int
    mutable: bool


@dataclass
class Loop:
    start: int
    breaks: list[Instruction] = field(default_factory=list)


def compile_source(source: str, path: str = "<input>") -> Program:
    project = Project(path)
    project.load(source, path, imports=False)
    return compile_project(project)


def compile_project(project: Project) -> Program:
    declarations = {}
    for fn in project.functions:
        name = fn.token.text
        if name in declarations or name in BUILTINS:
            project.report(Diagnostic(fn.token, f"function '{name}' already defined"))
            continue
        declarations[name] = fn
    main = declarations.get("main")
    if not main:
        if not project.errors:
            project.report(Diagnostic(project.location(), "missing entry function 'main'"))
    elif main.params or main.result not in ("void", "int"):
        project.report(Diagnostic(main.token, "main must have no parameters and return void or int"))
    functions = {}
    for name, fn in declarations.items():
        try:
            functions[name] = Lowerer(declarations, fn).compile()
        except Diagnostic as exc:
            project.report(exc)
    return Program(project.path, functions)


class Lowerer:
    def __init__(self, declarations: dict[str, ast.Function], fn: ast.Function):
        self.declarations = declarations
        self.fn = fn
        self.scopes: list[dict[str, Binding]] = [{}]
        self.loops: list[Loop] = []
        self.types: list[str] = []
        self.code: list[Instruction] = []

    def compile(self) -> Function:
        for name, typ in self.fn.params:
            self.bind(name, typ, False)
        falls_through = self.statements(self.fn.body)
        if falls_through:
            if self.fn.result != "void":
                raise Diagnostic(self.fn.token, f"not all paths return {self.fn.result}")
            self.emit(self.fn.token, "ret")
        return Function(self.fn.token.text, len(self.fn.params), self.fn.result, self.types, self.code, self.fn.token)

    def register(self, typ: str) -> int:
        self.types.append(typ)
        return len(self.types) - 1

    def bind(self, name: Token, typ: str, mutable: bool) -> int:
        scope = self.scopes[-1]
        if name.text in scope:
            raise Diagnostic(name, f"duplicate binding '{name.text}'")
        reg = self.register(typ)
        scope[name.text] = Binding(reg, mutable)
        return reg

    def lookup(self, name: Token) -> Binding:
        for scope in reversed(self.scopes):
            if name.text in scope:
                return scope[name.text]
        raise Diagnostic(name, f"unknown variable '{name.text}'")

    def expect_type(self, t: Token, reg: int, *types: str) -> None:
        actual = self.types[reg]
        if actual not in types:
            raise Diagnostic(t, f"expected {' or '.join(types)}, found {actual}")

    def emit(self, t: Token, op: str, *args: int, dst=None, data=None) -> Instruction:
        inst = Instruction(t, op, dst, args, data)
        self.code.append(inst)
        return inst

    def value(self, t: Token, op: str, typ: str, *args: int, data=None) -> int:
        dst = self.register(typ)
        self.emit(t, op, *args, dst=dst, data=data)
        return dst

    def statements(self, stmts: list[ast.Stmt]) -> bool:
        """Return whether control can reach the end of this sequence."""
        live = True
        for stmt in stmts:
            if not live:
                raise Diagnostic(stmt.token, "unreachable statement")
            live = self.statement(stmt)
        return live

    def block(self, stmts: list[ast.Stmt]) -> bool:
        self.scopes.append({})
        live = self.statements(stmts)
        self.scopes.pop()
        return live

    def statement(self, stmt: ast.Stmt) -> bool:
        t = stmt.token
        if isinstance(stmt, ast.Let):
            reg = self.expression(stmt.value)
            if stmt.annotation:
                self.expect_type(t, reg, stmt.annotation)
            dst = self.bind(t, self.types[reg], stmt.mutable)
            self.emit(t, "copy", reg, dst=dst)
        elif isinstance(stmt, ast.Assign):
            if isinstance(stmt.target, ast.Name):
                binding = self.lookup(stmt.target.token)
                if not binding.mutable:
                    raise Diagnostic(t, f"cannot assign to immutable binding '{stmt.target.token.text}'")
                reg = self.expression(stmt.value)
                self.expect_type(t, reg, self.types[binding.reg])
                self.emit(t, "copy", reg, dst=binding.reg)
            else:
                base, index = self.index_args(stmt.target, store=True)
                reg = self.expression(stmt.value)
                self.expect_type(t, reg, "int")
                self.emit(stmt.target.token, "store", base, index, reg)
        elif isinstance(stmt, ast.ExprStmt):
            self.call(stmt.expr)
        elif isinstance(stmt, ast.Return):
            if stmt.value is None:
                if self.fn.result != "void":
                    raise Diagnostic(t, f"expected a return value of type {self.fn.result}")
                self.emit(t, "ret")
            else:
                if self.fn.result == "void":
                    raise Diagnostic(t, "void function cannot return a value")
                reg = self.expression(stmt.value)
                self.expect_type(t, reg, self.fn.result)
                self.emit(t, "ret", reg)
            return False
        elif isinstance(stmt, ast.If):
            condition = self.expression(stmt.condition)
            self.expect_type(t, condition, "bool")
            skip = self.emit(t, "br_false", condition)
            then_live = self.block(stmt.then_body)
            done = self.emit(t, "jump") if then_live and stmt.else_body else None
            skip.data = len(self.code)
            else_live = self.block(stmt.else_body)
            if done:
                done.data = len(self.code)
            return then_live or else_live
        elif isinstance(stmt, ast.While):
            loop = Loop(len(self.code))
            self.loops.append(loop)
            condition = self.expression(stmt.condition)
            self.expect_type(t, condition, "bool")
            loop.breaks.append(self.emit(t, "br_false", condition))
            if self.block(stmt.body):
                self.emit(t, "jump", data=loop.start)
            for jump in loop.breaks:
                jump.data = len(self.code)
            self.loops.pop()
        elif isinstance(stmt, ast.LoopControl):
            if not self.loops:
                raise Diagnostic(t, f"'{t.text}' outside loop")
            loop = self.loops[-1]
            if t.kind == "break":
                loop.breaks.append(self.emit(t, "jump"))
            else:
                self.emit(t, "jump", data=loop.start)
            return False
        else:
            raise AssertionError(stmt)
        return True

    def index_args(self, expr: ast.Index, store=False) -> tuple[int, int]:
        base = self.expression(expr.base)
        if store:
            self.expect_type(expr.token, base, "[int]")
        else:
            self.expect_type(expr.token, base, "[int]", "str")
        index = self.expression(expr.index)
        self.expect_type(expr.token, index, "int")
        return base, index

    def expression(self, expr: ast.Expr) -> int:
        t = expr.token
        if isinstance(expr, ast.Literal):
            typ = {int: "int", bool: "bool", bytes: "str"}[type(expr.value)]
            if typ == "int" and expr.value >= 2**63:
                raise Diagnostic(t, "integer literal out of range")
            return self.value(t, "const", typ, data=expr.value)
        if isinstance(expr, ast.Name):
            return self.lookup(t).reg
        if isinstance(expr, ast.Call):
            result = self.call(expr)
            if result is None:
                raise Diagnostic(t, "void function has no value")
            return result
        if isinstance(expr, ast.Index):
            return self.value(t, "load", "int", *self.index_args(expr))
        if isinstance(expr, ast.Unary):
            if t.kind == "-" and isinstance(expr.operand, ast.Literal) and expr.operand.value == 2**63:
                return self.value(t, "const", "int", data=-(2**63))
            arg = self.expression(expr.operand)
            typ, op = ("int", "neg") if t.kind == "-" else ("bool", "not")
            self.expect_type(t, arg, typ)
            return self.value(t, op, typ, arg)
        if isinstance(expr, ast.Binary):
            return self.binary(expr)
        raise AssertionError(expr)

    def binary(self, expr: ast.Binary) -> int:
        t = expr.token
        op = t.kind
        left = self.expression(expr.left)
        if op in ("&&", "||"):
            self.expect_type(t, left, "bool")
            dst = self.value(t, "copy", "bool", left)
            skip = self.emit(t, "br_false" if op == "&&" else "br_true", left)
            right = self.expression(expr.right)
            self.expect_type(t, right, "bool")
            self.emit(t, "copy", right, dst=dst)
            skip.data = len(self.code)
            return dst
        right = self.expression(expr.right)
        if op in ("==", "!="):
            self.expect_type(t, left, "int", "bool", "str")
            self.expect_type(t, right, self.types[left])
            return self.value(t, op, "bool", left, right)
        if op == "+" and self.types[left] == "str":
            self.expect_type(t, right, "str")
            return self.value(t, "concat", "str", left, right)
        self.expect_type(t, left, "int")
        self.expect_type(t, right, "int")
        typ = "bool" if op in ("<", "<=", ">", ">=") else "int"
        return self.value(t, op, typ, left, right)

    def call(self, expr: ast.Call) -> int | None:
        t = expr.token
        name = t.text
        if name in BUILTINS:
            signature, result = BUILTINS[name]
            op, data = name, None
        elif name in self.declarations:
            fn = self.declarations[name]
            signature = tuple((typ,) for _, typ in fn.params)
            result = fn.result
            op, data = "call", name
        else:
            raise Diagnostic(t, f"unknown function '{name}'")
        if len(expr.args) != len(signature):
            raise Diagnostic(t, f"'{name}' expects {len(signature)} argument(s), got {len(expr.args)}")
        args = []
        for arg, types in zip(expr.args, signature):
            reg = self.expression(arg)
            self.expect_type(arg.token, reg, *types)
            args.append(reg)
        if result == "void":
            self.emit(t, op, *args, data=data)
            return None
        return self.value(t, op, result, *args, data=data)
