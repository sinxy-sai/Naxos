"""Local optimizations on typed instructions, before VM or LLVM emission."""

from dataclasses import replace
import operator

from .bytecode import BRANCHES, Instruction
from .vm import signed


OPS = {"+": operator.add, "-": operator.sub, "*": operator.mul, "neg": operator.neg,
       "not": operator.not_, "==": operator.eq, "!=": operator.ne, "<": operator.lt,
       ">": operator.gt, "<=": operator.le, ">=": operator.ge, "copy": lambda x: x}


def fold(fn):
    """Forget facts at every possible join. Preserve all traps and allocations."""
    targets = {inst.data for inst in fn.code if inst.op in BRANCHES}
    constants = {}
    for pc, inst in enumerate(fn.code):
        if pc in targets:
            constants.clear()
        op, args, dst = inst.op, inst.args, inst.dst
        if op in OPS and all(r in constants for r in args):
            value = OPS[op](*(constants[r] for r in args))
            if type(value) is int:
                value = signed(value)
            inst = Instruction(inst.token, "const", dst, (), value)
        if op in ("br_false", "br_true") and args[0] in constants:
            taken = constants[args[0]] == (op == "br_true")
            inst = Instruction(inst.token, "jump", data=inst.data if taken else pc + 1)
        if dst is not None:
            constants.pop(dst, None)
            if inst.op == "const" and fn.types[dst] in ("int", "bool"):
                constants[dst] = inst.data
        if op in BRANCHES or op == "ret":
            constants.clear()
        yield inst


def prune(code):
    # Keep instructions with side effects even if their result is unused.
    reachable, work = set(), [0]
    while work:
        pc = work.pop()
        if pc in reachable:
            continue
        reachable.add(pc)
        inst = code[pc]
        if inst.op in BRANCHES:
            work.append(inst.data)
        if inst.op not in ("ret", "jump"):
            work.append(pc + 1)
    used = {r for pc in reachable for r in code[pc].args}
    remap, result = {}, []
    for pc, inst in enumerate(code):
        remap[pc] = len(result)
        if pc not in reachable or (inst.op == "const" and inst.dst not in used):
            continue
        if inst.op != "jump" or inst.data != pc + 1:
            result.append(inst)
    return [replace(i, data=remap[i.data]) if i.op in BRANCHES else i for i in result]


def optimize(program, level=1):
    if level >= 3:
        program = replace(program, functions={
            name: hoist(expand(fn, program.functions)) for name, fn in program.functions.items()
        })
    return replace(program, functions={
        name: replace(fn, code=prune(list(fold(fn)))) for name, fn in program.functions.items()
    })


PURE = set(OPS) | {"const", "&", "|", "^", "<<", ">>"}


def expand(fn, functions):
    """Inline small straight-line leaves and reuse the frame for direct tail calls."""
    types = fn.types.copy()
    out, targets = [], {}
    for pc, inst in enumerate(fn.code):
        targets[pc] = len(out)
        if inst.op != "call":
            out.append(inst)
            continue
        target = functions[inst.data]
        tail = fn.code[pc+1] if pc+1 < len(fn.code) else None
        if (target is fn and inst.dst is not None and tail and tail.op == "ret"
                and tail.args == (inst.dst,)):
            # Parallel assignment is required for e.g. swap(b, a).
            base = len(types)
            for r in inst.args:
                out.append(Instruction(inst.token, "copy", len(types), (r,)))
                types.append(fn.types[r])
            for i in range(fn.arity):
                out.append(Instruction(inst.token, "copy", i, (base+i,)))
            out.append(Instruction(inst.token, "jump", data=0))
        elif (target is not fn and inst.dst is not None and len(target.code) <= 10
              and target.code[-1].op == "ret" and all(
                  x.op in PURE and x.dst >= target.arity for x in target.code[:-1])):
            registers = [*inst.args]
            for typ in target.types[target.arity:]:
                registers.append(len(types))
                types.append(typ)
            for x in target.code[:-1]:
                out.append(replace(x, dst=registers[x.dst], args=tuple(registers[i] for i in x.args)))
            result = registers[target.code[-1].args[0]]
            out.append(Instruction(inst.token, "copy", inst.dst, (result,)))
        else:
            out.append(inst)
    code = [replace(x, data=targets[x.data]) if x.op in BRANCHES else x for x in out]
    return replace(fn, types=types, code=prune(code))


def hoist(fn):
    """Move nontrapping, single-definition computations into existing preheaders."""
    from collections import Counter
    from .ssa import graph, dominance, liveness

    blocks = graph(fn)
    dominance(blocks)
    liveness(fn, blocks)
    defs = Counter(i.dst for i in fn.code)
    before, moved = {}, set()
    for header, block in blocks.items():
        back = {p for p in block.predecessors if header in blocks[p].dominators}
        outside = block.predecessors - back
        if not back or len(outside) != 1:
            continue
        pre = blocks[next(iter(outside))]
        if pre.start < 0 or pre.successors != (header,) or pre.end != header:
            continue
        if fn.code[pre.end-1].op in BRANCHES:
            continue
        natural = {header}
        work = list(back)
        while work:
            k = work.pop()
            if k not in natural:
                natural.add(k)
                work.extend(blocks[k].predecessors)
        inside = sorted(pc for k in natural for pc in range(k, blocks[k].end))
        varying = {fn.code[pc].dst for pc in inside}
        for pc in inside:
            i = fn.code[pc]
            if (pc not in moved and i.op in PURE and defs[i.dst] == 1
                    and i.dst not in block.live_in and not varying.intersection(i.args)):
                before.setdefault(header, []).append(i)
                moved.add(pc)
                varying.remove(i.dst)
    out, targets = [], {}
    for pc, i in enumerate(fn.code):
        out.extend(before.get(pc, ()))
        targets[pc] = len(out)
        if pc not in moved:
            out.append(i)
    return replace(fn, code=[replace(i, data=targets[i.data]) if i.op in BRANCHES else i for i in out])
