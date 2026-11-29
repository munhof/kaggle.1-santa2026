"""Benchmark a frozen extracted index. Every recipient is from practice."""
import argparse
import csv
import json
import random
import sqlite3
from collections import Counter
from itertools import combinations
from pathlib import Path
from time import process_time

from scripts.global_region_pilot import (DATA, PRACTICE, ROOT, SAMPLE, Puzzle, allocate,
    checked, compare, digest, export_verified, insert, library, ordered, packed, programs,
    puzzles, recipes, regions, signature, solve, validate, write)

SEED = 26
N = 12
SLOT = 0.12
SEARCH = 0.055


def select(regs, pid, policy, n):
    candidates = [r for r in regs if len(r['ops'])>=3]
    rng = random.Random(signature([SEED,pid]))
    rng.shuffle(candidates)
    if policy=='cost':
        candidates.sort(key=lambda r: (len(r['ops'])-len(r['outputs']),r['shared']),reverse=True)
    return candidates[:n]


def lookup(db, inputs, outputs, pid, program, scored):
    keys = [packed(s) for k in range(1,len(inputs)+1) for s in combinations(inputs,k)]
    marks = ','.join('?' for _ in keys)
    query = f"""SELECT r.id,r.ops,s.puzzle,s.dataset,s.origin FROM recipe r
        JOIN source s ON s.rowid=(SELECT ss.rowid FROM source ss WHERE ss.recipe=r.id
        AND ss.puzzle!=? AND ss.program!=? AND (ss.dataset!='scored' OR ?) LIMIT 1)
        WHERE r.outputs=? AND r.inputs IN ({marks}) ORDER BY r.cost,r.id"""
    yield from db.execute(query,(pid,program,scored,packed(outputs),*keys))


def local_witness(inputs,outputs,ops,limit):
    p = Puzzle('contract',list(inputs),list(outputs),limit)
    graph = {v:(op,a,b) for v,op,a,b in ops}
    order = ordered(inputs,outputs,graph)
    if order is None:
        raise ValueError('Local cycle')
    code = allocate(p,graph,order)
    validate(p,code)
    return code


def training(bank, ps, base, ids, opt, events):
    start=process_time()
    count=Counter()
    for pid in sorted(base.keys()-set(ids)):
        p=ps[pid]
        regs=list(regions(p,base[pid],*opt))
        for r in select(regs,pid,'cost',3)+select(regs,pid,'random',3):
            count['attempts']+=1
            sol=solve(r['inputs'],r['outputs'],p.value_limit,len(r['ops']),'beam',500,SEARCH)
            path=sol['path']
            if not path:
                continue
            c=local_witness(r['inputs'],r['outputs'],path,p.value_limit)
            sp=Puzzle('source',list(r['inputs']),list(r['outputs']),p.value_limit)
            recipe=next(x for x in regions(sp,c,1,len(c),3,3) if len(x['nodes'])==len(c))
            info=dict(synthetic_puzzle_id=signature([pid,r['nodes']]),original_cost=len(r['ops']),
                      best_cost=len(c),algorithm='beam',optimality_proven=sol['proven'])
            rid=insert(bank,recipe,'practice',pid,signature(base[pid]),'synthesized',info)
            events.write(packed(dict(recipe=rid,source=pid,**info))+'\n')
            count['inserted']+=1
    bank.commit()
    return dict(count,cpu=process_time()-start,unique=bank.execute('select count(*) from recipe').fetchone()[0])


def patch(p,code,own,original_order,r,ops):
    # Only output producers may change at the boundary. Preserve all other
    # external producers, including pre-existing producers of donor intermediates.
    old = {v:(op,a,b) for v,op,a,b in r['ops']}
    if len(old)!=len(r['ops']) or any(own.get(v)!=rule for v,rule in old.items()):
        return 'ambiguous_producer',{},None
    external={a for v in original_order if v not in old for a in own[v][1:]}|set(p.targets)
    if (external & old.keys())-set(r['outputs']):
        return 'external_use',{},None
    graph={v:rule for v,rule in own.items() if v not in old}
    known=set(r['inputs'])
    for v,op,a,b in ops:
        if a not in known or b not in known or checked(op,a,b,p.value_limit)!=v:
            raise ValueError('Invalid local recipe')
        known.add(v)
        if v not in p.starting_values:
            graph.setdefault(v,(op,a,b))
    if not set(r['outputs'])<=known:
        return 'missing_output',{},None
    try:
        order=ordered(p.starting_values,p.targets,graph)
    except KeyError:
        return 'missing_dependency',{},None
    if order is None:
        return 'cycle',{},None
    delta=len(original_order)-len(order)
    if len(order)>=len(code):
        return 'operation_bound',{},delta
    return 'compile',{v:graph[v] for v in order},delta


