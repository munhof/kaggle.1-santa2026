"""Small matched online comparison on copies of G7 T1 checkpoints."""
import argparse
import hashlib
import json
import shutil
from collections import Counter
from pathlib import Path
import runtime
from policy import TERMINAL, priority, visible

RUN = Path(__file__).resolve().parent.parent


def choose(policy, keys, spent, rows, base, turn):
    if policy == 'P0' or turn % 5 == 0:
        return min(keys,key=lambda k:(spent[k],k))
    def score(k):
        t=rows[k]
        return priority(t[-1],visible(t,t[-1]['cpu']-5),base[k[0]]) if t else priority(None,None,base[k[0]])
    return max(keys,key=lambda k:(score(k),-spent[k],k))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare_online(source, out, keys, budget):
    manifest=json.loads((RUN/'manifest.json').read_text())
    base={k:manifest['features'][k]['physical_len'] for k in manifest['ids']}
    origins={(p,e):source/f'{p}_{e}.json' for p,e in keys}
    hashes={p.name:digest(p) for p in origins.values()}
    out.mkdir()
    output={}
    for policy in ('P0','P1'):
        workspace=out/policy
        workspace.mkdir()
        for name in ('manifest.json','engines'):
            (workspace/name).symlink_to(RUN/name)
        (workspace/'checkpoints').mkdir()
        for src in origins.values():
            shutil.copyfile(src,workspace/'checkpoints'/src.name)
        def read(k):
            return json.loads((workspace/'checkpoints'/origins[k].name).read_text())
        initial={k:read(k) for k in keys}
        state=dict(initial)
        spent=Counter()
        decisions=[]
        old=runtime.RUN
        runtime.RUN=workspace
        try:
            while sum(spent.values())<budget:
                active=[k for k in keys if state[k]['status'].lower() not in TERMINAL]
                if not active:
                    break
                key=choose(policy,active,spent,{k:state[k]['trace'] for k in active},base,len(decisions))
                seconds=min(5,budget-sum(spent.values()))
                before=state[key]['cpu_seconds']
                runtime.run(key[1],key[0],before+seconds)
                state[key]=read(key)
                decisions.append(dict(pair=key,allocated=seconds,observed_cpu_before=before,
                          observed_cpu_after=state[key]['cpu_seconds'],status=state[key]['status']))
                spent[key]+=seconds
        finally:
            runtime.RUN=old
        physical=base.copy()
        for k,s in state.items():
            physical[k[0]]=min(physical[k[0]],len(s['best_program']))
        output[policy]=dict(nominal_cpu=sum(spent.values()),decisions=decisions,
            actual_cpu=sum(state[k]['cpu_seconds']-initial[k]['cpu_seconds'] for k in keys),
            new_dags=sum(len(state[k]['graphs'])-len(initial[k]['graphs']) for k in keys),
            physical=physical,physical_saved=sum(base.values())-sum(physical.values()))
    if hashes!={p.name:digest(p) for p in origins.values()}:
        raise ValueError('Original snapshot changed during online pilot')
    return dict(snapshot=str(source),sha256=hashes,budget_per_policy=budget,keys=keys,policies=output)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--name',required=True)
    ap.add_argument('--budget',type=float,default=20)
    args=ap.parse_args()
    if Path(args.name).name != args.name or not 20<=args.budget<=30:
        ap.error('invalid directory or CPU budget')
    source=RUN/'benchmarks/t1_snapshot'
    manifest=json.loads((RUN/'manifest.json').read_text())
    keys=(('scored_0630','shared'),('scored_0696','shared'),
          ('scored_0014','lns'),('scored_0221','lns'))
    if any(k[0] not in manifest['ids'] for k in keys):
        raise ValueError('pair outside frozen sample')
    out=RUN/'benchmarks'/args.name
    result=compare_online(source,out,keys,args.budget)
    with (out/'summary.json').open('x') as stream:
        json.dump(result,stream,indent=2)
    print({k:{a:b for a,b in r.items() if a not in ('decisions','physical')}
            for k,r in result['policies'].items()})

if __name__=='__main__':
    main()
