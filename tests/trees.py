"""Normalize the Python tree independently of the bootstrap parser."""

from naxos import ast
from naxos.parser import Parser


def row(tag, text="", *kids):
    return f"{tag}\t{len(kids)}\t{text}\n" + "".join(kids)


def params(items):
    return row("params", "", *(row("param", name.text, row("type", typ)) for name, typ in items))


def block(items):
    return row("block", "", *map(normalize, items))


def normalize(n):
    t = n.token.text
    if isinstance(n, ast.Function):
        generics = row("generics", "", *(row("type", item.text) for item in n.generics))
        kids = [generics, params(n.params), row("type", n.result)]
        if not n.external:
            kids.append(block(n.body))
        return row("extern" if n.external else "fn", t, *kids)
    if isinstance(n, ast.Import):
        return row("import", t)
    if isinstance(n, ast.Record):
        return row("struct", t, params(n.fields))
    if isinstance(n, ast.Enum):
        return row("enum", t, *(row("variant", item.text) for item in n.variants))
    if isinstance(n, ast.Let):
        return row("mut" if n.mutable else "let", t, row("type", n.annotation or ""), normalize(n.value))
    if isinstance(n, ast.Return):
        return row("return") if n.value is None else row("return", "", normalize(n.value))
    if isinstance(n, ast.If):
        return row("if", "", normalize(n.condition), block(n.then_body), block(n.else_body))
    if isinstance(n, ast.For):
        bounds = [normalize(n.source)]
        if n.stop:
            bounds.append(normalize(n.stop))
        return row("for", n.name.text, *bounds, block(n.body))
    if isinstance(n, ast.While):
        return row("while", "", normalize(n.condition), block(n.body))
    if isinstance(n, ast.LoopControl):
        return row(t)
    if isinstance(n, ast.ExprStmt):
        return row("expr", "", normalize(n.expr))
    if isinstance(n, ast.Assign):
        return row("assign", n.op.kind, normalize(n.target), normalize(n.value))
    if isinstance(n, (ast.Literal, ast.Name)):
        return row(n.token.kind, t)
    if isinstance(n, ast.Index):
        return row("index", "", normalize(n.base), normalize(n.index))
    if isinstance(n, ast.Member):
        return row("member", t, normalize(n.base))
    if isinstance(n, ast.Call):
        return row(t, n.element) if n.element else row("call", t, *map(normalize, n.args))
    if isinstance(n, ast.Unary):
        return row("unary", t, normalize(n.operand))
    if isinstance(n, ast.Binary):
        return row("binary", t, normalize(n.left), normalize(n.right))
    raise AssertionError(n)


def tree(source):
    return row("program", "", *map(normalize, Parser(source).parse())).encode()
