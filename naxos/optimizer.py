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


def optimize(program):
    return replace(program, functions={
        name: replace(fn, code=prune(list(fold(fn)))) for name, fn in program.functions.items()
    })
