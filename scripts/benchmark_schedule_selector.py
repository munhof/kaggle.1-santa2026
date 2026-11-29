"""Marginal B0/B1 benchmark on the frozen 31,656-step practice portfolio."""
import csv
import json
import platform
from pathlib import Path
from tempfile import mkdtemp
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_schedule_select import schedule_program
from scripts.recipe_transfer_pilot import digest
from scripts.validate_submission import verify

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'practice_puzzles.csv'
BASE=ROOT/'reports/practice_multi_schedule_5l2e52fb/portfolio_combined.csv'


def read_portfolio(path):
    with path.open(newline='',encoding='utf-8') as f:
        return {r['id']:json.loads(r['program']) for r in csv.DictReader(f)}


def run():
    input_hash=digest(BASE.read_bytes())
    if verify(DATA,BASE)!=(200,31656):
        raise ValueError('Frozen input portfolio validation failed')
    puzzles={p.id:p for p in map(Puzzle.from_dict,csv.DictReader(DATA.open()))}
    inputs=read_portfolio(BASE)
    out=Path(mkdtemp(prefix='selector_b0_b1_',dir=ROOT/'reports'))
    results=[]
    portfolios={'B0':dict(inputs),'B1':{}}
    started=process_time()
    for pid in inputs:
        p=puzzles[pid]; original=inputs[pid]
        row=dict(puzzle_id=pid,input_instructions=len(original),input_hash=digest(
            json.dumps(original,separators=(',',':')).encode()))
        try:
            validate(p,original)
            t=process_time(); code,stats=schedule_program(p,original,enabled=True); cpu=process_time()-t
            validate(p,code)
            portfolios['B1'][pid]=code
            row.update(b1_instructions=len(code),winner=stats['winner'],
                       candidates=stats['candidates'],errors=stats.get('errors',{}),
                       normalization_changed=stats['normalization_changed'],
                       dag_nodes=stats['dag_nodes'],b1_cpu=cpu,status='valid')
        except Exception as e:
            portfolios['B1'][pid]=original
            row.update(b1_instructions=len(original),winner='original',candidates={},
                       errors={'benchmark':repr(e)},normalization_changed=None,dag_nodes=None,
                       b1_cpu=None,status='error_fallback')
        row['b0_instructions']=len(original)
        row['saved']=row['b0_instructions']-row['b1_instructions']
        results.append(row)
    hashes={}
    totals={}
    for mode,codes in portfolios.items():
        path=out/f'{mode}.csv'
        with path.open('x',newline='',encoding='utf-8') as f:
            w=csv.writer(f);w.writerow(['id','program'])
            for pid,code in codes.items():w.writerow([pid,json.dumps(code,separators=(',',':'))])
        count,total=verify(DATA,path); totals[mode]=dict(programs=count,instructions=total)
        hashes[mode]=digest(path.read_bytes())
    with (out/'results.csv').open('x',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in results for k in r)))
        w.writeheader()
        for r in results:w.writerow({k:json.dumps(v,sort_keys=True) if isinstance(v,(dict,list)) else v for k,v in r.items()})
    cpu=sum(r.get('b1_cpu') or 0 for r in results)
    summary=dict(input=str(BASE.relative_to(ROOT)),input_sha256=input_hash,input_programs=200,
                 input_instructions=31656,verified=totals,output_sha256=hashes,
                 b1_cpu_seconds=cpu,wall_process_cpu_seconds=process_time()-started,
                 improved=sum(r['saved']>0 for r in results),
                 unchanged=sum(r['saved']==0 for r in results),
                 saved=sum(r['saved'] for r in results),
                 reduction_percent=100*sum(r['saved'] for r in results)/31656,
                 errors=sum(r['status']!='valid' for r in results),
                 winners={k:sum(r['winner']==k for r in results) for k in ('original','S0','S1','S3')},
                 python=platform.python_version())
    (out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    (out/'manifest.json').write_text(json.dumps(dict(run_id=out.name,baseline_sha256=input_hash,
        baseline_programs=200,baseline_steps=31656,mode_definition={
        'B0':'frozen input programs, selector disabled',
        'B1':'same programs, schedule_program(enabled=True); original fallback'},
        ordering='CSV input order',cpu_measure='time.process_time per B1 ID',
        dataset_sha256=digest(DATA.read_bytes()),selector_sha256=digest(
        (ROOT/'elf_calculator/optimizers/elf_schedule_select.py').read_bytes())),indent=2)+'\n')
    lines=['# Benchmark marginal del selector S0/S1/S3','','| Modo | Programas válidos | Instrucciones |',
           '|---|---:|---:|',f"| B0 | {totals['B0']['programs']} | {totals['B0']['instructions']} |",
           f"| B1 | {totals['B1']['programs']} | {totals['B1']['instructions']} |",'',
           f"Ahorro: {summary['saved']} instrucciones ({summary['reduction_percent']:.4f} %). "
           f"Mejoraron {summary['improved']} puzzles; sin cambio {summary['unchanged']}.",
           f"CPU B1: {cpu:.3f} s; errores con fallback: {summary['errors']}.",
           'Ganadores: '+', '.join(f'{k} {v}' for k,v in summary['winners'].items())+'.']
    (out/'report.md').write_text('\n'.join(lines)+'\n')
    print(out)
    print(json.dumps(summary))


if __name__=='__main__':run()
