"""In-memory experiments on single-leaf arithmetic DAGs. No dataset or CLI defaults."""
from collections import Counter
from dataclasses import dataclass
from itertools import combinations_with_replacement, product
from time import process_time

from elf_calculator.constructors.elf_baselines import validate
from elf_calculator.optimizers.elf_a4 import _apply
from elf_calculator.optimizers.elf_partial import ordered, recipes
from scripts.cross_puzzle_segments import _allocate_candidate, _transfer, recombine_segments


def observe_exact(p, base, donors, max_roots=16, max_trials=3000, on_root=None):
    """Run the original search, observing prefilters for donors it actually visits."""
    initial = set(p.starting_values)
    own = recipes(p, base)
    live = set(ordered(initial, p.targets, own))
    uses = Counter(x for v in live for x in set(own[v][1:]))
    extra = Counter(truncated_roots=0, absent_roots=0, identical_roots=0,
                    incompatible_inputs=0, retained_roots=0)

    def observed():
        for donor_id, graph in donors:
            if donor_id != p.id:
                common = live & graph.keys()
                extra['absent_roots'] += len(live) - len(common)
                ranks = []
                for root in common:
                    if own[root] == graph[root]:
                        extra['identical_roots'] += 1
                        continue
                    patch = _transfer(root, graph, own, initial)
                    if patch is None:
                        extra['incompatible_inputs'] += 1
                    else:
                        ranks.append((-uses[root], len(patch), root))
                feasible = len(ranks)
                if on_root is not None:
                    for rank, (_, _, root) in enumerate(sorted(ranks), start=1):
                        on_root((donor_id, root, rank, rank <= max_roots))
                extra['retained_roots'] += min(feasible, max_roots)
                extra['truncated_roots'] += max(0, feasible - max_roots)
            yield donor_id, graph

    stats = {}
    code, _ = recombine_segments(p, base, observed(), max_trials, max_roots, stats)
    # Patches from one donor always agree on common producers.
    stats['duplicates'] = stats['shared_groups'] - stats['trials']
    stats['cycles'] = stats['trials'] - stats['valid_graphs']
    return code, dict(stats, **extra)


def checked(op, a, b, limit):
    if op not in ('+', '-', '*', '/'):
        raise ValueError('unknown_operation')
    value = _apply(op, a, b)
    if value is None:
        raise ValueError('inexact_division')
    if not 1 <= value <= limit:
        raise ValueError('out_of_range')
    return value


@dataclass(frozen=True)
class Template:
    # Donor values serve as local node identifiers; evaluation never renames these keys.
    leaf: int
    nodes: tuple
    fixed: frozenset

    @property
    def signature(self):
        labels = {v: ('constant', v) for v in self.fixed}
        labels[self.leaf] = ('parameter',)
        for v, op, a, b in self.nodes:
            children = (labels[a], labels[b])
            if op in ('+', '*'):
                children = sorted(children)
            labels[v] = (op, *children)
        return labels[self.nodes[-1][0]]

    def evaluate(self, binding, limit):
        values = {v: v for v in self.fixed}
        values[self.leaf] = binding
        if any(type(v) is not int or not 1 <= v <= limit for v in values.values()):
            raise ValueError('out_of_range')
        patch = {}
        for node, op, left, right in self.nodes:
            a, b = values[left], values[right]
            result = checked(op, a, b, limit)
            values[node] = result
            # Preserve an already materialized value (including identity operations).
            if result not in (a, b):
                patch.setdefault(result, (op, a, b))
        return result, patch

    def required_input(self, target, limit):
        """Invert a single dependent path. None denotes a branching constraint."""
        dependent = {self.leaf}
        rules = {}
        for node, op, a, b in self.nodes:
            if a in dependent or b in dependent:
                dependent.add(node)
                rules[node] = (op, a, b)
        node = self.nodes[-1][0]
        while node != self.leaf:
            op, a, b = rules[node]
            if a in dependent and b in dependent:
                return None
            left = a in dependent
            c = b if left else a
            node = a if left else b
            if op == '+':
                target -= c
            elif op == '-':
                target = target+c if left else c-target
            elif op == '*':
                target = checked('/', target, c, limit)
            elif left:
                target *= c
            else:
                target = checked('/', c, target, limit)
            if not 1 <= target <= limit:
                raise ValueError('out_of_range')
        return target


