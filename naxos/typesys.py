"""Nominal types and demand-driven specialization of generic functions."""

from dataclasses import replace

from . import ast
from .lexer import Diagnostic, Token


def element(typ: str) -> str | None:
    if typ.startswith(("vec[", "map[")):
        return typ[4:-1]
    return None


def substitute(typ: str, bindings: dict[str, str]) -> str:
    if inner := element(typ):
        return typ[:4] + substitute(inner, bindings) + "]"
    return bindings.get(typ, typ)


class Types:
    def __init__(self):
        self.records: dict[str, list[tuple[Token, str]]] = {}
        self.enums: dict[str, list[str]] = {}
        self.functions: dict[str, ast.Function] = {}
        self.pending: list[tuple[str, ast.Function, dict[str, str]]] = []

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

    def validate(self, t: Token, typ: str, generics=()) -> str:
        base = typ
        while inner := element(base):
            base = inner
        if (base not in ("int", "bool", "str", "float", "[int]") and base not in generics
                and base not in self.records and base not in self.enums):
            raise Diagnostic(t, f"expected a type, found '{base}'")
        return typ

    def declare(self, fn: ast.Function):
        name = fn.token.text
        params = set()
        for param in fn.generics:
            if param.text in params:
                raise Diagnostic(param, f"duplicate generic parameter '{param.text}'")
            if param.text in self.records or param.text in self.enums or name == "main":
                raise Diagnostic(param, "invalid generic parameter")
            params.add(param.text)
        for t, typ in fn.params:
            self.validate(t, typ, params)
        if fn.result != "void":
            self.validate(fn.token, fn.result, params)
        if fn.external:
            if (not name.startswith("ffi_") or params or fn.result not in ("int", "float", "bool", "void")
                    or any(typ not in ("int", "float", "bool", "str") for _, typ in fn.params)):
                raise Diagnostic(fn.token, "extern requires an ffi_ name and supported C ABI")
            if len({t.text for t, _ in fn.params}) != len(fn.params):
                raise Diagnostic(fn.token, "duplicate external parameter")
        self.functions[name] = fn
        if not params and not fn.external:
            self.pending.append((name, fn, {}))

    def specialize(self, t: Token, fn: ast.Function, args: list[str]) -> tuple[str, ast.Function]:
        names = [token.text for token in fn.generics]
        bindings = {}
        # Peel matching container layers. Repeated uses are checked against
        # the concrete signature by the same argument checks as normal calls.
        for (_, pattern), actual in zip(fn.params, args):
            while element(pattern) and pattern[:4] == actual[:4]:
                pattern, actual = element(pattern), element(actual)
            if pattern in names:
                bindings.setdefault(pattern, actual)
        for name in names:
            if name not in bindings:
                raise Diagnostic(t, f"cannot infer '{name}'")
            if bindings[name].count("[") > 32:
                raise Diagnostic(t, "generic specialization exceeds nesting limit")
        key = f"{t.text}<{','.join(bindings[name] for name in names)}>"
        if key not in self.functions:
            params = [(token, substitute(typ, bindings)) for token, typ in fn.params]
            instance = replace(fn, params=params, result=substitute(fn.result, bindings))
            self.functions[key] = instance
            self.pending.append((key, instance, bindings))
        return key, self.functions[key]
