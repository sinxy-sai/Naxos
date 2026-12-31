"""Resolve names, check types and lower syntax to typed register bytecode."""

from dataclasses import dataclass, field, fields, replace

from . import ast
from .bytecode import Function, Instruction, Program, worker_safe
from .lexer import Diagnostic, Token
from .project import Project
from .parser import Parser
from .typesys import INTEGERS, REALS, NUMBERS, Types, element, substitute, parts

# Each parameter position lists its accepted types.
BUILTINS = {
    **{name: ((NUMBERS,), name) for name in NUMBERS if name not in ("int", "float")},
    "print": ((("str", "bool", *NUMBERS),), "void"),
    "write": ((("str", "bool", *NUMBERS),), "void"),
    "len": (((),), "int"),
    "push": (((), ()), "void"),
    "pop": (((),), "int"),
    "remove": (((), ("str",)), "bool"),
    "byte_str": ((("int",),), "str"),
    "stringify": ((("str", "int", "char"),), "str"),
    "rune_count": ((("str",),), "int"),
    "to_float": ((NUMBERS,), "float"),
    "to_int": ((NUMBERS,), "int"),
    "has": (((), ("str",)), "bool"),
    "ints": ((("int",),), "[int]"),
    "slice": ((("str",), ("int",), ("int",)), "str"),
    "text": ((("int",),), "str"),
    "read": ((), "str"),
    "argc": ((), "int"),
    "arg": ((("int",),), "str"),
    "try_read_file": ((("str",),), "Result[str,str]"),
    "read_file": ((("str",),), "str"),
    "write_file": ((("str",), ("str",)), "void"),
    "append_file": ((("str",), ("str",)), "void"),
    "trace_calls": ((("bool",),), "void"),
    "fork_join": (((), (), ()), "$tuple[int,int]"),
    "attempt": (((),), "void"),
    "collect": ((), "void"),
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
    types = Types()
    for item in Parser("enum Option<T>{Some(T),None} enum Result<T,E>{Ok(T),Err(E)}").parse():
        types.define(item)
    for item in Parser("""struct Task<T> { resume:fn()->Option<T>, cached:Option<T> }
impl<T> Task<T> {
    fn poll(self:Task<T>)->Option<T> {
        if self.cached.tag == 1 {
            let step = self.resume;
            self.cached = step();
        }
        return self.cached;
    }
    fn wait(self:Task<T>)->T {
        let mut v = self.poll();
        while v.tag == 1 { v = self.poll(); }
        match v { Some(x)=>{return x;} None=>{return self.wait();} }
    }
}""", project.path).parse():
        if isinstance(item, ast.Function):
            types.declare(item)
        else:
            types.define(item)
    for item in project.types:
        try:
            if item.token.text in BUILTINS or item.token.text == "main":
                raise Diagnostic(item.token, "reserved type name")
            types.define(item)
        except Diagnostic as exc:
            project.report(exc)
    for item in project.types:
        if isinstance(item, ast.Enum):
            for variant, fields in zip(item.variants, item.payloads):
                try:
                    for field in fields:
                        types.validate(variant, field, [t.text for t in item.generics])
                except Diagnostic as exc:
                    project.report(exc)
    for name, fields in types.records.items():
        for token, typ in fields:
            try:
                types.validate(token, typ, types.params[name])
            except Diagnostic as exc:
                project.report(exc)
    for trait in project.traits:
        try:
            types.interface(trait)
        except Diagnostic as exc:
            project.report(exc)
    for fn in project.functions:
        name = fn.token.text
        if name in types.functions or name in BUILTINS or name in types.records or name in types.enums:
            project.report(Diagnostic(fn.token, f"function '{name}' already defined"))
            continue
        try:
            types.declare(fn)
        except Diagnostic as exc:
            project.report(exc)
    for fn in project.functions:
        if fn.generics:
            try:
                check_template(fn, types)
            except Diagnostic as exc:
                project.report(exc)
    main = types.functions.get("main")
    if not main:
        if not project.errors:
            project.report(Diagnostic(project.location(), "missing entry function 'main'"))
    elif main.params or main.result not in ("void", "int"):
        project.report(Diagnostic(main.token, "main must have no parameters and return void or int"))
    functions = {}
    # Compiling a call can append a new concrete instance to this queue.
    for name, fn, actual in types.pending:
        try:
            functions[name] = Lowerer(types, fn, actual).compile(name)
        except Diagnostic as exc:
            project.report(exc)
    for fn in functions.values():
        for op in fn.code:
            if op.op == "fork_join" and (op.data not in functions or not worker_safe(functions[op.data])):
                project.report(Diagnostic(op.token, "worker must be a heap-free fn(int)->int leaf"))
    externals = {name: ([typ for _, typ in fn.params], fn.result)
                 for name, fn in types.functions.items() if fn.external}
    return Program(project.path, functions, {k for k in types.enums if not types.boxed(k)}, externals)


def check_template(fn, types):
    """Resolve names before specialization, leaving type-dependent calls open."""
    globals_ = set(BUILTINS) | types.functions.keys() | types.params.keys()

    def check(node, scope):
        if isinstance(node, list):
            local = scope.copy()
            for item in node:
                check(item, local)
                if isinstance(item, ast.Unpack) and item.declare:
                    local.update(t.text for t in item.names)
                if isinstance(item, ast.Let):
                    local.add(item.token.text)
            return
        if isinstance(node, ast.For):
            check(node.source, scope)
            check(node.stop, scope)
            check(node.body, scope | {node.name.text} | ({node.index.text} if node.index else set()))
            return
        if isinstance(node, ast.Arm):
            check(node.guard, scope | {t.text for t in node.names})
            check(node.body, scope | {t.text for t in node.names})
            return
        if isinstance(node, ast.Lambda):
            check(node.body, scope | {t.text for t, _ in node.params})
            return
        if isinstance(node, ast.Name) or (isinstance(node, ast.Call) and not node.receiver and not node.callee and not node.element):
            name = parts(node.token.text)[0]
            if name not in scope and name not in globals_:
                raise Diagnostic(node.token, f"unknown name '{name}' in generic function")
        if isinstance(node, ast.Node):
            for field in fields(node):
                check(getattr(node, field.name), scope)

    check(fn.body, {p.text for p, _ in fn.params})


class Lowerer:
    def __init__(self, context: Types, fn: ast.Function, actual: dict[str, str]):
        self.context = context
        self.actual = actual
        self.fn = fn
        self.scopes: list[dict[str, Binding]] = [{}]
        self.loops: list[Loop] = []
        self.types: list[str] = []
        self.code: list[Instruction] = []
        self.locals = []

    def resolve(self, t: Token, typ: str) -> str:
        typ = substitute(typ, self.actual)
        return self.context.validate(t, typ)

    def compile(self, key: str) -> Function:
        for name, typ in self.fn.params:
            self.bind(name, typ, False)
        for i, (name, typ) in enumerate(self.context.captures.get(key, []), 1):
            dst = self.bind(name, typ, False)
            self.emit(name, "capture", dst=dst, data=i)
        falls_through = self.statements(self.fn.body)
        if falls_through:
            if self.fn.result != "void":
                raise Diagnostic(self.fn.token, f"not all paths return {self.fn.result}")
            self.emit(self.fn.token, "ret")
        return Function(key, len(self.fn.params), self.fn.result, self.types, self.code, self.fn.token, self.locals)

    def register(self, typ: str) -> int:
        self.types.append(typ)
        return len(self.types) - 1

    def bind(self, name: Token, typ: str, mutable: bool) -> int:
        scope = self.scopes[-1]
        if name.text in scope:
            raise Diagnostic(name, f"duplicate binding '{name.text}'")
        reg = self.register(typ)
        scope[name.text] = Binding(reg, mutable)
        self.locals.append((name.text, reg))
        return reg

    def lookup(self, name: Token, optional=False) -> Binding | None:
        for scope in reversed(self.scopes):
            if name.text in scope:
                return scope[name.text]
        if optional:
            return None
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
        if isinstance(stmt, ast.Unpack):
            obj = self.expression(stmt.value)
            kind, items = parts(self.types[obj])
            if kind != "$tuple" or len(items) != len(stmt.names):
                raise Diagnostic(t, "expected a tuple of matching arity")
            for i, (name, typ) in enumerate(zip(stmt.names, items)):
                if name.text == "_":
                    continue
                if stmt.declare:
                    dst = self.bind(name, typ, False)
                else:
                    binding = self.lookup(name)
                    if not binding.mutable:
                        raise Diagnostic(name, "immutable tuple target")
                    dst = binding.reg
                    self.expect_type(name, dst, typ)
                self.emit(name, "getfield", obj, dst=dst, data=i)
        elif isinstance(stmt, ast.Let):
            reg = self.expression(stmt.value)
            if stmt.annotation:
                self.expect_type(t, reg, self.resolve(t, stmt.annotation))
            dst = self.bind(t, self.types[reg], stmt.mutable)
            self.emit(t, "copy", reg, dst=dst)
        elif isinstance(stmt, ast.Assign):
            if isinstance(stmt.target, ast.Name):
                binding = self.lookup(stmt.target.token)
                if not binding.mutable:
                    raise Diagnostic(t, f"cannot assign to immutable binding '{stmt.target.token.text}'")
                reg = self.assigned_value(stmt, binding.reg)
                self.expect_type(t, reg, self.types[binding.reg])
                self.emit(t, "copy", reg, dst=binding.reg)
            elif isinstance(stmt.target, ast.Member):
                base, field, typ = self.member(stmt.target)
                old = None if stmt.op.kind == "=" else self.value(stmt.target.token, "getfield", typ, base, data=field)
                reg = self.assigned_value(stmt, old)
                self.expect_type(t, reg, typ)
                self.emit(stmt.target.token, "setfield", base, reg, data=field)
            else:
                base, index, typ = self.index_args(stmt.target, store=True)
                old = None if stmt.op.kind == "=" else self.value(stmt.target.token, "load", typ, base, index)
                reg = self.assigned_value(stmt, old)
                self.expect_type(t, reg, typ)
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
        elif isinstance(stmt, ast.Match):
            return self.match_statement(stmt)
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
        elif isinstance(stmt, ast.For):
            self.for_loop(stmt)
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

    def match_statement(self, stmt):
        subject = self.expression(stmt.value)
        typ = self.types[subject]
        variants = self.context.enums.get(typ)
        scalar = typ in ("int", "str", "bool")
        if not variants and not scalar:
            raise Diagnostic(stmt.token, "expected an enum or scalar")
        tag = subject
        if not scalar and self.context.boxed(typ):
            tag = self.value(stmt.token, "getfield", "int", subject, data=0)
        remaining = set(variants or ["_"])
        seen = set()
        exits = []
        live = False
        for arm in stmt.arms:
            t = arm.token
            skip = None
            fields = []
            if not remaining:
                raise Diagnostic(t, "unreachable match arm")
            if t.text == "_":
                if not arm.guard:
                    remaining.clear()
            elif scalar:
                if not arm.literal or t.text in seen:
                    raise Diagnostic(t, "expected a new literal pattern")
                if not arm.guard:
                    seen.add(t.text)
                other = self.expression(arm.literal)
                self.expect_type(t, other, typ)
                skip = self.emit(t, "br_false", self.value(t, "==", "bool", subject, other))
            else:
                if t.text not in remaining:
                    raise Diagnostic(t, "unknown or duplicate variant")
                if not arm.guard:
                    remaining.remove(t.text)
                index = variants.index(t.text)
                fields = self.context.payload(typ, index)
                if remaining:
                    num = self.value(t, "const", self.types[tag], data=index)
                    ok = self.value(t, "==", "bool", tag, num)
                    skip = self.emit(t, "br_false", ok)
            if len(fields) != len(arm.names):
                raise Diagnostic(t, "wrong number of bindings")
            self.scopes.append({})
            for i, (name, field) in enumerate(zip(arm.names, fields), 1):
                if name.text != "_":
                    dst = self.bind(name, field, False)
                    self.emit(t, "getfield", subject, dst=dst, data=i)
            guard = None
            if arm.guard:
                cond = self.expression(arm.guard)
                self.expect_type(t, cond, "bool")
                guard = self.emit(t, "br_false", cond)
            if self.statements(arm.body):
                live = True
                if skip or guard:
                    exits.append(self.emit(t, "jump"))
            self.scopes.pop()
            if guard:
                guard.data = len(self.code)
            if skip:
                skip.data = len(self.code)
        if remaining:
            raise Diagnostic(stmt.token, "non-exhaustive match, missing " + ", ".join(sorted(remaining)))
        for jump in exits:
            jump.data = len(self.code)
        return live

    def assigned_value(self, stmt: ast.Assign, old: int | None) -> int:
        right = self.expression(stmt.value)
        if stmt.op.kind == "=":
            return right
        return self.operation(stmt.op, stmt.op.kind[0], old, right)

    def for_loop(self, stmt: ast.For):
        t = stmt.token
        source = self.expression(stmt.source)
        item = "int"
        if stmt.stop is not None:
            self.expect_type(t, source, "int")
            cursor = self.value(t, "copy", "int", source)
            end = self.expression(stmt.stop)
            self.expect_type(t, end, "int")
            limit = self.value(t, "copy", "int", end)
        else:
            typ = self.types[source]
            if typ.startswith("vec["):
                item = element(typ)
            elif typ.startswith("map["):
                item = "str"
            elif typ not in ("[int]", "str"):
                raise Diagnostic(t, "expected a range, vector, integer array or string")
            source = self.value(t, "copy", typ, source)
            cursor = self.value(t, "const", "int", data=0)
            limit = self.value(t, "len", "int", source)
        step = self.value(t, "const", "int", data=1)
        loop = Loop(len(self.code))
        self.loops.append(loop)
        test = self.value(t, "<", "bool", cursor, limit)
        loop.breaks.append(self.emit(t, "br_false", test))
        self.scopes.append({})
        if stmt.index:
            if stmt.stop:
                raise Diagnostic(stmt.index, "indexed iteration requires a sequence")
            self.emit(t, "copy", cursor, dst=self.bind(stmt.index, "int", False))
        dst = self.bind(stmt.name, item, False)
        if stmt.stop is not None:
            self.emit(t, "copy", cursor, dst=dst)
        else:
            op = "key_at" if typ.startswith("map[") else "load"
            self.emit(t, op, source, cursor, dst=dst)
        # Advance the private cursor first so continue targets the usual test.
        self.emit(t, "+", cursor, step, dst=cursor)
        if self.statements(stmt.body):
            self.emit(t, "jump", data=loop.start)
        self.scopes.pop()
        self.loops.pop()
        for jump in loop.breaks:
            jump.data = len(self.code)

    def member(self, expr: ast.Member, read=False) -> tuple[int, int, str]:
        base = self.expression(expr.base)
        typ = self.types[base]
        if read and self.context.boxed(typ) and expr.token.text == "tag":
            return base, 0, "int"
        for i, (name, field) in enumerate(self.context.fields(typ)):
            if name.text == expr.token.text:
                return base, i, field
        raise Diagnostic(expr.token, f"unknown field '{expr.token.text}' on {typ}")

    def index_args(self, expr: ast.Index, store=False) -> tuple[int, int, str]:
        base = self.expression(expr.base)
        typ = self.types[base]
        if not element(typ):
            allowed = ("[int]",) if store else ("[int]", "str")
            self.expect_type(expr.token, base, *allowed)
        index = self.expression(expr.index)
        self.expect_type(expr.token, index, "str" if typ.startswith("map[") else "int")
        return base, index, element(typ) or "int"

    def closure(self, expr):
        # Lift the body and snapshot the visible bindings it references.
        used = set()

        def visit(node):
            if isinstance(node, (ast.Name, ast.Call)):
                used.add(node.token.text)
            if isinstance(node, ast.Node):
                for field in fields(node):
                    visit(getattr(node, field.name))
            elif isinstance(node, list):
                for item in node:
                    visit(item)

        visit(expr.body)
        visible = {k: b for scope in self.scopes for k, b in scope.items()}
        used.difference_update(p.text for p, _ in expr.params)
        t = expr.token
        params = [(p, self.resolve(p, typ)) for p, typ in expr.params]
        result = "void" if expr.result == "void" else self.resolve(t, expr.result)
        key = f"$lambda{len(self.context.captures)}"
        captures = []
        values = [self.value(t, "address", "int", data=key)]
        for name, binding in visible.items():
            if name in used:
                captures.append((replace(t, text=name), self.types[binding.reg]))
                values.append(binding.reg)
        self.context.captures[key] = captures
        fn = ast.Function(replace(t, text=key), params, result, expr.body)
        self.context.pending.append((key, fn, self.actual))
        sig = "fn[" + ",".join([result, *(typ for _, typ in params)]) + "]"
        return self.value(t, "record", sig, *values)

    def expression(self, expr: ast.Expr) -> int:
        t = expr.token
        if isinstance(expr, ast.TupleExpr):
            args = [self.expression(e) for e in expr.items]
            if expr.vector:
                item = self.types[args[0]]
                result = self.value(t, "container", "vec[" + item + "]")
                for r in args:
                    self.expect_type(t, r, item)
                    self.emit(t, "push", result, r)
                return result
            typ = "$tuple[" + ",".join(self.types[r] for r in args) + "]"
            return self.value(t, "record", typ, *args)
        if isinstance(expr, ast.Lambda):
            return self.closure(expr)
        if isinstance(expr, ast.Try):
            obj = self.expression(expr.operand)
            kind, fields = parts(self.types[obj])
            target, outputs = parts(self.fn.result)
            if kind not in ("Result", "Option") or target != kind or fields[1:] != outputs[1:]:
                raise Diagnostic(t, "incompatible propagation and return types")
            tag = self.value(t, "getfield", "int", obj, data=0)
            zero = self.value(t, "const", "int", data=0)
            ok = self.value(t, "==", "bool", tag, zero)
            skip = self.emit(t, "br_true", ok)
            # The error variant has the same layout for all success types.
            self.emit(t, "ret", obj)
            skip.data = len(self.code)
            return self.value(t, "getfield", fields[0], obj, data=1)
        if isinstance(expr, ast.Literal):
            typ = {int: "int", float: "float", bool: "bool", bytes: "str"}[type(expr.value)]
            if typ == "int" and expr.value >= 2**63:
                raise Diagnostic(t, "integer literal out of range")
            reg = self.value(t, "const", typ, data=expr.value)
            if t.kind == "character":
                return self.value(t, "copy", "char", reg)
            return reg
        if isinstance(expr, ast.Name):
            local = self.lookup(t, optional=True)
            if local:
                return local.reg
            fn = self.context.functions.get(t.text)
            if not fn or fn.external or fn.generics:
                raise Diagnostic(t, f"unknown variable '{t.text}'")
            sig = "fn[" + ",".join([fn.result, *(typ for _, typ in fn.params)]) + "]"
            addr = self.value(t, "address", "int", data=t.text)
            return self.value(t, "record", sig, addr)
        if isinstance(expr, ast.Call):
            result = self.call(expr)
            if result is None:
                raise Diagnostic(t, "void function has no value")
            return result
        if isinstance(expr, ast.Index):
            base, index, typ = self.index_args(expr)
            return self.value(t, "load", typ, base, index)
        if isinstance(expr, ast.Member):
            if isinstance(expr.base, ast.Name) and parts(expr.base.token.text)[0] in self.context.enums:
                return self.variant(t, expr.base, [])
            base, field, typ = self.member(expr, read=True)
            return self.value(t, "getfield", typ, base, data=field)
        if isinstance(expr, ast.Unary):
            if t.kind == "-" and isinstance(expr.operand, ast.Literal) and type(expr.operand.value) is int and expr.operand.value == 2**63:
                return self.value(t, "const", "int", data=-(2**63))
            arg = self.expression(expr.operand)
            if t.kind == "~":
                self.expect_type(t, arg, *INTEGERS)
                return self.value(t, "^", self.types[arg], arg, self.value(t, "const", "int", data=-1))
            if t.kind == "-" and self.types[arg] in NUMBERS:
                return self.value(t, "neg", self.types[arg], arg)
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
        return self.operation(t, op, left, right)

    def operation(self, t: Token, op: str, left: int, right: int) -> int:
        if op in ("==", "!="):
            if self.context.boxed(self.types[left]):
                raise Diagnostic(t, "cannot compare data enums")
            self.expect_type(t, left, "int", "bool", "str", "char", "float", *INTEGERS[1:], *REALS[1:], *self.context.enums)
            self.expect_type(t, right, self.types[left])
            return self.value(t, op, "bool", left, right)
        if op == "+" and self.types[left] == "str":
            self.expect_type(t, right, "str")
            return self.value(t, "concat", "str", left, right)
        allowed = INTEGERS if op in ("%", "&", "|", "^", "<<", ">>") else NUMBERS
        number = self.types[left] if self.types[left] in allowed else "int"
        self.expect_type(t, left, number)
        self.expect_type(t, right, number)
        typ = "bool" if op in ("<", "<=", ">", ">=") else number
        return self.value(t, op, typ, left, right)

    def variant(self, t, base, args):
        if not isinstance(base, ast.Name) or parts(base.token.text)[0] not in self.context.enums:
            raise Diagnostic(t, "expected an enum")
        typ = self.resolve(t, base.token.text)
        variants = self.context.enums[typ]
        if t.text not in variants:
            raise Diagnostic(t, f"unknown variant '{t.text}' on {typ}")
        index = variants.index(t.text)
        fields = self.context.payload(typ, index)
        if len(args) != len(fields):
            raise Diagnostic(t, "wrong variant argument count")
        if not self.context.boxed(typ):
            return self.value(t, "const", typ, data=index)
        values = [self.value(t, "const", "int", data=index)]
        for arg, field in zip(args, fields):
            r = self.expression(arg)
            self.expect_type(t, r, field)
            values.append(r)
        return self.value(t, "record", typ, *values)

    def call(self, expr: ast.Call) -> int | None:
        t = expr.token
        name = t.text
        if expr.receiver:
            if isinstance(expr.receiver, ast.Name) and parts(expr.receiver.token.text)[0] in self.context.enums:
                return self.variant(t, expr.receiver, expr.args)
            base = self.expression(expr.receiver)
            name = parts(self.types[base])[0] + "." + name
            method = self.context.functions.get(name)
            if not method or len(method.params) != len(expr.args) + 1:
                raise Diagnostic(t, f"unknown method or invalid argument count for {name}")
            if method.generics:
                name, method = self.context.specialize(replace(t, text=name), method, [self.types[base]])
            self.expect_type(t, base, method.params[0][1])
            args = [base]
            for arg, (_, typ) in zip(expr.args, method.params[1:]):
                r = self.expression(arg)
                self.expect_type(arg.token, r, typ)
                args.append(r)
            if method.result == "void":
                self.emit(t, "call", *args, data=name)
                return None
            return self.value(t, "call", method.result, *args, data=name)
        if expr.element:
            elem = self.resolve(t, expr.element)
            return self.value(t, "container", f"{name}[{elem}]")
        if name == "fork_join":
            if len(expr.args) != 3 or not isinstance(expr.args[0], ast.Name):
                raise Diagnostic(t, "expected a named worker and two integers")
            worker = expr.args[0].token
            if self.lookup(worker, optional=True):
                raise Diagnostic(worker, "worker must be a top-level function")
            args = [self.expression(arg) for arg in expr.args[1:]]
            for r in args:
                self.expect_type(t, r, "int")
            return self.value(t, name, "$tuple[int,int]", *args, data=worker.text)
        callback = self.expression(expr.callee) if expr.callee else None
        args = [self.expression(arg) for arg in expr.args]
        if name == "slice" and len(args) == 3 and self.types[args[0]] != "str":
            src, start, stop = args
            typ = self.types[src]
            if typ != "[int]" and not typ.startswith("vec["):
                raise Diagnostic(t, "expected sequence")
            item = element(typ) or "int"
            self.expect_type(t, start, "int")
            self.expect_type(t, stop, "int")
            self.emit(t, "bounds", start, stop, self.value(t, "len", "int", src))
            result = self.value(t, "container", "vec[" + item + "]")
            index = self.value(t, "copy", "int", start)
            one = self.value(t, "const", "int", data=1)
            pc = len(self.code)
            end = self.emit(t, "br_false", self.value(t, "<", "bool", index, stop))
            self.emit(t, "push", result, self.value(t, "load", item, src, index))
            self.emit(t, "+", index, one, dst=index)
            self.emit(t, "jump", data=pc)
            end.data = len(self.code)
            return result
        local = self.lookup(t, optional=True)
        if local and self.types[local.reg].startswith("fn["):
            callback = local.reg
        if callback is not None:
            if not self.types[callback].startswith("fn["):
                raise Diagnostic(t, "expected a function value")
            result, *params = parts(self.types[callback])[1]
            if len(params) != len(args):
                raise Diagnostic(t, "wrong callback argument count")
            for arg, reg, typ in zip(expr.args, args, params):
                self.expect_type(arg.token, reg, typ)
            if result == "void":
                self.emit(t, "invoke", callback, *args)
                return None
            return self.value(t, "invoke", result, callback, *args)
        if name == "attempt":
            if len(args) != 1:
                raise Diagnostic(t, "attempt expects one callback")
            kind, sig = parts(self.types[args[0]])
            if kind != "fn" or len(sig) != 1 or sig[0] == "void":
                raise Diagnostic(t, "expected fn()->T returning a value")
            result = self.context.validate(t, "Result[" + sig[0] + ",str]")
            tag = self.value(t, "const", "int", data=1)
            err = self.value(t, "const", "str", data=b"call depth limit exceeded")
            box = self.value(t, "record", result, tag, err)
            self.emit(t, "attempt", args[0], box)
            return box
        if name in ("print", "write") and len(args) == 1 and self.types[args[0]] == "char":
            args[0] = self.value(t, "copy", "str", args[0])
        if name == "stringify" and len(args) == 1:
            self.expect_type(t, args[0], "int", "char", "str")
            op = "text" if self.types[args[0]] == "int" else "copy"
            return self.value(t, op, "str", args[0])
        if name in BUILTINS:
            signature, result = BUILTINS[name]
            op, data = ("cast" if name in NUMBERS or name in ("to_float", "to_int") else name), None
            if len(args) == len(signature) and name in ("len", "push", "pop", "has", "remove"):
                typ = self.types[args[0]]
                elem = element(typ)
                if name == "len" and not elem:
                    self.expect_type(t, args[0], "str", "[int]")
                if name in ("remove", "has") and not typ.startswith("map["):
                    raise Diagnostic(t, "expected a map")
                if name in ("push", "pop") and not typ.startswith("vec["):
                    raise Diagnostic(t, "expected a vector")
                if name == "push":
                    self.expect_type(t, args[1], elem)
                if name == "pop":
                    result = elem
        elif parts(name)[0] in self.context.records:
            name = self.context.construct(t, substitute(name, self.actual), [self.types[a] for a in args])
            signature = tuple((typ,) for _, typ in self.context.fields(name))
            result, op, data = name, "record", None
        elif name in self.context.functions:
            fn = self.context.functions[name]
            if fn.generics and len(args) == len(fn.params):
                name, fn = self.context.specialize(t, fn, [self.types[arg] for arg in args])
            signature = tuple((typ,) for _, typ in fn.params)
            result = fn.result
            op, data = ("extern" if fn.external else "call"), name
        else:
            raise Diagnostic(t, f"unknown function '{name}'")
        if len(args) != len(signature):
            raise Diagnostic(t, f"'{name}' expects {len(signature)} argument(s), got {len(args)}")
        for arg, reg, types in zip(expr.args, args, signature):
            if types:
                self.expect_type(arg.token, reg, *types)
        if op == "try_read_file":
            self.context.validate(t, result)
            tag = self.value(t, "const", "int", data=1)
            error = self.value(t, "const", "str", data=b"file read error")
            obj = self.value(t, "record", result, tag, error)
            self.emit(t, "read_into", args[0], obj)
            return obj
        if result == "void":
            self.emit(t, op, *args, data=data)
            return None
        return self.value(t, op, result, *args, data=data)
