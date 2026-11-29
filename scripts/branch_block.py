"""Blind one-helper branch substitutions on the frozen 36-puzzle diagnostic."""
import csv
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations
from multiprocessing import get_context
from pathlib import Path
from tempfile import mkdtemp

from scripts.blind_scaffold import allocate, inverse, operations, ordered, recipes, validate
from scripts.practice_plateau import ROOT, Puzzle, portfolio
from scripts.tail_cross import witness_order


def optimize(p, base, anchor_count=10, helper_depth=2, candidate_limit=32):
    graph = recipes(p, base)
    seeds = set(p.starting_values)
    goals = witness_order(p, base)
    cones = {t: set(ordered(seeds, [t], graph)) for t in goals}
    uses = Counter(v for cone in cones.values() for v in cone)
    # Rank partners by their construction cost and reuse in the incumbent.
    common = sorted(graph.keys() - set(goals), key=lambda v: (-uses[v], v))
    anchors = sorted(seeds | set(common[:anchor_count]))
    available = seeds | graph.keys()
    one = {}
    for i, a in enumerate(anchors):
        for b in anchors[:i+1]:
            for value, recipe in operations(a, b, p.value_limit):
                if value not in available:
                    one.setdefault(value, recipe)
    helpers = dict(one)
    if helper_depth >= 2:
        for a in anchors:
            for b in one:
                for value, recipe in operations(a, b, p.value_limit):
                    if value not in available:
                        helpers.setdefault(value, recipe)

    # Only one- or two-step new helpers. Each complementary operand is
    # already in the graph or constructible from two anchors.
    extended = graph | helpers
    ancestry = {v: set(ordered(seeds, [v], extended)) for v in available | one.keys()}
    offers = {}
    for h in helpers:
        support = set(ordered(seeds, [h], extended))
        patches = []
        for t in goals:
            if t in support:
                continue
            options = []
            for op, x, rev in inverse(t, h):
                if x not in ancestry or t in ancestry[x]:
                    continue
                deps = support | ancestry[x]
                rule = (op, x, h) if rev else (op, h, x)
                options.append((len(deps - graph.keys()) - len(cones[t] - deps), rule))
            if options:
                cost, rule = min(options)
                patches.append((cost, t, rule))
        if len(patches) >= 2:
            offers[h] = sorted(patches)[:6]

    single = block = base
    detail = dict(eligible_helpers=len(offers), tested_helpers=min(32, len(offers)),
                  single_trials=0, block_trials=0, best_block_dag=None)
    candidates = sorted(offers, key=lambda h: (sum(min(0, k) for k, _, _ in offers[h]), -len(offers[h]), h))
    for h in candidates[:candidate_limit]:
        for size in range(1, len(offers[h]) + 1):
            for group in combinations(offers[h], size):
                patch = {t: rule for _, t, rule in group}
                modified = extended | patch
                live = ordered(seeds, goals, modified)
                detail["single_trials" if size == 1 else "block_trials"] += 1
                if size > 1 and live is not None:
                    previous = detail["best_block_dag"]
                    if previous is None or len(live) < previous:
                        detail["best_block_dag"] = len(live)
                incumbent = single if size == 1 else block
                if live is None or len(live) >= len(incumbent):
                    continue
                code = allocate(p, modified, live)
                if code is None:
                    continue
                validate(p, code)
                if size == 1:
                    single = code
                else:
                    block = code
                    detail.update(helper=h, replacements=patch, added=sorted(set(live)-graph.keys()),
                                  removed=sorted(graph.keys()-set(live)))
    detail["saved_steps"] = len(base) - min(len(single), len(block))
    return single, block, detail


def run(job):
    p, base, anchor_count, helper_depth, candidate_limit = job
    validate(p, base)
    return p.id, optimize(p, base, anchor_count, helper_depth, candidate_limit)


def main():
    bases = portfolio(ROOT/'reports/rewrite_diagnostic_m6dsrcq8/best.csv')
    with (ROOT/'puzzles.csv').open() as f:
        puzzles = {p.id:p for p in map(Puzzle.from_dict, csv.DictReader(f))}
    out = Path(mkdtemp(prefix='branch_block_',dir=ROOT/'reports'))
    print(out,flush=True)
    with (out/'results.csv').open('w') as f, (out/'best.csv').open('w') as sf, ProcessPoolExecutor(10, mp_context=get_context('fork')) as pool:
        writer, saved = csv.writer(f), csv.writer(sf)
        writer.writerow(['id','base','single','block','detail'])
        saved.writerow(['id','program'])
        ids = sorted(bases,key=lambda i:(i!='scored_0971',i))
        for i,(single,block,detail) in pool.map(run,[(puzzles[i],bases[i]) for i in ids]):
            winner = min((bases[i],single,block),key=len)
            writer.writerow([i,len(bases[i]),len(single),len(block),json.dumps(detail)])
            saved.writerow([i,json.dumps(winner,separators=(',',':'))])


if __name__ == '__main__':
    main()
