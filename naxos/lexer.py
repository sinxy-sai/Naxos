"""Tokenization and source locations. Positions are 1-based Unicode columns."""

from dataclasses import dataclass
import re


@dataclass(frozen=True, slots=True)
class Token:
    kind: str
    text: str
    line: int
    column: int
    path: str = ""


class Diagnostic(Exception):
    def __init__(self, token: Token, message: str):
        self.token = token
        self.message = message
        super().__init__(f"{token.line}:{token.column}: {message}")

    def render(self, path: str, source: str) -> str:
        t = self.token
        line = source.split("\n")[t.line - 1]
        indent = len(line[:t.column - 1].expandtabs(4))
        return f"{path}:{t.line}:{t.column}: error: {self.message}\n{line.expandtabs(4)}\n{' ' * indent}^"


KEYWORDS = set("""
    async await yield const type pub as trait impl match extern struct enum vec map float import fn let mut if else while for in break continue return true false int bool str void
""".split())
TOKEN_RE = re.compile(
    r"(?P<space>[ \r\n\t\v\f]+)|(?P<comment>//[^\n]*)|(?P<block>/\*)"
    r"|(?P<name>[a-zA-Z_][a-zA-Z_0-9]*)|"
    r"(?P<decimal>[0-9]+(?:\.[0-9]+(?:[eE][+-]?[0-9]+)?|[eE][+-]?[0-9]+))"
    r"|(?P<number>0[xX][0-9a-fA-F]+|0[oO][0-7]+|0[bB][01]+|[0-9]+)"
    r'|(?P<string>"(?:[^"\\\n]|\\[^\n])*")'
    r"|(?P<character>'(?:[^'\\\n]|\\[nrt0\\'])')"
    r"|(?P<op>\.\.|[+\-*/%]=|<<|>>|=>|->|==|!=|<=|>=|&&|\|\||[+\-*/%!?&^|~=<>(){}\[\],.:;])"
)
BLOCK_DELIM = re.compile(r"/\*|\*/")
ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", '"': '"', "\\": "\\"}


def string_value(t: Token) -> bytes:
    def unescape(match: re.Match) -> str:
        char = match[1]
        if char not in ESCAPES:
            raise Diagnostic(t, f"unknown escape sequence '\\{char}'")
        return ESCAPES[char]

    return re.sub(r"\\(.)", unescape, t.text[1:-1]).encode("utf-8")


def lex(source: str, path: str = "") -> list[Token]:
    tokens = []
    offset, line, col = 0, 1, 1
    while offset < len(source):
        match = TOKEN_RE.match(source, offset)
        if not match:
            char = source[offset]
            msg = "unterminated string" if char == '"' else f"unexpected character {char!r}"
            raise Diagnostic(Token("invalid", char, line, col, path), msg)
        kind, text = match.lastgroup, match[0]
        if kind == "block":
            depth = 1
            for delimiter in BLOCK_DELIM.finditer(source, match.end()):
                depth += 1 if delimiter[0] == "/*" else -1
                if depth == 0:
                    text = source[offset:delimiter.end()]
                    break
            else:
                raise Diagnostic(Token("block", text, line, col, path), "unterminated block comment")
        elif kind not in ("space", "comment"):
            if kind == "op" or (kind == "name" and text in KEYWORDS):
                kind = text
            token = Token(kind, text, line, col, path)
            if kind == "string" and "\\" in text:
                string_value(token)
            tokens.append(token)
        offset += len(text)
        if "\n" in text:
            line += text.count("\n")
            col = len(text) - text.rfind("\n")
        else:
            col += len(text)
    tokens.append(Token("eof", "", line, col, path))
    return tokens
