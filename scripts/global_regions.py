"""Local practice experiment. The scored portfolio is only a source for the index."""
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from itertools import combinations_with_replacement
from time import process_time

from scripts.experimental_recipe_transfer import _operations, checked


def packed(obj):
    return json.dumps(obj, separators=(',', ':'))


def signature(obj):
    return hashlib.sha256(packed(obj).encode()).hexdigest()


def regions(p, code, minimum=3, maximum=8, max_inputs=3, max_outputs=3):
    """Index actual instruction definitions; negative definition IDs denote seeds."""
    regs = list(range(-len(p.starting_values), 0)) + [None]*(48-len(p.starting_values))
    values = dict(zip(regs, p.starting_values))
    definitions = []
    edges, rules, available = [], [], []
    users = defaultdict(set)
    targets = set(p.targets)
    for i, (op, a, b, d) in enumerate(code):
        definitions.append(tuple(k for k in regs if k is not None))
        available.append({values[k] for k in definitions[-1]})
        deps = regs[a], regs[b]
        edges.append(deps)
        x, y = (values[k] for k in deps)
        values[i] = checked(op, x, y, p.value_limit)
        rules.append((values[i], op, x, y))
        for k in deps:
            users[k].add(i)
        regs[d] = i

    cuts = {}
    for end in range(len(code)):
        # Singletons retain each alternative producer in the donor index.
        for size in [1, *range(max(2, minimum), min(maximum, end+1)+1)]:
            cut = tuple(range(end-size+1, end+1))
            cuts[cut] = 'segment'
        cut = {end}
        frontier = set(edges[end]) - set(range(-len(p.starting_values), 0))
        while frontier and len(cut) < maximum:
            k = max(frontier)
            cut.add(k)
            frontier.update(x for x in edges[k] if x >= 0)
            frontier -= cut
            if len(cut) >= minimum:
                cuts.setdefault(tuple(sorted(cut)), 'connected')
    for nodes, kind in cuts.items():
        inside = set(nodes)
        inputs = tuple(sorted({values[k] for i in nodes for k in edges[i] if k not in inside}))
        outputs = tuple(sorted({values[i] for i in nodes if users[i]-inside or values[i] in targets}))
        if not (1 <= len(inputs) <= max_inputs and 1 <= len(outputs) <= max_outputs):
            continue
        if not set(inputs) <= available[nodes[0]]:
            continue
        ops = tuple(rules[i] for i in nodes)
        refs = {v: -j-1 for j,v in enumerate(inputs)}
        shape = []
        for j,i in enumerate(nodes):
            op = rules[i][1]
            pair = [nodes.index(k) if k in inside else refs[values[k]] for k in edges[i]]
            shape.append((op, *(sorted(pair) if op in ('+','*') else pair)))
        live_through = sorted({values[k] for k in definitions[nodes[0]]
                               if any(j >= nodes[0] and j not in inside for j in users[k])})
        external_edges = [(i,j) for i in nodes for j in sorted(users[i]-inside)]
        yield dict(live_through=live_through, external_edges=external_edges, nodes=nodes, kind=kind, inputs=inputs, outputs=outputs, ops=ops,
                   shape=(shape, [j for j,i in enumerate(nodes) if values[i] in outputs]),
                   shared=sum(len(users[i]&inside)>1 for i in nodes),
                   goals=tuple(sorted(targets.intersection(outputs))))


def library(path):
    db = sqlite3.connect(path)
    db.executescript("""
    CREATE TABLE recipe(id TEXT PRIMARY KEY, inputs TEXT, outputs TEXT, ops TEXT,
      shape TEXT, cost INTEGER, ni INTEGER, no INTEGER, operators TEXT, shared INTEGER, relation TEXT);
    CREATE TABLE source(recipe TEXT, dataset TEXT, puzzle TEXT, program TEXT, nodes TEXT,
      kind TEXT, goals TEXT, origin TEXT, synthesis TEXT, live_through TEXT, external_edges TEXT);
    CREATE INDEX by_source ON source(recipe,dataset,puzzle);
    CREATE INDEX by_out ON recipe(outputs,cost,id);
    CREATE INDEX by_in ON recipe(inputs);
    CREATE INDEX by_cost ON recipe(cost);
    CREATE INDEX by_arity ON recipe(ni,no);
    CREATE INDEX by_shape ON recipe(shape);
    CREATE INDEX by_op ON recipe(operators);
    CREATE INDEX by_shared ON recipe(shared);
    CREATE INDEX by_relation ON recipe(relation);
    """)
    return db


def insert(db, r, dataset, pid, program, origin='extracted', synthesis=None):
    inputs, outputs, ops = r['inputs'], r['outputs'], r['ops']
    rid = signature([inputs, outputs, ops, r['shape']])
    # Offsets from the smallest input, an exact translation-relative retrieval key.
    relation = packed([v-min(inputs) for v in outputs])
    db.execute('INSERT OR IGNORE INTO recipe VALUES (?,?,?,?,?,?,?,?,?,?,?)',
               (rid, packed(inputs), packed(outputs), packed(ops), signature(r['shape']),
                len(ops),len(inputs),len(outputs), ''.join(sorted({s[1] for s in ops})),
                r['shared'], relation))
    db.execute('INSERT INTO source VALUES (?,?,?,?,?,?,?,?,?,?,?)',
               (rid,dataset,pid,program,packed(r['nodes']),r['kind'],packed(r['goals']),origin,packed(synthesis),
                packed(r['live_through']),packed(r['external_edges'])))
    return rid


def solve(inputs, outputs, limit, original_cost, algorithm, cap, seconds, width=24):
    """Layered search. The original witness supplies an upper bound."""
    start = process_time()
    goals = frozenset(outputs)
    first = frozenset(inputs)
    lb = len(goals-first)
    frontier = {first: ()}
    expanded = 0

    def finish(path, proven, status):
        return dict(path=path, proven=proven, status=status, expanded=expanded,
                    lower_bound=(len(path) if path is not None else original_cost) if proven else lb,
                    cpu=process_time()-start)

    if not lb:
        return finish((), True, 'solved')
    for depth in range(1, original_cost):
        layer = {}
        for state,path in frontier.items():
            if expanded >= cap or process_time()-start >= seconds:
                return finish(None, False, 'budget')
            expanded += 1
            for a,b in combinations_with_replacement(sorted(state),2):
                for v,rule in _operations(a,b,limit):
                    if v in state:
                        continue
                    nxt = state | {v}
                    if nxt in layer:
                        continue
                    if goals <= nxt:
                        return finish(path+((v,*rule),), algorithm=='bfs' or depth==lb, 'solved')
                    if depth+len(goals-nxt) < original_cost:
                        layer[nxt] = path+((v,*rule),)
        if algorithm=='beam' and len(layer)>width:
            def rank(s):
                return (len(goals-s), sum(min(abs(v-x) for x in s) for v in goals-s), tuple(sorted(s)))
            layer = {s:layer[s] for s in sorted(layer,key=rank)[:width]}
        frontier = layer
        if not frontier:
            break
    proven = algorithm=='bfs' or lb==original_cost
    return finish(None, proven, 'original_optimal' if proven else 'beam_exhausted')
