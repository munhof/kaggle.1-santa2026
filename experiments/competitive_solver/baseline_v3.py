"""Run E1 from the repository root. Use an empty output directory for replication."""
import argparse
import csv
import hashlib
import json
import operator
import os
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from elf_calculator.constructors.elf_baselines import Puzzle
from experiments.competitive_solver.independent_planner import CONSTRUCTORS
from experiments.competitive_solver.validator.validate_candidate import validate_candidate
from experiments.research_coordination.runs.cycle_g11_macro01.macro_synthesis.macro_generator import synthesize_macro
from experiments.research_coordination.runs.cycle_g11_macro01.bidirectional.bidirectional_engine import synthesize_bidirectional
from scripts.tail_cross import compile_graph

RUNS = Path('experiments/research_coordination/runs')
OUT = Path('experiments/competitive_solver/runs/campaign_v3/construction')
BASE = OUT.parents[1] / 'campaign_v21/portfolios'
OPS = {'+': operator.add, '-': operator.sub, '*': operator.mul, '/': operator.floordiv}


def cpu():
    import resource, time
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    return time.process_time() + children.ru_utime + children.ru_stime


def rows(path):
    with path.open(newline='') as f:
        return list(csv.DictReader(f))


def generate(p, method):
    if method in CONSTRUCTORS:
        return CONSTRUCTORS[method](p)
    if method == 'G11_macro':
        pool = synthesize_macro(p, budget_s=.05,confidence=0.)
    else:
        pool = synthesize_bidirectional(p.starting_values,p.targets,p.value_limit,puzzle_id=p.id,budget_ms=40,max_candidates=3)['candidates']
    if not pool:
        raise ValueError('empty candidate pool')
    candidate = min(pool,key=lambda c:c['global_dag_cost'])
    graph = {int(v):(op,int(a),int(b)) for v,op,a,b in candidate['producers']}
    return compile_graph(p.starting_values + [None]*(48-len(p.starting_values)),p.targets,graph,False,False)[0]


def metrics(p, program):
    regs = p.starting_values.copy()+[None]*(48-len(p.starting_values))
    seen = set(p.starting_values)
    consumers = defaultdict(set)
    writes = pressure = repeat = remat = 0
    live = set()
    for op,i,j,d in reversed(program):
        live.discard(d)
        live.update([i,j])
        pressure=max(pressure,len(live))
    for op,i,j,d in program:
        a,b=regs[i],regs[j]
        v=OPS[op](a,b)
        consumers[a].add(v)
        consumers[b].add(v)
        repeat+=v in seen
        remat+=v in seen and v not in regs
        writes+=regs[d] is not None
        regs[d]=v
        seen.add(v)
    produced=seen-set(p.starting_values)
    shared=sum(len(consumers[v])>1 for v in produced)
    return dict(dag_producers=len(produced),private_producers=len(produced)-shared,shared_producers=shared,
                max_register_pressure=pressure,recomputations=repeat,spill_count=remat,overwrites=writes)


def run(out):
    start=cpu()
    pred={r['puzzle_id']:r for r in rows(RUNS/'cycle_g11_macro01/classification/scored_predictions.csv')}
    cohort=json.loads((OUT/'cohort.json').read_text())
    out.mkdir(parents=True,exist_ok=True)
    groups=defaultdict(list)
    methods=[*CONSTRUCTORS,'G11_macro','G11_bidir']
    with (out/'attempts.jsonl').open('x') as log:
        for split,path in [('practice',Path('practice_puzzles.csv')),('scored',RUNS/'cycle_43zo97pl/scored_eligible_puzzles.csv')]:
            previous={r['id']:len(json.loads(r['program'])) for r in rows(BASE/f'{split}.csv')}
            with (out/f'{split}.csv').open('x') as f:
                writer=csv.writer(f);writer.writerow(['id','program'])
                for spec in rows(path):
                    p=Puzzle.from_dict(spec)
                    if split=='scored' and p.id not in cohort: continue
                    best=None
                    for name in methods:
                        if cpu()-start>248: raise RuntimeError('E1 CPU reserve reached')
                        t=cpu()
                        record=dict(puzzle_id=p.id,split=split,strategy=name,incumbent_length=previous[p.id],random_seed=None,restart_id=0,
                                    family_predicted=pred.get(p.id,{}).get('predicted_family',spec.get('family')),family_confidence=pred.get(p.id,{}).get('confidence'))
                        try:
                            code=generate(p,name)
                            replay=validate_candidate(p,code)
                            record.update(metrics(p,code),candidate_hash=replay['sha256'],targets_completed=len(set(p.targets)),physical_length=len(code),
                                          physical_gap=len(code)-previous[p.id],validation_status='valid')
                            if best is None or len(code)<len(best):best=code
                        except (ValueError,RecursionError,KeyError,IndexError,RuntimeError) as exc:
                            record.update(validation_status='failed',error=str(exc))
                        record['cpu_seconds']=cpu()-t
                        log.write(json.dumps(record)+'\n')
                        groups[split,name].append(record)
                    if best is None: raise ValueError(f'G0: no valid program for {p.id}')
                    writer.writerow([p.id,json.dumps(best,separators=(',',':'))])
    summary={}
    for (split,method),items in groups.items():
        valid=[r for r in items if r['validation_status']=='valid']
        summary[f'{split}/{method}']=dict(valid=len(valid),attempted=len(items),median_gap=median([r['physical_gap'] for r in valid]) if valid else None,
            cpu=sum(r['cpu_seconds'] for r in items),errors=dict(Counter(r.get('error') for r in items if 'error' in r)))
    summary['cpu_seconds']=cpu()-start
    (out/'summary.json').write_text(json.dumps(summary,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,default=OUT)
    run(parser.parse_args().out)
