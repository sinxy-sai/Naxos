"""Typed register bytecode shared by the VM and the LLVM lowering pass."""

from dataclasses import dataclass, field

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
    data: int | float | bytes | str | None = None

    def __str__(self) -> str:
        result = "" if self.dst is None else f"r{self.dst} = "
        operands = [f"r{i}" for i in self.args]
        if self.op in ("call", "extern", "address", "fork_join"):
            operands.insert(0, self.data)
        elif self.op in ("getfield", "setfield", "capture"):
            operands.append(str(self.data))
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
    token: Token
    locals: list[tuple[str, int]] = field(default_factory=list)


@dataclass(frozen=True)
class Limits:
    heap: int = HEAP_LIMIT
    input: int = INPUT_LIMIT
    depth: int = MAX_DEPTH

    def __post_init__(self):
        if (not 0 < self.heap < 2**62 or not 0 < self.input < 2**31
                or not 0 < self.depth < 2**31):
            raise ValueError("invalid runtime limits")


@dataclass
class Program:
    path: str
    functions: dict[str, Function]
    enums: set[str]
    externals: dict[str, tuple[list[str], str]]

    limits: Limits = Limits()

    def listing(self, debug=False) -> str:
        lines = []
        for fn in self.functions.values():
            params = ", ".join(fn.types[:fn.arity])
            lines.append(f"fn {fn.name}({params}) -> {fn.result}")
            for pc, inst in enumerate(fn.code):
                t = inst.token
                where = f"  ; {t.path or self.path}:{t.line}:{t.column}" if debug else ""
                lines.append(f"  {pc:04}  {inst}{where}")
            lines.append("")
        return "\n".join(lines)

    def error(self, token: Token, reason: str) -> str:
        return f"{token.path or self.path}:{token.line}:{token.column}: runtime error: {reason}"


WORKER_OPS = frozenset("const copy neg not + - * & | ^ << >> == != < <= > >= jump br_true br_false ret".split())


def worker_safe(fn):
    """A heap-free leaf cannot touch the collector or global error state."""
    return (fn.arity == 1 and fn.types[0] == fn.result == "int"
            and all(t in ("int","bool") for t in fn.types)
            and all(inst.op in WORKER_OPS for inst in fn.code))
