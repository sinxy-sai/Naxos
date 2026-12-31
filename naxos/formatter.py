"""Whitespace formatter. Preserve token spelling and nested comments."""

from pathlib import Path
from tempfile import NamedTemporaryFile
import os

from .lexer import Diagnostic, lex


def format_source(source):
    tokens = lex(source)
    lines = []
    indent = offset = 0
    current = previous = ""
    starts = [0]
    for line in source.split("\n"):
        starts.append(starts[-1] + len(line) + 1)

    def flush():
        nonlocal current
        if current:
            lines.append("    " * indent + current.rstrip())
            current = ""

    angles = 0
    for i, t in enumerate(tokens):
        pos = starts[t.line - 1] + t.column - 1
        gap = source[offset:pos]
        offset = pos + len(t.text)
        k = t.kind
        if gap.strip():
            flush()
            # Whitespace inside a block comment belongs to the comment.
            lines.append("    " * indent + gap.strip())
        if k == "eof":
            break
        nxt = tokens[i+1].kind
        if k == "}":
            flush()
            indent -= 1
            if indent < 0:
                raise Diagnostic(t, "unmatched closing brace")
            current = "}"
            if nxt not in ("else", ";", ")", ",", "]", ".", "?"):
                flush()
        elif k == "{":
            current = (current + " {").lstrip()
            flush()
            indent += 1
        else:
            tight = k in (")", "]", ",", ";", ".", "?", ":") or previous in (
                "(", "[", ".", "::", "generic", "unary")
            if k in ("(", "[") and previous in ("name", "fn", "vec", "map", ")", "]", "close"):
                tight = True
            if k == "<" and (previous == "::" or (
                    previous == "name" and (tokens[i-1].text[:1].isupper() or
                                            (i >= 2 and tokens[i-2].kind == "fn")))):
                angles += 1
                tight = True
                k = "generic"
            elif k == ">" and angles:
                angles -= 1
                tight = True
                k = "close"
            if k == "!" or (k == "-" and previous not in (
                    "name", "decimal", "number", "true", "false", "string", ")", "]", "?")):
                k = "unary"
            if k == ":" and previous == ":":
                k = "::"
            if current and not tight:
                current += " "
            current += t.text
            if k == ";":
                flush()
        previous = k
    flush()
    if indent:
        raise Diagnostic(tokens[-1], "unclosed block")
    result = "\n".join(lines) + "\n"
    if [(t.kind, t.text) for t in lex(result)] != [(t.kind, t.text) for t in tokens]:
        raise ValueError("formatting would change tokens")
    return result


def format_files(path: Path, check=False):
    paths = sorted(path.rglob("*.nax")) if path.is_dir() else [path]
    changed = False
    for file in paths:
        if file.suffix != ".nax" or file.is_symlink():
            raise ValueError(f"expected a regular .nax file: {file}")
        source = file.read_text("utf-8-sig")
        try:
            result = format_source(source)
        except Diagnostic as exc:
            raise ValueError(exc.render(str(file), source)) from exc
        if result == source:
            continue
        print(file)
        changed = True
        if not check:
            with NamedTemporaryFile(dir=file.parent, delete=False) as tmp:
                tmp.write(result.encode())
            temp = Path(tmp.name)
            temp.chmod(file.stat().st_mode & 0o777)
            os.replace(temp, file)
    return int(check and changed)
