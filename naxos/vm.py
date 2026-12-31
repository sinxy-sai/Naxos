"""Naxos register VM. Each call pushes a frame, never a Python stack frame."""

from array import array
from ctypes import c_float
from .typesys import INTEGERS, REALS
from dataclasses import dataclass
from typing import BinaryIO

from . import ffi
from .bytecode import Function, Program, RUNTIME_ERROR
from .ssa import lifetimes


def signed(n: int) -> int:
    return ((n + 2**63) % 2**64) - 2**63


def display(value) -> bytes:
    if isinstance(value, bool):
        return b"true" if value else b"false"
    if isinstance(value, int):
        return str(value).encode("ascii")
    if isinstance(value, float):
        return format(value, ".15g").encode()
    return bytes(value)


@dataclass(slots=True)
class Frame:
    fn: Function
    registers: list
    destination: int | None
    pc: int = 0
    environment: list | None = None

    @classmethod
    def enter(cls, fn: Function, args: list, destination: int | None):
        return cls(fn, args + [None] * (len(fn.types) - len(args)), destination)


class HeapBytes(bytes):
    """Distinguish dynamic storage from literals even for empty strings."""

    def __new__(cls, data, size=None):
        obj = super().__new__(cls, data)
        obj.charge = (len(obj) if size is None else size) + 8
        return obj


class Mapping(dict):
    capacity = 0

    def __init__(self):
        super().__init__()
        self.order = []


class Vector(list):
    capacity = 0


def live_bytes(stack, cache=None):
    """Recompute the logical charge. Python owns the actual VM objects."""
    pending = []
    for frame in stack:
        pending.append(frame.environment)
        if cache is None or frame.pc == 0:
            pending.extend(frame.registers)
            continue
        if frame.fn.name not in cache:
            cache[frame.fn.name] = lifetimes(frame.fn)[0]
        live = cache[frame.fn.name][frame.pc-1]
        pending.extend(frame.registers[r] for r in live)
    seen = set()
    total = 0
    while pending:
        item = pending.pop()
        if isinstance(item, memoryview):
            item = item.obj
        if id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, HeapBytes):
            total += item.charge
        elif isinstance(item, array):
            total += 8 + len(item) * 8
        elif isinstance(item, dict):
            total += 32
            if item.capacity:
                total += 8 + item.capacity * 72
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            if isinstance(item, Vector):
                total += 32 + (8 + item.capacity * 24 if item.capacity else 0)
            else:
                total += 8 + len(item) * 24
            pending.extend(item)
    return total


class Fault(Exception):
    """A Naxos runtime error, reported at the currently executing instruction."""


