"""Recursive-descent statements and precedence-climbing expressions."""

from . import ast
from .lexer import Diagnostic, Token, lex, string_value

PRECEDENCE = {
    "||": 1, "&&": 2, "==": 3, "!=": 3,
    "<": 4, ">": 4, "<=": 4, ">=": 4,
    "+": 5, "-": 5, "*": 6, "/": 6, "%": 6,
}


class Parser:
    def __init__(self, source: str):
        self.tokens = lex(source)
        self.pos = 0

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
        if self.token.kind != kind:
            actual = repr(self.token.text) if self.token.text else "end of file"
            expected = "an identifier" if kind == "name" else repr(kind)
            raise Diagnostic(self.token, f"expected {expected}, found {actual}")
        return self.take()

    def parse(self) -> list[ast.Function]:
        functions = []
        while self.token.kind != "eof":
            self.expect("fn")
            name = self.expect("name")
            self.expect("(")
            params = []
            if self.token.kind != ")":
                while True:
                    param = self.expect("name")
                    self.expect(":")
                    params.append((param, self.value_type()))
                    if not self.accept(","):
                        break
            self.expect(")")
            result = "void"
            if self.accept("->") and not self.accept("void"):
                result = self.value_type()
            functions.append(ast.Function(name, params, result, self.block()))
        if not functions:
            raise Diagnostic(self.token, "missing entry function 'main'")
        return functions

    def value_type(self) -> str:
        if self.token.kind in ("int", "bool", "str"):
            return self.take().kind
        if self.accept("["):
            self.expect("int")
            self.expect("]")
            return "[int]"
        raise Diagnostic(self.token, "expected a type (int, bool, str or [int])")

    def block(self) -> list[ast.Stmt]:
        self.expect("{")
        body = []
        while self.token.kind not in ("}", "eof"):
            body.append(self.statement())
        self.expect("}")
        return body

    def statement(self) -> ast.Stmt:
        token = self.token
        if self.accept("if"):
            condition = self.expression()
            body = self.block()
            other = []
            if self.accept("else"):
                other = [self.statement()] if self.token.kind == "if" else self.block()
            return ast.If(token, condition, body, other)
        if self.accept("while"):
            return ast.While(token, self.expression(), self.block())
        stmt: ast.Stmt
        if self.accept("let"):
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
            if self.accept("="):
                if not isinstance(expr, (ast.Name, ast.Index)):
                    raise Diagnostic(token, "invalid assignment target")
                stmt = ast.Assign(token, expr, self.expression())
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

    def prefix(self) -> ast.Expr:
        token = self.token
        if self.accept("-") or self.accept("!"):
            return ast.Unary(token, self.prefix())
        expr: ast.Expr
        if self.accept("("):
            expr = self.expression()
            self.expect(")")
        elif self.accept("name"):
            if self.accept("("):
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
        elif self.accept("number"):
            digits = token.text.lstrip("0") or "0"
            if len(digits) > 19:
                raise Diagnostic(token, "integer literal out of range")
            expr = ast.Literal(token, int(digits))
        elif self.accept("string"):
            expr = ast.Literal(token, string_value(token))
        else:
            raise Diagnostic(token, "expected an expression")
        while self.token.kind == "[":
            bracket = self.take()
            expr = ast.Index(bracket, expr, self.expression())
            self.expect("]")
        return expr
