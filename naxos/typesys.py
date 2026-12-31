"""Nominal types and demand-driven specialization of generic functions."""

from dataclasses import replace

from . import ast
from .lexer import Diagnostic, Token


INTEGERS = ("int", "i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64")
REALS = ("float", "f32", "f64")
NUMBERS = INTEGERS + REALS


def element(typ: str) -> str | None:
    if typ.startswith(("vec[", "map[")):
        return typ[4:-1]
    return None


def parts(typ: str) -> tuple[str, list[str]]:
    """Split only outer arguments, keeping nested nominal and container types intact."""
    pos = typ.find("[")
    if pos <= 0:
        return typ, []
    args = []
    start, depth = pos + 1, 0
    for i in range(start, len(typ) - 1):
        if typ[i] == "," and not depth:
            args.append(typ[start:i])
            start = i + 1
        depth += (typ[i] == "[") - (typ[i] == "]")
    return typ[:pos], [*args, typ[start:-1]]


def substitute(typ: str, bindings: dict[str, str]) -> str:
    name, args = parts(typ)
    if not args:
        return bindings.get(name, name)
    return name + "[" + ",".join(substitute(a, bindings) for a in args) + "]"


def infer(pattern, actual, names, bindings):
    if pattern in names:
        bindings.setdefault(pattern, actual)
        return
    name, args = parts(pattern)
    other, values = parts(actual)
    if name == other:
        for p, a in zip(args, values):
            infer(p, a, names, bindings)


class Types:
    def __init__(self):
        self.captures = {}
        self.traits = {}
        self.params = {}
        self.payloads = {}
        self.records: dict[str, list[tuple[Token, str]]] = {}
        self.enums: dict[str, list[str]] = {}
        self.functions: dict[str, ast.Function] = {}
        self.pending: list[tuple[str, ast.Function, dict[str, str]]] = []

    def define(self, item: ast.Record | ast.Enum):
        name = item.token.text
        if name in self.records or name in self.enums:
            raise Diagnostic(item.token, f"type '{name}' already defined")
        params = [p.text for p in item.generics]
        if len(set(params)) != len(params) or name in params:
            raise Diagnostic(item.token, "invalid generic parameters")
        self.params[name] = params
        members = item.variants if isinstance(item, ast.Enum) else [t for t, _ in item.fields]
        names = []
        for token in members:
            if token.text in names:
                raise Diagnostic(token, f"duplicate member '{token.text}'")
            names.append(token.text)
        if isinstance(item, ast.Enum):
            self.enums[name] = names
            self.payloads[name] = item.payloads
        else:
            self.records[name] = item.fields

    def validate(self, t: Token, typ: str, generics=()) -> str:
        name, args = parts(typ)
        if name == "$tuple":
            for arg in args:
                self.validate(t, arg, generics)
            return typ
        if name == "fn":
            for i, arg in enumerate(args):
                if i or arg != "void":
                    self.validate(t, arg, generics)
            return typ
        if name in ("vec", "map"):
            arity = 1
        elif name in (*NUMBERS, "bool", "char", "str", "[int]") or name in generics:
            arity = 0
        elif name in self.params:
            arity = len(self.params[name])
        else:
            raise Diagnostic(t, f"expected a type, found '{name}'")
        if len(args) != arity:
            raise Diagnostic(t, f"'{name}' expects {arity} type arguments")
        for a in args:
            self.validate(t, a, generics)
        if name in self.enums and not generics:
            self.enums[typ] = self.enums[name]
        return typ

    def boxed(self, typ):
        return any(self.payloads.get(parts(typ)[0], ()))

    def payload(self, typ, index):
        name, args = parts(typ)
        bindings = dict(zip(self.params[name], args))
        return [substitute(field, bindings) for field in self.payloads[name][index]]

    def fields(self, typ):
        name, args = parts(typ)
        bindings = dict(zip(self.params.get(name, []), args))
        return [(t, substitute(field, bindings)) for t, field in self.records.get(name, [])]

    def construct(self, t, typ, args):
        name, explicit = parts(typ)
        params = self.params[name]
        if params and not explicit:
            bindings = {}
            for (_, field), actual in zip(self.records[name], args):
                infer(field, actual, params, bindings)
            if len(bindings) != len(params):
                raise Diagnostic(t, "cannot infer record type arguments")
            typ = name + "[" + ",".join(bindings[p] for p in params) + "]"
        return self.validate(t, typ)

    def interface(self, trait):
        name = trait.token.text
        if name in self.traits or name in self.params:
            raise Diagnostic(trait.token, "duplicate trait")
        members = set()
        for method in trait.methods:
            if method.token.text in members:
                raise Diagnostic(method.token, "duplicate trait method")
            members.add(method.token.text)
            for token, typ in method.params:
                self.validate(token, typ, {"Self"})
            if method.result != "void":
                self.validate(method.token, method.result, {"Self"})
        self.traits[name] = trait

    def require_trait(self, t, typ, interface):
        for method in self.traits[interface].methods:
            name = parts(typ)[0] + "." + method.token.text
            impl = self.functions.get(name)
            if impl and impl.generics:
                _, impl = self.specialize(replace(t, text=name), impl, [typ])
            bindings = {"Self": typ}
            signature = [substitute(p, bindings) for _, p in method.params]
            if (not impl or [p for _, p in impl.params] != signature
                    or impl.result != substitute(method.result, bindings)):
                raise Diagnostic(t, f"{typ} does not satisfy {interface}, expected {name}")

    def declare(self, fn: ast.Function):
        name = fn.token.text
        if "." in name and name.split(".")[0] not in self.records:
            raise Diagnostic(fn.token, "expected a struct receiver")
        for _, trait in fn.bounds:
            if trait.text not in self.traits:
                raise Diagnostic(trait, "unknown trait")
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
        for (_, pattern), actual in zip(fn.params, args):
            infer(pattern, actual, names, bindings)
        for name in names:
            if name not in bindings:
                raise Diagnostic(t, f"cannot infer '{name}'")
            if bindings[name].count("[") > 32:
                raise Diagnostic(t, "generic specialization exceeds nesting limit")
        for param, bound in fn.bounds:
            self.require_trait(t, bindings[param.text], bound.text)
        key = f"{t.text}<{','.join(bindings[name] for name in names)}>"
        if key not in self.functions:
            params = [(token, substitute(typ, bindings)) for token, typ in fn.params]
            instance = replace(fn, params=params, result=substitute(fn.result, bindings))
            if instance.result != "void":
                self.validate(t, instance.result)
            self.functions[key] = instance
            self.pending.append((key, instance, bindings))
        return key, self.functions[key]
