"""Summarize matched CPU ceilings and common-horizon anytime results."""
import json
from collections import defaultdict
from itertools import groupby
from statistics import median
from experiments.competitive_solver.v3_search import RUN


def summarize():
    results={}
    for group in ('multi_target','physical_search','multi_start','benchmarks'):
        groups=defaultdict(list)
        with (RUN/group/'attempts.jsonl').open() as src:
            for line in src:
                r=json.loads(line)
                key=(r['policy'],r['physical'],r['max_attempts'])
                groups[(r['puzzle_id'],key)].append(r)
        common={}
        for pid,key in groups:
            # An arm that stops early holds its previous valid result for
            # the rest of its allotted time, without charging idle CPU.
            common[pid]=min(x[-1]['cpu_elapsed'] for (p,k),x in groups.items() if p==pid)
        out=defaultdict(list)
        for (pid,key),rows in groups.items():
            valid=[x for x in rows if x['validation_status']=='valid']
            matched=[x for x in valid if x['cpu_elapsed']<=common[pid]]
            row=min(valid,key=lambda x:x['physical_length']) if valid else {}
            out[str(key)].append(dict(id=pid,completed=len(valid),attempts=len(rows),
                cpu=rows[-1]['cpu_elapsed'],best=row.get('physical_length'),
                private=row.get('private_producers'),recomputations=row.get('recomputations'),
                matched_horizon_cpu=common[pid],matched_best=min(
                (x['physical_length'] for x in matched),default=None)))
        results[group]=out
    (RUN/'benchmarks/comparisons.json').write_text(json.dumps(results,indent=2))
    return results

if __name__=='__main__':
    summarize()
