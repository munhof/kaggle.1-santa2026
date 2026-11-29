"""Causal replay and deterministic promotion on G7 checkpoint observations."""
import argparse
import json
import math
from collections import Counter
from pathlib import Path

RUN = Path(__file__).resolve().parent.parent
TERMINAL = {'exhausted', 'error', 'optimal', 'infeasible'}


def visible(trace, consumed):
    return next((r for r in reversed(trace) if r['cpu'] <= consumed), None)


def priority(row, old, base):
    if row is None:
        return (0, 0, 0, 0)
    old = old or dict(unique=0, states=0, physical_valid=0, cpu=0)
    span = max(0.001, row['cpu']-old['cpu'])
    return (base-row['best_physical'], base-row['best_dag'],
            (row['physical_valid']-old['physical_valid'])/span,
            (math.log1p(row['unique']-old['unique'])
             + 0.1*math.log1p(row['states']-old['states']))/span)


def compare(traces, base, budget, chunk=5, horizon=10):
    keys = sorted(traces)
    results = {}
    if budget < 0 or chunk <= 0 or horizon <= 0:
        raise ValueError('invalid policy budget or time cap')
    for policy in ('P0','P1'):
        spent = Counter()
        physical = dict(base)
        structural = {}
        allocations = []
        total = 0
        while total < budget:
            observations = {k: visible(traces[k],spent[k]) for k in keys}
            eligible = [k for k,r in observations.items()
                        if spent[k] < horizon and (not r or r['status'].lower() not in TERMINAL)]
            explore = policy == 'P1' and len(allocations)%5 == 0
            if not eligible:
                cost = budget-total
                allocations.append(dict(puzzle=None, engine=None, cpu=cost, exploration=False))
                total += cost
                continue
            if policy == 'P0' or explore:
                chosen = min(eligible, key=lambda k:(spent[k],k))
            else:
                chosen = max(eligible,key=lambda k:(priority(observations[k],
                        visible(traces[k],spent[k]-chunk),base[k[0]]),-spent[k],k))
            p,e = chosen
            cost = min(budget-total,chunk,horizon-spent[chosen])
            spent[chosen] += cost
            total += cost
            row = visible(traces[chosen],spent[chosen])
            if row:
                physical[p] = min(physical[p],row['best_physical'])
                structural[p] = min(structural.get(p,base[p]),row['best_dag'])
            allocations.append(dict(puzzle=p,engine=e,cpu=cost,exploration=explore,
                                    observed_cpu=row['cpu'] if row else None,
                                    revealed_unique=row['unique'] if row else 0,
                                    physical_saved=sum(base.values())-sum(physical.values())))
        results[policy] = dict(cpu=total,saved=sum(base.values())-sum(physical.values()),
            physical=physical,structural=structural,allocations=allocations,
            observed_unique=sum((visible(traces[k],t) or {}).get('unique',0) for k,t in spent.items()),
            unknown_tail_cpu=sum(t for k,t in spent.items() if not traces[k]) + sum(
                 max(t-traces[k][-1]['cpu'],0) for k,t in spent.items() if traces[k]))
    return results


def promote(traces, base, target, budget, min_cpu=0):
    active = {k:t for k,t in traces.items() if t and min_cpu <= t[-1]['cpu'] < target and t[-1]['cpu'] > 0
              and t[-1]['status'].lower() not in TERMINAL}
    def score(k):
        t=active[k]
        return priority(t[-1],visible(t,t[-1]['cpu']-5),base[k[0]])
    jobs = []
    used_engines = set()
    while active:
        remaining = [k for k,t in active.items() if target-t[-1]['cpu'] <= budget]
        if not remaining:
            break
        explore = len(jobs)%5 == 0
        if explore:
            chosen = min(remaining,key=lambda k:(k[1] in used_engines,score(k),k))
        else:
            chosen = max(remaining,key=lambda k:(k[1] not in used_engines,score(k),k))
        spent = active.pop(chosen)[-1]['cpu']
        budget -= target-spent
        used_engines.add(chosen[1])
        jobs.append([*chosen,target])
    return jobs


def read_traces(directory, allowed):
    traces = {}
    for path in sorted(directory.glob('*.json')):
        row = json.loads(path.read_text())
        if row['puzzle_id'] in allowed:
            traces[row['puzzle_id'],row['engine']] = row['trace']
    return traces


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--output',required=True)
    ap.add_argument('--budget',type=int,default=240)
    ap.add_argument('--horizon',type=int,default=10)
    ap.add_argument('--target',type=int,default=60)
    ap.add_argument('--promote-cpu',type=float,default=400)
    ap.add_argument('--checkpoints',type=Path,default=RUN/'checkpoints')
    ap.add_argument('--min-cpu',type=float,default=0)
    args=ap.parse_args()
    if Path(args.output).name!=args.output:
        ap.error('output must be a file name in scheduler')
    manifest=json.loads((RUN/'manifest.json').read_text())
    traces=read_traces(args.checkpoints,manifest['ids'])
    base={k:manifest['features'][k]['physical_len'] for k in manifest['ids']}
    result=dict(policies=compare(traces,base,args.budget,horizon=args.horizon),
                promote=promote(traces,base,args.target,args.promote_cpu,args.min_cpu),
                source_pairs=len(traces),virtual_horizon=args.horizon)
    with (RUN/'scheduler'/args.output).open('x') as stream:
        json.dump(result,stream,indent=2)
    print(result['promote'])

if __name__=='__main__':
    main()
