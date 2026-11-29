"""Select a compact DAG from incumbent and synthesized arithmetic recipes."""
from itertools import combinations_with_replacement

from .elf_partial import allocate, ordered, recipes
from ..constructors.elf_baselines import validate


def _operations(a, b, limit):
    high, low = max(a, b), min(a, b)
    for value, recipe in (
        (a + b, ('+', a, b)),
        (a * b, ('*', a, b)),
        (high - low, ('-', high, low)),
        (high // low if high % low == 0 else 0, ('/', high, low)),
    ):
        if 0 < value <= limit:
            yield value, recipe


def power_ladder_helpers(bases, known, value_limit, max_exponent=16):
    """Return exact repeated-power recipes for bases, bounded by puzzle values."""
    helpers = {}
    for base in sorted(set(bases)):
        if base <= 1:
            continue
        power = base
        for _ in range(2, max_exponent + 1):
            value = power * base
            if value > value_limit:
                break
            if value not in known and value not in helpers:
                helpers[value] = ('*', power, base)
            power = value
    return helpers


def power_ladder_rewrite(p, base, max_exponent=16):
    """Try strict-shortening rewrites using powers of initial values plus exact corrections."""
    validate(p, base)
    initial = set(p.starting_values)
    graph = recipes(p, base)
    best = base

    # Keep power recipes even when the incumbent can already produce that value:
    # a target may be cheaper to construct directly along the power ladder.
    powers = {}
    for seed in sorted(initial):
        if seed <= 1:
            continue
        power = seed
        for _ in range(2, max_exponent + 1):
            value = power * seed
            if value > p.value_limit:
                break
            powers.setdefault(value, ('*', power, seed))
            power = value

    for target in sorted(set(p.targets) - initial):
        incumbent_graph = graph
        donors = set(initial) | set(incumbent_graph)
        alternatives = {}
        for power, power_recipe in powers.items():
            if power == target:
                alternatives.setdefault(power_recipe, power)
                continue
            checks = (
                (target - power, ('+', power, target - power)),
                (power - target, ('-', power, power - target)),
                (target + power, ('-', target + power, power)),
            )
            for donor, recipe in checks:
                if donor in donors and donor != target and donor > 0:
                    alternatives.setdefault(recipe, power)
            if target % power == 0 and target // power in donors:
                alternatives.setdefault(('*', power, target // power), power)
            if power % target == 0 and power // target in donors:
                alternatives.setdefault(('/', power, power // target), power)
            product = target * power
            if product in donors:
                alternatives.setdefault(('/', product, power), power)

        for target_recipe, power in alternatives.items():
            if target_recipe[0] in ('+', '*'):
                target_recipe = (target_recipe[0], *sorted(target_recipe[1:]))
            incumbent_recipe = incumbent_graph.get(target)
            if incumbent_recipe and incumbent_recipe[0] in ('+', '*'):
                incumbent_recipe = (incumbent_recipe[0], *sorted(incumbent_recipe[1:]))
            if target_recipe == incumbent_recipe:
                continue
            candidate_graph = incumbent_graph.copy()
            pending = [power]
            added = set()
            while pending:
                value = pending.pop()
                if value in initial or (value in incumbent_graph and value != target):
                    continue
                if value in added:
                    continue
                recipe = powers.get(value)
                if recipe is None:
                    break
                candidate_graph[value] = recipe
                added.add(value)
                pending.extend(recipe[1:])
            else:
                candidate_graph[target] = target_recipe
                order = ordered(initial, p.targets, candidate_graph)
                if order is None:
                    continue
                code = allocate(p, candidate_graph, order)
                if code is None or len(code) >= len(best):
                    continue
                try:
                    validate(p, code)
                except (ValueError, TypeError, IndexError, ZeroDivisionError):
                    continue
                best = code
                graph = recipes(p, best)

    return best


def _candidate_graph(p, base, helper_depth, anchor_count):
    incumbent = recipes(p, base)
    seeds = set(p.starting_values)
    goals = set(p.targets) - seeds
    uses = {}
    for target in goals:
        for value in ordered(seeds, [target], incumbent):
            uses[value] = uses.get(value, 0) + 1
    anchors = sorted(seeds | set(sorted(incumbent.keys() - goals,
                                        key=lambda v: (-uses.get(v, 0), v))[:anchor_count]))
    helpers = {}
    frontier = set(anchors)
    known = seeds | incumbent.keys()
    for _ in range(helper_depth):
        next_frontier = set()
        operands = sorted(set(anchors) | frontier)
        for a in sorted(frontier):
            for b in operands:
                for value, recipe in _operations(a, b, p.value_limit):
                    if value not in known and value not in helpers:
                        helpers[value] = recipe
                        next_frontier.add(value)
        # Keep each layer bounded so candidate synthesis remains usable on
        # large practice programs.
        frontier = set(sorted(next_frontier)[:256])
        if not frontier:
            break

    # Explicitly extend geometric power sequences beyond the generic helper depth.
    for value, recipe in power_ladder_helpers(anchors, known, p.value_limit).items():
        helpers.setdefault(value, recipe)

    # Bound the CP-SAT model by retaining helpers that can directly participate in
    # rebuilding several goals from values already resident in the incumbent.
    incumbent_values = sorted(incumbent, key=lambda v: (-uses.get(v, 0), v))[:24]
    donors = set(anchors) | set(incumbent_values)
    helper_scores = {}
    for helper in helpers:
        reached = {value for other in donors
                   for value, _ in _operations(helper, other, p.value_limit)
                   if value in goals}
        if reached:
            helper_scores[helper] = len(reached)
    shortlisted = sorted(helper_scores, key=lambda v: (-helper_scores[v], v))[:128]
    retained = {}
    pending = list(shortlisted)
    while pending:
        value = pending.pop()
        if value in helpers and value not in retained:
            retained[value] = helpers[value]
            pending.extend(helpers[value][1:])
    options = {v: {r} for v, r in incumbent.items()}
    options.update({v: {r} for v, r in retained.items()})
    for a, b in combinations_with_replacement(sorted(donors | retained.keys()), 2):
        for value, recipe in _operations(a, b, p.value_limit):
            if value in goals and value not in recipe[1:]:
                options[value].add(recipe)
    return options, len(retained)

def synthesize(p, base, helper_depth=2, anchor_count=10, seconds=2.0):
    """Synthesize short helper chains, select recipes jointly, then allocate."""
    try:
        from ortools.sat.python import cp_model
    except ImportError:
        return base, 'ortools_unavailable', {'generated_helpers': 0, 'candidate_values': 0}

    validate(p, base)
    options, helper_count = _candidate_graph(p, base, helper_depth, anchor_count)
    model = cp_model.CpModel()
    active = {v: model.new_bool_var(f'active_{i}') for i, v in enumerate(options)}
    level = {v: model.new_int_var(0, len(options), f'level_{i}') for i, v in enumerate(options)}
    choices = {}
    hint = recipes(p, base)
    index = 0
    for value, recipes_for_value in options.items():
        for recipe in sorted(recipes_for_value):
            flag = model.new_bool_var(f'recipe_{index}')
            index += 1
            choices.setdefault(value, []).append((flag, recipe))
            model.add_hint(flag, int(hint.get(value) == recipe))
            for operand in set(recipe[1:]):
                if operand in active:
                    model.add(active[operand] >= flag)
                    model.add(level[operand] < level[value]).only_enforce_if(flag)
        model.add(sum(flag for flag, _ in choices[value]) == active[value])
    for target in set(p.targets) & active.keys():
        model.add(active[target] == 1)
    model.minimize(sum(active.values()))

    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 42
    solver.parameters.max_time_in_seconds = seconds
    status = solver.solve(model)
    stats = {'generated_helpers': helper_count, 'candidate_values': len(options),
             'solver_status': solver.status_name(status)}
    if status not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        return base, stats['solver_status'], stats
    selected = {v: r for v, options in choices.items() for flag, r in options
                if solver.value(flag)}
    shortest = len(selected)
    if shortest >= len(base):
        return base, stats['solver_status'], stats

    targets = list(p.targets)
    cones = {target: len(ordered(p.starting_values, [target], selected)) for target in targets}
    for goals in (targets, targets[::-1], sorted(targets, key=cones.get),
                  sorted(targets, key=cones.get, reverse=True)):
        order = ordered(p.starting_values, goals, selected)
        code = allocate(p, selected, order)
        if code is not None:
            validate(p, code)
            stats['steps'] = len(code)
            return min((base, code), key=len), stats['solver_status'], stats
    return base, 'register_limit', stats
