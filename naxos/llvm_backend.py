"""Lower Naxos register bytecode to LLVM IR. Both native modes start here."""

import os
from pathlib import Path
from importlib.resources import files

from llvmlite import binding as llvm, ir

from .bytecode import (
    BRANCHES, HEAP_LIMIT, INPUT_LIMIT, MAX_DEPTH, RUNTIME_ERROR,
    Function, Instruction, Program,
)

I1 = ir.IntType(1)
I8 = ir.IntType(8)
I32 = ir.IntType(32)
I64 = ir.IntType(64)
PTR = I8.as_pointer()
VOID = ir.VoidType()
SLICE = ir.LiteralStructType([PTR, I64])
TYPES = {"bool": I1, "int": I64, "str": SLICE, "[int]": SLICE, "void": VOID}
WINDOWS = os.name == "nt"


class Module:
    def __init__(self, program: Program, triple: str, layout: str, debug=False):
        self.program = program
        self.ir = ir.Module(name="Naxos")
        self.ir.triple = triple
        self.ir.data_layout = layout
        self.debug = debug
        if debug:
            self.ir.add_named_metadata("llvm.module.flags", [I32(2), "Debug Info Version", I32(3)])
            self.ir.add_named_metadata("llvm.module.flags", [I32(2), "Dwarf Version", I32(4)])
            self.unit = self.ir.add_debug_info("DICompileUnit", {
                "language": ir.DIToken("DW_LANG_C"), "file": self.debug_file(program.path),
                "producer": "Naxos", "runtimeVersion": 0, "emissionKind": ir.DIToken("LineTablesOnly"),
            }, is_distinct=True)
            self.ir.add_named_metadata("llvm.dbg.cu", self.unit)
        self.strings = {}
        self.failed = ir.GlobalVariable(self.ir, I1, "failed")
        self.failed.linkage = "internal"
        self.failed.initializer = I1(0)
        self.declare("nx_alloc", PTR, I64, I64)
        self.declare("nx_decimal", I64, PTR, I64)
        self.declare("nx_write", I1, I32, PTR, I64)
        self.declare("nx_read", SLICE, I64, I64)
        self.declare("nx_release", VOID)
        self.declare("memcmp", I32, PTR, PTR, I64)
        self.declare("memcpy", PTR, PTR, PTR, I64)
        self.io_adapters()

        self.functions = {}
        for fn in program.functions.values():
            params = [TYPES[typ] for typ in fn.types[:fn.arity]]
            # The hidden parameter counts active Naxos calls, including main.
            func = self.declare("nax." + fn.name, TYPES[fn.result], I32, *params)
            func.linkage = "internal"
            self.functions[fn.name] = func
        for fn in program.functions.values():
            FunctionEmitter(self, fn).emit()
        self.entry()

    def debug_file(self, path):
        file = Path(path).absolute()
        return self.ir.add_debug_info("DIFile", {"filename": file.name, "directory": str(file.parent)})

    def declare(self, name, result, *params):
        return ir.Function(self.ir, ir.FunctionType(result, params), name)

    def io_adapters(self):
        # Windows CRT uses 32-bit counts. POSIX uses size_t and ssize_t.
        for name in ("read", "write"):
            adapter = self.declare("nx_os_" + name, I64, I32, PTR, I64)
            b = ir.IRBuilder(adapter.append_basic_block("entry"))
            fd, ptr, count = adapter.args
            if WINDOWS:
                func = self.declare("_" + name, I32, I32, PTR, I32)
                n = b.call(func, [fd, ptr, b.trunc(count, I32)])
                b.ret(b.sext(n, I64))
            else:
                func = self.declare(name, I64, I32, PTR, I64)
                b.ret(b.call(func, [fd, ptr, count]))

    def entry(self):
        main = self.declare("main", I32)
        b = ir.IRBuilder(main.append_basic_block("entry"))
        if WINDOWS:
            # Keep redirected UTF-8 bytes and newlines identical to the VM.
            mode = self.declare("_setmode", I32, I32, I32)
            original = [b.call(mode, [I32(i), I32(0x8000)]) for i in range(3)]
        b.store(I1(0), self.failed)
        value = b.call(self.functions["main"], [I32(1)])
        status = I32(0) if value.type == VOID else b.and_(b.trunc(value, I32), I32(255))
        b.call(self.ir.globals["nx_release"], [])
        if WINDOWS:
            for fd, old in enumerate(original):
                b.call(mode, [I32(fd), old])
        b.ret(b.select(b.load(self.failed), I32(RUNTIME_ERROR), status))

    def string(self, data: bytes):
        if data not in self.strings:
            buf = bytearray(data + b"\0")
            typ = ir.ArrayType(I8, len(buf))
            obj = ir.GlobalVariable(self.ir, typ, f".str.{len(self.strings)}")
            obj.linkage = "private"
            obj.global_constant = True
            obj.initializer = ir.Constant(typ, buf)
            self.strings[data] = obj.gep([I32(0), I32(0)])
        return self.strings[data]

    def linked(self):
        module = llvm.parse_assembly(str(self.ir))
        runtime = llvm.parse_assembly(files("naxos").joinpath("runtime.ll").read_text(encoding="utf-8"))
        runtime.triple = self.ir.triple
        runtime.data_layout = self.ir.data_layout
        module.link_in(runtime)
        for fn in module.functions:
            if fn.name.startswith("nx_") and not fn.is_declaration:
                fn.linkage = "internal"
        module.verify()
        return module


