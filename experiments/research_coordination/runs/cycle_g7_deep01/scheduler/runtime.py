"""Resume one experimental engine on one frozen puzzle and save committed events."""
import argparse
import csv
import hashlib
import importlib.util
import json
import os
import resource
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from scripts.experimental_recipe_transfer import checked

RUN = Path(__file__).resolve().parent.parent

def signature(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True,separators=(',',':')).encode()).hexdigest()

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def save_checkpoint(path, state):
    temp=path.with_suffix('.tmp')
    with temp.open('w') as out:
        json.dump(state,out,separators=(',',':'))
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp,path)

def load_checkpoint(path, binding):
    content=json.loads(path.read_text())
    if content['binding'] != binding:
        raise ValueError('Incompatible checkpoint')
    return content

def cpu():
    u=resource.getrusage(resource.RUSAGE_CHILDREN)
    return process_time()+u.ru_utime+u.ru_stime

def rules(p, raw):
    graph={}
    for v,op,a,b in raw:
        if v in graph or v in p.starting_values or not all(type(x) is int and 0<x<=p.value_limit for x in (v,a,b)) or checked(op,a,b,p.value_limit)!=v:
            raise ValueError('Invalid producer')
        graph[v]=(op,*sorted((a,b))) if op in '+*' else (op,a,b)
    order=ordered(p.starting_values,p.targets,graph)
    if order is None or set(order)!=graph.keys():
        raise ValueError('Invalid DAG closure')
    return graph

def run(engine,pid,target):
    shared=RUN/'manifest.json'
    m=json.loads(shared.read_text())
    if pid not in m['ids'] or pid in m['blocked']:
        raise ValueError('Puzzle outside frozen sample')
    for n in ('puzzles','baseline'):
        if digest(m[n]) != m['sha256'][m[n]]:
            raise ValueError('Frozen input changed')
    with open(m['puzzles']) as f:
        p=next(Puzzle.from_dict(r) for r in csv.DictReader(f) if r['id']==pid)
    with open(m['baseline']) as f:
        baseline=next(json.loads(r['program']) for r in csv.DictReader(f) if r['id']==pid)
    validate(p,baseline)
    path=RUN/'engines'/engine/'engine.py'
    sys.path.insert(0,str(path.parent))
    spec=importlib.util.spec_from_file_location('g7_'+engine,path)
    module=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=module
    spec.loader.exec_module(module)
    files=[x for x in path.parent.iterdir() if x.is_file() and x.suffix in ('.py','.cpp')]
    binding=signature([pid,engine,digest(shared),digest(__file__),signature(baseline),sorted((x.name,digest(x)) for x in files)])
    cp=RUN/'checkpoints'/f'{pid}_{engine}.json'
    g=recipes(p,baseline)
    n=len(ordered(p.starting_values,p.targets,g))
    state=load_checkpoint(cp,binding) if cp.exists() else dict(binding=binding,puzzle_id=pid,engine=engine,
       seed=m['seed'],baseline_hash=signature(baseline),state=None,cpu_seconds=0,overhead_cpu=0,
       best_program=baseline,best_dag=n,states=0,graphs={},programs=[],events=[],trace=[],status='ready',
       last_new=0,last_improvement=0)
    def event(kind,**kw):
        state['events'].append(dict(timestamp=datetime.now(timezone.utc).isoformat(),
            puzzle_id=pid,engine=engine,seed=state['seed'],cpu_seconds=state['cpu_seconds'],
            event_type=kind,dag_nodes=state['best_dag'],physical_length=len(state['best_program']),
            candidate_hash=None,validation_status=None,event_id=f'{pid}/{engine}/{len(state["events"])}')|kw)
    if state['cpu_seconds']>=target or state['status'] in ('exhausted','error'):
        return
    event('resume' if cp.exists() else 'initialize')
    while state['cpu_seconds'] < target and state['status'] not in ('exhausted','error'):
        requested=min(m['budget']['chunk'],target-state['cpu_seconds'])
        if requested<0.005:
            break
        start=cpu()
        try:
            result=module.step(p,baseline,state['seed'],state['state'],requested)
        except Exception as exc:
            state['cpu_seconds']+=cpu()-start
            state['status']='error'
            event('error',error=repr(exc))
            save_checkpoint(cp,state)
            raise
        state['cpu_seconds']+=cpu()-start
        start=cpu()
        state['status']='exhausted' if result.get('exhausted') or result['status'].lower() in ('exhausted','optimal','infeasible') else result['status']
        state['state']=result['state']
        state['states']+=result['states']
        programs=list(result['programs'])
        for raw in result['dags']:
            try:
                graph=rules(p,raw)
                key=signature(sorted(graph.items()))
                if key in state['graphs']:
                    continue
                state['graphs'][key]=raw
                state['last_new']=state['cpu_seconds']
                event('new_dag',candidate_hash=key,dag_nodes=len(graph),validation_status='structural')
                if len(graph)<state['best_dag']:
                    state['best_dag']=len(graph)
                    state['last_improvement']=state['cpu_seconds']
                    event('structural_improvement',candidate_hash=key)
                if len(graph)<len(state['best_program']):
                    code,_=select_schedule(p,state['best_program'],graph)
                    programs.append(code)
            except (ValueError,KeyError,TypeError) as exc:
                event('error',validation_status='invalid_dag',error=str(exc))
        for program in programs:
            key=signature(program)
            if key in state['programs']:
                continue
            try:
                validate(p,program)
            except (ValueError,TypeError,IndexError) as exc:
                event('error',candidate_hash=key,validation_status='invalid_program',error=str(exc))
                continue
            state['programs'].append(key)
            event('new_candidate',candidate_hash=key,validation_status='valid',physical_length=len(program))
            if len(program)<len(state['best_program']):
                state['best_program']=program
                state['last_improvement']=state['cpu_seconds']
                event('physical_improvement',candidate_hash=key,validation_status='valid')
        if 'limit' in state['status'].lower() or 'timeout' in state['status'].lower():
            event('timeout',status=state['status'])
        row=dict(cpu=state['cpu_seconds'],states=state['states'],unique=len(state['graphs']),
             physical_valid=len(state['programs']),latency_new=state['cpu_seconds']-state['last_new'],
             latency_gain=state['cpu_seconds']-state['last_improvement'],
             best_dag=state['best_dag'],best_physical=len(state['best_program']),status=state['status'],
             rss_kib=max(resource.getrusage(who).ru_maxrss for who in (resource.RUSAGE_SELF,resource.RUSAGE_CHILDREN)),
             engine_metrics=result.get('metrics',{}))
        state['trace'].append(row)
        state['overhead_cpu']+=cpu()-start
        event('checkpoint')
        save_checkpoint(cp,state)
        if result.get('exhausted'):
            break
    print(pid,engine,state['trace'][-1] if state['trace'] else state['status'],flush=True)

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('engine',choices=('deep','shared','lns','exact'))
    ap.add_argument('pid')
    ap.add_argument('target',type=float)
    args=ap.parse_args()
    run(args.engine,args.pid,args.target)
