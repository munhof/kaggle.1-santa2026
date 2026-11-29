"""Online arithmetic construction from seeds. Ranking estimates are heuristic."""
import random
from collections import Counter
from functools import lru_cache

from elf_calculator.constructors.elf_baselines import validate
from scripts.tail_cross import compile_graph

STRATEGIES = ('individual', 'ordering', 'shared', 'residual', 'multiplicative', 'hybrid')


def construct(puzzle, strategy='hybrid', seed=0, physical=True):
    if strategy not in STRATEGIES:
        raise ValueError(strategy)
    rng = random.Random(seed)
    regs = list(puzzle.starting_values) + [None] * (48 - len(puzzle.starting_values))
    available = set(puzzle.starting_values)
    goals = list(dict.fromkeys(puzzle.targets))
    remaining = set(goals) - available
    code, graph = [], {}
    one_dest = None
    used_one = 1 in remaining
    radix = rng.choice([4, 8, 16]) if strategy != 'individual' else 2
    if not remaining:
        return []
    # 1 must itself be synthesized. Preserve a free destination when possible.
    if 1 not in available:
        src = regs[0]
        dest = regs.index(None) if None in regs else 47
        one_dest = dest
        regs[dest] = 1
        graph[1] = ('/', src, src)
        code.append(['/', 0, 0, dest])
        if physical:
            available = set(regs) - {None}
        else:
            available.add(1)
        remaining.discard(1)

    @lru_cache(maxsize=4096)
    def template(v):
        if v == 1:
            return ()
        q, d = divmod(v, radix if v >= radix * 2 else 2)
        base = radix if v >= radix * 2 else 2
        pivot = q * base
        result = []
        if base == 2:
            result.extend(template(q))
            result.append((pivot, '+', q, q))
        else:
            result.extend(template(base))
            result.extend(template(q))
            result.append((pivot, '*', q, base))
        if d:
            result.extend(template(d))
            result.append((v, '+', pivot, d))
        return tuple(result)

    def trim(path, target):
        needed = {target} - available
        chosen = []
        for v, op, a, b in reversed(path):
            if v in needed:
                needed.remove(v)
                needed.update({a, b} - available)
                chosen.append((v, op, a, b))
        return list(reversed(chosen)) if not needed else None

    while remaining:
        targets = [next(v for v in goals if v in remaining)] if strategy == 'individual' else sorted(remaining)
        if len(targets) > 6:
            targets = rng.sample(targets, 6)
        candidates = []
        anchors = sorted(available)
        # Keep the logical ablation's unlimited bank from dominating compute.
        if len(anchors) > 64:
            anchors = sorted(rng.sample(anchors, 64))
        for t in targets:
            paths = [template(t)]
            if strategy != 'individual':
                for a in anchors:
                    for op, b in (('+', t-a), ('-', a-t), ('*', t//a if t%a == 0 else 0),
                                  ('/', a//t if a%t == 0 else 0)):
                        if b in available:
                            paths.append(((t, op, a, b),))
            if strategy in ('residual', 'hybrid'):
                for a in sorted(anchors, key=lambda x: abs(x-t))[:3]:
                    diff = abs(t-a)
                    if diff:
                        paths.append(template(diff) + ((t, '+' if t>a else '-', a, diff),))
            if strategy in ('multiplicative','hybrid'):
                for a in sorted((v for v in anchors if 1<v<t and t%v==0),reverse=True)[:3]:
                    paths.append(template(t//a) + ((t, '*', a, t//a),))
            for path in paths:
                ops = trim(path, t)
                if not ops:
                    continue
                emitted = {step[0] for step in ops}
                # Credit actual missing prefix instructions removable from one
                # other goal's radix recipe if this path is chosen.
                credit = 0
                if strategy in ('hybrid','shared') and len(targets)>1:
                    other = next(u for u in targets if u != t)
                    prefix = trim(template(other), other) or []
                    credit = len({s[0] for s in prefix} & emitted)
                cost = len(ops) - 0.45*credit
                candidates.append((cost + rng.random()*0.9, ops))
        _, ops = min(candidates, key=lambda item:item[0])
        uses = Counter(x for _,_,a,b in ops for x in (a,b))
        for v, op, a, b in ops:
            uses[a] -= 1
            uses[b] -= 1
            if physical:
                i,j = regs.index(a), regs.index(b)
                used_one |= 1 in (a, b)
                if None in regs:
                    dest = regs.index(None)
                else:
                    # Reserve 1 and operands scheduled later in this prefix.
                    slots = [k for k,x in enumerate(regs) if x!=1 and uses[x]<=0]
                    dest = max(slots, key=lambda k:(regs[k]>radix, regs[k].bit_length()))
                regs[dest] = v
                available = set(regs) - {None}
                code.append([op,i,j,dest])
            else:
                available.add(v)
            graph.setdefault(v, (op,a,b))
            remaining.discard(v)
    if not physical:
        entry = list(puzzle.starting_values) + [None]*(48-len(puzzle.starting_values))
        code = compile_graph(entry, goals, graph, weighted=False, reorder=False)[0]
    if physical and one_dest is not None and not used_one:
        code = code[1:]
    validate(puzzle, code)
    return code
