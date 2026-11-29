"""Paired second-use experiment on the frozen practice plateau cohort."""
import csv
import json
import random
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from tempfile import mkdtemp

from scripts.practice_plateau import (
    DATA, ROOT, SECONDS, Puzzle, portfolio, recipes, rewrite, search, second_use, validate,
)

SEEDS = (11, 23, 37, 53)
DEVELOPMENT = 'practice_0024'


def trial(p, base, seed, guided):
    rng = random.Random(seed)
    lineage = {id(base): ()}
    move = None

    def guide(candidate, helpers, group):
        nonlocal move
        result, move = second_use(p, candidate, helpers, group)
        return result

    def mutate(parent):
        nonlocal move
        move = None
        return rewrite(p, parent, rng, guide if guided else None)

    def accepted(parent, child):
        lineage[id(child)] = lineage[id(parent)] + ((move,) if move else ())

    def signature(code):
        return frozenset((v, op, *sorted((a, b))) if op in ('+', '*') else (v, op, a, b)
                         for v, (op, a, b) in recipes(p, code).items())

    code, path, attempts, _ = search(base, mutate, signature, True, 10000,
                                     SECONDS / len(SEEDS), seed, accepted)
    validate(p, code)
    return code, path, attempts, lineage[id(code)]


def run(job):
    p, base = job
    validate(p, base)
    results = []
    for index, seed in enumerate(SEEDS):
        for guided in ((False, True) if index % 2 == 0 else (True, False)):
            results.append((seed, 'guided' if guided else 'plateau', *trial(p, base, seed, guided)))
    return p.id, results


def main():
    bases = portfolio(ROOT/'reports/planner_polish/practice.csv')
    reference = portfolio(ROOT/'reports/shared_factors_practice/portfolio.csv')
    with DATA.open() as f:
        puzzles = {p.id: p for p in map(Puzzle.from_dict, csv.DictReader(f))}
    ids = sorted(i for i in bases if i != DEVELOPMENT and len(bases[i]) > len(reference[i]))
    out = Path(mkdtemp(prefix='second_use_practice_', dir=ROOT/'reports'))
    print(out, flush=True)
    with (out/'results.csv').open('w') as report, (out/'programs.csv').open('w') as programs, ProcessPoolExecutor(4, mp_context=get_context('fork')) as workers:
        stats, saved = csv.writer(report), csv.writer(programs)
        stats.writerow(['id','seed','arm','base','final','path','attempts','directed_moves_on_path'])
        saved.writerow(['id','seed','arm','program'])
        for batch in ([DEVELOPMENT], ids):
            for pid, results in workers.map(run, [(puzzles[i], bases[i]) for i in batch]):
                for seed, arm, code, path, attempts, moves in results:
                    stats.writerow([pid,seed,arm,len(bases[pid]),len(code),json.dumps(path),attempts,json.dumps(moves)])
                    saved.writerow([pid,seed,arm,json.dumps(code,separators=(',',':'))])
                report.flush()
            print(len(batch), 'puzzles', flush=True)


if __name__ == '__main__':
    main()
