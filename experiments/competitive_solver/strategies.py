"""Thin adapters to existing engines; no generator implementations copied."""
import sys
from pathlib import Path
from elf_calculator.optimizers.elf_partial import recipes,ordered
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from elf_calculator.optimizers.dag_lns_driver import optimize_puzzle,DagLnsConfig
ROOT=Path(__file__).resolve().parents[2]
RUNS=ROOT/'experiments/research_coordination/runs'
sys.path.insert(0,str(RUNS/'cycle_gemini_s4_g5/s4_compiler'))
from s4_beam_compiler import s4_compile

def physical(p,code,seconds,seed):
    raw=recipes(p,code)
    graph={v:raw[v] for v in ordered(p.starting_values,p.targets,raw)}
    base,meta=select_schedule(p,code,graph)
    result,detail=s4_compile(p,graph,base,cpu_budget=max(.01,seconds-.05),beam_width=12 if seconds<3 else 32)
    return (result if len(result)<len(base) else base),dict(scheduling=meta,s4=detail,best_structural=len(graph))

def lns(p,code,seconds,seed):
    return optimize_puzzle(p,code,DagLnsConfig(seconds=max(.01,seconds-.15),seed=seed,enable_plateau=True,max_cluster_size=5,max_candidates_emit=8))

ADAPTERS={'physical':physical,'G7_LNS':lns}

sys.path[:0]=[str(RUNS/'cycle_g12_gap01/recombination'),str(RUNS/'cycle_g12_gap01/guided_search'),str(RUNS/'cycle_g11_macro01/macro_synthesis'),str(RUNS/'cycle_g11_macro01/bidirectional'),str(RUNS/'cycle_g9_regional01/integration'),str(RUNS/'cycle_g9_regional01/regional_synthesis')]

def hybrid(p,code,seconds,seed):
    from macro_generator import synthesize_macro
    from bidirectional_engine import synthesize_bidirectional
    from targeted_recombiner import recombine_and_compile
    a=synthesize_macro(p,family='auto',confidence=0.,budget_s=seconds*.15)
    b=synthesize_bidirectional(p.starting_values,p.targets,p.value_limit,puzzle_id=p.id,family='auto',budget_ms=int(seconds*150),max_candidates=4)
    from experiments.competitive_solver.candidate_bank import load
    candidates=load(p.id,recipes(p,code))+a+(b['candidates'] if isinstance(b,dict) else b)
    result=recombine_and_compile(p,code,candidates,m2_seconds=seconds*.5,s4_seconds=seconds*.1,include_program=True,max_compile_candidates=2)
    return result['program'] or code,result

def regional(p,code,seconds,seed):
    from region_integration import select_regions,evaluate
    from solver import solve
    from time import process_time
    start=process_time();attempts=[];best=code
    for region in select_regions(p,code,max_regions=2):
        remaining=seconds-(process_time()-start)
        if remaining<.05: break
        res=solve(region['inputs'],region['outputs'],p.value_limit,region['region_size']-1,remaining*.8)
        attempts.append(dict(region=region,status=res['status'],checkpoint=res.get('checkpoint')))
        if res.get('path') is not None:
            ev=evaluate(p,code,region,res['path'],s4_seconds=.05)
            if len(ev['program'])<len(best):best=ev['program']
    return best,dict(attempts=attempts)

def mixed(p,code,seconds,seed):
    best=code;details={}
    for label,fn,fraction in [('G7_LNS',lns,.4),('G11+G8_M2',hybrid,.4),('G9',regional,.15)]:
        result,detail=fn(p,best,seconds*fraction,seed)
        details[label]=detail
        if len(result)<len(best):best=result
    return best,details
ADAPTERS.update({'G11+G8_M2':hybrid,'G9':regional,'mixed':mixed})