def experiment(folder, label, modes, db, syn, ps, base, ids, opt, manifest):
    folder.mkdir()
    write(folder/'manifest.json',dict(manifest,modes=modes,seed=SEED,regions_per_policy=N,
           cpu_per_region=SLOT,search_cpu=SEARCH,state_cap=500,beam_width=24))
    rows=[]
    summary={}
    with (folder/'events.jsonl').open('x') as log:
        def emit(row):
            log.write(packed(row)+'\n')
        for mode,policy in modes:
            bests={}
            sums=Counter()
            for pid in ids:
                started=process_time()
                code=base[pid]
                p=ps[pid]
                h=signature(code)
                own=recipes(p,code)
                orig=ordered(p.starting_values,p.targets,own)
                pool=list(regions(p,code,*opt))
                choices=select(pool,pid,policy,N)
                best=code
                c=Counter(regions_available=sum(len(r['ops'])>=3 for r in pool))
                for r in choices:
                    t=process_time()
                    uid=signature([pid,r['nodes']])
                    context=dict(puzzle=pid,region=uid,nodes=r['nodes'],mode=mode,policy=policy)
                    c['regions']+=1
                    if len(r['outputs'])>1:
                        c['multioutput']+=1
                    if mode in ('bfs','beam'):
                        sol=solve(r['inputs'],r['outputs'],p.value_limit,len(r['ops']),mode,500,SEARCH)
                        path=sol['path']
                        c['expanded']+=sol['expanded']
                        c['proven']+=sol['proven']
                        c['local_shorter']+=int(path is not None)
                        c[sol['status']]+=1
                        c['search_cpu']+=sol['cpu']
                        emit(dict(context,synthetic_puzzle_id=uid,inputs=r['inputs'],outputs=r['outputs'],
                                  original_cost=len(r['ops']),best_cost=len(path) if path is not None else len(r['ops']),
                                  **sol))
                        candidates=[] if path is None else [(signature(path),packed(path),pid,'practice','local')]
                    else:
                        candidates=lookup(db,r['inputs'],r['outputs'],pid,h,mode!='library200')
                        if mode=='augmented':
                            from itertools import chain
                            candidates=chain(lookup(syn,r['inputs'],r['outputs'],pid,h,False),candidates)
                    seen=set()
                    for rid,raw,source,dataset,origin in candidates:
                        if process_time()-t>=SLOT:
                            c['time_cut']+=1
                            break
                        if rid in seen:
                            continue
                        seen.add(rid)
                        ops=json.loads(raw)
                        c['compatible']+=1
                        c['origin_'+origin]+=1
                        c['dataset_'+dataset]+=1
                        try:
                            reason,graph,dg=patch(p,code,own,orig,r,ops)
                        except ValueError:
                            reason,graph,dg='arithmetic',{},None
                        result={}
                        if dg is not None and dg>0:
                            c['reduced']+=1
                        if reason=='compile':
                            candidate,result=compare(p,graph,code,code)
                            c['compiled']+=1
                            if any(result.get(s+'_instructions') is not None for s in ('s0','s1','s3')):
                                c['valid']+=1
                            if process_time()-t>SLOT:
                                reason='late'
                            elif len(candidate)<len(code):
                                reason='physical'
                                if len(candidate)<len(best):
                                    best=candidate
                            else:
                                reason='no_physical'
                        c[reason]+=1
                        emit(dict(context,recipe_id=rid,source=source,dataset=dataset,origin=origin,
                                  delta_graph=dg,reason=reason,**result))
                    if mode not in ('bfs','beam') and not seen:
                        c['no_match']+=1
                validate(p,best)
                bests[pid]=best
                c.update(saved=len(code)-len(best),improved=int(len(best)<len(code)),cpu=process_time()-started)
                rows.append(dict(puzzle=pid,mode=mode,policy=policy,baseline=len(code),final=len(best),**c))
                sums.update(c)
            name=mode+'_'+policy
            total=export_verified(folder/(name+'.csv'),base,bests)
            summary[name]=dict(sums,total=total,valid_ids=200,rate=60*sums['saved']/sums['cpu'])
            print(label,name,total,flush=True)
    with (folder/'results.csv').open('x',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        w.writeheader()
        w.writerows(rows)
    write(folder/'summary.json',summary)
    (folder/'report.md').write_text('# '+label+'\n\n| Brazo | Total validado | Ahorro | IDs mejorados | CPU (s) |\n|---|---:|---:|---:|---:|\n'+
        ''.join(f"| {k} | {v['total']} | {v['saved']} | {v['improved']} | {v['cpu']:.3f} |\n" for k,v in summary.items()))


def main(out):
    parent=json.loads((out/'manifest.json').read_text())
    ids=parent['sample']
    opt=[parent['parameters'][k] for k in ('min_ops','max_ops','max_inputs','max_outputs')]
    ps=puzzles(DATA)
    base=programs(PRACTICE)
    for f in (DATA,PRACTICE,SAMPLE):
        assert digest(f.read_bytes())==parent['sha256'][str(f.relative_to(ROOT))]
    db=sqlite3.connect((out/'recipes.sqlite').resolve().as_uri()+'?mode=ro',uri=True)
    from tempfile import mkdtemp
    dest=Path(mkdtemp(prefix='pilot_',dir=out))
    manifest=dict(parent,library_hash=digest((out/'recipes.sqlite').read_bytes()),
                  runner_hash=digest(Path(__file__).read_bytes()),core_hash=digest((ROOT/'scripts/global_regions.py').read_bytes()))
    experiment(dest/'R1','R1',[('library200','cost'),('library1200','cost')],db,None,ps,base,ids,opt,manifest)
    experiment(dest/'R2','R2',[(s,p) for s in ('bfs','beam') for p in ('random','cost')],db,None,ps,base,ids,opt,manifest)
    syn=library(dest/'synthetic.sqlite')
    with (dest/'synthesis_training.jsonl').open('x') as f:
        train=training(syn,ps,base,ids,opt,f)
    write(dest/'training.json',train)
    experiment(dest/'R3','R3',[('library1200','cost'),('bfs','cost'),('augmented','cost')],db,syn,ps,base,ids,opt,
               dict(manifest,training=train,synthetic_bank_hash=digest((dest/'synthetic.sqlite').read_bytes())))
    print(dest)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('library_run',type=Path)
    main(parser.parse_args().library_run)
