"""Evaluate public instances only, with append-free runs and comparable CPU limits."""
import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

from controls import RUN, accept, cpu, previous
from elf_calculator.constructors.elf_baselines import Puzzle, validate

sys.path[:0]=[str(RUN/'integration'),str(RUN/'regional_synthesis')]

def load_dataset(phase):
    manifest=json.loads((RUN/'manifest.json').read_text())
    if phase in ('practice','scored'):
        if phase=='scored' and not (RUN/'promotion.json').is_file():
            raise ValueError('P3 requires a sealed promotion decision')
        if phase=='scored' and not json.loads((RUN/'promotion.json').read_text())['promoted']:
            raise ValueError('Promotion criterion unmet')
        spec=manifest['datasets'][phase]
        ids=json.loads((RUN/'cohorts.json').read_text())[phase]['ids']
        assert len(ids)==12 and not set(ids)&set(manifest['excluded'])
        with open(spec['puzzles']) as src:
            ps={r['id']:r for r in csv.DictReader(src) if r['id'] in ids}
        with open(spec['baseline']) as src:
            codes={r['id']:json.loads(r['program']) for r in csv.DictReader(src) if r['id'] in ids}
        return [dict(id=pid,puzzle=ps[pid],incumbent=codes[pid],split=phase) for pid in ids]
    with (RUN/'benchmark'/'public.jsonl').open() as src:
        return [r for r in map(json.loads,src) if r['split']==phase]

def regional(p,original,row,method,seconds,s4,max_regions,hints,minimum,maximum):
    from region_integration import select_regions, evaluate, make_region
    from solver import solve,solve_g8
    solver=solve if method=='G9' else solve_g8
    start=cpu()
    regions=list(select_regions(p,original,minimum=minimum,maximum=maximum,max_regions=max_regions))
    # The benchmark may expose a cut without revealing its known replacement.
    hint=row.get('region_hint',next(iter(row.get('region_hints',[])),None)) if hints else None
    if hint:
        nodes=hint.get('nodes') if isinstance(hint,dict) else hint
        if nodes:
            r=make_region(p,original,nodes)
            regions=[r]+[x for x in regions if x['region_id']!=r['region_id']]
    regions=regions[:max_regions]
    best=original
    attempts=[]
    for i,r in enumerate(regions):
        remaining=seconds-(cpu()-start) if row['split'] not in ('practice','scored') else seconds*(len(regions)-i)
        if remaining<.006:
            break
        result=solver(r['inputs'],r['outputs'],p.value_limit,r['region_size']-1,remaining/(len(regions)-i))
        trial=dict(region=r,**result)
        if result.get('path') is not None:
            try:
                execution=evaluate(p,original,r,result['path'],s4_seconds=min(s4,max(0,seconds-(cpu()-start))))
                trial['evaluation']=execution
                if execution['global_dag_after']<=execution['global_dag_before']:
                    best=accept(p,best,execution['program'])
            except (ValueError,KeyError,TypeError,IndexError) as exc:
                trial['integration_error']=str(exc)
        attempts.append(trial)
    return best,attempts

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('phase',choices=('development','calibration','holdout','practice','scored'))
    ap.add_argument('--output',required=True)
    ap.add_argument('--methods',nargs='+',default=['LNS','G5-A','G8-full','G8-regional','G9'])
    ap.add_argument('--seconds',type=float,default=1)
    ap.add_argument('--regions',type=int,default=4)
    ap.add_argument('--s4',type=float,default=.1)
    ap.add_argument('--minimum',type=int,default=5)
    ap.add_argument('--maximum',type=int,default=12)
    ap.add_argument('--hints',action='store_true')
    o=ap.parse_args()
    out=RUN/'benchmarks'/o.output
    out.mkdir()
    cases=load_dataset(o.phase)
    if not cases:
        raise ValueError('No public cases')
    with (out/'manifest.json').open('x') as f:
        json.dump(dict(parameters=vars(o),cases=[r['id'] for r in cases],
            public_inputs_hash=hashlib.sha256(json.dumps(cases,sort_keys=True).encode()).hexdigest()),f,indent=2)
    with (out/'results.jsonl').open('x',buffering=1) as log:
        for row in cases:
            p=Puzzle.from_dict(row['puzzle'])
            old=row['incumbent']
            validate(p,old)
            for method in o.methods:
                start=cpu()
                code=old
                extra={}
                try:
                    if method in ('G9','G8-regional'):
                        code,attempts=regional(p,old,row,method,o.seconds,o.s4,o.regions,o.hints,o.minimum,o.maximum)
                        status='COMPLETED'
                        extra['attempts']=attempts
                    else:
                        code,status=previous(method,p,old,o.seconds)
                except Exception as exc:
                    status='ERROR'
                    extra['error']=repr(exc)
                validate(p,code)
                result=dict(id=row['id'],puzzle_id=p.id,split=row['split'],method=method,
                    class_=row.get('class'),baseline=len(old),final=len(code),saved=len(old)-len(code),
                    program=code if len(code)<len(old) else None,status=status,cpu_seconds=cpu()-start,**extra)
                log.write(json.dumps(result,separators=(',',':'))+'\n')
                print(row['id'],method,status,result['saved'],flush=True)
if __name__=='__main__':
    main()