def templates(graph, root):
    """Enumerate connected producer cuts, expanding one frontier value at a time."""
    pending = [frozenset([root])]
    seen = set()
    while pending:
        cut = pending.pop()
        if cut in seen:
            continue
        seen.add(cut)
        sub = {v: graph[v] for v in cut}
        leaves = {a for _, x, y in sub.values() for a in (x, y)} - cut
        order = ordered(leaves, [root], sub)
        if order is None:
            continue
        if len(cut) >= 2:
            nodes = tuple((v, *sub[v]) for v in order)
            for leaf in sorted(leaves):
                yield Template(leaf, nodes, frozenset(leaves-{leaf}))
        if len(cut) < 4:
            pending.extend(cut | {v} for v in sorted(leaves & graph.keys(), reverse=True))


def _operations(a, b, limit):
    lo, hi = sorted((a, b))
    for v, op, x, y in ((lo+hi, '+', lo, hi), (lo*hi, '*', lo, hi),
                         (hi-lo, '-', hi, lo)):
        if 0 < v <= limit:
            yield v, (op, x, y)
    if hi % lo == 0 and hi//lo <= limit:
        yield hi//lo, ('/', hi, lo)


def adapters(anchors, limit, depth=2, target=None):
    """Yield (binding, producer map) by cost, retaining distinct dependency paths."""
    if depth not in (0, 1, 2):
        raise ValueError('depth must be 0, 1 or 2')
    available = set(anchors)
    if any(type(v) is not int or not 1 <= v <= limit for v in available):
        raise ValueError('out_of_range')
    anchors = sorted(available)
    for v in anchors:
        if target is None or target == v:
            yield v, {}
    if depth == 0:
        return
    layer = []
    for a, b in combinations_with_replacement(anchors, 2):
        for v, recipe in _operations(a, b, limit):
            if v in available:
                continue
            if target is None or v == target:
                yield v, {v: recipe}
            if depth == 2:
                layer.append((v, recipe))
    for (v, recipe), anchor in product(layer, anchors):
        for w, second in _operations(v, anchor, limit):
            if w in available or w == v:
                continue
            if target is None or w == target:
                yield w, {v: recipe, w: second}


def evaluate_patch(p, base, patch):
    validate(p, base)
    own = recipes(p, base)
    initial = set(p.starting_values)
    baseline_nodes = len(ordered(initial, p.targets, own))
    return _evaluate_patch(p, base, patch, initial, own, baseline_nodes)


def _evaluate_patch(p, base, patch, initial, own, baseline_nodes, diagnostics=False,
                    compiler_mode='C0'):
    graph = own | patch
    event = dict(baseline_nodes=baseline_nodes,
                 candidate_nodes=None, instructions_before=len(base), instructions_after=None,
                 net_savings=None, allocation_valid=None, program_valid=None,
                 cpu_compilation=None, cpu_replay_validation=None)

    def reject(reason):
        return None, dict(event, reason=reason)

    try:
        order = ordered(initial, p.targets, graph)
    except KeyError:
        return reject('missing_dependency')
    if order is None:
        return reject('cycle')
    event['candidate_nodes'] = len(order)
    for v in order:
        op, a, b = graph[v]
        try:
            if checked(op, a, b, p.value_limit) != v:
                return reject('wrong_value')
        except ValueError as exc:
            return reject(str(exc))
    if len(order) >= len(base):
        return reject('no_structural_reduction')
    strategy_lengths = None
    compilation_started = process_time()
    if compiler_mode == 'C0':
        code = _allocate_candidate(p, graph, order)
    elif compiler_mode == 'C1':
        # Keep the producer map fixed; only the topological/register schedule varies.
        from scripts.dag_scheduling_experiment import plan
        fixed_graph = {v: graph[v] for v in order}
        alternatives = {}
        for strategy in ('S0', 'S1', 'S3'):
            try:
                candidate, _ = plan(strategy, p, fixed_graph, base)
                validate(p, candidate)
                alternatives[strategy] = candidate
            except (ValueError, TypeError, KeyError, IndexError, RecursionError):
                continue
        strategy_lengths = {k: len(v) for k, v in alternatives.items()}
        code = min(alternatives.values(), key=len) if alternatives else None
    else:
        raise ValueError(f'Unknown compiler mode: {compiler_mode}')
    event['cpu_compilation'] = process_time()-compilation_started
    event['allocation_valid'] = code is not None
    if code is None:
        return reject('register_allocation')
    event['instructions_after'] = len(code)
    if strategy_lengths is not None:
        event['strategy_lengths'] = strategy_lengths
    validation_started = process_time()
    try:
        validate(p, code)
    except ValueError:
        event['cpu_replay_validation'] = process_time()-validation_started
        event['program_valid'] = False
        return reject('invalid_program')
    event['cpu_replay_validation'] = process_time()-validation_started
    event.update(program_valid=True, net_savings=len(base)-len(code))
    if diagnostics:
        live = set()
        peak = 0
        for _, left, right, dest in reversed(code):
            live.discard(dest)
            live.update((left, right))
            peak = max(peak, len(live))
        event.update(peak_live_registers=peak, recomputations=len(code)-len(order))
    if len(code) >= len(base):
        return reject('no_instruction_reduction')
    return code, dict(event, reason='accepted')


