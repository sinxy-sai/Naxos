"""An incremental VM session. Do not replay previously evaluated statements."""

import sys

from .compiler import compile_source
from .lexer import Diagnostic, lex
from .vm import execute


class Session:
    def __init__(self):
        self.definitions = ""
        self.body = ""
        self.state = {}
        self.prefix = []

    def submit(self, text, stdin, stdout, stderr):
        definitions = self.definitions
        body = self.body
        tokens = lex(text)
        if len(tokens) == 1:
            return
        if tokens[0].kind in ("fn", "struct", "enum", "impl", "trait", "type", "const"):
            definitions += text + "\n"
        else:
            if tokens[0].kind == "let" and tokens[-2].kind != ";":
                text += "\n;"
            elif tokens[-2].kind not in (";", "}"):
                # Bare expressions are evaluated once and displayed by the VM.
                text = "print(" + text + "\n);"
            body += text + "\n"
        source = definitions + "fn main(){\n" + body + "}\n"
        try:
            program = compile_source(source, "<repl>")
        except Diagnostic as exc:
            raise ValueError(exc.render("<repl>", source)) from exc
        main = program.functions["main"]
        if any(i.op == "ret" for i in main.code[:-1]) or main.code[-1].token.text != "main":
            raise ValueError("return is not allowed at the REPL top level")
        prefix = [str(i) for i in main.code[:-1]]
        if prefix[:len(self.prefix)] != self.prefix:
            raise ValueError("definition changes previous bindings")
        if not execute(program, stdin, stdout, stderr, session=self.state):
            self.prefix = prefix
            self.definitions, self.body = definitions, body


def repl():
    session = Session()
    source = ""
    while True:
        try:
            line = input(("... " if source else "nax> ") if sys.stdin.isatty() else "")
        except EOFError:
            return 0
        except KeyboardInterrupt:
            print()
            source = ""
            continue
        if not source and line.strip() in (":quit", ":q"):
            return 0
        if not source and line.strip() == ":reset":
            session = Session()
            continue
        source += line + "\n"
        try:
            tokens = lex(source)
            if sum(t.kind in ("(", "{", "[") for t in tokens) > sum(t.kind in (")", "}", "]") for t in tokens):
                continue
            session.submit(source, sys.stdin.buffer, sys.stdout.buffer, sys.stderr.buffer)
        except (Diagnostic, ValueError, RecursionError) as exc:
            print(exc, file=sys.stderr)
        source = ""
