"""Trace blind plateau repairs at fixed effort across three known gap strata."""
import csv
import json
import random
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from tempfile import mkdtemp

from scripts.practice_second_use import ROOT, SEEDS, Puzzle, portfolio, recipes, rewrite, search, validate
from scripts.compare_four import ordered
from scripts.validate_submission import verify


def signature(graph, values):
    return frozenset((v, op, *sorted((a,b))) if op in '+*' else (v,op,a,b)
                     for v in values for op,a,b in [graph[v]])


def diagnose(job):
    p, base = job
    results = []
    for seed in SEEDS:
        rng = random.Random(seed)
        stats = Counter()
        best = len(base)
        parent_key = None
        proposed = None

        def code_key(code):
            graph = recipes(p, code)
            return signature(graph, graph)

        def observe(event, graph=None):
            nonlocal proposed
            stats[event] += 1
            if event == 'proposed':
                live = ordered(p.starting_values, p.targets, graph)
                proposed = signature(graph, live)
                stats['different_recipe'] += proposed != parent_key

        def mutate(parent):
            nonlocal parent_key
            parent_key = code_key(parent)
            candidate = rewrite(p, parent, rng, observe=observe)
            if candidate is not None:
                stats['compiled'] += 1
                stats['within'] += len(candidate) <= best + 2
                if proposed != parent_key:
                    stats['different_compiled'] += 1
                    stats['different_within'] += len(candidate) <= best + 2
                if len(candidate) > best + 2:
                    stats['dag_within_but_program_over'] += len(proposed) <= best + 2
            return candidate

        def accepted(parent, code):
            nonlocal best
            stats['accepted'] += 1
            if len(code) < best:
                stats['records'] += 1
                best = len(code)

        code, _, attempts, _ = search(base, mutate, code_key, True, 64, float('inf'), seed, accepted)
        stats['attempts'] = attempts
        validate(p, code)
        results.append((seed, stats, code))
    return p.id, results


def main():
    data = ROOT/'puzzles.csv'
    own = ROOT/'artifacts/submission_shared_factors_156294.csv'
    public = ROOT/'reports/public_scaffold_scored/portfolio.csv'
    assert verify(data,own) == (1000,156294) and verify(data,public) == (1000,130922)
    bases, refs = portfolio(own), portfolio(public)
    with data.open() as f:
        puzzles = {p.id:p for p in map(Puzzle.from_dict,csv.DictReader(f))}
    groups = {}
    rng = random.Random(2026)
    for low,high in [(1,5),(6,25),(26,4096)]:
        eligible = sorted(i for i in bases if low <= len(bases[i])-len(refs[i]) <= high)
        for i in rng.sample(eligible,12):
            groups[i] = f'{low}-{high}'
    out = Path(mkdtemp(prefix='rewrite_diagnostic_',dir=ROOT/'reports'))
    print(out,flush=True)
    fields = 'attempts no_hub cycle forbidden proposed different_recipe compile_failed compiled different_compiled within different_within dag_within_but_program_over accepted records'.split()
    with (out/'results.csv').open('w') as f, (out/'best.csv').open('w') as s, ProcessPoolExecutor(12,mp_context=get_context('fork')) as pool:
        w,b = csv.writer(f),csv.writer(s)
        w.writerow(['id','group','seed','base','reference','final']+fields)
        b.writerow(['id','program'])
        for i,results in pool.map(diagnose,[(puzzles[i],bases[i]) for i in groups]):
            winner = min((code for _,_,code in results),key=len)
            b.writerow([i,json.dumps(winner,separators=(',',':'))])
            for seed,stats,code in results:
                assert stats['attempts']==stats['no_hub']+stats['cycle']+stats['forbidden']+stats['proposed']
                assert stats['proposed']==stats['compiled']+stats['compile_failed']
                w.writerow([i,groups[i],seed,len(bases[i]),len(refs[i]),len(code)]+[stats[k] for k in fields])


if __name__ == '__main__':
    main()
