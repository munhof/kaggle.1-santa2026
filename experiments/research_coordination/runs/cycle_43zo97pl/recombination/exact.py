"""Branch-and-bound for single-producer arithmetic DAG selection."""
from collections import Counter, defaultdict
from time import process_time


def pool_of(graphs):
    pool = defaultdict(set)
    for graph in graphs:
        for value, (op, a, b) in graph.items():
            if op in ('+', '*') and a > b:
                a, b = b, a
            pool[value].add((op, a, b))
    return {value: tuple(sorted(rules)) for value, rules in pool.items()}


def introduces_cycle(value, rule, chosen):
    pending = list(rule[1:])
    seen = set()
    while pending:
        arg = pending.pop()
        if arg == value:
            return True
        if arg in chosen and arg not in seen:
            seen.add(arg)
            pending.extend(chosen[arg][1:])
    return False


def optimize(initial, targets, pool, incumbent, *, seconds=1.0, state_cap=100_000):
    """Certify the best node count within pool if all improving branches close."""
    deadline = process_time() + seconds
    best = incumbent
    discovered = []
    counters = Counter()
    demand = Counter(arg for rules in pool.values() for _, a, b in rules for arg in {a, b})
    proven = True

    def search(chosen, pending):
        nonlocal best, proven
        if not proven:
            return
        counters['states'] += 1
        if counters['states'] > state_cap or process_time() >= deadline:
            proven = False
            return

        # Selecting a singleton adds forced dependencies without branching.
        while pending:
            if len(chosen) + len(pending) >= len(best):
                counters['bound'] += 1
                return
            value = min(pending, key=lambda v: (len(pool.get(v, ())), -demand[v], -v))
            rules = pool.get(value, ())
            if not rules:
                counters['missing'] += 1
                return
            pending.remove(value)
            if len(rules) > 1:
                available = initial | chosen.keys() | pending
                for rule in sorted(rules, key=lambda r: (len(set(r[1:])-available),
                                                         r != best.get(value), r)):
                    if not proven:
                        return
                    if introduces_cycle(value, rule, chosen):
                        counters['cycles'] += 1
                        continue
                    next_pending = pending | (set(rule[1:]) - initial - chosen.keys())
                    search(chosen | {value: rule}, next_pending)
                return
            rule = rules[0]
            if introduces_cycle(value, rule, chosen):
                counters['cycles'] += 1
                return
            chosen[value] = rule
            pending.update(set(rule[1:]) - initial - chosen.keys())
        if len(chosen) < len(best):
            best = chosen
            discovered.append(chosen)

    search({}, set(targets)-initial)
    return best, dict(counters, proven=proven, discoveries=discovered)


def neighborhoods(pool, graph, initial, targets, width, maximum):
    """Freeze producer choices outside target cones in the current witness."""
    hits = Counter(arg for rule in graph.values() for arg in set(rule[1:]))
    alternatives = [v for v in graph if len(pool[v]) > 1]
    for root in sorted(alternatives, key=lambda v: (-hits[v], -v))[:maximum]:
        stack = [root]
        seen, mutable = set(), set()
        while stack and len(mutable) < width:
            value = stack.pop()
            if value in seen or value in initial:
                continue
            seen.add(value)
            if len(pool[value]) > 1:
                mutable.add(value)
            stack.extend(sorted(set(graph[value][1:]) - initial))
        for value in alternatives:
            if len(mutable) >= width:
                break
            mutable.add(value)
        if mutable:
            yield {value: (graph[value],) if value in graph and value not in mutable else choices
                   for value, choices in pool.items()}
