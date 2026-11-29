"""Shared checkpoints sought by exact inverse arithmetic over live DAG values."""
from collections import Counter, defaultdict
from itertools import combinations_with_replacement
from time import process_time

from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_recipe_synthesis import _operations
from elf_calculator.optimizers.elf_schedule_select import select_schedule


def inverse_rules(target, anchor, limit):
    candidates = [
        (target - anchor, ('+', target - anchor, anchor)),
        (target + anchor, ('-', target + anchor, anchor)),
        (anchor - target, ('-', anchor, anchor - target)),
        (target * anchor, ('/', target * anchor, anchor)),
    ]
    if target % anchor == 0:
        candidates.append((target // anchor, ('*', target // anchor, anchor)))
    if anchor % target == 0:
        candidates.append((anchor // target, ('/', anchor, anchor // target)))
    for checkpoint, rule in candidates:
        if 1 <= checkpoint <= limit and checkpoint != target and anchor != target:
            yield checkpoint, rule


def descendants(graph, roots):
    users = defaultdict(set)
    for value, rule in graph.items():
        for operand in rule[1:]:
            users[operand].add(value)
    deps = {}
    for root in roots:
        seen = set()
        pending = list(users[root])
        while pending:
            value = pending.pop()
            if value not in seen:
                seen.add(value)
                pending.extend(users[value] - seen)
        deps[root] = seen
    return deps


def optimize_shared(p, incumbent, *, seconds=1, max_trials=72):
    started = process_time()
    seeds = set(p.starting_values)
    targets = set(p.targets) - seeds
    old = recipes(p, incumbent)
    live = ordered(seeds, sorted(targets), old)
    graph = {v:old[v] for v in live}
    values = seeds | graph.keys()
    downstream = descendants(graph, targets)
    intrinsic_cycle_filtered = 0
    consumers = Counter(a for rule in graph.values() for a in rule[1:])
    alt = defaultdict(dict)

    def priority(value):
        return int(value in seeds or value in targets), consumers[value]

    for target in sorted(targets):
        if process_time() - started >= seconds:
            break
        for anchor in sorted(values):
            for checkpoint, rule in inverse_rules(target, anchor, p.value_limit):
                if anchor in downstream[target] or checkpoint in downstream[target]:
                    intrinsic_cycle_filtered += 1
                    continue
                if rule == graph[target] or (rule[0] in ('*','+') and
                                              (rule[0],rule[2],rule[1]) == graph[target]):
                    continue
                previous = alt[checkpoint].get(target)
                if previous is None or priority(anchor) > previous[0]:
                    alt[checkpoint][target] = (priority(anchor), rule)

    pools = {c:r for c,r in alt.items() if len(r) >= 2 and c not in r}
    novel = pools.keys() - values
    producers = {}
    for a,b in combinations_with_replacement(sorted(values),2):
        for checkpoint, rule in _operations(a,b,p.value_limit):
            if checkpoint in novel:
                surviving = sum(a != t and b != t and
                                a not in downstream[t] and b not in downstream[t]
                                for t in pools[checkpoint])
                if surviving < 2:
                    continue
                score = surviving, tuple(sorted((priority(a), priority(b))))
                if checkpoint not in producers or score > producers[checkpoint][0]:
                    producers[checkpoint] = score, rule

    stats = Counter(candidates=0, checkpoints=len(pools), reachable_checkpoints=0,
                    intrinsic_cycle_filtered=intrinsic_cycle_filtered,
                    cyclic=0, lower_bound=0, compiled=0, expired=0)
    supported = sorted(pools.keys() & (values | producers.keys()),
                       key=lambda c:(-(len(pools[c]) - int(c not in values)), c not in values, c))
    stats['reachable_checkpoints'] = len(supported)
    best = incumbent
    winner = None
    for checkpoint in supported:
        if process_time() - started >= seconds:
            stats['expired'] = 1
            break
        if stats['candidates'] >= max_trials:
            break
        patch = {}
        if checkpoint in producers:
            patch[checkpoint] = producers[checkpoint][1]
        # Keep the largest valid subset in deterministic target order. Cyclic
        # replacement of a producer must leave the last valid subset intact.
        dropped = 0
        for target, (_, rule) in sorted(pools[checkpoint].items()):
            # Individually independent operands can still form cycles after
            # simultaneous rewrites.
            trial = graph | patch | {target:rule}
            if ordered(seeds, p.targets, trial) is None:
                stats['cyclic'] += 1
                continue
            patch[target] = rule
            dropped += 1
        if dropped < 2:
            continue
        stats['candidates'] += 1
        trial = graph | patch
        order = ordered(seeds, p.targets, trial)
        if len(order) >= len(best):
            stats['lower_bound'] += 1
            continue
        code, schedule = select_schedule(p, incumbent, {v:trial[v] for v in order})
        stats['compiled'] += 1
        if len(code) < len(best):
            winner = dict(checkpoint=checkpoint, added=checkpoint not in values,
                          rewritten_targets=dropped, scheduler=schedule['winner'],
                          original_dag=len(graph), new_dag=len(order))
            best = code
    return best, dict(stats, winning_patch=winner)
