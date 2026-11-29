"""Prior engines under the same per-case CPU envelope."""
import resource
import sys
from pathlib import Path
from time import process_time

from elf_calculator.constructors.elf_baselines import validate
from elf_calculator.optimizers.dag_lns_driver import DagLnsConfig, optimize_puzzle
from elf_calculator.optimizers.elf_schedule_select import select_schedule

HERE=Path(__file__).resolve().parent
RUN=HERE.parent
G8=RUN.parent/'cycle_g8_exact01'
G5=RUN.parent/'cycle_gemini_s4_g5'
sys.path[:0]=[str(G8/'branch_bound'),str(G5/'g5a_scaffolds'),str(G5/'eval_milp')]

def cpu():
    u=resource.getrusage(resource.RUSAGE_CHILDREN)
    return process_time()+u.ru_utime+u.ru_stime

def accept(p,original,candidate):
    if candidate is None or len(candidate)>=len(original):
        return original
    try:
        validate(p,candidate)
    except (ValueError,TypeError,IndexError):
        return original
    return candidate

def previous(method,p,original,seconds):
    if method=='LNS':
        bins=sorted(Path('reports/.bin').glob('dag_lns_*'))
        if not bins:
            raise FileNotFoundError('Historical DAG-LNS binary')
        prog,stats=optimize_puzzle(p,original,DagLnsConfig(seconds=seconds),str(bins[0]))
        return accept(p,original,prog),stats.get('status','COMPLETED')
    if method=='G8-full':
        from bb_runner import solve_exact_bb
        stats=solve_exact_bb(p,len(original)-1,seconds,baseline_length=len(original))
        return accept(p,original,stats['program']),stats['status']
    if method=='G5-A':
        from run_g5a import run_constructor_on_puzzle
        from run_eval_s4_g5 import validate_and_prune_dag
        result=run_constructor_on_puzzle(p,len(original)-1,seconds,42,G5/'g5a_scaffolds/g5a_constructor')
        best=original
        for row in result:
            graph=validate_and_prune_dag(p,row['recipes'])
            if graph and len(graph)<len(best):
                code,_=select_schedule(p,best,graph)
                best=accept(p,best,code)
        return best,'COMPLETED'
    raise ValueError(method)
