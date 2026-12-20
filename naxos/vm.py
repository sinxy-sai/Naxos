"""Naxos register VM. Each call pushes a frame, never a Python stack frame."""

from array import array
from dataclasses import dataclass
from typing import BinaryIO

from .bytecode import Function, Program, HEAP_LIMIT, INPUT_LIMIT, MAX_DEPTH, RUNTIME_ERROR


def signed(n: int) -> int:
    return ((n + 2**63) % 2**64) - 2**63


def display(value) -> bytes:
    if isinstance(value, bool):
        return b"true" if value else b"false"
    if isinstance(value, int):
        return str(value).encode("ascii")
    return bytes(value)


@dataclass(slots=True)
class Frame:
    fn: Function
    registers: list
    destination: int | None
    pc: int = 0

    @classmethod
    def enter(cls, fn: Function, args: list, destination: int | None):
        return cls(fn, args + [None] * (len(fn.types) - len(args)), destination)


class Fault(Exception):
    """A Naxos runtime error, reported at the currently executing instruction."""


def execute(program: Program, stdin: BinaryIO, stdout: BinaryIO, stderr: BinaryIO) -> int:
    stack = [Frame.enter(program.functions["main"], [], None)]
    used = 0

    def reserve(size: int):
        # Match the 8-byte allocation header used in the native runtime.
        nonlocal used
        used += size + 8
        if used > HEAP_LIMIT:
            raise Fault("heap limit exceeded")

    try:
        while True:
            frame = stack[-1]
            inst = frame.fn.code[frame.pc]
            frame.pc += 1
            regs = frame.registers
            op, args, data = inst.op, inst.args, inst.data
            a = regs[args[0]] if args else None
            b = regs[args[1]] if len(args) > 1 else None

            match op:
                case "const":
                    result = data
                case "copy":
                    result = a
                case "neg":
                    result = signed(-a)
                case "not":
                    result = not a
                case "+":
                    result = signed(a + b)
                case "-":
                    result = signed(a - b)
                case "*":
                    result = signed(a * b)
                case "/" | "%":
                    if b == 0:
                        raise Fault("division by zero")
                    quotient = abs(a) // abs(b)
                    if (a < 0) != (b < 0):
                        quotient = -quotient
                    result = signed(quotient) if op == "/" else a - quotient * b
                case "==":
                    result = a == b
                case "!=":
                    result = a != b
                case "<":
                    result = a < b
                case "<=":
                    result = a <= b
                case ">":
                    result = a > b
                case ">=":
                    result = a >= b
                case "jump":
                    frame.pc = data
                    continue
                case "br_true" | "br_false":
                    if a == (op == "br_true"):
                        frame.pc = data
                    continue
                case "call":
                    if len(stack) >= MAX_DEPTH:
                        raise Fault("call depth limit exceeded")
                    values = [regs[i] for i in args]
                    stack.append(Frame.enter(program.functions[data], values, inst.dst))
                    continue
                case "ret":
                    stack.pop()
                    if not stack:
                        return (a or 0) & 255
                    if frame.destination is not None:
                        stack[-1].registers[frame.destination] = a
                    continue
                case "len":
                    result = len(a)
                case "ints":
                    if a < 0:
                        raise Fault("negative array length")
                    reserve(a * 8)
                    result = array("q", [0]) * a
                case "load" | "store":
                    if b < 0 or b >= len(a):
                        raise Fault("index out of bounds")
                    if op == "store":
                        a[b] = regs[args[2]]
                        continue
                    result = a[b]
                case "slice":
                    end = regs[args[2]]
                    if not 0 <= b <= end <= len(a):
                        raise Fault("slice out of bounds")
                    result = memoryview(a)[b:end]
                case "concat":
                    reserve(len(a) + len(b))
                    result = bytes(a) + bytes(b)
                case "text":
                    reserve(20)
                    result = display(a)
                case "read":
                    try:
                        result = stdin.read(INPUT_LIMIT + 1)
                    except OSError as exc:
                        raise Fault("input error") from exc
                    if len(result) > INPUT_LIMIT:
                        raise Fault("input limit exceeded")
                    reserve(len(result))
                case "write" | "print":
                    try:
                        stdout.write(display(a))
                        if op == "print":
                            stdout.write(b"\n")
                        stdout.flush()
                    except OSError as exc:
                        raise Fault("output error") from exc
                    continue
                case _:
                    raise AssertionError(op)
            regs[inst.dst] = result
    except Fault as e:
        stderr.write((program.error(inst.token, str(e)) + "\n").encode())
        return RUNTIME_ERROR
