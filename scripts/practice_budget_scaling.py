"""Measure search yield as CPU budget grows on known practice improvements."""
import csv
import json
import random
import time
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from tempfile import mkdtemp

from scripts.practice_plateau import DATA, ROOT, Puzzle, portfolio, rewrite, search, recipes, validate
from scripts.tail_cross import witness_order

SEEDS = (11, 23, 37, 53)
BUDGETS = (0.75, 3.0, 12.0)
SAMPLE_SIZE = 12


def trial(p, base, seed, budget, exploratory):
    rng = random.Random(seed)
    def signature(code):
        return frozenset((v, op, *sorted((a, b))) if op in ('+', '*') else (v, op, a, b)
                         for v, (op, a, b) in recipes(p, code).items())
    start = time.process_time()
    code, path, attempts, distinct = search(
        base, lambda parent: rewrite(p, parent, rng), signature,
        exploratory, 10_000_000, budget / len(SEEDS), seed,
    )
    elapsed = time.process_time() - start
    validate(p, code)
    return len(code), path, attempts, distinct, elapsed


def run(job):
    p, base = job
    rows = []
    for budget in BUDGETS:
        for seed in SEEDS:
            for arm, exploratory in (('strict', False), ('plateau', True)):
                rows.append((p.id, len(base), budget, seed, arm,
                             *trial(p, base, seed, budget, exploratory)))
    return rows


def main():
    bases = portfolio(ROOT/'reports/planner_polish/practice.csv')
    refs = portfolio(ROOT/'reports/shared_factors_practice/portfolio.csv')
    eligible = sorted(i for i in bases if len(bases[i]) > len(refs[i]))
    sample = sorted(eligible, key=lambda i: (
        -(len(bases[i]) - len(refs[i])), i
    ))[:SAMPLE_SIZE]
    # Mix high-gap examples with a fixed random sample of the remaining cohort.
    rng = random.Random(20261124)
    rest = [i for i in eligible if i not in sample]
    sample = sample[:6] + sorted(rng.sample(rest, SAMPLE_SIZE - 6))
    with DATA.open() as f:
        puzzles = {p.id: p for p in map(Puzzle.from_dict, csv.DictReader(f))}
    out = Path(mkdtemp(prefix='budget_scaling_practice_', dir=ROOT/'reports'))
    print(out, flush=True)
    with (out/'results.csv').open('w') as f, ProcessPoolExecutor(8, mp_context=get_context('fork')) as pool:
        writer = csv.writer(f)
        writer.writerow(['id','base','budget_per_arm','seed','arm','final','path','attempts','distinct','cpu_seconds'])
        for rows in pool.map(run, [(puzzles[i], bases[i]) for i in sample]):
            writer.writerows(rows)
            f.flush()
    print('sample', sample, flush=True)


if __name__ == '__main__':
    main()
