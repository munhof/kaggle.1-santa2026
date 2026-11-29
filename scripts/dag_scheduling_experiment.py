"""Fixed-producer scheduling experiment for the two archived practice_0005 patches."""
import argparse
import csv
import gzip
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from tempfile import mkdtemp
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import allocate
from scripts import experimental_recipe_transfer as exp
from scripts.recipe_transfer_pilot import BASE, DATA, ROOT, digest, stable_patch
from scripts.tail_cross import compile_graph, witness_order

ARMS = ('S0', 'S1', 'S2', 'S3', 'S4')
PILOT = ROOT/'reports/parameterized_recipes/runs/pilot_sj750l7s'
KEY = 'practice_0005'


def load_cases():
    def row(path):
        with path.open() as f:
            return next(r for r in csv.DictReader(f) if r['id'] == KEY)
    p = Puzzle.from_dict(row(DATA))
    raw = row(BASE)['program']
    base = json.loads(raw)
    validate(p, base)
    own = exp.recipes(p, base)
    cases = {}
    with gzip.open(PILOT/'events.jsonl.gz', 'rt') as f:
        for line in f:
            e = json.loads(line)
            if e['puzzle_id'] != KEY:
                break  # first receiver, contiguous by construction
            if e['arm'] != 'E1' or (e['delta_dag'] or 0) <= 0:
                continue
            for _, patch in exp.adapters(e['anchor_id'], p.value_limit, 1, e['binding']):
                sig = digest(repr(stable_patch(patch)).encode())
                if sig != e['candidate_signature']:
                    continue
                updated = own | patch
                closure = exp.ordered(p.starting_values, p.targets, updated)
                if len(closure) != e['candidate_dag_nodes']:
                    raise ValueError('Closure mismatch')
                cases[sig] = {v: updated[v] for v in closure}
    if len(cases) != 2:
        raise ValueError('Expected exactly two verified patch signatures')
    return p, base, digest(raw.encode()), cases


def consumers(graph):
    out = {}
    for node, (_, a, b) in graph.items():
        for v in {a, b}:
            out.setdefault(v, set()).add(node)
    return out


def trace(p, graph, code):
    """Verify the emitted producer at each step and trace physical and DAG liveness."""
    validate(p, code)
    needed = set()
    exits = []
    for _, i, j, d in reversed(code):
        exits.append(needed.copy())
        needed.discard(d)
        needed.update((i, j))
    regs = list(p.starting_values) + [None]*(48-len(p.starting_values))
    done = set(p.starting_values)
    pending = {v:len(nodes) for v,nodes in consumers(graph).items()}
    evicted = {}
    rows = []
    for index, ((op, i, j, d), after) in enumerate(zip(code, reversed(exits)), 1):
        a, b = regs[i], regs[j]
        v = exp.checked(op, a, b, p.value_limit)
        recipe = graph.get(v)
        if recipe != (op,a,b) and not (op in ('+', '*') and recipe == (op,b,a)):
            raise ValueError(f'Foreign producer at {index}')
        first = v not in done
        last = evicted.get(v)
        before = sorted({regs[k] for k in (after-{d}) | {i,j}})
        old = regs[d]
        regs[d] = v
        if old is not None and old not in regs:
            evicted[old] = index
        if first:
            for x in {a,b}:
                pending[x] -= 1
        done.add(v)
        logical = sorted(x for x in done if pending.get(x, 0))
        live_after = sorted({regs[k] for k in after})
        rows.append(dict(instruction_index=index, dag_node=v, operation=op, source_values=[a,b],
                         destination_register=d, overwritten=old, first_computation=first,
                         recomputation=not first, last_eviction=None if first else last,
                         live_values_before=before, live_values_after=live_after,
                         register_pressure=len(live_after), occupied=sum(x is not None for x in regs),
                         remaining_consumers=pending.get(v, 0), logical_live=logical,
                         missing_live=sorted(set(logical)-set(regs))))
    if not graph.keys() <= done:
        raise ValueError('Incomplete DAG')
    return rows


