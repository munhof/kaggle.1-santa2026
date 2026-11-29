"""Use remaining T2 allowance on complementary engines, without repeating T1."""
import json,csv
from experiments.competitive_solver.campaign import OUT,RUNS,cpu,Puzzle,Portfolio,validate_candidate,validate_portfolio,digest,ROOT
from experiments.competitive_solver.strategies import hybrid,regional

def main():
    path=OUT/'results.jsonl'; rows=[json.loads(x) for x in path.read_text().splitlines()]
    inputs=RUNS/'cycle_43zo97pl/scored_eligible_puzzles.csv'
    puzzles={r['id']:Puzzle.from_dict(r) for r in csv.DictReader(inputs.open())}
    dest=OUT/'portfolios'
    programs={r['id']:json.loads(r['program']) for r in csv.DictReader((dest/'scored.csv').open())}
    portfolio=Portfolio(dest/'versions',programs,lambda pid,p:validate_candidate(puzzles[pid],p))
    targets=[r['puzzle_id'] for r in rows if r['tier']=='T2']
    for pid in targets:
        spent=sum(r['cpu_seconds'] for r in rows if r['puzzle_id']==pid and r['tier'].startswith('T2'))
        remaining=10-spent
        if remaining<.25:continue
        strategy='G9' if targets.index(pid)%2 else 'G11+G8_M2'
        code=portfolio.programs[pid];start=cpu()
        try:
            prog,meta=(regional if strategy=='G9' else hybrid)(puzzles[pid],code,remaining*.85,20261201)
            portfolio.accept(pid,prog,strategy)
            row=dict(puzzle_id=pid,tier='T2_remaining',strategy=strategy,initial=len(code),physical=len(portfolio.programs[pid]),saved=len(code)-len(portfolio.programs[pid]),details=meta)
        except Exception as e:row=dict(puzzle_id=pid,tier='T2_remaining',strategy=strategy,initial=len(code),physical=len(code),saved=0,error=repr(e))
        row['cpu_seconds']=cpu()-start;rows.append(row)
        with path.open('a') as f:f.write(json.dumps(row)+'\n')
        print(pid,strategy,row['saved'],row.get('error'),row['cpu_seconds'],flush=True)
    with (dest/'scored.csv').open('w') as f:
        w=csv.writer(f);w.writerow(['id','program']);w.writerows((pid,json.dumps(portfolio.programs[pid])) for pid in sorted(puzzles))
    summary=json.loads((OUT/'summary.json').read_text())
    summary.update(scored=validate_portfolio(inputs,dest/'scored.csv'),cpu_seconds=sum(r['cpu_seconds'] for r in rows),saved=12372-sum(map(len,portfolio.programs.values())),strategy_performance={s:dict(cpu_seconds=sum(r['cpu_seconds'] for r in rows if r['strategy']==s),saved=sum(r['saved'] for r in rows if r['strategy']==s)) for s in {r['strategy'] for r in rows}})
    (OUT/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    manifest=json.loads((OUT/'manifest.json').read_text())
    for p in [*Path(__file__).parent.glob('*.py'),path,dest/'scored.csv']:
        manifest[str(p.relative_to(ROOT))]=digest(p)
    (OUT/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
from pathlib import Path
if __name__=='__main__':main()
