"""Nominal types and demand-driven specialization of generic functions."""

from dataclasses import replace

from . import ast
from .lexer import Diagnostic, Token


def element(typ: str) -> str | None:
    if typ.startswith(("vec[", "map[")):
        return typ[4:-1]
    return None


def substitute(typ: str, param: str, actual: str) -> str:
    if inner := element(typ):
        return typ[:4] + substitute(inner, param, actual) + "]"
    return actual if typ == param else typ


class Types:
    def __init__(self):
        self.records: dict[str, list[tuple[Token, str]]] = {}
        self.enums: dict[str, list[str]] = {}
        self.functions: dict[str, ast.Function] = {}
        self.pending: list[tuple[str, ast.Function, str]] = []

    def define(self, item: ast.Record | ast.Enum):
        name = item.token.text
        if name in self.records or name in self.enums:
            raise Diagnostic(item.token, f"type '{name}' already defined")
        members = item.variants if isinstance(item, ast.Enum) else [t for t, _ in item.fields]
        names = []
        for token in members:
            if token.text in names:
                raise Diagnostic(token, f"duplicate member '{token.text}'")
            names.append(token.text)
        if isinstance(item, ast.Enum):
            self.enums[name] = names
        else:
            self.records[name] = item.fields

    def validate(self, t: Token, typ: str, generic="") -> str:
        base = typ
        while inner := element(base):
            base = inner
        if (base not in ("int", "bool", "str", "float", "[int]", generic)
                and base not in self.records and base not in self.enums):
            raise Diagnostic(t, f"expected a type, found '{base}'")
        return typ

    def declare(self, fn: ast.Function):
        name = fn.token.text
        param = fn.generic.text if fn.generic else ""
        if param and (param in self.records or param in self.enums or name == "main"):
            raise Diagnostic(fn.generic, "invalid generic parameter")
        for t, typ in fn.params:
            self.validate(t, typ, param)
        if fn.result != "void":
            self.validate(fn.token, fn.result, param)
        if fn.external:
            if (not name.startswith("ffi_") or param or fn.result not in ("int", "float", "void")
                    or any(typ not in ("int", "float") for _, typ in fn.params)):
                raise Diagnostic(fn.token, "extern requires an ffi_ name and numeric C ABI")
            if len({t.text for t, _ in fn.params}) != len(fn.params):
                raise Diagnostic(fn.token, "duplicate external parameter")
        self.functions[name] = fn
        if not param and not fn.external:
            self.pending.append((name, fn, ""))

    def specialize(self, t: Token, fn: ast.Function, args: list[str]) -> tuple[str, ast.Function]:
        param = fn.generic.text
        for (_, pattern), actual in zip(fn.params, args):
            while element(pattern) and pattern[:4] == actual[:4]:
                pattern, actual = element(pattern), element(actual)
            if pattern != param:
                continue
            key = f"{t.text}<{actual}>"
            if key not in self.functions:
                if actual.count("[") > 32:
                    raise Diagnostic(t, "generic specialization exceeds nesting limit")
                params = [(token, substitute(typ, param, actual)) for token, typ in fn.params]
                instance = replace(fn, params=params, result=substitute(fn.result, param, actual))
                self.functions[key] = instance
                self.pending.append((key, instance, actual))
            return key, self.functions[key]
        raise Diagnostic(t, f"cannot infer '{param}'")
