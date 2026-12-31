"""Recursive-descent statements and precedence-climbing expressions."""

from dataclasses import replace
import math

from . import ast
from .lexer import Diagnostic, Token, lex, string_value

PRECEDENCE = {
    "||": 1, "&&": 2, "==": 3, "!=": 3,
    "<": 4, ">": 4, "<=": 4, ">=": 4,
    "|": 5, "^": 6, "&": 7, "<<": 8, ">>": 8,
    "+": 9, "-": 9, "*": 10, "/": 10, "%": 10,
}


class Parser:
    def __init__(self, source: str, path: str = ""):
        self.tokens = lex(source, path)
        self.pos = 0
        self.constants = {}
        self.aliases = {}

    @property
    def token(self) -> Token:
        return self.tokens[self.pos]

    def take(self) -> Token:
        token = self.token
        self.pos += 1
        return token

    def accept(self, kind: str) -> bool:
        if self.token.kind != kind:
            return False
        self.take()
        return True

    def expect(self, kind: str) -> Token:
        # Only a type delimiter can consume the first half of >=.
        if kind == ">" and self.token.kind in (">=", ">>"):
            t = self.token
            self.tokens[self.pos] = replace(t, kind=t.kind[1], text=t.text[1], column=t.column + 1)
            return replace(t, kind=">", text=">")
        if self.token.kind != kind:
            actual = repr(self.token.text) if self.token.text else "end of file"
            expected = "an identifier" if kind == "name" else repr(kind)
            raise Diagnostic(self.token, f"expected {expected}, found {actual}")
        return self.take()

    def parse(self, errors: list[Diagnostic] | None = None) -> list[ast.Import | ast.Function | ast.Record | ast.Enum]:
        items = []
        while self.token.kind != "eof":
            try:
                if self.token.kind in ("type", "const"):
                    kind = self.take().kind
                    name = self.expect("name")
                    if name.text in self.constants or name.text in self.aliases:
                        raise Diagnostic(name, "duplicate compile-time definition")
                    annotation = self.value_type() if kind == "const" and self.accept(":") else None
                    self.expect("=")
                    if kind == "type":
                        self.aliases[name.text] = self.value_type()
                    else:
                        value = self.constant(self.expression())
                        typ = {int: "int", bool: "bool", float: "float", bytes: "str"}[type(value)]
                        if annotation and typ != annotation:
                            raise Diagnostic(name, "wrong constant type")
                        self.constants[name.text] = value
                    self.expect(";")
                elif self.token.kind in ("trait", "impl"):
                    kind = self.take().kind
                    params = self.generics() if kind == "impl" else ()
                    owner = self.expect("name")
                    receiver = owner.text
                    if params:
                        receiver = self.application(receiver)
                        if receiver != owner.text + "[" + ",".join(t.text for t in params) + "]":
                            raise Diagnostic(owner, "expected all impl parameters in order")
                    self.expect("{")
                    methods = []
                    while not self.accept("}"):
                        fn = self.function(signature=kind == "trait")
                        if fn.external or fn.generics or not fn.params or fn.params[0][0].text != "self":
                            raise Diagnostic(fn.token, "expected a method with a self parameter")
                        expected = "Self" if kind == "trait" else receiver
                        if fn.params[0][1] != expected:
                            raise Diagnostic(fn.token, "wrong receiver type")
                        if kind == "impl":
                            fn.generics = params
                            fn.token = replace(fn.token, text=owner.text + "." + fn.token.text)
                        methods.append(fn)
                    if kind == "trait":
                        items.append(ast.Trait(owner, methods))
                    else:
                        items.extend(methods)
                elif self.accept("struct"):
                    name = self.expect("name")
                    generics = self.generics()
                    self.expect("{")
                    items.append(ast.Record(name, self.parameters("}"), generics))
                elif self.accept("enum"):
                    name = self.expect("name")
                    generics = self.generics()
                    self.expect("{")
                    variants, payloads = [], []
                    while True:
                        variants.append(self.expect("name"))
                        fields = []
                        if self.accept("("):
                            fields.append(self.value_type())
                            while self.accept(","):
                                fields.append(self.value_type())
                            self.expect(")")
                        payloads.append(fields)
                        if not self.accept(","):
                            break
                    self.expect("}")
                    items.append(ast.Enum(name, variants, payloads, generics))
                elif self.accept("import"):
                    token = self.expect("string")
                    self.expect(";")
                    items.append(ast.Import(token, string_value(token).decode()))
                else:
                    items.append(self.function())
            except Diagnostic as exc:
                if errors is None:
                    raise
                errors.append(exc)
                # Only resume where a fresh top-level declaration can start.
                while self.token.kind not in ("fn", "extern", "import", "struct", "enum", "impl", "trait", "eof"):
                    self.take()
        return items

    def constant(self, expr):
        from .vm import signed
        if isinstance(expr, ast.Literal):
            if type(expr.value) is int and expr.value >= 2**63:
                raise Diagnostic(expr.token, "integer literal out of range")
            return expr.value
        if isinstance(expr, ast.Unary) and expr.token.kind == "-":
            a = self.constant(expr.operand)
            if type(a) is int:
                return signed(-a)
        if isinstance(expr, ast.Binary):
            a, b = self.constant(expr.left), self.constant(expr.right)
            op = expr.token.kind
            if type(a) is type(b) is int and op in ("&", "|", "^", "<<", ">>"):
                return signed({"&": a & b, "|": a | b, "^": a ^ b,
                               "<<": a << (b & 63), ">>": a >> (b & 63)}[op])
            if type(a) is type(b) is int and op in ("+", "-", "*", "/", "%"):
                if op in ("/", "%"):
                    if not b:
                        raise Diagnostic(expr.token, "constant division by zero")
                    q = abs(a) // abs(b) * (-1 if (a < 0) != (b < 0) else 1)
                    return signed(q if op == "/" else a - q*b)
                return signed({"+": a+b, "-": a-b, "*": a*b}[op])
        raise Diagnostic(expr.token, "expected a constant expression")

    def function(self, signature=False) -> ast.Function:
        asynchronous = self.accept("async")
        external = self.accept("extern")
        self.expect("fn")
        name = self.expect("name")
        bounds = []
        generics = self.generics(bounds)
        self.expect("(")
        params = self.parameters(")")
        result = "void"
        if self.accept("->") and not self.accept("void"):
            result = self.value_type()
        if asynchronous:
            if signature or external or result == "void":
                raise Diagnostic(name, "async fn requires a body and a result type")
            body = self.coroutine(name, result)
            return ast.Function(name, params, "Task["+result+"]", body, generics, bounds=tuple(bounds))
        if external or signature:
            self.expect(";")
            return ast.Function(name, params, result, [], generics, external)
        return ast.Function(name, params, result, self.block(), generics, bounds=tuple(bounds))

    def coroutine(self, token, result):
        """Split a lazy coroutine at yield and direct await bindings.

        The next closure captures the live lexical environment. Each poll runs
        one segment. Internal names cannot be written in a source identifier.
        """
        from dataclasses import fields
        def name(s):
            return replace(token, kind="name", text=s)
        option = "Option[" + result + "]"
        kind = ast.Name(name(option))
        empty = ast.Member(name("None"), kind)
        pending = ast.Return(token, empty)
        task = ast.Name(name("$task"))
        assign = replace(token, kind="=", text="=")

        def wrap(stmt):
            if isinstance(stmt, ast.Return):
                if not stmt.value:
                    raise Diagnostic(stmt.token, "async return requires a value")
                stmt.value = ast.Call(name("Some"), [stmt.value], receiver=kind)
            elif isinstance(stmt, ast.Node) and not isinstance(stmt,ast.Lambda):
                for field in fields(stmt):
                    wrap(getattr(stmt,field.name))
            elif isinstance(stmt,list):
                for x in stmt:
                    wrap(x)

        def install(body):
            step = ast.Lambda(token, [], option, body)
            return ast.Assign(token, ast.Member(name("resume"),task), assign, step)

        def segment():
            body = []
            while not self.accept("}"):
                if self.accept("yield"):
                    self.expect(";")
                    return [*body, install(segment()), pending]
                stmt = self.statement()
                if (isinstance(stmt, ast.Let) and isinstance(stmt.value, ast.Call)
                        and stmt.value.token.kind == "await"):
                    sub = name("$sub"+str(self.pos))
                    ready = name("$ready"+str(self.pos))
                    body.append(ast.Let(sub,False,None,stmt.value.receiver))
                    stmt.value = ast.Name(ready)
                    poll = ast.Call(name("poll"), [], receiver=ast.Name(sub))
                    arms = [ast.Arm(name("None"), [], [pending]),
                            ast.Arm(name("Some"), [ready], [stmt,*segment()])]
                    return [*body,install([ast.Match(token,poll,arms)]),pending]
                wrap(stmt)
                body.append(stmt)
            return body

        self.expect("{")
        initial = ast.Lambda(token, [], option, [pending])
        create = ast.Call(name("Task["+result+"]"), [initial,empty])
        return [ast.Let(task.token,False,None,create),install(segment()),ast.Return(token,task)]

    def generics(self, bounds=None):
        if not self.accept("<"):
            return ()
        names = []
        while True:
            names.append(self.expect("name"))
            if bounds is not None and self.accept(":"):
                bounds.append((names[-1], self.expect("name")))
                while self.accept("+"):
                    bounds.append((names[-1], self.expect("name")))
            if not self.accept(","):
                break
        self.expect(">")
        return tuple(names)

    def application(self, name):
        self.expect("<")
        parts = [self.value_type()]
        while self.accept(","):
            parts.append(self.value_type())
        self.expect(">")
        return name + "[" + ",".join(parts) + "]"

    def parameters(self, end: str) -> list[tuple[Token, str]]:
        params = []
        if self.token.kind != end:
            while True:
                param = self.expect("name")
                self.expect(":")
                params.append((param, self.value_type()))
                if not self.accept(","):
                    break
        self.expect(end)
        return params

    def value_type(self) -> str:
        if self.accept("("):
            items = [self.value_type()]
            self.expect(",")
            items.append(self.value_type())
            while self.accept(","):
                items.append(self.value_type())
            self.expect(")")
            return "$tuple[" + ",".join(items) + "]"
        if self.accept("fn"):
            self.expect("(")
            params = []
            if self.token.kind != ")":
                params.append(self.value_type())
                while self.accept(","):
                    params.append(self.value_type())
            self.expect(")")
            self.expect("->")
            result = "void" if self.accept("void") else self.value_type()
            return "fn[" + ",".join([result, *params]) + "]"
        if self.token.kind in ("int", "bool", "str", "float", "name"):
            name = self.take().text
            return self.application(name) if self.token.kind == "<" else self.aliases.get(name, name)
        if self.token.kind in ("vec", "map"):
            kind = self.take().kind
            self.expect("[")
            elem = self.value_type()
            self.expect("]")
            return f"{kind}[{elem}]"
        if self.accept("["):
            self.expect("int")
            self.expect("]")
            return "[int]"
        raise Diagnostic(self.token, "expected a type")

    def block(self) -> list[ast.Stmt]:
        self.expect("{")
        body = []
        while self.token.kind not in ("}", "eof"):
            body.append(self.statement())
        self.expect("}")
        return body

    def statement(self) -> ast.Stmt:
        token = self.token
        if self.accept("match"):
            subject = self.expression()
            self.expect("{")
            arms = []
            while not self.accept("}"):
                label = self.token
                literal = self.prefix() if label.kind in ("number", "string", "true", "false") else None
                if not literal:
                    self.expect("name")
                names = []
                if self.accept("("):
                    names.append(self.expect("name"))
                    while self.accept(","):
                        names.append(self.expect("name"))
                    self.expect(")")
                guard = self.expression() if self.accept("if") else None
                self.expect("=>")
                arms.append(ast.Arm(label, names, self.block(), guard, literal))
                self.accept(",")
            return ast.Match(token, subject, arms)
        if self.accept("if"):
            condition = self.expression()
            body = self.block()
            other = []
            if self.accept("else"):
                other = [self.statement()] if self.token.kind == "if" else self.block()
            return ast.If(token, condition, body, other)
        if self.accept("for"):
            name = self.expect("name")
            index = None
            if self.accept(","):
                index, name = name, self.expect("name")
            self.expect("in")
            source = self.expression()
            stop = self.expression() if self.accept("..") else None
            return ast.For(token, name, source, stop, self.block(), index)
        if self.accept("while"):
            return ast.While(token, self.expression(), self.block())
        stmt: ast.Stmt
        if self.accept("let"):
            if self.accept("("):
                names = [self.expect("name")]
                while self.accept(","):
                    names.append(self.expect("name"))
                self.expect(")")
                self.expect("=")
                stmt = ast.Unpack(token, names, self.expression(), True)
                self.expect(";")
                return stmt
            mutable = self.accept("mut")
            name = self.expect("name")
            annotation = self.value_type() if self.accept(":") else None
            self.expect("=")
            stmt = ast.Let(name, mutable, annotation, self.expression())
        elif self.accept("return"):
            value = None if self.token.kind == ";" else self.expression()
            stmt = ast.Return(token, value)
        elif self.accept("break") or self.accept("continue"):
            stmt = ast.LoopControl(token)
        else:
            expr = self.expression()
            if self.token.kind in ("=", "+=", "-=", "*=", "/=", "%="):
                op = self.take()
                if isinstance(expr, ast.TupleExpr) and not expr.vector and op.kind == "=" and all(isinstance(e, ast.Name) for e in expr.items):
                    stmt = ast.Unpack(token, [e.token for e in expr.items], self.expression(), False)
                    self.expect(";")
                    return stmt
                if not isinstance(expr, (ast.Name, ast.Index, ast.Member)):
                    raise Diagnostic(token, "invalid assignment target")
                stmt = ast.Assign(token, expr, op, self.expression())
            else:
                if not isinstance(expr, ast.Call):
                    raise Diagnostic(token, "expected a function call or assignment")
                stmt = ast.ExprStmt(token, expr)
        self.expect(";")
        return stmt

    def expression(self, minimum: int = 1) -> ast.Expr:
        left = self.prefix()
        while (priority := PRECEDENCE.get(self.token.kind, 0)) >= minimum:
            op = self.take()
            right = self.expression(priority + 1)
            left = ast.Binary(op, left, right)
        return left

    def interpolate(self, token):
        raw = token.text[1:-1]
        op = replace(token, kind="+", text="+")
        expr = ast.Literal(token, b"")
        while "{" in raw:
            before, _, suffix = raw.partition("{")
            name, end, raw = suffix.partition("}")
            if not end or not name.isascii() or not name.isidentifier():
                raise Diagnostic(token, "expected an interpolation name")
            col = token.column + len(token.text) - len(suffix) - 1
            value = ast.Name(replace(token, kind="name", text=name, column=col))
            text = ast.Call(replace(token, kind="name", text="stringify"), [value])
            literal = ast.Literal(token, string_value(replace(token, text='"'+before+'"')))
            expr = ast.Binary(op, ast.Binary(op, expr, literal), text)
        return ast.Binary(op, expr, ast.Literal(token, string_value(replace(token, text='"'+raw+'"'))))

    def prefix(self) -> ast.Expr:
        token = self.token
        if self.accept("await"):
            return ast.Call(replace(token, text="wait"), [], receiver=self.prefix())
        if self.accept("-") or self.accept("!") or self.accept("~"):
            return ast.Unary(token, self.prefix())
        expr: ast.Expr
        if self.accept("["):
            items = [self.expression()]
            while self.accept(","):
                items.append(self.expression())
            self.expect("]")
            expr = ast.TupleExpr(token, items, vector=True)
        elif self.accept("fn"):
            self.expect("(")
            params = self.parameters(")")
            result = "void"
            if self.accept("->") and not self.accept("void"):
                result = self.value_type()
            expr = ast.Lambda(token, params, result, self.block())
        elif self.accept("("):
            expr = self.expression()
            if self.accept(","):
                items = [expr, self.expression()]
                while self.accept(","):
                    items.append(self.expression())
                expr = ast.TupleExpr(token, items)
            self.expect(")")
        elif self.accept("character"):
            expr = ast.Literal(token, b"'" if token.text == "'\\''" else string_value(token))
        elif self.accept("name"):
            if token.text == "f" and self.token.kind == "string":
                return self.interpolate(self.take())
            if self.accept(":"):
                self.expect(":")
                token = replace(token, text=self.application(token.text))
            if token.text in self.constants:
                expr = ast.Literal(token, self.constants[token.text])
            elif self.accept("("):
                args = []
                if self.token.kind != ")":
                    while True:
                        args.append(self.expression())
                        if not self.accept(","):
                            break
                self.expect(")")
                expr = ast.Call(token, args)
            else:
                expr = ast.Name(token)
        elif self.accept("true") or self.accept("false"):
            expr = ast.Literal(token, token.kind == "true")
        elif self.accept("vec") or self.accept("map"):
            self.expect("[")
            element = self.value_type()
            self.expect("]")
            self.expect("(")
            self.expect(")")
            expr = ast.Call(token, [], element)
        elif self.accept("decimal"):
            value = float(token.text)
            if not math.isfinite(value):
                raise Diagnostic(token, "float literal out of range")
            expr = ast.Literal(token, value)
        elif self.accept("number"):
            digits = token.text.lstrip("0") or "0"
            if token.text[:2].lower() in ("0x", "0o", "0b"):
                value = int(token.text, 0)
                if value > 2**63:
                    raise Diagnostic(token, "integer literal out of range")
                digits = str(value)
            if len(digits) > 19:
                raise Diagnostic(token, "integer literal out of range")
            expr = ast.Literal(token, int(digits))
        elif self.accept("string"):
            expr = ast.Literal(token, string_value(token))
        else:
            raise Diagnostic(token, "expected an expression")
        while self.token.kind in ("[", ".", "?", "("):
            if self.token.kind == "(":
                op = self.take()
                args = []
                if self.token.kind != ")":
                    args.append(self.expression())
                    while self.accept(","):
                        args.append(self.expression())
                self.expect(")")
                expr = ast.Call(op, args, callee=expr)
                continue
            if self.token.kind == "?":
                expr = ast.Try(self.take(), expr)
                continue
            if self.accept("."):
                field = self.expect("name")
                if self.accept("("):
                    args = []
                    if self.token.kind != ")":
                        args.append(self.expression())
                        while self.accept(","):
                            args.append(self.expression())
                    self.expect(")")
                    expr = ast.Call(field, args, receiver=expr)
                else:
                    expr = ast.Member(field, expr)
                continue
            bracket = self.take()
            first = self.expression()
            if self.accept(".."):
                expr = ast.Call(replace(bracket, text="slice"), [expr, first, self.expression()])
            else:
                expr = ast.Index(bracket, expr, first)
            self.expect("]")
        return expr
