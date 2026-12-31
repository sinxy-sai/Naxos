"""Lower Naxos register bytecode to LLVM IR. Both native modes start here."""

import os
from pathlib import Path
from importlib.resources import files

from llvmlite import binding as llvm, ir

from .typesys import INTEGERS, REALS, parts
from .bytecode import (
    BRANCHES, RUNTIME_ERROR,
    Function, Instruction, Program, worker_safe,
)

I1 = ir.IntType(1)
I8 = ir.IntType(8)
I32 = ir.IntType(32)
I64 = ir.IntType(64)
PTR = I8.as_pointer()
VOID = ir.VoidType()
PAIR = ir.LiteralStructType([PTR, I64])
SLICE = ir.LiteralStructType([PTR, I64, PTR])
DOUBLE = ir.DoubleType()
TYPES = {"float": DOUBLE, "bool": I1, "int": I64, "str": SLICE, "char": SLICE, "[int]": SLICE, "void": VOID}
TYPES.update(dict.fromkeys(INTEGERS, I64))
TYPES.update(dict.fromkeys(REALS, DOUBLE))
WINDOWS = os.name == "nt"


class Module:
    def __init__(self, program: Program, triple: str, layout: str, debug=False, unit=None):
        self.whole = unit is None
        self.entry_unit = self.whole or unit == program.path
        self.program = program
        self.ir = ir.Module(name="Naxos")
        self.ir.triple = triple
        self.windows = llvm.get_triple_parts(triple).OS == "windows"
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
        if self.whole:
            self.failed.linkage = "internal"
        if self.entry_unit:
            self.failed.initializer = I1(0)
        ops = {i.op for f in program.functions.values() for i in f.code}
        self.can_catch = "attempt" in ops or not self.whole
        self.can_trace = "trace_calls" in ops or not self.whole
        for key, typ in (("catching", I1), ("reason", SLICE), ("tracing", I1)):
            var = ir.GlobalVariable(self.ir, typ, "nx_" + key)
            if self.entry_unit:
                var.initializer = ir.Constant(typ, None)
            setattr(self, key, var)
        self.declare("nx_alloc", PTR, I64, I64, I1)
        self.declare("nx_enter", VOID, PTR, I64)
        self.declare("nx_leave", VOID)
        self.declare("nx_collect", VOID)
        self.declare("nx_udecimal", I64, PTR, I64)
        self.declare("nx_decimal", I64, PTR, I64)
        self.declare("nx_write", I1, I32, PTR, I64)
        self.declare("nx_read", PAIR, I64, I64)
        self.declare("nx_release", VOID)
        self.declare("memcmp", I32, PTR, PTR, I64)
        self.declare("memcpy", PTR, PTR, PTR, I64)
        self.declare("nx_runes", I64, PTR, I64)
        self.declare("nx_remove", I1, PTR, PTR, I64)
        self.declare("nx_index", VOID, PTR, I64)
        self.declare("nx_find", I64, PTR, PTR, I64)
        self.declare("nx_append", PTR, PTR, I64, I64)
        self.declare("nx_open", PTR, PTR, I64, PTR)
        self.declare("nx_file_read", PAIR, PTR, I64, I64)
        self.declare("fwrite", I64, PTR, I64, I64, PTR)
        self.declare("fclose", I32, PTR)
        self.declare("strlen", I64, PTR)
        self.argc = ir.GlobalVariable(self.ir, I64, "nx_argc")
        self.argv = ir.GlobalVariable(self.ir, PTR.as_pointer(), "nx_argv")
        for var in (self.argc, self.argv):
            if self.whole:
                var.linkage = "internal"
            if self.entry_unit:
                var.initializer = ir.Constant(var.value_type, None)
        if self.entry_unit:
            self.io_adapters()

        for name, (params, result) in program.externals.items():
            args = []
            for typ in params:
                if typ == "str":
                    args.extend((PTR, I64))
                else:
                    args.append(I32 if typ == "bool" else TYPES[typ])
            self.declare(name, I32 if result == "bool" else TYPES[result], *args)
        if "fork_join" in ops:
            if self.windows:
                self.declare("CreateThread", PTR, PTR, I64, PTR, PTR, I32, PTR)
                self.declare("WaitForSingleObject", I32, PTR, I32)
                self.declare("CloseHandle", I32, PTR)
            else:
                self.declare("pthread_create", I32, PTR, PTR, PTR, PTR)
                self.declare("pthread_join", I32, I64, PTR)
        self.workers = {}
        self.functions = {}
        for fn in program.functions.values():
            params = [self.type_of(typ) for typ in fn.types[:fn.arity]]
            # Hidden arguments carry active call depth and the closure environment.
            func = self.declare("nax." + fn.name, self.type_of(fn.result), I32, PTR, *params)
            if self.whole:
                func.linkage = "internal"
            self.functions[fn.name] = func
        for fn in program.functions.values():
            if self.whole or fn.token.path == unit:
                FunctionEmitter(self, fn).emit()
        if self.entry_unit:
            self.entry()

    def type_of(self, typ):
        return I64 if typ in self.program.enums else TYPES.get(typ, PTR)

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
            if self.windows:
                func = self.declare("_" + name, I32, I32, PTR, I32)
                n = b.call(func, [fd, ptr, b.trunc(count, I32)])
                b.ret(b.sext(n, I64))
            else:
                func = self.declare(name, I64, I32, PTR, I64)
                b.ret(b.call(func, [fd, ptr, count]))

    def entry(self):
        main = self.declare("main", I32, I32, PTR.as_pointer())
        b = ir.IRBuilder(main.append_basic_block("entry"))
        b.store(b.sub(b.zext(main.args[0], I64), I64(1)), self.argc)
        b.store(b.gep(main.args[1], [I64(1)]), self.argv)
        if self.windows:
            # Keep redirected UTF-8 bytes and newlines identical to the VM.
            mode = self.declare("_setmode", I32, I32, I32)
            original = [b.call(mode, [I32(i), I32(0x8000)]) for i in range(3)]
        b.store(I1(0), self.failed)
        value = b.call(self.functions["main"], [I32(1), PTR(None)])
        status = I32(0) if value.type == VOID else b.and_(b.trunc(value, I32), I32(255))
        b.call(self.ir.globals["nx_release"], [])
        if self.windows:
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
        if not self.entry_unit:
            module.verify()
            return module
        runtime = llvm.parse_assembly(files("naxos").joinpath("runtime.ll").read_text(encoding="utf-8"))
        runtime.triple = self.ir.triple
        runtime.data_layout = self.ir.data_layout
        module.link_in(runtime)
        for fn in module.functions:
            if self.whole and fn.name.startswith("nx_") and not fn.is_declaration:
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
        self.slots = [self.b.alloca(module.type_of(t), name=f"r{i}") for i, t in enumerate(fn.types)]
        # The shadow stack keeps only heap owners, never interior slice pointers.
        refs = [i for i, t in enumerate(fn.types) if module.type_of(t) in (PTR, SLICE)]
        roots = self.b.alloca(PTR, I32(len(refs) + 2))
        self.roots = {r: self.b.gep(roots, [I64(i + 2)]) for i, r in enumerate(refs)}
        for addr in self.roots.values():
            self.b.store(PTR(None), addr)
        self.local_only = worker_safe(fn)
        if any(i.op == "fork_join" for i in fn.code):
            self.thread = self.b.alloca(I64)
        if not self.local_only:
            self.runtime("nx_enter", self.b.bitcast(roots, PTR), I64(len(refs)))
        for i, param in enumerate(self.func.args[2:]):
            self.assign(i, param)
        self.scratch = self.b.alloca(I8, I32(64), name="digits")
        self.abort = self.func.append_basic_block("abort")
        ret = ir.IRBuilder(self.abort)
        if not self.local_only:
            ret.call(module.ir.globals["nx_leave"], [])
        if fn.result == "void":
            ret.ret_void()
        else:
            ret.ret(ir.Constant(module.type_of(fn.result), None))

    def emit(self):
        from .ssa import lifetimes
        inputs, releases = lifetimes(self.fn)
        for r in self.roots.keys() - inputs[0]:
            if r < self.fn.arity:
                self.b.store(PTR(None), self.roots[r])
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
                if not self.local_only:
                    self.runtime("nx_leave")
                if args:
                    b.ret(args[0])
                else:
                    b.ret_void()
            else:
                result = self.instruction(inst, args)
                if inst.dst is not None:
                    self.assign(inst.dst, result)
                # Keep call arguments rooted until the callee has returned.
                for r in sorted(releases.get(pc, set()) & self.roots.keys()):
                    self.b.store(PTR(None), self.roots[r])

    def owner(self, value):
        if value.type == SLICE:
            return self.b.extract_value(value, 2)
        return value if value.type == PTR else PTR(None)

    def assign(self, reg, value):
        target = self.fn.types[reg]
        if target in INTEGERS[1:] and not target.endswith("64"):
            small = self.b.trunc(value, ir.IntType(int(target[1:])))
            value = (self.b.zext if target.startswith("u") else self.b.sext)(small, I64)
        elif target == "f32":
            value = self.b.fpext(self.b.fptrunc(value, ir.FloatType()), DOUBLE)
        self.b.store(value, self.slots[reg])
        if reg in self.roots:
            self.b.store(self.owner(value), self.roots[reg])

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
        if self.module.can_catch:
            with b.if_else(b.load(self.module.catching)) as (caught, fatal):
                with caught:
                    ptr = self.module.string(reason.encode())
                    b.store(self.pair(ptr, I64(len(reason)), PTR(None)), self.module.reason)
                with fatal:
                    self.runtime("nx_write", I32(2), self.module.string(message), I64(len(message)))
        else:
            self.runtime("nx_write", I32(2), self.module.string(message), I64(len(message)))
        b.store(I1(1), self.module.failed)
        b.branch(self.abort)
        b.position_at_end(ok)

    def allocate(self, inst, size, scan=False):
        ptr = self.runtime("nx_alloc", size, I64(self.module.program.limits.heap), I1(scan))
        self.guard(inst, self.b.icmp_unsigned("==", ptr, PTR(None)), "heap limit exceeded")
        return ptr

    def pair(self, ptr, length, owner=None):
        first = self.b.insert_value(ir.Constant(SLICE, ir.Undefined), ptr, 0)
        pair = self.b.insert_value(first, length, 1)
        return self.b.insert_value(pair, ptr if owner is None else owner, 2)

    def unpack(self, pair):
        return self.b.extract_value(pair, 0), self.b.extract_value(pair, 1)

    def decimal(self, buf, number, unsigned=False):
        offset = self.runtime("nx_udecimal" if unsigned else "nx_decimal", buf, number)
        return self.b.gep(buf, [offset]), self.b.sub(I64(20), offset)

    def output(self, inst, ptr, size):
        ok = self.runtime("nx_write", I32(1), ptr, size)
        self.guard(inst, self.b.not_(ok), "output error")

    def slot_store(self, addr, value):
        b = self.b
        b.store(value, b.bitcast(addr, value.type.as_pointer()))
        b.store(self.owner(value), b.bitcast(b.gep(addr, [I64(16)]), PTR.as_pointer()))

    def buffer(self, obj):
        return self.b.load(self.b.bitcast(self.b.gep(obj, [I64(16)]), PTR.as_pointer()))

    def slot_load(self, inst, addr):
        typ = self.module.type_of(self.fn.types[inst.dst])
        return self.b.load(self.b.bitcast(addr, typ.as_pointer()))

    def length_ptr(self, obj):
        return self.b.bitcast(self.b.gep(obj, [I64(8)]), I64.as_pointer())

    def append(self, inst, obj, stride):
        addr = self.runtime("nx_append", obj, I64(stride), I64(self.module.program.limits.heap))
        self.guard(inst, self.b.icmp_unsigned("==", addr, PTR(None)), "heap limit exceeded")
        return addr

    def container_access(self, inst, values, is_map):
        b = self.b
        obj, key = values[:2]
        size = b.load(self.length_ptr(obj))
        index = self.runtime("nx_find", obj, *self.unpack(key)) if is_map else key
        missing = b.icmp_unsigned(">=", index, size)
        if inst.op == "has":
            return b.not_(missing)
        if is_map and inst.op == "store":
            insert = self.func.append_basic_block("insert")
            update = self.func.append_basic_block("update")
            b.cbranch(missing, insert, update)
            b.position_at_end(insert)
            self.slot_store(self.append(inst, obj, 48), key)
            self.runtime("nx_index", obj, index)
            b.branch(update)
            b.position_at_end(update)
        else:
            self.guard(inst, missing, "missing map key" if is_map else "index out of bounds")
        buf = self.buffer(obj)
        offset = b.mul(index, I64(48 if is_map else 24))
        addr = b.gep(buf, [b.add(offset, I64(24)) if is_map else offset])
        if inst.op == "load":
            return self.slot_load(inst, addr)
        self.slot_store(addr, values[2])

    def fork_pair(self, inst, left, right):
        # A statically checked leaf needs no stack roots, allocation or error
        # state. Only the first scalar slot is shared with the worker.
        m, b = self.module, self.b
        fn = m.functions[inst.data]
        if inst.data not in m.workers:
            ret = I32 if m.windows else PTR
            wrapper = m.declare("thread." + inst.data, ret, PTR)
            wrapper.linkage = "internal"
            body = ir.IRBuilder(wrapper.append_basic_block("entry"))
            addr = body.bitcast(wrapper.args[0], I64.as_pointer())
            value = body.call(fn, [I32(1), PTR(None), body.load(addr)])
            body.store(value, addr)
            body.ret(ir.Constant(ret, None))
            m.workers[inst.data] = wrapper
        worker = b.bitcast(m.workers[inst.data], PTR)
        pair = self.allocate(inst, I64(48), scan=True)
        self.slot_store(pair, left)
        if m.windows:
            handle = self.runtime("CreateThread", PTR(None), I64(0), worker, pair, I32(0), PTR(None))
            bad = b.icmp_unsigned("==", handle, PTR(None))
        else:
            status = self.runtime("pthread_create", b.bitcast(self.thread,PTR), PTR(None), worker, pair)
            bad = b.icmp_signed("!=", status, I32(0))
        self.guard(inst, bad, "thread creation failed")
        second = b.call(fn, [I32(1), PTR(None), right])
        if m.windows:
            status = self.runtime("WaitForSingleObject", handle, I32(-1))
            self.runtime("CloseHandle", handle)
        else:
            status = self.runtime("pthread_join", b.load(self.thread), PTR(None))
        self.guard(inst, b.icmp_unsigned("!=", status, I32(0)), "thread join failed")
        self.slot_store(b.gep(pair,[I64(24)]), second)
        return pair

    def instruction(self, inst: Instruction, values):
        b = self.b
        op, data = inst.op, inst.data
        x = values[0] if values else None
        y = values[1] if len(values) > 1 else None
        typ = self.fn.types[inst.args[0]] if values else None
        if op == "cast":
            target = self.fn.types[inst.dst]
            if target in REALS:
                if typ in REALS:
                    return x
                return (b.uitofp if typ == "u64" else b.sitofp)(x, DOUBLE)
            if typ in INTEGERS:
                return x
            op = "to_int"
        if typ in REALS:
            if op == "neg":
                return b.fneg(x)
            if op in ("+", "-", "*", "/"):
                if op == "/":
                    self.guard(inst, b.fcmp_ordered("==", y, DOUBLE(0)), "division by zero")
                return {"+": b.fadd, "-": b.fsub, "*": b.fmul, "/": b.fdiv}[op](x, y)
            if op == "!=":
                return b.fcmp_unordered(op, x, y)
            if op in ("==", ">", ">=", "<", "<="):
                return b.fcmp_ordered(op, x, y)
        match op:
            case "const":
                if isinstance(data, bytes):
                    return self.pair(self.module.string(data), I64(len(data)), PTR(None))
                return self.module.type_of(self.fn.types[inst.dst])(data)
            case "copy":
                return x
            case "neg":
                return b.neg(x)
            case "not":
                return b.not_(x)
            case "&" | "|" | "^":
                return {"&": b.and_, "|": b.or_, "^": b.xor}[op](x, y)
            case "<<" | ">>":
                return (b.shl if op == "<<" else b.lshr if typ == "u64" else b.ashr)(x, b.and_(y, I64(63)))
            case "+":
                return b.add(x, y)
            case "-":
                return b.sub(x, y)
            case "*":
                return b.mul(x, y)
            case "/" | "%":
                self.guard(inst, b.icmp_signed("==", y, I64(0)), "division by zero")
                if typ == "u64":
                    return b.udiv(x, y) if op == "/" else b.urem(x, y)
                # LLVM sdiv/srem overflow on INT_MIN / -1. Dividing by +1
                # instead gives exactly the specified wrapped result.
                overflow = b.and_(b.icmp_signed("==", x, I64(-(2**63))),
                                  b.icmp_signed("==", y, I64(-1)))
                divisor = b.select(overflow, I64(1), y)
                return b.sdiv(x, divisor) if op == "/" else b.srem(x, divisor)
            case "<" | "<=" | ">" | ">=" | "==" | "!=":
                if typ == "u64":
                    return b.icmp_unsigned(op, x, y)
                if typ not in ("str", "char"):
                    return b.icmp_signed(op, x, y)
                a, an = self.unpack(x)
                c, cn = self.unpack(y)
                same = b.icmp_unsigned("==", an, cn)
                cmp = self.runtime("memcmp", a, c, b.select(same, an, I64(0)))
                equal = b.and_(same, b.icmp_signed("==", cmp, I32(0)))
                return equal if op == "==" else b.not_(equal)
            case "extern":
                params, result = self.module.program.externals[data]
                args = []
                for typ, value in zip(params, values):
                    if typ == "str":
                        args.extend(self.unpack(value))
                    else:
                        args.append(b.zext(value, I32) if typ == "bool" else value)
                raw = self.runtime(data, *args)
                return b.icmp_unsigned("!=", raw, I32(0)) if result == "bool" else raw
            case "capture":
                return self.slot_load(inst, b.gep(self.func.args[1], [I64(data * 24)]))
            case "address":
                return b.ptrtoint(self.module.functions[data], I64)
            case "fork_join":
                return self.fork_pair(inst, x, y)
            case "trace_calls":
                b.store(x, self.module.tracing)
            case "attempt":
                depth = self.func.args[0]
                with b.if_then(b.icmp_unsigned("<", depth, I32(self.module.program.limits.depth))):
                    old = b.load(self.module.catching)
                    b.store(I1(1), self.module.catching)
                    ret = self.module.type_of(parts(typ)[1][0])
                    signature = ir.FunctionType(ret, [I32, PTR])
                    address = b.load(b.bitcast(x, I64.as_pointer()))
                    target = b.inttoptr(address, signature.as_pointer())
                    result = b.call(target, [b.add(depth, I32(1)), x])
                    b.store(old, self.module.catching)
                    slot = b.gep(y, [I64(24)])
                    with b.if_else(b.load(self.module.failed)) as (failure, success):
                        with failure:
                            b.store(I1(0), self.module.failed)
                            self.slot_store(slot, b.load(self.module.reason))
                        with success:
                            self.slot_store(y, I64(0))
                            self.slot_store(slot, result)
            case "call" | "invoke":
                depth = self.func.args[0]
                self.guard(inst, b.icmp_unsigned(">=", depth, I32(self.module.program.limits.depth)),
                           "call depth limit exceeded")
                if op == "invoke":
                    ret = VOID if inst.dst is None else self.module.type_of(self.fn.types[inst.dst])
                    signature = ir.FunctionType(ret, [I32, PTR, *(v.type for v in values[1:])])
                    address = b.load(b.bitcast(x, I64.as_pointer()))
                    target = b.inttoptr(address, signature.as_pointer())
                    values = values[1:]
                else:
                    target = self.module.functions[data]
                env = x if op == "invoke" else PTR(None)
                result = b.call(target, [b.add(depth, I32(1)), env, *values])
                ok = self.func.append_basic_block("resume")
                failed = b.load(self.module.failed)
                if self.module.can_trace:
                    fatal = b.and_(failed, b.not_(b.load(self.module.catching)))
                    with b.if_then(b.and_(fatal, b.load(self.module.tracing))):
                        t = inst.token
                        msg = f"  at {t.path or self.module.program.path}:{t.line}:{t.column}\n".encode()
                        self.runtime("nx_write", I32(2), self.module.string(msg), I64(len(msg)))
                b.cbranch(failed, self.abort, ok)
                b.position_at_end(ok)
                return result
            case "record":
                obj = self.allocate(inst, I64(len(values) * 24), scan=True)
                for i, value in enumerate(values):
                    self.slot_store(b.gep(obj, [I64(i * 24)]), value)
                return obj
            case "getfield" | "setfield":
                addr = b.gep(x, [I64(data * 24)])
                if op == "getfield":
                    return self.slot_load(inst, addr)
                self.slot_store(addr, y)
            case "rune_count":
                return self.runtime("nx_runes", *self.unpack(x))
            case "to_float":
                return b.sitofp(x, DOUBLE)
            case "to_int":
                valid = b.and_(b.fcmp_ordered(">=", x, DOUBLE(-float(2**63))),
                               b.fcmp_ordered("<", x, DOUBLE(float(2**63))))
                self.guard(inst, b.not_(valid), "integer conversion out of range")
                return b.fptosi(x, I64)
            case "remove":
                return self.runtime("nx_remove", x, *self.unpack(y))
            case "key_at":
                self.guard(inst, b.icmp_unsigned(">=", y, b.load(self.length_ptr(x))), "index out of bounds")
                return self.slot_load(inst, b.gep(self.buffer(x), [b.mul(y, I64(48))]))
            case "container":
                return self.allocate(inst, I64(24), scan=True)
            case "len":
                if x.type == PTR:
                    return b.load(self.length_ptr(x))
                return b.extract_value(x, 1)
            case "push":
                self.slot_store(self.append(inst, x, 24), y)
            case "pop":
                size = self.length_ptr(x)
                n = b.load(size)
                self.guard(inst, b.icmp_unsigned("==", n, I64(0)), "pop from empty vector")
                index = b.sub(n, I64(1))
                b.store(index, size)
                buf = self.buffer(x)
                addr = b.gep(buf, [b.mul(index, I64(24))])
                result = self.slot_load(inst, addr)
                b.store(PTR(None), b.bitcast(b.gep(addr, [I64(16)]), PTR.as_pointer()))
                return result
            case "load" | "store" | "has" if x.type == PTR:
                return self.container_access(inst, values, typ.startswith("map["))
            case "ints":
                self.guard(inst, b.icmp_signed("<", x, I64(0)), "negative array length")
                self.guard(inst, b.icmp_unsigned(">", x, I64(self.module.program.limits.heap // 8)), "heap limit exceeded")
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
            case "bounds":
                self.guard(inst, b.or_(b.icmp_unsigned(">", x, y), b.icmp_unsigned(">", y, values[2])),
                           "slice out of bounds")
            case "slice":
                ptr, size = self.unpack(x)
                end = values[2]
                bad = b.or_(b.icmp_unsigned(">", y, end), b.icmp_unsigned(">", end, size))
                self.guard(inst, bad, "slice out of bounds")
                return self.pair(b.gep(ptr, [y]), b.sub(end, y), self.owner(x))
            case "concat":
                first, n = self.unpack(x)
                second, m = self.unpack(y)
                total = b.add(n, m)
                ptr = self.allocate(inst, total)
                self.runtime("memcpy", ptr, first, n)
                self.runtime("memcpy", b.gep(ptr, [n]), second, m)
                return self.pair(ptr, total)
            case "byte_str":
                ptr = self.allocate(inst, I64(1))
                b.store(b.trunc(x, I8), ptr)
                return self.pair(ptr, I64(1))
            case "text":
                owner = self.allocate(inst, I64(20))
                return self.pair(*self.decimal(owner, x), owner)
            case "argc":
                return b.load(self.module.argc)
            case "arg":
                self.guard(inst, b.icmp_unsigned(">=", x, b.load(self.module.argc)), "argument out of bounds")
                ptr = b.load(b.gep(b.load(self.module.argv), [x]))
                return self.pair(ptr, self.runtime("strlen", ptr), PTR(None))
            case "write_file" | "append_file":
                mode = self.module.string(b"wb" if op == "write_file" else b"ab")
                file = self.runtime("nx_open", *self.unpack(x), mode)
                self.guard(inst, b.icmp_unsigned("==", file, PTR(None)), "file write error")
                ptr, size = self.unpack(y)
                n = self.runtime("fwrite", ptr, I64(1), size, file)
                status = self.runtime("fclose", file)
                self.guard(inst, b.or_(b.icmp_signed("!=", n, size), b.icmp_signed("!=", status, I32(0))),
                           "file write error")
            case "read_into":
                file = self.runtime("nx_open", *self.unpack(x), self.module.string(b"rb"))
                with b.if_then(b.icmp_unsigned("!=", file, PTR(None))):
                    result = self.runtime("nx_file_read", file, I64(self.module.program.limits.input), I64(self.module.program.limits.heap))
                    ptr, size = self.unpack(result)
                    with b.if_then(b.icmp_unsigned("<=", size, I64(self.module.program.limits.input))):
                        self.guard(inst, b.icmp_unsigned("==", ptr, PTR(None)), "heap limit exceeded")
                        self.slot_store(y, I64(0))
                        self.slot_store(b.gep(y, [I64(24)]), self.pair(ptr, size))
            case "read" | "read_file":
                if op == "read_file":
                    file = self.runtime("nx_open", *self.unpack(x), self.module.string(b"rb"))
                    self.guard(inst, b.icmp_unsigned("==", file, PTR(None)), "file read error")
                    result = self.runtime("nx_file_read", file, I64(self.module.program.limits.input), I64(self.module.program.limits.heap))
                else:
                    result = self.runtime("nx_read", I64(self.module.program.limits.input), I64(self.module.program.limits.heap))
                ptr, size = self.unpack(result)
                self.guard(inst, b.icmp_signed("<", size, I64(0)),
                           "input error" if op == "read" else "file read error")
                self.guard(inst, b.icmp_unsigned(">", size, I64(self.module.program.limits.input)), "input limit exceeded")
                self.guard(inst, b.icmp_unsigned("==", ptr, PTR(None)), "heap limit exceeded")
                return self.pair(ptr, size)
            case "collect":
                self.runtime("nx_collect")
            case "write" | "print":
                if typ in INTEGERS:
                    self.output(inst, *self.decimal(self.scratch, x, typ == "u64"))
                elif typ in REALS:
                    name = "_snprintf" if self.module.windows else "snprintf"
                    if name not in self.module.ir.globals:
                        fmt = ir.FunctionType(I32, [PTR, I64, PTR], var_arg=True)
                        ir.Function(self.module.ir, fmt, name)
                    n = self.runtime(name, self.scratch, I64(64), self.module.string(b"%.15g"), x)
                    self.guard(inst, b.icmp_unsigned(">=", n, I32(64)), "output error")
                    self.output(inst, self.scratch, b.zext(n, I64))
                elif typ == "bool":
                    ptr = b.select(x, self.module.string(b"true"), self.module.string(b"false"))
                    self.output(inst, ptr, b.select(x, I64(4), I64(5)))
                else:
                    self.output(inst, *self.unpack(x))
                if op == "print":
                    self.output(inst, self.module.string(b"\n"), I64(1))
            case _:
                raise AssertionError(op)
