"""Run the fixed plateau search at 12 CPU seconds per arm on the public portfolio."""
import argparse
import csv
import json
import random
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from tempfile import mkdtemp

from scripts.practice_budget_scaling import SEEDS, trial
from scripts.practice_plateau import ROOT, Puzzle, portfolio, validate
from scripts.validate_submission import verify

BUDGET = 3.0
BASE = ROOT/'reports/public_scaffold_scored/portfolio.csv'


def run_job(args):
    p, base = args
    from scripts.practice_plateau import search, rewrite, recipes
    import time
    results = []
    for seed in SEEDS:
        for arm, exploratory in (('strict', False), ('plateau', True)):
            rng = random.Random(seed)
            def signature(code):
                return frozenset((v, op, *sorted((a,b))) if op in ('+','*') else (v,op,a,b)
                                 for v,(op,a,b) in recipes(p,code).items())
            code,path,attempts,distinct=search(base,lambda parent:rewrite(p,parent,rng),
                signature,exploratory,10_000_000,BUDGET/len(SEEDS),seed)
            validate(p,code)
            results.append((seed,arm,code,path,attempts,distinct))
    best=min([base]+[r[2] for r in results],key=len)
    return p.id,results,best


def main():
    assert verify(ROOT/'puzzles.csv', BASE)==(1000,130922)
    bases=portfolio(BASE)
    with (ROOT/'puzzles.csv').open() as f:
        puzzles={p.id:p for p in map(Puzzle.from_dict,csv.DictReader(f))}
    parser=argparse.ArgumentParser()
    parser.add_argument('--resume',type=Path)
    parser.add_argument('--limit',type=int,default=10)
    args=parser.parse_args()
    out=args.resume or Path(mkdtemp(prefix='budget_scaling_scored_',dir=ROOT/'reports'))
    print(out,flush=True)
    prior=set()
    if args.resume:
        with (out/'results.csv').open() as old:
            prior={r['id'] for r in csv.DictReader(old)}
        stats_mode=sub_mode='a'
    else:
        stats_mode=sub_mode='w'
    with (out/'results.csv').open(stats_mode) as stats,(out/'submission.csv').open(sub_mode) as sub,ProcessPoolExecutor(14,mp_context=get_context('fork')) as pool:
        w,s=csv.writer(stats),csv.writer(sub)
        if not args.resume:
            w.writerow(['id','seed','arm','base','final','path','attempts','distinct'])
            s.writerow(['id','program'])
        total=0;wins=0
        pending=[i for i in bases if i not in prior]
        for offset in range(0,len(pending),args.limit):
            batch=pending[offset:offset+args.limit]
            for pid,results,best in pool.map(run_job,[(puzzles[i],bases[i]) for i in batch]):
                for seed,arm,code,path,attempts,distinct in results:
                    w.writerow([pid,seed,arm,len(bases[pid]),len(code),json.dumps(path),attempts,distinct])
                s.writerow([pid,json.dumps(best,separators=(',',':'))])
            stats.flush();sub.flush()
            prior.update(batch)
            print(len(prior),'of 1000 saved',flush=True)
    if len(prior)==1000:
        print('validated',verify(ROOT/'puzzles.csv',out/'submission.csv'),'path',out,flush=True)


if __name__=='__main__':
    main()
