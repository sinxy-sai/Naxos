"""Load a source graph once, keeping locations for all diagnostics."""

from pathlib import Path

from . import ast
from .lexer import Diagnostic, Token
from .packages import resolve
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
        self.traits: list[ast.Trait] = []
        self.types: list[ast.Record | ast.Enum] = []
        self.functions: list[ast.Function] = []

    def report(self, exc: Diagnostic):
        if not self.recover:
            raise exc
        self.errors.append(exc)

    def load(self, source: str, path: str, *, imports: bool):
        self.sources[path] = source
        if imports:
            file = Path(path).resolve()
            self.active.add(file)
        try:
            items = Parser(source, path).parse(self.errors if self.recover else None)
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
                    if child not in self.loaded:
                        self.load(child.read_text("utf-8-sig"), str(child), imports=True)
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
