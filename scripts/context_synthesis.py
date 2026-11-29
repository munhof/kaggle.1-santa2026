"""F1 físico. Reconstrucción de cortes y reemplazos en una cartera congelada."""
import random
from collections import Counter, defaultdict
from math import gcd

from elf_calculator.constructors.elf_baselines import validate
from elf_calculator.optimizers.elf_a4 import _state
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from scripts.experimental_recipe_transfer import _operations, checked
from scripts.global_regions import signature, solve


def emit_tail(registers, operations):
    """Allocate a fixed sequence without copies, spills, or rematerialization."""
    live = set()
    after = []
    for value, _, a, b in reversed(operations):
        after.append(live.copy())
        live.discard(value)
        live.update((a, b))
    mem = list(registers)
    program = []
    for (value, op, a, b), needed in zip(operations, reversed(after)):
        left, right = mem.index(a), mem.index(b)
        if value in mem:
            dest = mem.index(value)
        else:
            counts = Counter(mem)
            dest = next((i for i, old in enumerate(mem)
                         if old not in needed or counts[old] > 1), None)
            if dest is None:
                raise ValueError('48 registros ocupados por valores aún necesarios')
        program.append([op, left, right, dest])
        mem[dest] = value
    return program


def boundary(p, code, region, states=None):
    states = states if states is not None else _state(p, code)
    nodes = set(region['nodes'])
    first = min(nodes)
    registers = states[first]
    if not set(region['inputs']).issubset(registers):
        raise ValueError('entradas ausentes en la frontera')
    tail = [(states[i+1][d], op, states[i][a], states[i][b])
            for i, (op, a, b, d) in enumerate(code)
            if i >= first and i not in nodes]
    # Exhibit a physical witness for grouping a disconnected-in-time cut.
    if len(nodes) != max(nodes) - first + 1:
        lifted = emit_tail(registers, list(region['ops']) + tail)
        validate(p, code[:first] + lifted)
    external = defaultdict(list)
    for reg, value in enumerate(registers):
        if value is not None and value not in region['inputs']:
            external[value].append(reg)
    return dict(external), tail


def rank_values(region, available, limit, mode, region_id, seed):
    values = sorted(available)
    if mode == 'Random':
        random.Random(signature([seed, region_id])).shuffle(values)
        return values
    if mode != 'Guided':
        raise ValueError(mode)
    goals = set(region['outputs'])
    internal = {op[0] for op in region['ops']}

    def score(c):
        neighbors = {v for a in (*region['inputs'], c)
                     for v, _ in _operations(a, c, limit)}
        return (c not in goals, -len(goals & neighbors), c not in internal,
                min(abs(v-y) for y in goals for v in (neighbors | {c})),
                -max(gcd(c, y) for y in goals), c)
    return sorted(values, key=score)


def bfs_result(p, region, c, cap, seconds):
    inputs = (*region['inputs'], c)
    local = solve(inputs, region['outputs'], p.value_limit, len(region['ops']),
                  'bfs', cap, seconds)
    status = {'solved': 'IMPROVED', 'original_optimal': 'OPTIMAL', 'budget': 'TIMEOUT'}
    return dict(local, status=status[local['status']])


def compile_repair(p, code, region, c, path, tail):
    first = min(region['nodes'])
    mem = _state(p, code)[first]
    try:
        known = set(region['inputs']) | {c}
        if not known.issubset(mem):
            raise ValueError('entrada ausente')
        for v, op, a, b in path:
            if a not in known or b not in known or checked(op, a, b, p.value_limit) != v:
                raise ValueError('productor inválido')
            known.add(v)
        if not set(region['outputs']).issubset(known):
            raise ValueError('falta una salida del corte')
        direct = code[:first] + emit_tail(mem, list(path) + tail)
        validate(p, direct)
    except (ValueError, IndexError) as exc:
        return code, dict(error=str(exc), winner='original', lengths={})

    graph = recipes(p, direct)
    order = ordered(p.starting_values, p.targets, graph)
    live_graph = {v: graph[v] for v in order}
    best, schedules = select_schedule(p, code, live_graph)
    winner = schedules['winner']
    lengths = dict(schedules['candidates'], direct=len(direct))
    if len(direct) <= len(best) and len(direct) < len(code):
        best, winner = direct, 'direct'
    validate(p, best)
    return best, dict(winner=winner, lengths=lengths, graph_nodes=len(order),
                      recomputations={s:lengths[s]-len(order) for s in ('S0','S1','S3')
                                      if s in lengths}, errors=schedules['errors'])
