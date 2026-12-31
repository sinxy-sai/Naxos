"""NXB v1. Portable VM programs, never Python objects or native pointers."""

from dataclasses import asdict
import hashlib
import json
import math

from .bytecode import worker_safe, BRANCHES, Function, Instruction, Limits, Program
from .lexer import Token
from .ssa import lifetimes

MAGIC = b"NXB\x00\x01"
MAX_SIZE = 64 << 20
ARITY = {
    0: "const jump capture address container argc read collect",
    1: "cast copy neg not br_true br_false trace_calls len ints getfield pop rune_count "
       "to_float to_int byte_str text arg read_file write print",
    2: "fork_join & | ^ << >> + - * / % == != < <= > >= attempt setfield push key_at remove has load "
       "concat write_file append_file read_into",
    3: "store bounds slice",
}
COUNTS = {op: n for n, ops in ARITY.items() for op in ops.split()}
VOID = BRANCHES | set("ret setfield push store bounds trace_calls attempt write_file append_file "
                      "read_into collect write print".split())


def require(condition):
    if not condition:
        raise ValueError("invalid NXB program")


def dumps(program):
    if program.externals:
        raise ValueError("NXB v1 does not support foreign libraries")
    def encode(value):
        if isinstance(value, bytes):
            return {"bytes": value.hex()}
        raise ValueError("unsupported NXB literal")
    rows = [program.path, sorted(program.enums), asdict(program.limits),
            [asdict(fn) for fn in program.functions.values()]]
    payload = json.dumps(rows, ensure_ascii=False, allow_nan=False, default=encode,
                         separators=(",", ":"), sort_keys=True).encode()
    require(len(payload) <= MAX_SIZE)
    return MAGIC + hashlib.sha256(payload).digest() + payload


def location(data):
    t = Token(**data)
    require(all(type(x) is str for x in (t.kind,t.text,t.path)))
    require(all(type(x) is int and x>0 for x in (t.line,t.column)))
    return t


def validate(fn, functions):
    require(type(fn.arity) is int and 0 <= fn.arity <= len(fn.types))
    require(isinstance(fn.result,str) and isinstance(fn.types,list) and all(
        isinstance(t,str) and t for t in fn.types))
    require(fn.code and fn.code[-1].op in ("ret", "jump"))
    for inst in fn.code:
        dst, op, args, data = inst.dst, inst.op, inst.args, inst.data
        require(all(type(r) is int and 0 <= r < len(fn.types)
                    for r in (*args, *((dst,) if dst is not None else ()))))
        if op in COUNTS:
            require(len(args) == COUNTS[op])
        elif op == "ret":
            require(len(args) == int(fn.result != "void"))
        elif op == "call":
            target = functions[data]
            require(len(args) == target.arity and (dst is None) == (target.result == "void"))
            require([fn.types[i] for i in args] == target.types[:target.arity])
        else:
            require(op == "record" or (op == "invoke" and args))
        if op not in ("call", "invoke"):
            require((dst is None) == (op in VOID))
        if op in BRANCHES:
            require(type(data) is int and 0 <= data < len(fn.code))
        elif op in ("getfield","setfield","capture"):
            require(type(data) is int and data >= 0)
        elif op == "fork_join":
            require(worker_safe(functions[data]))
        elif op in ("call","address"):
            require(data in functions)
        elif op == "const":
            require(type(data) in (bool,int,bytes,float))
            if type(data) is float:
                require(math.isfinite(data))
            if type(data) is int:
                require(-2**63 <= data < 2**63)
        else:
            require(data is None)
    inputs, _ = lifetimes(fn)
    require(inputs[0] <= set(range(fn.arity)))


def loads(raw):
    if not raw.startswith(MAGIC):
        raise ValueError("unsupported NXB header or version")
    payload = raw[len(MAGIC)+32:]
    if len(payload)>MAX_SIZE or hashlib.sha256(payload).digest()!=raw[len(MAGIC):len(MAGIC)+32]:
        raise ValueError("NXB checksum or size mismatch")
    try:
        path, enums, limits, rows = json.loads(payload)
        require(type(path) is str and all(type(x) is str for x in enums))
        require(all(type(x) is int for x in limits.values()))
        fns = {}
        for row in rows:
            row["token"] = location(row["token"])
            fn = Function(**row)
            require(isinstance(fn.name,str) and fn.name not in fns)
            fns[fn.name] = fn
            for pc, obj in enumerate(fn.code):
                obj["token"] = location(obj["token"])
                obj["args"] = tuple(obj["args"])
                if isinstance(obj["data"],dict):
                    obj["data"] = bytes.fromhex(obj["data"]["bytes"])
                fn.code[pc] = Instruction(**obj)
        require(fns["main"].arity == 0 and fns["main"].result in ("void","int"))
        for fn in fns.values():
            validate(fn, fns)
        return Program(path, fns, set(enums), {}, Limits(**limits))
    except (TypeError, KeyError, IndexError, AttributeError, ValueError, RecursionError) as exc:
        raise ValueError("invalid NXB program") from exc
