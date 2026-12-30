"""Syntax nodes. Tokens carry the source location needed for diagnostics."""

from __future__ import annotations

from dataclasses import dataclass

from .lexer import Token


@dataclass
class Node:
    token: Token


@dataclass
class Literal(Node):
    value: int | bool | bytes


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


@dataclass
class Index(Node):
    base: Expr
    index: Expr


Expr = Literal | Name | Unary | Binary | Call | Index


@dataclass
class Let(Node):
    mutable: bool
    annotation: str | None
    value: Expr


@dataclass
class Assign(Node):
    target: Name | Index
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
class LoopControl(Node):
    pass


@dataclass
class Return(Node):
    value: Expr | None


Stmt = Let | Assign | ExprStmt | If | While | LoopControl | Return


@dataclass
class Function(Node):
    params: list[tuple[Token, str]]
    result: str
    body: list[Stmt]


@dataclass
class Import(Node):
    path: str
