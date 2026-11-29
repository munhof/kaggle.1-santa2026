"""Blind regional rewrites on practice puzzles with known improvements."""
import argparse
import csv
import json
import random
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from tempfile import mkdtemp

from scripts.compare_four import DATA, ROOT, Puzzle, inverse, ordered, recipes, validate
from scripts.tail_cross import compile_graph, witness_order

PILOT = ['practice_0188', 'practice_0134', 'practice_0145', 'practice_0078', 'practice_0180']
SECONDS = 0.75


def search(base, mutate, signature, exploratory, attempts, seconds, seed=42, on_accept=None):
    best, path = base, (len(base),)
    original = signature(base)
    bank = {original: (best, path)}
    seen = {original}
    rng = random.Random(seed)
    deadline = time.process_time() + seconds
    count = 0
    while count < attempts and time.process_time() < deadline:
        count += 1
        parent, history = rng.choice(list(bank.values()))
        code = mutate(parent)
        if code is None or len(code) > len(best) + (2 if exploratory else -1):
            continue
        key = signature(code)
        if key in seen:
            continue
        if on_accept is not None:
            on_accept(parent, code)
        seen.add(key)
        trail = history + (len(code),)
        if len(code) < len(best):
            best, path = code, trail
        if exploratory:
            bank = {k: v for k, v in bank.items() if len(v[0]) <= len(best) + 2}
            if len(bank) >= 8:
                victims = [k for k, v in bank.items() if v[0] is not best]
                del bank[rng.choice(victims)]
        else:
            bank.clear()
        bank[key] = code, trail
    return best, path, count, len(seen)


def second_use(p, code, helpers, group):
    if not helpers:
        return code, None
    graph = recipes(p, code)
    seeds = set(p.starting_values)
    values = seeds | graph.keys()
    goals = witness_order(p, code)
    entry = list(p.starting_values) + [None] * (48 - len(p.starting_values))
    best, move = code, None
    inside = set(ordered(seeds, sorted(group), graph))
    for target in sorted(set(goals) - group):
        branch = set(ordered(seeds, [target], graph))
        for helper in sorted((helpers & inside) - branch):
            for op, other, reverse in inverse(target, helper):
                if other not in values or other == target:
                    continue
                recipe = (op, other, helper) if reverse else (op, helper, other)
                patched = graph | {target: recipe}
                order = ordered(seeds, goals, patched)
                if order is None or len(order) >= len(best):
                    continue
                try:
                    candidate, _ = compile_graph(entry, goals, patched, False, False)
                except ValueError:
                    continue
                if len(candidate) < len(best):
                    validate(p, candidate)
                    best, move = candidate, (helper, target, recipe, len(code), len(candidate))
    return best, move


