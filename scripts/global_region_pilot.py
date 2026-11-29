"""Local R1/R2/R3 pilot, with immutable input portfolios and a SQLite recipe bank."""
import argparse
import csv
import json
import random
from collections import Counter
from pathlib import Path
from tempfile import mkdtemp
from time import process_time

from elf_calculator.optimizers.elf_partial import allocate, ordered, recipes
from elf_calculator.constructors.elf_baselines import Puzzle, validate
from scripts.global_regions import insert, library, packed, regions, signature, solve
from scripts.recipe_transfer_pilot import DATA, ROOT, programs, export_verified, digest
from scripts.validate_submission import verify
from scripts.practice_dag_scheduling import compare
from scripts.experimental_recipe_transfer import checked

PRACTICE = ROOT/'reports/practice_multi_schedule_5l2e52fb/portfolio_combined.csv'
SCORED = ROOT/'reports/public_frontier_128182/submission.csv'
SAMPLE = ROOT/'reports/parameterized_recipes/runs/pilot_sj750l7s/manifest.json'


def puzzles(path):
    with path.open() as f:
        return {p.id:p for p in map(Puzzle.from_dict,csv.DictReader(f))}


def write(path, obj):
    with path.open('x') as f:
        json.dump(obj,f,indent=2)


def extract(out, opt):
    db = library(out/'recipes.sqlite')
    stats = {}
    counts = Counter()
    for dataset, data, portfolio, expected in (
        ('practice', DATA, PRACTICE, (200,31656)),
        ('scored', ROOT/'puzzles.csv', SCORED, (1000,128182))):
        start = process_time()
        if verify(data, portfolio) != expected:
            raise ValueError(f'Unexpected portfolio {portfolio}')
        rows = puzzles(data)
        for pid,code in programs(portfolio).items():
            h = signature(code)
            for r in regions(rows[pid],code,*opt):
                insert(db,r,dataset,pid,h)
                counts[dataset]+=1
        db.commit()
        n,sh,m = db.execute('SELECT count(*),count(distinct shape),sum(no>1) FROM recipe').fetchone()
        stats[dataset]=dict(programs=len(rows), occurrences=counts[dataset], cumulative_unique=n,
                            cumulative_shapes=sh, cumulative_multioutput=m,cpu=process_time()-start)
        print(dataset,stats[dataset],flush=True)
    db.close()
    write(out/'library.json',stats)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--min-ops',type=int,default=3)
    parser.add_argument('--max-ops',type=int,default=8)
    parser.add_argument('--max-inputs',type=int,default=3)
    parser.add_argument('--max-outputs',type=int,default=3)
    args=parser.parse_args()
    out=Path(mkdtemp(prefix='global_regions_',dir=ROOT/'reports'))
    opt=tuple(vars(args).values())
    write(out/'manifest.json',dict(parameters=vars(args), seed=26, sample=json.loads(SAMPLE.read_text())['pilot'],
         sha256={str(p.relative_to(ROOT)):digest(p.read_bytes()) for p in
         (DATA,ROOT/'puzzles.csv',PRACTICE,SCORED,SAMPLE,Path(__file__),ROOT/'scripts/global_regions.py')}))
    print(out,flush=True)
    extract(out,opt)
