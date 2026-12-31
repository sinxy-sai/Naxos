"""Syntax nodes. Tokens carry the source location needed for diagnostics."""

from __future__ import annotations

from dataclasses import dataclass

from .lexer import Token


@dataclass
class Node:
    token: Token


@dataclass
class Literal(Node):
    value: int | float | bool | bytes


@dataclass
class Name(Node):
    pass


@dataclass
class Unary(Node):
    operand: Expr


@dataclass
class Binary(Node):
    left: Expr
    right: Expr


@dataclass
class Call(Node):
    args: list[Expr]
    element: str | None = None
    receiver: Expr | None = None
    callee: Expr | None = None


@dataclass
class Index(Node):
    base: Expr
    index: Expr


@dataclass
class Member(Node):
    base: Expr


@dataclass
class Try(Node):
    operand: Expr


@dataclass
class Lambda(Node):
    params: list[tuple[Token, str]]
    result: str
    body: list[Stmt]


@dataclass
class TupleExpr(Node):
    items: list[Expr]
    vector: bool = False


Expr = TupleExpr | Lambda | Try | Literal | Name | Unary | Binary | Call | Index | Member


@dataclass
class Let(Node):
    mutable: bool
    annotation: str | None
    value: Expr


@dataclass
class Assign(Node):
    target: Name | Index | Member
    op: Token
    value: Expr


@dataclass
class ExprStmt(Node):
    expr: Call


@dataclass
class If(Node):
    condition: Expr
    then_body: list[Stmt]
    else_body: list[Stmt]


@dataclass
class While(Node):
    condition: Expr
    body: list[Stmt]


@dataclass
class For(Node):
    name: Token
    source: Expr
    stop: Expr | None
    body: list[Stmt]
    index: Token | None = None


@dataclass
class LoopControl(Node):
    pass


@dataclass
class Return(Node):
    value: Expr | None


@dataclass
class Arm(Node):
    names: list[Token]
    body: list[Stmt]
    guard: Expr | None = None
    literal: Expr | None = None


@dataclass
class Match(Node):
    value: Expr
    arms: list[Arm]


@dataclass
class Unpack(Node):
    names: list[Token]
    value: Expr
    declare: bool


Stmt = Unpack | Match | Let | Assign | ExprStmt | If | While | For | LoopControl | Return


@dataclass
class Function(Node):
    params: list[tuple[Token, str]]
    result: str
    body: list[Stmt]
    generics: tuple[Token, ...] = ()
    external: bool = False
    bounds: tuple[tuple[Token, Token], ...] = ()


@dataclass
class Trait(Node):
    methods: list[Function]


@dataclass
class Record(Node):
    fields: list[tuple[Token, str]]
    generics: tuple[Token, ...] = ()


@dataclass
class Enum(Node):
    variants: list[Token]
    payloads: list[list[str]]
    generics: tuple[Token, ...] = ()


@dataclass
class Import(Node):
    path: str