class FunctionEmitter:
    def __init__(self, module: Module, fn: Function):
        self.module = module
        self.fn = fn
        self.func = module.functions[fn.name]
        if module.debug:
            token = fn.token
            file = module.debug_file(token.path)
            self.scope = module.ir.add_debug_info("DISubprogram", {
                "name": fn.name, "scope": file, "file": file, "line": token.line,
                "type": module.ir.add_debug_info("DISubroutineType", {"types": module.ir.add_metadata([])}),
                "unit": module.unit, "spFlags": ir.DIToken("DISPFlagDefinition"),
            }, is_distinct=True)
            self.func.set_metadata("dbg", self.scope)
        self.b = ir.IRBuilder(self.func.append_basic_block("entry"))
        # A register has a stable type. LLVM promotes these slots to SSA.
        self.slots = [self.b.alloca(TYPES[t], name=f"r{i}") for i, t in enumerate(fn.types)]
        for slot, param in zip(self.slots, self.func.args[1:]):
            self.b.store(param, slot)
        self.scratch = self.b.alloca(I8, I32(20), name="digits")
        self.abort = self.func.append_basic_block("abort")
        ret = ir.IRBuilder(self.abort)
        if fn.result == "void":
            ret.ret_void()
        else:
            ret.ret(ir.Constant(TYPES[fn.result], None))

    def emit(self):
        # Split at branch destinations and conditional fallthroughs.
        leaders = {0}
        for pc, inst in enumerate(self.fn.code):
            if inst.op in BRANCHES:
                leaders.add(inst.data)
                if inst.op != "jump":
                    leaders.add(pc + 1)
        blocks = {pc: self.func.append_basic_block(f"pc{pc}") for pc in sorted(leaders)}
        b = self.b
        for pc, inst in enumerate(self.fn.code):
            if pc in blocks:
                if not b.block.is_terminated:
                    b.branch(blocks[pc])
                b.position_at_end(blocks[pc])
            if self.module.debug:
                b.debug_metadata = self.module.ir.add_debug_info("DILocation", {
                    "line": inst.token.line, "column": inst.token.column, "scope": self.scope,
                })
            args = [b.load(self.slots[i]) for i in inst.args]
            if inst.op == "jump":
                b.branch(blocks[inst.data])
            elif inst.op in ("br_true", "br_false"):
                yes, no = blocks[inst.data], blocks[pc + 1]
                if inst.op == "br_false":
                    yes, no = no, yes
                b.cbranch(args[0], yes, no)
            elif inst.op == "ret":
                if args:
                    b.ret(args[0])
                else:
                    b.ret_void()
            else:
                result = self.instruction(inst, args)
                if inst.dst is not None:
                    b.store(result, self.slots[inst.dst])

    def runtime(self, name, *args):
        return self.b.call(self.module.ir.globals[name], args)

    def guard(self, inst: Instruction, bad, reason: str):
        """Propagate errors to the entry point without exiting the JIT host."""
        fail = self.func.append_basic_block("error")
        ok = self.func.append_basic_block("ok")
        b = self.b
        b.cbranch(bad, fail, ok)
        b.position_at_end(fail)
        message = (self.module.program.error(inst.token, reason) + "\n").encode()
        self.runtime("nx_write", I32(2), self.module.string(message), I64(len(message)))
        b.store(I1(1), self.module.failed)
        b.branch(self.abort)
        b.position_at_end(ok)

    def allocate(self, inst, size):
        ptr = self.runtime("nx_alloc", size, I64(HEAP_LIMIT))
        self.guard(inst, self.b.icmp_unsigned("==", ptr, PTR(None)), "heap limit exceeded")
        return ptr

    def pair(self, ptr, length):
        first = self.b.insert_value(ir.Constant(SLICE, ir.Undefined), ptr, 0)
        return self.b.insert_value(first, length, 1)

    def unpack(self, pair):
        return self.b.extract_value(pair, 0), self.b.extract_value(pair, 1)

    def decimal(self, buf, number):
        offset = self.runtime("nx_decimal", buf, number)
        return self.b.gep(buf, [offset]), self.b.sub(I64(20), offset)

    def output(self, inst, ptr, size):
        ok = self.runtime("nx_write", I32(1), ptr, size)
        self.guard(inst, self.b.not_(ok), "output error")

    def instruction(self, inst: Instruction, values):
        b = self.b
        op, data = inst.op, inst.data
        x = values[0] if values else None
        y = values[1] if len(values) > 1 else None
        typ = self.fn.types[inst.args[0]] if values else None
        match op:
            case "const":
                if isinstance(data, bytes):
                    return self.pair(self.module.string(data), I64(len(data)))
                return TYPES[self.fn.types[inst.dst]](data)
            case "copy":
                return x
            case "neg":
                return b.neg(x)
            case "not":
                return b.not_(x)
            case "+":
                return b.add(x, y)
            case "-":
                return b.sub(x, y)
            case "*":
                return b.mul(x, y)
            case "/" | "%":
                self.guard(inst, b.icmp_signed("==", y, I64(0)), "division by zero")
                # LLVM sdiv/srem overflow on INT_MIN / -1. Dividing by +1
                # instead gives exactly the specified wrapped result.
                overflow = b.and_(b.icmp_signed("==", x, I64(-(2**63))),
                                  b.icmp_signed("==", y, I64(-1)))
                divisor = b.select(overflow, I64(1), y)
                return b.sdiv(x, divisor) if op == "/" else b.srem(x, divisor)
            case "<" | "<=" | ">" | ">=" | "==" | "!=":
                if typ != "str":
                    return b.icmp_signed(op, x, y)
                a, an = self.unpack(x)
                c, cn = self.unpack(y)
                same = b.icmp_unsigned("==", an, cn)
                cmp = self.runtime("memcmp", a, c, b.select(same, an, I64(0)))
                equal = b.and_(same, b.icmp_signed("==", cmp, I32(0)))
                return equal if op == "==" else b.not_(equal)
            case "call":
                depth = self.func.args[0]
                self.guard(inst, b.icmp_unsigned(">=", depth, I32(MAX_DEPTH)),
                           "call depth limit exceeded")
                result = b.call(self.module.functions[data], [b.add(depth, I32(1)), *values])
                ok = self.func.append_basic_block("resume")
                b.cbranch(b.load(self.module.failed), self.abort, ok)
                b.position_at_end(ok)
                return result
            case "len":
                return b.extract_value(x, 1)
            case "ints":
                self.guard(inst, b.icmp_signed("<", x, I64(0)), "negative array length")
                self.guard(inst, b.icmp_unsigned(">", x, I64(HEAP_LIMIT // 8)), "heap limit exceeded")
                return self.pair(self.allocate(inst, b.mul(x, I64(8))), x)
            case "load" | "store":
                ptr, size = self.unpack(x)
                self.guard(inst, b.icmp_unsigned(">=", y, size), "index out of bounds")
                if typ == "str":
                    return b.zext(b.load(b.gep(ptr, [y])), I64)
                addr = b.gep(b.bitcast(ptr, I64.as_pointer()), [y])
                if op == "load":
                    return b.load(addr)
                b.store(values[2], addr)
            case "slice":
                ptr, size = self.unpack(x)
                end = values[2]
                bad = b.or_(b.icmp_unsigned(">", y, end), b.icmp_unsigned(">", end, size))
                self.guard(inst, bad, "slice out of bounds")
                return self.pair(b.gep(ptr, [y]), b.sub(end, y))
            case "concat":
                first, n = self.unpack(x)
                second, m = self.unpack(y)
                total = b.add(n, m)
                ptr = self.allocate(inst, total)
                self.runtime("memcpy", ptr, first, n)
                self.runtime("memcpy", b.gep(ptr, [n]), second, m)
                return self.pair(ptr, total)
            case "text":
                return self.pair(*self.decimal(self.allocate(inst, I64(20)), x))
            case "read":
                result = self.runtime("nx_read", I64(INPUT_LIMIT), I64(HEAP_LIMIT))
                ptr, size = self.unpack(result)
                self.guard(inst, b.icmp_signed("<", size, I64(0)), "input error")
                self.guard(inst, b.icmp_unsigned(">", size, I64(INPUT_LIMIT)), "input limit exceeded")
                self.guard(inst, b.icmp_unsigned("==", ptr, PTR(None)), "heap limit exceeded")
                return result
            case "write" | "print":
                if typ == "int":
                    self.output(inst, *self.decimal(self.scratch, x))
                elif typ == "bool":
                    ptr = b.select(x, self.module.string(b"true"), self.module.string(b"false"))
                    self.output(inst, ptr, b.select(x, I64(4), I64(5)))
                else:
                    self.output(inst, *self.unpack(x))
                if op == "print":
                    self.output(inst, self.module.string(b"\n"), I64(1))
            case _:
                raise AssertionError(op)