def emit_order(p, graph, order):
    code = allocate(p, graph, order)
    if code is not None:
        return code
    entry = list(p.starting_values)+[None]*(48-len(p.starting_values))
    # All producers appear as goals in topological order, preserving this sequence.
    return compile_graph(entry, order, graph, weighted=False, reorder=False)[0]


def ranks(p, base):
    regs = list(p.starting_values)+[None]*(48-len(p.starting_values))
    rank = {}
    for i,(op,a,b,d) in enumerate(base):
        regs[d] = exp.checked(op, regs[a], regs[b], p.value_limit)
        rank.setdefault(regs[d], i)
    return rank


def list_order(p, graph, rank, strategy):
    remaining = set(graph)
    done = set(p.starting_values)
    users = consumers(graph)
    order = []
    while remaining:
        def priority(v):
            _, a, b = graph[v]
            released = sum(len(users[x] & remaining) == 1 for x in {a,b})
            future = users.get(v,set()) & remaining
            delta = int(bool(future))-released
            if strategy == 'S2':
                return -released, v
            # Consider the local frontier change, then distance to next consumer
            # in the original program, which supplies a locality estimate.
            next_use = min((rank.get(n, len(graph)*2) for n in future), default=0)
            return delta, next_use, rank.get(v,len(graph)*2), v
        v = min((v for v in remaining if set(graph[v][1:]) <= done), key=priority)
        remaining.remove(v)
        done.add(v)
        order.append(v)
    return order


@dataclass
class State:
    executed: frozenset
    regs: tuple
    code: tuple


def advance(state, v, graph, seeds, users, rank):
    """Issue one ready producer. Missing operands must be rematerialized by their recipe."""
    regs = list(state.regs)
    emitted = []
    pending = graph.keys() - state.executed - {v}

    def materialize(node, locked):
        if node in regs:
            return regs.index(node)
        op, a, b = graph[node]
        i = materialize(a, locked)
        j = materialize(b, locked | {i})
        def victim(slot):
            x = regs[slot]
            uses = users.get(x,set()) & pending
            next_use = min((rank.get(y, len(graph)*2) for y in uses), default=len(graph)*3)
            return bool(uses), -next_use, slot
        if None in regs:
            dest = regs.index(None)
        else:
            dest = min((k for k,x in enumerate(regs) if k not in locked and x not in seeds),
                       key=victim)
        regs[dest] = node
        emitted.append((op, i, j, dest))
        return dest

    materialize(v, set())
    return State(state.executed | {v}, tuple(regs), state.code+tuple(emitted))


def beam_schedule(p, graph, rank, width, budget):
    start = process_time()
    seeds = set(p.starting_values)
    users = consumers(graph)
    beam = [State(frozenset(), tuple(p.starting_values)+(None,)*(48-len(p.starting_values)), ())]
    expanded = 0
    timed_out = False
    for _ in range(len(graph)):
        candidates = {}
        for state in beam:
            pending = graph.keys()-state.executed
            known = seeds | state.executed
            ready = [v for v in pending if set(graph[v][1:]) <= known]
            def priority(v):
                releases = sum(len(users[x] & pending) == 1 for x in set(graph[v][1:]))
                missing = sum(x not in state.regs for x in set(graph[v][1:]))
                return missing, -releases, rank.get(v,len(graph)*2), v
            ready.sort(key=priority)
            for v in ready[:1 if timed_out else 4]:
                trial = advance(state, v, graph, seeds, users, rank)
                expanded += 1
                live = {x for x in seeds | trial.executed if users.get(x,set())-trial.executed}
                score = (len(trial.code), len(live-set(trial.regs)), len(live),
                         sum(rank.get(x,len(graph)*2) for x in trial.executed), v)
                key = trial.executed, trial.regs
                if key not in candidates or score < candidates[key][0]:
                    candidates[key] = score, trial
            if timed_out or process_time()-start >= budget:
                timed_out = True
                break
        beam = [s for _,s in sorted(candidates.values(),key=lambda item:item[0])[:1 if timed_out else width]]
    best = min(beam,key=lambda s:len(s.code))
    return [list(i) for i in best.code], dict(expansions=expanded, width=width,
                                             search_budget=budget, greedy_finish=timed_out)


