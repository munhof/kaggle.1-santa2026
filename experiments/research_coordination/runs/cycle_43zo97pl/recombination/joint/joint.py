"""Ablation with fresh M3 and D1-D4 banks over the historical MILP pool."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
from resource import RUSAGE_SELF, getrusage
import sys
from time import process_time

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))

from run import (ROOT, archived_sources, digest, independent_donors, live_graph,
                 load_programs, normalize, pool_of, select_schedule, trace_program, validate)
from milp_backend import choose
from elf_calculator.constructors.elf_baselines import Puzzle


def union_rules(*banks):
    choices = defaultdict(set)
    for bank in banks:
        for value,rules in bank.items():
            choices[value].update(rules)
    return {value:tuple(sorted(rules)) for value,rules in choices.items()}


def compare_lengths(base, prior, standalone, final):
    return dict(saved=base-final, over_prior=prior-final,
                over_standalone=standalone-final, over_best=min(prior,standalone)-final)


def read_jsonl(path):
    with path.open() as handle:
        yield from map(json.loads,handle)


def fresh_sources(cycle, name, ids, config, manifest_path):
    ms = cycle/'multistart/eligible'/f'{name}_M3'
    lns = cycle/'dag_lns'
    manifests = [ms/'manifest.json', lns/'manifest.json']
    ms_manifest = json.loads(manifests[0].read_text())
    lns_manifest = json.loads(manifests[1].read_text())
    if ms_manifest['target_ids'] != list(ids):
        raise ValueError('Unexpected M3 cohort')
    for key in ('puzzles','baseline'):
        if ms_manifest[key+'_sha256'] != config['sha256'][config[key]]:
            raise ValueError('M3 input mismatch')
    if digest(manifest_path) not in lns_manifest['sha256'].values():
        raise ValueError('DAG-LNS input mismatch')

    anchors, dags = defaultdict(list), defaultdict(list)
    m3_bank, lns_log = ms/'diverse_dags.jsonl', lns/(name+'_events.jsonl')
    counts = Counter()
    for row in read_jsonl(m3_bank):
        pid = row['puzzle_id']
        if pid not in ids:
            raise ValueError(f'Unexpected M3 puzzle {pid}')
        origin = str(m3_bank.relative_to(ROOT))+'#'+row['candidate_id']
        dags[pid].append((origin,dict(normalize(*r) for r in row['dag_recipes'])))
        counts['m3_dags'] += 1
    for row in read_jsonl(lns_log):
        pid = row['id']
        if pid not in ids:
            raise ValueError(f'Unexpected DAG-LNS puzzle {pid}')
        for candidate in row['candidates']:
            origin = str(lns_log.relative_to(ROOT))+'#'+candidate['signature']
            dags[pid].append((origin,dict(normalize(*r) for r in candidate['recipes'])))
            counts['dag_lns_dags'] += 1
    programs = [ms/'portfolio_experimental.csv', lns/(name+'.csv')]
    for path in programs:
        for pid,code in load_programs(path,ids).items():
            anchors[pid].append((str(path.relative_to(ROOT)),code))
    return anchors,dags,counts,[*manifests,m3_bank,lns_log,*programs]


def evaluate(p, base, previous, earlier, fresh, budget):
    start=process_time()
    published=min((base, *(code for _,code in fresh[0])),key=len)
    validate(p,published)
    validate(p,previous)
    selected, _, graph, repeated, _, _, _, old_invalid = independent_donors(
        p, earlier[0], earlier[1], base)
    _, fresh_witnesses, _, _, best_fresh, fresh_source, _, fresh_invalid = independent_donors(
        p, fresh[0], fresh[1], base)
    old_pool=union_rules(pool_of([graph,*selected]),repeated)
    all_fresh=[dag for _,dag in fresh_witnesses.values()]
    pool=union_rules(old_pool,pool_of(all_fresh))
    previous_graph,_=trace_program(p,previous)
    admissible_previous=all(rule in pool.get(v,()) for v,rule in previous_graph.items())
    witnesses=[*selected,*all_fresh]
    if admissible_previous:
        witnesses.append(previous_graph)
    structural=min(witnesses,key=len)
    remaining=max(0,budget-(process_time()-start)-0.05)
    model,status=choose(set(p.starting_values),p.targets,pool,structural,remaining)
    fallback=min([previous,best_fresh],key=len)
    best=fallback
    compiler='prior' if fallback is previous else fresh_source
    if len(model)<len(fallback):
        if live_graph(p,model) is None:
            raise ValueError('MILP selected a cyclic graph')
        code,stats=select_schedule(p,fallback,model)
        if len(code)<len(fallback):
            best,compiler=code,stats['winner']
    validate(p,best)
    row=dict(id=p.id,original=len(base),prior=len(previous),fresh_export=len(published),
             fresh_recompiled=len(best_fresh), final=len(best), compiler=compiler,
             model_dag=len(model), old_rules=sum(map(len,old_pool.values())),
             new_rules=sum(map(len,pool.values()))-sum(map(len,old_pool.values())),
             bad_historical_dags=old_invalid,bad_fresh_dags=fresh_invalid,
             witness_fresh=len(fresh_witnesses),cpu_seconds=process_time()-start,**status,
             **compare_lengths(len(base),len(previous),len(best_fresh),len(best)))
    return best,row,model if len(best)<len(fallback) else None


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--seconds',type=float,default=2)
    ap.add_argument('--out',type=Path,default=HERE)
    args=ap.parse_args()
    if args.seconds<=0:
        ap.error('seconds must be positive')
    args.out.mkdir(exist_ok=True)
    cycle=HERE.parents[1]
    source=cycle/'manifest_eligible.json'
    shared=json.loads(source.read_text())
    summary={}
    manifest=dict(source_sha256=digest(source), seconds=args.seconds, workers=1, hashes={},datasets={})
    for path in (Path(__file__), HERE/'test_joint.py', *(HERE.parent/file for file in
                 ('run.py','exact.py','milp_backend.py','manifest.json'))):
        manifest['hashes'][str(path.relative_to(ROOT))]=digest(path)
    historical=json.loads((HERE.parent/'manifest.json').read_text())
    for name,config in shared['datasets'].items():
        started=process_time()
        ids=config['ids']
        old_file=HERE.parent/(name+'.csv')
        prior=load_programs(old_file,ids)
        baseline=load_programs(ROOT/config['baseline'],ids)
        with (ROOT/config['puzzles']).open() as f:
            puzzles={r['id']:Puzzle.from_dict(r) for r in csv.DictReader(f) if r['id'] in ids}
        old_anchors,old_dags,old_paths=archived_sources(name,set(ids))
        anchors,dags,counts,paths=fresh_sources(cycle,name,ids,config,source)
        hashes={str(p.relative_to(ROOT)):digest(p) for p in old_paths}
        if hashes!=historical['datasets'][name]['donors']:
            raise ValueError('Historical pool source changed')
        for key,sha in config['sha256'].items():
            if digest(ROOT/key)!=sha:
                raise ValueError(f'Frozen input changed: {key}')
        manifest['datasets'][name]=dict(ids=ids,inputs=config['sha256'],historical=hashes,
            new={str(p.relative_to(ROOT)):digest(p) for p in [old_file,*paths]})
        with (args.out/(name+'.csv')).open('x',newline='') as f, (
                args.out/(name+'_results.jsonl')).open('x') as events:
            w=csv.writer(f)
            w.writerow(('id','program'))
            for n,pid in enumerate(ids,1):
                p,base=puzzles[pid],baseline[pid]
                code,row,dag=evaluate(p,base,prior.get(pid,base),
                                      (old_anchors[pid],old_dags[pid]),(anchors[pid],dags[pid]),args.seconds)
                if len(code)<len(base):
                    w.writerow((pid,json.dumps(code,separators=(',',':'))))
                if dag is not None:
                    row['dag']=dag
                print(json.dumps(row,separators=(',',':')),file=events,flush=True)
                counts['improved']+=len(code)<len(base)
                counts['competitive_joint_ids']+=row['over_best']>0
                counts['fresh_export_savings']+=row['original']-row['fresh_export']
                counts['fresh_standalone_savings']+=row['original']-row['fresh_recompiled']
                counts['milp_'+str(row['milp_status'])]+=1
                for k in ('saved','over_prior','over_standalone','over_best','old_rules','new_rules'):
                    counts[k]+=row[k]
                if n%20==0:
                    print(name,n,'marginal',counts['over_best'],flush=True)
        summary[name]=dict(counts, evaluated=len(ids), cpu_seconds=process_time()-started,
                           max_rss_kib=getrusage(RUSAGE_SELF).ru_maxrss)
        print(name,summary[name],flush=True)
    for name,data in (('manifest',manifest),('summary',summary)):
        with (args.out/(name+'.json')).open('x') as f:
            json.dump(data,f,indent=2)


if __name__=='__main__':
    main()
