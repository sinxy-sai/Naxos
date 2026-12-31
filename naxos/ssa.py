"""Reachable CFG, liveness, dominators and typed SSA over virtual registers."""

from dataclasses import dataclass, field

from .bytecode import BRANCHES, Function


@dataclass
class Block:
    start: int
    end: int
    successors: tuple
    predecessors: set = field(default_factory=set)
    live_in: set = field(default_factory=set)
    live_out: set = field(default_factory=set)
    dominators: set = field(default_factory=set)
    phis: dict = field(default_factory=dict)
    instructions: list = field(default_factory=list)


def graph(fn: Function):
    code = fn.code
    leaders = {0, len(code)}
    for pc, op in enumerate(code):
        if op.op in BRANCHES:
            leaders.add(op.data)
        if op.op in BRANCHES or op.op == "ret":
            leaders.add(pc+1)
    blocks = {-1: Block(-1, 0, (0,))}
    ordered = sorted(leaders)
    for start, end in zip(ordered, ordered[1:]):
        last = code[end-1]
        edges = [last.data] if last.op in BRANCHES else []
        if last.op not in ("jump", "ret") and end not in edges:
            edges.append(end)
        blocks[start] = Block(start, end, tuple(edges))
    work, reachable = [-1], set()
    while work:
        start = work.pop()
        if start in reachable:
            continue
        reachable.add(start)
        for succ in blocks[start].successors:
            blocks[succ].predecessors.add(start)
            work.append(succ)
    return {k: v for k, v in blocks.items() if k in reachable}


def liveness(fn, blocks):
    """Solve IN = USE union (OUT minus DEF) to a backwards fixed point."""
    uses, defs = {}, {}
    for start, b in blocks.items():
        uses[start], defs[start] = set(), set()
        if start == -1:
            defs[start].update(range(fn.arity))
        else:
            for inst in fn.code[start:b.end]:
                uses[start].update(set(inst.args) - defs[start])
                if inst.dst is not None:
                    defs[start].add(inst.dst)
    work = list(blocks)
    while work:
        start = work.pop()
        b = blocks[start]
        b.live_out = set().union(*(blocks[s].live_in for s in b.successors))
        incoming = uses[start] | (b.live_out - defs[start])
        if incoming != b.live_in:
            b.live_in = incoming
            work.extend(b.predecessors)


def dominance(blocks):
    for k, b in blocks.items():
        b.dominators = {-1} if k == -1 else set(blocks)
    changed = True
    while changed:
        changed = False
        for k, b in blocks.items():
            if k == -1:
                continue
            common = set.intersection(*(blocks[p].dominators for p in b.predecessors))
            if common | {k} != b.dominators:
                b.dominators = common | {k}
                changed = True


def convert(fn):
    """Use block arguments at live joins. Resolve back edges after renaming."""
    blocks = graph(fn)
    liveness(fn, blocks)
    dominance(blocks)
    outgoing = {-1: {r: f"r{r}.arg" for r in range(fn.arity)}}
    work = [0]
    while work:
        start = work.pop()
        if start in outgoing:
            continue
        b = blocks[start]
        if len(b.predecessors) == 1:
            pred = next(iter(b.predecessors))
            names = {r: outgoing[pred][r] for r in b.live_in}
        else:
            names = {r: f"r{r}.phi{start}" for r in sorted(b.live_in)}
            b.phis = {r: {} for r in names}
        for pc in range(start, b.end):
            op = fn.code[pc]
            args = tuple(names[r] for r in op.args)
            dst = None
            if op.dst is not None:
                dst = names[op.dst] = f"r{op.dst}.{pc}"
            b.instructions.append((dst, op, args))
        outgoing[start] = names
        work.extend(reversed(b.successors))
    for b in blocks.values():
        for r in b.phis:
            b.phis[r] = {p: outgoing[p][r] for p in sorted(b.predecessors)}
    return blocks


def listing(program):
    lines = []
    for fn in program.functions.values():
        args = ", ".join(f"r{i}.arg:{fn.types[i]}" for i in range(fn.arity))
        lines.append(f"fn {fn.name}({args}) -> {fn.result}")
        for k, b in convert(fn).items():
            label = "entry" if k == -1 else f"B{k}"
            succ = ", ".join(f"B{x}" for x in b.successors)
            lines.append(f"{label} -> [{succ}]  live-in={sorted(b.live_in)} live-out={sorted(b.live_out)}")
            for r, inputs in b.phis.items():
                values = ", ".join(f"{'entry' if p == -1 else 'B'+str(p)}: {v}" for p,v in inputs.items())
                lines.append(f"  r{r}.phi{k}:{fn.types[r]} = phi({values})")
            for dst, op, operands in b.instructions:
                lhs = f"{dst}:{fn.types[op.dst]} = " if dst else ""
                values = list(operands)
                if op.data is not None:
                    values.append(f"B{op.data}" if op.op in BRANCHES else repr(op.data))
                lines.append(f"  {lhs}{op.op} {', '.join(values)}".rstrip())
    return "\n".join(lines)+"\n"


def lifetimes(fn):
    """Live inputs at each instruction and last uses to clear on normal return."""
    blocks = graph(fn)
    liveness(fn, blocks)
    inputs, releases = {}, {}
    for start, b in blocks.items():
        if start == -1:
            continue
        live = b.live_out.copy()
        for pc in reversed(range(start, b.end)):
            inst = fn.code[pc]
            used = set(inst.args)
            if inst.dst is not None:
                used.add(inst.dst)
            releases[pc] = used - live
            live.discard(inst.dst)
            live.update(inst.args)
            inputs[pc] = live.copy()
    return inputs, releases