def plan(arm, p, graph, base, width=8, budget=8):
    if width < 1 or budget <= 0:
        raise ValueError('Invalid beam configuration')
    info = {}
    if arm == 'S0':
        code = exp._allocate_candidate(p, graph, exp.ordered(p.starting_values,p.targets,graph))
    elif arm == 'S1':
        witness = witness_order(p, base)
        cones = {t:set(exp.ordered(p.starting_values,[t],graph)) for t in witness}
        visited = set()
        goals = []
        while len(goals) < len(witness):
            t = min((t for t in witness if t not in goals),
                    key=lambda t:(-len(cones[t] & visited), len(cones[t]-visited), t))
            visited.update(cones[t])
            goals.append(t)
        variants = {'witness':witness, 'reverse_witness':witness[::-1], 'shared':goals}
        options = {k:emit_order(p, graph, exp.ordered(p.starting_values,ts,graph))
                   for k,ts in variants.items()}
        for option in options.values():
            validate(p, option)
        chosen = min(options,key=lambda k:len(options[k]))
        info = dict(lengths={k:len(c) for k,c in options.items()}, chosen=chosen)
        code = options[chosen]
    elif arm in ('S2','S3'):
        code = emit_order(p, graph, list_order(p, graph, ranks(p,base), arm))
    elif arm == 'S4':
        code, info = beam_schedule(p, graph, ranks(p,base), width, budget)
    else:
        raise ValueError(arm)
    validate(p, code)
    return code, info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--width', type=int, default=8)
    parser.add_argument('--budget', type=float, default=8)
    args = parser.parse_args()
    p, base, input_hash, cases = load_cases()
    out = Path(mkdtemp(prefix='dag_schedule_0005_', dir=ROOT/'reports'))
    results = []
    manifest = dict(puzzle=p.id, input_cell_sha256=input_hash, source_run=PILOT.name,
                    seed=None, beam=vars(args), script_sha256=digest(Path(__file__).read_bytes()))
    for sig, graph in cases.items():
        graph_id = digest(repr(stable_patch(graph)).encode())
        folder = out/sig[:8]
        folder.mkdir()
        (folder/'dag.json').write_text(json.dumps(graph,sort_keys=True))
        for arm in ARMS:
            start = process_time()
            code, info = plan(arm,p,graph,base,args.width,args.budget)
            elapsed = process_time()-start
            rows = trace(p,graph,code)
            repeat = Counter(r['dag_node'] for r in rows if r['recomputation'])
            result = dict(arm=arm, patch=sig, graph_sha256=graph_id, nodes=len(graph),
                          steps=len(code), repeated=dict(repeat), overhead=len(code)-len(graph),
                          physical_peak=max(max(len(r['live_values_before']),r['register_pressure']) for r in rows),
                          logical_peak=max(len(r['logical_live']) for r in rows),
                          occupied=max(r['occupied'] for r in rows), cpu=elapsed, replay=True, **info)
            if arm == 'S0' and (len(code)!=288 or sum(repeat.values())!=89):
                raise ValueError('Historical result not reproduced')
            results.append(result)
            (folder/f'{arm}.json').write_text(json.dumps(code))
            with gzip.open(folder/f'{arm}_trace.jsonl.gz','wt') as f:
                for r in rows:
                    f.write(json.dumps(r)+'\n')
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2))
    (out/'results.json').write_text(json.dumps(results,indent=2))
    print(out)
    for r in results:
        print(r['patch'][:8],r['arm'],r['steps'],r['occupied'],r['physical_peak'],
              r['logical_peak'],round(r['cpu'],4))


if __name__ == '__main__':
    main()
