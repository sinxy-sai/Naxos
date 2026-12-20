"""Typed register bytecode shared by the VM and the LLVM lowering pass."""

from dataclasses import dataclass

from .lexer import Token

MAX_DEPTH = 256
HEAP_LIMIT = 64 * 1024 * 1024
INPUT_LIMIT = 8 * 1024 * 1024
RUNTIME_ERROR = 70
BRANCHES = {"jump", "br_true", "br_false"}


@dataclass(slots=True)
class Instruction:
    token: Token
    op: str
    dst: int | None = None
    args: tuple[int, ...] = ()
    # Literal value, function name or absolute jump address.
    data: int | bytes | str | None = None

    def __str__(self) -> str:
        result = "" if self.dst is None else f"r{self.dst} = "
        operands = [f"r{i}" for i in self.args]
        if self.op == "call":
            operands.insert(0, self.data)
        elif self.op in BRANCHES:
            operands.append(f"@{self.data}")
        elif self.op == "const":
            operands.append(repr(self.data))
        return f"{result}{self.op} {', '.join(operands)}".rstrip()


@dataclass
class Function:
    name: str
    arity: int
    result: str
    types: list[str]
    code: list[Instruction]


@dataclass
class Program:
    path: str
    functions: dict[str, Function]

    def listing(self) -> str:
        lines = []
        for fn in self.functions.values():
            params = ", ".join(fn.types[:fn.arity])
            lines.append(f"fn {fn.name}({params}) -> {fn.result}")
            for pc, inst in enumerate(fn.code):
                lines.append(f"  {pc:04}  {inst}")
            lines.append("")
        return "\n".join(lines)

    def error(self, token: Token, reason: str) -> str:
        return f"{self.path}:{token.line}:{token.column}: runtime error: {reason}"
