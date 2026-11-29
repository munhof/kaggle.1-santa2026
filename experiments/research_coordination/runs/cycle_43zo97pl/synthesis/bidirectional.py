"""Synthesize up to three producers around a rooted dependency cut."""
from collections import defaultdict
from itertools import combinations_with_replacement, islice
from math import isqrt
from time import process_time

from elf_calculator.constructors.elf_baselines import validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from scripts.experimental_recipe_transfer import _operations


def inverse(goal, anchor, limit):
    """Yield each positive in-range missing operand and its ordered operation."""
    candidates = [
        (goal - anchor, '+', False),
        (goal + anchor, '-', True),
        (anchor - goal, '-', False),
        (goal * anchor, '/', True),
    ]
    if goal % anchor == 0:
        candidates.append((goal // anchor, '*', False))
    if anchor % goal == 0:
        candidates.append((anchor // goal, '/', False))
    seen = set()
    for value, op, unknown_first in candidates:
        if not 1 <= value <= limit:
            continue
        a, b = (value, anchor) if unknown_first else (anchor, value)
        row = (value, (op, a, b))
        if row not in seen:
            seen.add(row)
            yield row


def repeated(goal):
    """Return nonconstant producers whose two operands coincide."""
    if goal % 2 == 0:
        yield goal // 2, ('+', goal // 2, goal // 2)
    root = isqrt(goal)
    if root * root == goal:
        yield root, ('*', root, root)


def witnesses(goal, anchors, limit, max_cost, frozen, deadline=float('inf'),
              forward_anchors=None):
    """Join one forward layer with inverse dependencies from the output."""
    seed = set(anchors)
    backward = {}
    for a in anchors:
        for unknown, rule in inverse(goal, a, limit):
            if unknown in seed:
                yield {goal: rule}
            elif unknown != goal and unknown not in frozen:
                backward.setdefault(unknown, rule)
    for unknown, rule in repeated(goal):
        if unknown != goal and unknown not in frozen:
            backward.setdefault(unknown, rule)
    if max_cost < 2:
        return

    forward = {}
    expansion_seeds = anchors if forward_anchors is None else forward_anchors
    for a, b in combinations_with_replacement(expansion_seeds, 2):
        for value, rule in _operations(a, b, limit):
            if value != goal and value not in seed and value not in frozen:
                forward.setdefault(value, rule)
    for intermediate in sorted(backward.keys() & forward.keys()):
        yield {intermediate: forward[intermediate], goal: backward[intermediate]}
    if max_cost < 3:
        return

    # Two disjoint one-step subexpressions may meet at the root.
    for right in forward:
        if process_time() >= deadline:
            return
        for left, rule in inverse(goal, right, limit):
            if left in forward and left != right:
                yield {left: forward[left], right: forward[right], goal: rule}
    # One backward step to a private intermediate, then a second inverse step.
    for middle, rule in backward.items():
        if process_time() >= deadline:
            return
        for anchor in expansion_seeds:
            for last, producer in inverse(middle, anchor, limit):
                if last in forward and last != middle:
                    yield {last: forward[last], middle: producer, goal: rule}
        for last, producer in repeated(middle):
            if last in forward and last != middle:
                yield {last: forward[last], middle: producer, goal: rule}


def exclusive_cone(root, graph, users, targets):
    """Collect ancestors that lose their last consumer when root is replaced."""
    removed = {root}
    pending = list(graph[root][1:])
    while pending:
        value = pending.pop()
        if (value not in graph or value in targets or value in removed
                or not users[value].issubset(removed)):
            continue
        removed.add(value)
        pending.extend(graph[value][1:])
    return removed


def descendants(root, users):
    seen = {root}
    pending = [root]
    while pending:
        for consumer in sorted(users[pending.pop()] - seen):
            seen.add(consumer)
            pending.append(consumer)
    return seen


def optimize(p, original, seconds, rounds=2, forward_cap=28, limit_per_root=8):
    started = process_time()
    deadline = started + seconds
    validate(p, original)
    program = original
    graph = recipes(p, program)
    targets = set(p.targets)
    seeds = set(p.starting_values)
    order = ordered(seeds, p.targets, graph)
    graph = {v: graph[v] for v in order}
    attempt_logs = []
    roots_count = 0
    for _ in range(rounds):
        users = defaultdict(set)
        for v, (_, a, b) in graph.items():
            users[a].add(v)
            users[b].add(v)
        cones = [(v, exclusive_cone(v, graph, users, targets)) for v in order]
        cones.sort(key=lambda x: -len(x[1]))
        winning_code, winning_graph, winning_order = program, graph, order
        for root, removed in cones:
            if len(removed) < 2 or process_time() >= deadline:
                break
            roots_count += 1
            frozen = graph.keys() - removed
            usable = frozen - descendants(root, users)
            anchors = sorted(seeds | usable)
            boundary = {x for node in removed for x in graph[node][1:]} - removed
            # First prioritize producers already consumed by the deleted region;
            # then reused producers and values close to the requested root.
            preferred = sorted(anchors, key=lambda x: (x not in boundary, x not in seeds,
                                                         -len(users[x]), abs(root-x), x))
            goal_patches = witnesses(root, anchors, p.value_limit, min(3, len(removed)-1),
                                     frozen, deadline, preferred[:forward_cap])
            seen = set()
            checks = 0
            for patch in goal_patches:
                signature = tuple(sorted((v, *rule) for v, rule in patch.items()))
                if signature in seen:
                    continue
                if process_time() >= deadline or checks >= limit_per_root:
                    break
                seen.add(signature)
                checks += 1
                challenger = graph | patch
                reordered = ordered(seeds, p.targets, challenger)
                event = dict(root=root, patch=signature, removed=len(removed),
                             anchors=len(anchors), length_before=len(program),
                             dag_before=len(order), dag_after=len(reordered) if reordered is not None else None)
                if reordered is None or len(reordered) >= len(order):
                    attempt_logs.append(dict(event, status='no_dag_reduction'))
                    continue
                live = {v: challenger[v] for v in reordered}
                candidate, stats = select_schedule(p, program, live)
                attempt_logs.append(dict(event, status='shorter' if len(candidate) < len(program) else 'fallback',
                                         length_after=len(candidate), schedule=stats))
                if len(candidate) < len(winning_code):
                    winning_code, winning_graph, winning_order = candidate, live, reordered
        if len(winning_code) >= len(program):
            break
        program, graph, order = winning_code, winning_graph, winning_order
    validate(p, program)
    candidate_dag = [(v, *graph[v]) for v in order] if len(program) < len(original) else None
    return program, dict(saved=len(original)-len(program), roots=roots_count,
                         before=len(original), after=len(program), cpu=process_time()-started,
                         deadline_hit=process_time() >= deadline, attempts=attempt_logs,
                         winning_dag=candidate_dag)
