"""Load a source graph once, keeping locations for all diagnostics."""

from dataclasses import replace
from pathlib import Path

from . import ast
from .lexer import Diagnostic, Token, string_value
from .packages import resolve, source_text
from .parser import Parser


class Project:
    def __init__(self, path: str, *, recover=False):
        self.path = path
        self.sources: dict[str, str] = {}
        self.imports: dict[str, dict[str, Path]] = {}
        self.errors: list[Diagnostic] = []
        self.recover = recover
        self.active: set[Path] = set()
        self.loaded: set[Path] = set()
        self.namespaces = {}
        self.traits: list[ast.Trait] = []
        self.types: list[ast.Record | ast.Enum] = []
        self.functions: list[ast.Function] = []

    def report(self, exc: Diagnostic):
        if not self.recover:
            raise exc
        self.errors.append(exc)

    def qualify(self, parser, path, imports, isolated):
        """Resolve namespace imports before parsing, keeping source coordinates."""
        tokens = parser.tokens
        names, exports, aliases = {}, {}, {}
        prefix = f"$m{len(self.sources)}$"
        depth = 0
        for i, t in enumerate(tokens[:-1]):
            depth += (t.kind == "{") - (t.kind == "}")
            if depth or t.kind not in ("fn", "struct", "enum", "trait") or tokens[i+1].kind != "name":
                continue
            name = tokens[i+1].text
            public = i > 0 and tokens[i-1].kind == "pub"
            if i >= 2 and tokens[i-1].kind == "async":
                public = tokens[i-2].kind == "pub"
            if i and tokens[i-1].kind == "extern":
                continue  # C symbols retain their ABI names in isolated modules.
            if isolated and name != "main":
                names[name] = prefix + name
                if public:
                    exports[name] = names[name]
            elif public:
                raise Diagnostic(t, "pub requires an aliased import")
        if isolated:
            self.namespaces[Path(path).resolve()] = exports
        out = []
        i = 0
        while i < len(tokens):
            t = tokens[i]
            if t.kind == "import" and i+2 < len(tokens) and tokens[i+2].kind == "as":
                if not imports or [x.kind for x in tokens[i+1:i+5]] != ["string", "as", "name", ";"]:
                    raise Diagnostic(t, "invalid namespace import")
                alias = tokens[i+3].text
                if alias in aliases:
                    raise Diagnostic(t, "duplicate module alias")
                raw = string_value(tokens[i+1]).decode()
                try:
                    child = resolve(Path(path).resolve().parent, raw)
                    self.imports.setdefault(path, {})[raw] = child
                    if child in self.active:
                        raise ValueError("cyclic import")
                    if child not in self.loaded:
                        self.load(source_text(child), str(child), imports=True, isolated=True)
                    if child not in self.namespaces:
                        raise ValueError("mixed flat and aliased imports")
                    aliases[alias] = self.namespaces[child]
                except (ValueError, RuntimeError, OSError) as exc:
                    raise Diagnostic(t, f"cannot import '{raw}': {exc}") from exc
                i += 5
                continue
            if t.kind == "pub":
                if not isolated or tokens[i+1].kind not in ("async", "fn", "struct", "enum", "trait"):
                    raise Diagnostic(t, "invalid visibility modifier")
                i += 1
                continue
            if t.kind == "name" and [x.kind for x in tokens[i+1:i+4]] == [":", ":", "name"]:
                symbol = tokens[i+3].text
                target = aliases.get(t.text, {}).get(symbol)
                if not target:
                    raise Diagnostic(t, f"unknown or private symbol '{t.text}::{symbol}'")
                t = replace(t, text=target)
                i += 3
            elif t.kind == "name" and t.text in names and (not i or tokens[i-1].kind != "."):
                if tokens[i+1].kind != ":" or tokens[i+2].kind == ":":
                    t = replace(t, text=names[t.text])
            out.append(t)
            i += 1
        parser.tokens = out

    def load(self, source: str, path: str, *, imports: bool, isolated=False):
        self.sources[path] = source
        if imports:
            file = Path(path).resolve()
            self.active.add(file)
        try:
            parser = Parser(source, path)
            self.qualify(parser, path, imports, isolated)
            items = parser.parse(self.errors if self.recover else None)
        except Diagnostic as exc:
            self.report(exc)
            items = []
        for item in items:
            if isinstance(item, ast.Import):
                if not imports:
                    self.report(Diagnostic(item.token, "imports require a source file"))
                    continue
                try:
                    child = resolve(file.parent, item.path)
                    self.imports.setdefault(path, {})[item.path] = child
                    if child in self.active:
                        raise ValueError("cyclic import")
                    if child in self.namespaces:
                        raise ValueError("mixed flat and aliased imports")
                    if child not in self.loaded:
                        self.load(source_text(child), str(child), imports=True)
                except (OSError, ValueError, RuntimeError) as exc:
                    self.report(Diagnostic(item.token, f"cannot import '{item.path}': {exc}"))
            elif isinstance(item, ast.Trait):
                self.traits.append(item)
            elif isinstance(item, (ast.Record, ast.Enum)):
                self.types.append(item)
            elif item.token.text == "main" and path != self.path:
                self.report(Diagnostic(item.token, "main must be defined in the entry file"))
            else:
                self.functions.append(item)
        if imports:
            self.active.remove(file)
            self.loaded.add(file)

    def location(self) -> Token:
        if self.functions:
            return self.functions[0].token
        return Token("eof", "", 1, 1, self.path)