def execute(program: Program, stdin: BinaryIO, stdout: BinaryIO, stderr: BinaryIO,
            argv=(), externals=None, *, session=None, debugger=None, worker=None) -> int:
    name, values = worker if worker else ("main", [])
    stack = [Frame.enter(program.functions[name], values, None)]
    used = 0
    cache = {} if session is None else None
    if session is not None:
        stack[0].pc = session.get("pc", 0)
        saved = session.get("registers", [])
        stack[0].registers[:len(saved)] = saved
        used = live_bytes(stack, cache)

    def grow(obj, stride):
        n = len(obj)
        if n == 0 or (n >= 4 and n & (n - 1) == 0):
            reserve(max(4, 2 * n) * stride)

    def reserve(size: int):
        # Match the logical charge and collection point of the native heap.
        nonlocal used
        if used + size + 8 > program.limits.heap:
            used = live_bytes(stack, cache)
        used += size + 8
        if used > program.limits.heap:
            raise Fault("heap limit exceeded")

    handlers = []
    tracing = False
    while True:
        try:
            frame = stack[-1]
            if debugger is not None:
                debugger(stack)
            inst = frame.fn.code[frame.pc]
            frame.pc += 1
            regs = frame.registers
            op, args, data = inst.op, inst.args, inst.data
            a = regs[args[0]] if args else None
            b = regs[args[1]] if len(args) > 1 else None

            match op:
                case "const":
                    result = data
                case "cast":
                    target = frame.fn.types[inst.dst]
                    if target in REALS:
                        result = float(a)
                    else:
                        if isinstance(a, float) and not -(2**63) <= a < 2**63:
                            raise Fault("integer conversion out of range")
                        result = int(a)
                case "copy":
                    result = a
                case "neg":
                    result = -a if isinstance(a, float) else signed(-a)
                case "not":
                    result = not a
                case "&":
                    result = a & b
                case "|":
                    result = a | b
                case "^":
                    result = a ^ b
                case "<<":
                    result = signed(a << (b & 63))
                case ">>":
                    result = a >> (b & 63)
                case "+":
                    result = a + b if isinstance(a, float) else signed(a + b)
                case "-":
                    result = a - b if isinstance(a, float) else signed(a - b)
                case "*":
                    result = a * b if isinstance(a, float) else signed(a * b)
                case "/" | "%":
                    if b == 0:
                        raise Fault("division by zero")
                    if isinstance(a, float):
                        regs[inst.dst] = a / b
                        continue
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
                case "extern":
                    if not externals or data not in externals:
                        raise Fault("external function unavailable")
                    result = ffi.invoke(externals[data], program.externals[data], (regs[i] for i in args))
                    if inst.dst is None:
                        continue
                case "capture":
                    result = frame.environment[data]
                case "address":
                    result = data
                case "fork_join":
                    from concurrent.futures import ThreadPoolExecutor
                    reserve(48)
                    def run_one(x):
                        return execute(program, stdin, stdout, stderr, worker=(data,[x]))
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        future = pool.submit(run_one, a)
                        second = run_one(b)
                        result = [future.result(), second]
                case "trace_calls":
                    tracing = a
                    continue
                case "attempt":
                    if len(stack) < program.limits.depth:
                        handlers.append((len(stack), b))
                        child = Frame.enter(program.functions[a[0]], [], None)
                        child.environment = a
                        stack.append(child)
                    continue
                case "call" | "invoke":
                    if len(stack) >= program.limits.depth:
                        raise Fault("call depth limit exceeded")
                    values = [regs[i] for i in args]
                    if op == "invoke":
                        closure = values.pop(0)
                        data = closure[0]
                    child = Frame.enter(program.functions[data], values, inst.dst)
                    if op == "invoke":
                        child.environment = closure
                    stack.append(child)
                    continue
                case "ret":
                    stack.pop()
                    if not stack:
                        if session is not None:
                            session.update(pc=frame.pc - 1, registers=frame.registers)
                        return a if worker else (a or 0) & 255
                    if handlers and handlers[-1][0] == len(stack):
                        _, box = handlers.pop()
                        box[:] = [0, a]
                    elif frame.destination is not None:
                        stack[-1].registers[frame.destination] = a
                    continue
                case "len":
                    result = len(a)
                case "ints":
                    if a < 0:
                        raise Fault("negative array length")
                    reserve(a * 8)
                    result = array("q", [0]) * a
                case "record":
                    reserve(len(args) * 24)
                    result = [regs[i] for i in args]
                case "getfield":
                    result = a[data]
                case "setfield":
                    a[data] = b
                    continue
                case "container":
                    reserve(24)
                    result = Mapping() if frame.fn.types[inst.dst].startswith("map[") else Vector()
                case "push":
                    if len(a) == a.capacity:
                        grow(a, 24)
                        a.capacity = max(4, a.capacity * 2)
                    a.append(b)
                    continue
                case "pop":
                    if not a:
                        raise Fault("pop from empty vector")
                    result = a.pop()
                case "rune_count":
                    result = sum(c & 192 != 128 for c in a)
                case "to_float":
                    result = float(a)
                case "to_int":
                    if not -(2**63) <= a < 2**63:
                        raise Fault("integer conversion out of range")
                    result = int(a)
                case "key_at":
                    if not 0 <= b < len(a):
                        raise Fault("index out of bounds")
                    result = a.order[b]
                case "remove":
                    result = b in a
                    if result:
                        a.order.remove(b)
                        del a[b]
                case "has":
                    result = b in a
                case "load" | "store" if isinstance(a, dict):
                    if op == "store":
                        if b not in a:
                            if len(a) == a.capacity:
                                grow(a, 72)
                                a.capacity = max(4, 2 * a.capacity)
                            a.order.append(b)
                        a[b] = regs[args[2]]
                        continue
                    if b not in a:
                        raise Fault("missing map key")
                    result = a[b]
                case "load" | "store":
                    if b < 0 or b >= len(a):
                        raise Fault("index out of bounds")
                    if op == "store":
                        a[b] = regs[args[2]]
                        continue
                    result = a[b]
                case "bounds":
                    if not 0 <= a <= b <= regs[args[2]]:
                        raise Fault("slice out of bounds")
                    continue
                case "slice":
                    end = regs[args[2]]
                    if not 0 <= b <= end <= len(a):
                        raise Fault("slice out of bounds")
                    result = memoryview(a)[b:end]
                case "concat":
                    reserve(len(a) + len(b))
                    result = HeapBytes(bytes(a) + bytes(b))
                case "byte_str":
                    reserve(1)
                    result = HeapBytes(bytes([a & 255]))
                case "text":
                    reserve(20)
                    result = HeapBytes(display(a), 20)
                case "argc":
                    result = len(argv)
                case "arg":
                    if not 0 <= a < len(argv):
                        raise Fault("argument out of bounds")
                    result = argv[a].encode()
                case "write_file" | "append_file":
                    try:
                        with open(bytes(a), "wb" if op == "write_file" else "ab") as file:
                            file.write(b)
                    except (OSError, ValueError) as exc:
                        raise Fault("file write error") from exc
                    continue
                case "read_into":
                    try:
                        with open(bytes(a), "rb") as file:
                            data = file.read(program.limits.input + 1)
                    except (ValueError, OSError):
                        continue
                    if len(data) <= program.limits.input:
                        reserve(len(data))
                        b[0], b[1] = 0, HeapBytes(data)
                    continue
                case "read" | "read_file":
                    try:
                        if op == "read_file":
                            with open(bytes(a), "rb") as file:
                                result = file.read(program.limits.input + 1)
                        else:
                            result = stdin.read(program.limits.input + 1)
                    except (OSError, ValueError) as exc:
                        raise Fault("input error" if op == "read" else "file read error") from exc
                    if len(result) > program.limits.input:
                        raise Fault("input limit exceeded")
                    reserve(len(result))
                    result = HeapBytes(result)
                case "collect":
                    used = live_bytes(stack, cache)
                    continue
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
            target = frame.fn.types[inst.dst]
            if target in INTEGERS[1:]:
                width = int(target[1:])
                bias = 1 << (width-1) if target[0] == "i" else 0
                result = ((result + bias) & ((1 << width) - 1)) - bias
            elif target == "int" and op == "cast":
                result = signed(result)
            elif target == "f32":
                result = c_float(result).value
            regs[inst.dst] = result
        except Fault as e:
            if handlers:
                depth, box = handlers.pop()
                del stack[depth:]
                box[:] = [1, str(e).encode()]
                continue
            stderr.write((program.error(inst.token, str(e)) + "\n").encode())
            if tracing:
                for caller in reversed(stack[:-1]):
                    t = caller.fn.code[caller.pc-1].token
                    stderr.write(f"  at {t.path or program.path}:{t.line}:{t.column}\n".encode())
            return RUNTIME_ERROR
