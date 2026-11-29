"""Adaptive hyperparameter batches on practice puzzles with known improvements."""
import csv
import json
import math
import random
import time
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from tempfile import mkdtemp

from scripts.branch_block import optimize
from scripts.practice_plateau import DATA as PRACTICE, ROOT, Puzzle, portfolio
from scripts.blind_scaffold import validate

CONFIGS = [
    (6, 1, 8), (6, 2, 16), (10, 1, 16), (10, 2, 32),
    (14, 1, 16), (14, 2, 32),
]


def evaluate(args):
    p, base, config = args
    start = time.process_time()
    _, _, stats = optimize(p, base, *config)
    return p.id, config, stats.get('saved_steps', 0), time.process_time() - start


def main():
    base = portfolio(ROOT/'reports/planner_polish/practice.csv')
    refs = portfolio(ROOT/'reports/shared_factors_practice/portfolio.csv')
    with PRACTICE.open() as f:
        puzzles = {p.id: p for p in map(Puzzle.from_dict, csv.DictReader(f))}
    eligible = sorted(i for i in base if len(base[i]) > len(refs[i]))
    random.Random(2026).shuffle(eligible)
    tune, holdout = eligible[:38], eligible[38:]
    out = Path(mkdtemp(prefix='dynamic_tune_practice_', dir=ROOT/'reports'))
    print(out, flush=True)
    counts = {c: 0 for c in CONFIGS}
    reward = {c: 0.0 for c in CONFIGS}
    elapsed = {c: 0.0 for c in CONFIGS}
    results = []
    # Warm each arm with one equal-sized batch, then allocate 4-puzzle batches
    # with an upper-confidence score based on saved steps per CPU second.
    cursor = 0
    for config in CONFIGS:
        batch = tune[cursor:cursor+4]
        cursor += 4
        with ProcessPoolExecutor(4, mp_context=get_context('fork')) as pool:
            chunk = list(pool.map(evaluate, [(puzzles[i], base[i], config) for i in batch]))
        results.extend(chunk)
        counts[config] += len(chunk)
        reward[config] += sum(x[2] for x in chunk)
        elapsed[config] += sum(x[3] for x in chunk)
    while cursor < len(tune):
        total = sum(counts.values())
        config = max(CONFIGS, key=lambda c: reward[c] / max(elapsed[c], 0.001)
                     + math.sqrt(2 * math.log(total + 1) / counts[c]))
        batch = tune[cursor:cursor+4]
        cursor += len(batch)
        with ProcessPoolExecutor(4, mp_context=get_context('fork')) as pool:
            chunk = list(pool.map(evaluate, [(puzzles[i], base[i], config) for i in batch]))
        results.extend(chunk)
        counts[config] += len(chunk)
        reward[config] += sum(x[2] for x in chunk)
        elapsed[config] += sum(x[3] for x in chunk)
    winner = max(CONFIGS, key=lambda c: reward[c] / max(elapsed[c], 0.001))
    print('tuning winner', winner, 'batches', counts, 'reward', reward, flush=True)

    with (out/'tuning.csv').open('w') as f:
        w = csv.writer(f); w.writerow(['id','anchors','depth','candidate_limit','gain','cpu_seconds'])
        w.writerows((i,*c,g,t) for i,c,g,t in results)
    # Locked holdout: compare the selected setting with the original default.
    with (out/'holdout.csv').open('w') as f, ProcessPoolExecutor(8, mp_context=get_context('fork')) as pool:
        w = csv.writer(f); w.writerow(['id','arm','anchors','depth','candidate_limit','gain','cpu_seconds'])
        jobs = [(puzzles[i],base[i],c) for i in holdout for c in (winner,(10,2,32))]
        for i,c,g,t in pool.map(evaluate,jobs):
            w.writerow([i,'tuned' if c==winner else 'default',*c,g,t])
    print('holdout puzzles',len(holdout),'output',out,flush=True)


if __name__ == '__main__':
    main()
