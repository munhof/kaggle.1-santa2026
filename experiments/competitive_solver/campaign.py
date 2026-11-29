"""Reproducible eligible-only physical campaign with resumable committed records."""
import csv,json,hashlib,resource,time,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from elf_calculator.constructors.elf_baselines import Puzzle
from experiments.competitive_solver.portfolio import Portfolio
from experiments.competitive_solver.strategies import ADAPTERS,RUNS
from experiments.competitive_solver.scheduler import choose,priority
from experiments.competitive_solver.validator.validate_candidate import validate_candidate,validate_portfolio
OUT=ROOT/'experiments/competitive_solver/runs/campaign_v1'
def cpu():
    c=resource.getrusage(resource.RUSAGE_CHILDREN)
    return time.process_time()+c.ru_utime+c.ru_stime
def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
    if not (OUT/'audit/summary.json').exists(): raise RuntimeError('Audit closure required')
    inputs=RUNS/'cycle_43zo97pl/scored_eligible_puzzles.csv'
    baseline=RUNS/'cycle_g12_gap01/portfolios/scored.csv'
    practice=RUNS/'cycle_g12_gap01/portfolios/practice.csv'
    puzzles={r['id']:Puzzle.from_dict(r) for r in csv.DictReader(inputs.open())}
    programs={r['id']:json.loads(r['program']) for r in csv.DictReader(baseline.open())}
    assert len(puzzles)==97 and puzzles.keys()==programs.keys()
    assert not {'scored_0223','scored_0287','scored_0369'}&puzzles.keys()
    predictions={r['puzzle_id']:r for r in csv.DictReader((RUNS/'cycle_g11_macro01/classification/scored_predictions.csv').open())}
    portfolio=Portfolio(OUT/'portfolios/versions',programs,lambda pid,p:validate_candidate(puzzles[pid],p))
    records=OUT/'results.jsonl'
    rows=[json.loads(x) for x in records.read_text().splitlines()] if records.exists() else []
    for file in sorted((OUT/'portfolios/versions').glob('*.json')):
        item=json.loads(file.read_text()); portfolio.accept(item['puzzle_id'],item['program'],item['strategy'])
    done={(r['puzzle_id'],r['tier']) for r in rows}
    for tier,budget in [('T1',2.),('T2',10.),('T3',60.)]:
        if tier=='T1': ids=sorted(puzzles)
        elif tier=='T2':
            prior=[r for r in rows if r['tier']=='T1']
            signal=[r for r in sorted(prior,key=priority) if r.get('structural_progress') or r['saved']]
            explore=[r for r in sorted(prior,key=lambda r:r['puzzle_id']) if r not in signal][::12][:4]
            ids=[r['puzzle_id'] for r in signal[:8]+explore]
        else:
            ids=[r['puzzle_id'] for r in sorted(rows,key=priority) if r['saved']>0][:2]
        for index,pid in enumerate(ids):
            if (pid,tier) in done: continue
            code=portfolio.programs[pid]; strategy=choose(pid,predictions[pid],tier,index)
            started=cpu()
            try:
                candidate,meta=ADAPTERS[strategy](puzzles[pid],code,budget,20261128+index)
                validate_candidate(puzzles[pid],candidate)
                accepted=portfolio.accept(pid,candidate,strategy)
                best_structural=meta.get('best_structural',meta.get('cpp_best_dag_nodes',len(code)))
                row=dict(puzzle_id=pid,tier=tier,strategy=strategy,budget_s=budget,initial=len(code),physical=len(portfolio.programs[pid]),saved=len(code)-len(portfolio.programs[pid]),best_structural=best_structural,structural_progress=best_structural<len(code),details=meta)
            except Exception as e:
                row=dict(puzzle_id=pid,tier=tier,strategy=strategy,budget_s=budget,initial=len(code),physical=len(code),saved=0,error=repr(e))
            row['cpu_seconds']=cpu()-started
            rows.append(row)
            with records.open('a') as f: f.write(json.dumps(row)+'\n')
            print(pid,tier,row['saved'],round(row['cpu_seconds'],3),flush=True)
    dest=OUT/'portfolios';dest.mkdir(exist_ok=True)
    with (dest/'scored.csv').open('w') as f:
        w=csv.writer(f);w.writerow(['id','program'])
        w.writerows((pid,json.dumps(portfolio.programs[pid],separators=(',',':'))) for pid in sorted(puzzles))
    if not (dest/'practice.csv').exists(): (dest/'practice.csv').write_bytes(practice.read_bytes())
    verified=validate_portfolio(inputs,dest/'scored.csv')
    practice_verified=validate_portfolio(ROOT/'practice_puzzles.csv',dest/'practice.csv')
    by_strategy={s:dict(cpu_seconds=sum(r['cpu_seconds'] for r in rows if r['strategy']==s),saved=sum(r['saved'] for r in rows if r['strategy']==s)) for s in {r['strategy'] for r in rows}}
    summary=dict(scored=verified,practice=practice_verified,cpu_seconds=sum(r['cpu_seconds'] for r in rows),saved=sum(map(len,programs.values()))-sum(map(len,portfolio.programs.values())),strategy_performance=by_strategy,unique_scored=len({r['puzzle_id'] for r in rows}),improvements=[{k:v for k,v in r.items() if k!='program'} for r in portfolio.improvements])
    (OUT/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    paths=[inputs,baseline,practice,*Path(__file__).parent.glob('*.py'),*dest.glob('*.csv'),records]
    (OUT/'manifest.json').write_text(json.dumps({str(p.relative_to(ROOT)):digest(p) for p in paths},indent=2)+'\n')
if __name__=='__main__': main()