def try_template(p, base, donor_id, template, root, anchors, depth=2, max_attempts=None):
    """Try one donor cut against one live root. Return the best code and attempt log."""
    validate(p, base)
    own = recipes(p, base)
    initial = set(p.starting_values)
    anchors = set(anchors)
    best = base
    events = []
    baseline_order = ordered(initial, p.targets, own)
    context = dict(puzzle_id=p.id, donor_id=donor_id, root=root,
                   template_id=template.signature, substituted_leaf=template.leaf,
                   instructions_before=len(base), instructions_after=None, net_savings=None,
                   baseline_nodes=len(baseline_order), candidate_nodes=None,
                   allocation_valid=None, program_valid=None, binding=None, adapter_cost=None,
                   adapter=None)
    if root not in baseline_order:
        return base, [dict(context, reason='unused_root')]
    if not template.fixed <= anchors or not anchors <= initial | own.keys():
        return base, [dict(context, reason='incompatible_input')]
    try:
        required = template.required_input(root, p.value_limit)
    except ValueError as exc:
        return base, [dict(context, reason=str(exc))]
    for binding, adapter in adapters(anchors, p.value_limit, depth, required):
        info = dict(context, binding=binding, adapter_cost=len(adapter),
                    adapter=tuple(adapter.items()))
        if max_attempts is not None and len(events) >= max_attempts:
            return best, events + [dict(info, reason='budget_exhausted')]
        try:
            result, fragment = template.evaluate(binding, p.value_limit)
        except ValueError as exc:
            events.append(dict(info, reason=str(exc)))
            continue
        if result != root:
            events.append(dict(info, reason='wrong_output'))
            continue
        patch = adapter | fragment
        optional = sorted((patch.keys() & own.keys()) - {root})
        for choices in product((False, True), repeat=len(optional)):
            if max_attempts is not None and len(events) >= max_attempts:
                return best, events + [dict(info, reason='budget_exhausted')]
            reuse = {v for v, keep in zip(optional, choices) if keep}
            candidate = {v: r for v, r in patch.items() if v not in reuse}
            code, outcome = _evaluate_patch(p, base, candidate, initial, own, len(baseline_order))
            outcome['reused_producers'] = tuple(sorted(reuse))
            if adapter and outcome['reason'] == 'no_structural_reduction':
                # Counterfactual only: how short would the closure be if the
                # adapted input were an extra seed? Never compile that program.
                free_order = ordered(initial | {binding}, p.targets, own | candidate)
                outcome['nodes_with_free_binding'] = len(free_order)
                if len(free_order) < len(base):
                    outcome['reason'] = 'adapter_too_costly'
            events.append(info | outcome)
            if code is not None and len(code) < len(best):
                best = code
    if not events:
        events.append(dict(context, reason='no_adapter'))
    return best, events
