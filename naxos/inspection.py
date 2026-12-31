"""Lexical bindings shared by the linter and editor requests."""

from dataclasses import fields
from pathlib import Path
import sys

from . import ast
from .lexer import Diagnostic, lex
from .project import Project


def bindings(source, path):
    project = Project(path)
    public = any(t.kind=="pub" for t in lex(source, path))
    project.load(source, path, imports=path != "<unsaved>", isolated=public)
    references, locals_, writes = {}, set(), set()
    issues = []

    def declare(t, scope):
        if t.text == "_":
            return
        if t.text in scope:
            issues.append((t, f"binding shadows '{t.text}'"))
        scope[t.text] = t
        references[t] = []
        locals_.add(t)

    def use(t, scope, write=False):
        name = scope.get(t.text)
        if name:
            references[name].append(t)
            if write:
                writes.add(name)

    def visit(node, scope):
        if isinstance(node, list):
            inner = scope.copy()
            for item in node:
                visit(item, inner)
        elif isinstance(node, (ast.Function, ast.Lambda)):
            local = scope.copy()
            for t, _ in node.params:
                declare(t, local)
            visit(node.body, local)
        elif isinstance(node, ast.Let):
            visit(node.value, scope)
            declare(node.token, scope)
            if node.mutable:
                mutable.add(node.token)
        elif isinstance(node, ast.Unpack):
            visit(node.value, scope)
            for t in node.names:
                if node.declare:
                    declare(t, scope)
                else:
                    use(t, scope, True)
        elif isinstance(node, ast.Assign) and isinstance(node.target, ast.Name):
            use(node.target.token, scope, True)
            visit(node.value, scope)
        elif isinstance(node, ast.Arm):
            local = scope.copy()
            for t in node.names:
                declare(t, local)
            visit(node.guard, local)
            visit(node.body, local)
        elif isinstance(node, ast.For):
            visit(node.source, scope)
            visit(node.stop, scope)
            local = scope.copy()
            declare(node.name, local)
            if node.index:
                declare(node.index, local)
            visit(node.body, local)
        elif isinstance(node, ast.Node):
            if isinstance(node, ast.Name) or (isinstance(node, ast.Call)
                    and not node.receiver and not node.callee and not node.element):
                use(node.token, scope)
            for f in fields(node):
                visit(getattr(node, f.name), scope)

    mutable = set()
    functions = [fn for fn in project.functions if fn.token.path == path and not fn.external]
    globals_ = {fn.token.text:fn.token for fn in functions if "." not in fn.token.text}
    references.update({t:[] for t in globals_.values()})
    for fn in functions:
        visit(fn, globals_)
    for t in locals_:
        if not references[t] and not t.text.startswith("_") and t.text != "self":
            issues.append((t, f"unused binding '{t.text}'"))
        elif t in mutable and t not in writes:
            issues.append((t, f"unnecessary mut on '{t.text}'"))
    return references, sorted(issues, key=lambda pair:(pair[0].line,pair[0].column))


def documentation(path, source):
    """Extract original signatures, public declarations and preceding /// comments."""
    tokens = lex(source, str(path))
    lines = source.split("\n")
    result = ["# " + path.name, ""]
    public = any(t.kind=="pub" for t in tokens)
    depth = 0
    for i, token in enumerate(tokens[:-1]):
        depth += (token.kind=="{") - (token.kind=="}")
        if depth or token.kind not in ("struct","trait","enum","fn","type","const"):
            continue
        if tokens[i+1].kind!="name" or (public and (not i or tokens[i-1].kind!="pub")):
            continue
        start = tokens[i-1] if i and tokens[i-1].kind=="pub" else token
        j = i+1
        while j<len(tokens) and tokens[j].kind not in ("{",";","eof"):
            j+=1
        if j==len(tokens) or tokens[j].kind=="eof":
            raise ValueError("incomplete declaration")
        if token.kind in ("struct","trait","enum"):
            while tokens[j].kind!="}":
                j+=1
                if j>=len(tokens):
                    raise ValueError("unterminated type")
            j+=1
        end = tokens[j]
        segment = lines[start.line-1:end.line]
        segment[-1] = segment[-1][:end.column-1]
        segment[0] = segment[0][start.column-1:]
        doc = []
        for line in reversed(lines[:start.line-1]):
            if not line.strip().startswith("///"):
                break
            doc.append(line.strip()[3:].strip())
        result += ["## "+tokens[i+1].text, "", "~~~naxos", "\n".join(segment).strip(), "~~~", ""]
        if doc:
            result += [*reversed(doc), ""]
    return "\n".join(result)


def inspect_files(args):
    path = args.source
    files = sorted(path.rglob("*.nax")) if path.is_dir() else [path]
    failed, docs = False, []
    for file in files:
        source = file.read_text("utf-8-sig")
        try:
            if args.command == "doc":
                docs.append(documentation(file, source))
            else:
                for t, msg in bindings(source, str(file))[1]:
                    print(f"{file}:{t.line}:{t.column}: warning: {msg}")
                    failed = True
        except Diagnostic as exc:
            print(f"{exc.token.path}:{exc.token.line}: {exc.message}",
                  file=sys.stderr)
            failed = True
    if docs:
        content = "\n".join(docs)
        if args.output:
            if args.output.suffix.lower() != ".md" or args.output.resolve() in {f.resolve() for f in files}:
                raise ValueError("expected a separate Markdown output")
            args.output.write_text(content, "utf-8")
        else:
            print(content)
    return int(failed)
