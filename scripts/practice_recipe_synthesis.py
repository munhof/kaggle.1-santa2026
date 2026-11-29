"""Practice-only pilot of synthesized helper chains with joint recipe selection."""
import csv
import json
import random
from pathlib import Path
from tempfile import mkdtemp

from elf_calculator.optimizers.elf_recipe_synthesis import synthesize
from scripts.practice_plateau import DATA, ROOT, Puzzle, portfolio, validate

SECONDS = 2.0
ANCHORS = 8
DEPTH = 2
SAMPLE = 12


def main():
    bases = portfolio(ROOT/'reports/planner_polish/practice.csv')
    refs = portfolio(ROOT/'reports/shared_factors_practice/portfolio.csv')
    with DATA.open() as f:
        puzzles = {p.id: p for p in map(Puzzle.from_dict, csv.DictReader(f))}
    eligible = sorted(i for i in bases if len(bases[i]) > len(refs[i]))
    rng = random.Random(20261124)
    sample = rng.sample(eligible, SAMPLE)
    out = Path(mkdtemp(prefix='recipe_synthesis_practice_', dir=ROOT/'reports'))
    print(out, flush=True)
    with (out/'results.csv').open('w') as f, (out/'programs.csv').open('w') as programs:
        writer, saved = csv.writer(f), csv.writer(programs)
        writer.writerow(['id','base','known_practice','final','status','generated_helpers','candidate_values','cpu_seconds'])
        saved.writerow(['id','program'])
        for pid in sample:
            code, status, stats = synthesize(puzzles[pid], bases[pid], DEPTH, ANCHORS, SECONDS)
            validate(puzzles[pid], code)
            writer.writerow([pid,len(bases[pid]),len(refs[pid]),len(code),status,
                             stats.get('generated_helpers',0),stats.get('candidate_values',0),
                             stats.get('cpu_seconds','')])
            saved.writerow([pid,json.dumps(code,separators=(',',':'))])
    print('sample',sample,'output',out,flush=True)


if __name__ == '__main__':
    main()
