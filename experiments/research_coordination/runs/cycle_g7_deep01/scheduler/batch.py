"""Run explicitly allocated cumulative budgets with at most four concurrent workers."""
import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE=Path(__file__).resolve().parent
RUN=HERE.parent

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('name')
    ap.add_argument('--engine',choices=('deep','shared','lns','exact'))
    ap.add_argument('--allocations',type=Path)
    args=ap.parse_args()
    if bool(args.engine)==bool(args.allocations):
        ap.error('select either --engine or --allocations')
    manifest=json.loads((RUN/'manifest.json').read_text())
    jobs=[(pid,args.engine,10) for pid in manifest['ids']] if args.engine else json.loads(args.allocations.read_text())
    assert len({(p,e) for p,e,_ in jobs})==len(jobs)
    assert all(p in manifest['ids'] and e in ('deep','shared','lns','exact') and 0<t<=300 for p,e,t in jobs)
    out=RUN/'benchmarks'/args.name
    out.mkdir()
    env=os.environ|dict(PYTHONDONTWRITEBYTECODE='1',PYTHONPATH='/tmp/santa-cycle-milp:.',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1')
    def task(job):
        pid,engine,target=job
        with (out/f'{pid}_{engine}.log').open('x') as stream:
            result=subprocess.run([sys.executable,'-B',str(HERE/'runtime.py'),engine,pid,str(target)],
                                  env=env,stdout=stream,stderr=subprocess.STDOUT)
        return dict(puzzle_id=pid,engine=engine,target=target,exit_code=result.returncode)
    with ThreadPoolExecutor(max_workers=manifest['budget']['workers_max']) as pool:
        results=list(pool.map(task,jobs))
    (out/'results.json').write_text(json.dumps(results,indent=2))
    if any(r['exit_code'] for r in results):
        raise SystemExit(1)

if __name__=='__main__':
    main()