def rewrite(p, code, rng, guide=None, observe=None):
    graph = recipes(p, code)
    seeds = set(p.starting_values)
    targets = set(p.targets) - seeds
    owners = defaultdict(list)
    for target in sorted(targets):
        for v in ordered(seeds, [target], graph):
            if v not in targets:
                owners[v].append(target)
    previous = set(graph) if guide is not None else None
    shared = [v for v, group in owners.items() if len(group) >= 3]
    if not shared:
        if observe:
            observe("no_hub")
        return None
    hub = rng.choice(shared)
    group = rng.sample(owners[hub], rng.randint(3, min(6, len(owners[hub]))))
    available = seeds | set(ordered(seeds, sorted(targets - set(group)), graph))
    forbidden = hub if rng.random() < 0.5 else None
    pool = sorted(available - {forbidden})
    # A bounded sample keeps the two-step dictionary cheap to rebuild.
    anchors = sorted(seeds | set(rng.sample(pool, min(56, len(pool)))))
    pairs = {}
    for i, a in enumerate(anchors):
        for b in anchors[:i+1]:
            for v, recipe in ((a+b, ('+', a, b)), (a-b, ('-', a, b)),
                              (a*b, ('*', a, b)), (a//b if a%b == 0 else 0, ('/', a, b))):
                if 0 < v <= p.value_limit and v not in available and v != forbidden:
                    pairs.setdefault(v, recipe)
    for target in group:
        if target in available:
            continue
        choices = []
        for a in pool:
            for op, b, reverse in inverse(target, a):
                if b != target and b != forbidden and (b in available or b in pairs):
                    choices.append((op, b, a) if reverse else (op, a, b))
        if target in pairs:
            choices.append(pairs[target])
        if choices:
            recipe = rng.choice(choices)
            for x in recipe[1:]:
                if x not in available:
                    graph[x] = pairs[x]
            graph[target] = recipe
        branch = ordered(seeds, [target], graph)
        if branch is None or (forbidden in branch and forbidden not in available):
            if observe:
                observe("cycle" if branch is None else "forbidden")
            return None
        available.update(branch)
        pool = sorted(available - {forbidden})
    if observe:
        observe("proposed", graph)
    try:
        candidate, _ = compile_graph(list(p.starting_values) + [None]*(48-len(p.starting_values)),
                                     witness_order(p, code), graph, False, False)
    except ValueError:
        if observe:
            observe("compile_failed")
        return None
    validate(p, candidate)
    if guide is not None:
        return guide(candidate, graph.keys() - previous - targets, set(group))
    return candidate


def run(job, seed=42, seconds=SECONDS):
    p, base = job
    validate(p, base)
    def signature(code):
        return frozenset((v, op, *sorted((a,b))) if op in ('+', '*') else (v, op, a, b)
                         for v, (op,a,b) in recipes(p, code).items())
    results = []
    for exploratory in (False, True):
        rng = random.Random(seed)
        results.append(search(base, lambda c: rewrite(p, c, rng), signature,
                              exploratory, 10000, seconds, seed))
    return p.id, results


def restarts(job):
    puzzle, base, seeds, budget = job
    return [(seed, *run((puzzle, base), seed, budget / len(seeds))) for seed in seeds]


def portfolio(path):
    with path.open() as f:
        return {r['id']: json.loads(r['program']) for r in csv.DictReader(f)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seeds', type=int, nargs='+', default=[42])
    seeds = parser.parse_args().seeds
    if len(set(seeds)) != len(seeds):
        parser.error('Las semillas deben ser distintas')
    extra = ['seed'] if len(seeds) > 1 or seeds != [42] else []
    bases = portfolio(ROOT/'reports/planner_polish/practice.csv')
    references = portfolio(ROOT/'reports/shared_factors_practice/portfolio.csv')
    with DATA.open() as f:
        puzzles = {p.id:p for p in map(Puzzle.from_dict, csv.DictReader(f))}
    ids = PILOT + sorted(i for i in bases if i not in PILOT and len(bases[i]) > len(references[i]))
    out = Path(mkdtemp(prefix='plateau_practice_', dir=ROOT/'reports'))
    print(out, flush=True)
    with (out/'results.csv').open('w') as f, (out/'programs.csv').open('w') as programs, ProcessPoolExecutor(4, mp_context=get_context("fork")) as workers:
        writer, saved = csv.writer(f), csv.writer(programs)
        writer.writerow(['id','split','base','reference','arm','final','path','attempts','accepted_signatures'] + extra)
        saved.writerow(['id','arm','program'] + extra)
        for split, batch in [('pilot', ids[:5]), ('holdout', ids[5:])]:
            jobs = [(puzzles[i], bases[i], seeds, SECONDS) for i in batch]
            for runs in workers.map(restarts, jobs):
                for seed, pid, results in runs:
                    suffix = [seed] if extra else []
                    for arm, (code,path,n,distinct) in zip(('strict','plateau'),results):
                        validate(puzzles[pid],code)
                        writer.writerow([pid,split,len(bases[pid]),len(references[pid]),arm,len(code),json.dumps(path),n,distinct] + suffix)
                        saved.writerow([pid,arm,json.dumps(code,separators=(',',':'))] + suffix)
            f.flush()
            programs.flush()
            print(split, len(batch), flush=True)


if __name__ == '__main__':
    main()
