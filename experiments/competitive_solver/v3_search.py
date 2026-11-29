"""CPU-censored comparisons and independent restart portfolio for campaign v3."""
import csv
import hashlib
import json
import random
import signal
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_a4 import _apply
from experiments.competitive_solver.validator.validate_candidate import validate_candidate
from experiments.competitive_solver.physical_search import optimize_independent

ROOT = Path(__file__).resolve().parents[2]
RUN = Path(__file__).parent / 'runs/campaign_v3'
REF = RUN.parent / 'campaign_v21/portfolios'
DATA = ROOT / 'experiments/research_coordination/runs'
ARMS = ('hybrid', 'ordering', 'shared', 'residual', 'multiplicative', 'individual')


def attempt_seed(pid, index):
    return int.from_bytes(hashlib.sha256(f'20261129:{pid}:{index}'.encode()).digest()[:8], 'big')


def choose_arm(index, probabilities, stats, seed):
    if index < len(ARMS):
        return ARMS[index]
    rng = random.Random(seed)
    if index % 5 == 0:
        return rng.choice(ARMS)
    family = {'shared': 'shared', 'multiplicative': 'multiplicative', 'residual': 'mixed'}
    def reward(name):
        lengths, seconds, unique, gains = stats.get(name, ([], 0, set(), 0))
        return ((1/min(lengths) if lengths else 0) *
                (1 + probabilities.get('p_' + family.get(name, ''), 0) * .1) *
                (1 + len(unique) / max(1,len(lengths)) * .05) +
                .00001*gains/max(.001,seconds))
    return max(ARMS,key=reward)


def trace(p, code):
    regs = list(p.starting_values) + [None]*(48-len(p.starting_values))
    seen = set(p.starting_values)
    consumers = defaultdict(set)
    recalcs = spill = overwrites = 0
    for index,(op,i,j,d) in enumerate(code):
        a,b = regs[i],regs[j]
        value = _apply(op,a,b)
        for source in (a,b):
            consumers[source].add(value)
        recalcs += value in seen
        spill += value in seen and value not in regs
        overwrites += regs[d] is not None
        seen.add(value)
        regs[d] = value
    live = set()
    peak = 0
    for _,i,j,d in reversed(code):
        live.discard(d)
        live.update((i,j))
        peak=max(peak,len(live))
    nodes = seen-set(p.starting_values)
    shared = sum(len(consumers[v])>1 for v in nodes)
    return dict(dag_producers=len(nodes),private_producers=len(nodes)-shared,
                shared_producers=shared,max_register_pressure=peak,recomputations=recalcs,
                overwrites=overwrites,spill_count=spill,targets_completed=len(set(p.targets)&seen))


def read_rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def append(path,row):
    with path.open('a') as out:
        out.write(json.dumps(row,separators=(',',':'))+'\n')


def time_limit(*_):
    raise TimeoutError('process CPU ceiling')


def run_arm(p, group, policy, cap, max_attempts, refs, pred, bests, *, schedule=False,
            physical=True):
    from experiments.competitive_solver.v3_planner import construct
    start = process_time()
    stats = {}
    lengths = []
    local_best = None
    trials = []
    for i in range(max_attempts):
        remaining = cap-(process_time()-start)
        if remaining < .003:
            break
        seed = attempt_seed(p.id,i)
        strategy = choose_arm(i,pred,stats,seed) if policy=='adaptive' else policy
        row = dict(puzzle_id=p.id,family_predicted=pred['family'],family_confidence=pred.get('confidence'),
                   strategy=strategy,random_seed=seed,restart_id=i,incumbent_length=refs[p.id],
                   experiment=group,physical=physical,policy=policy,arm_cap=cap,max_attempts=max_attempts)
        tick = process_time()
        signal.setitimer(signal.ITIMER_PROF,remaining-.001)
        try:
            code = construct(p,strategy=strategy,seed=seed,physical=physical)
            if schedule:
                code, meta = optimize_independent(p,code,beam_budget=.008)
                row['schedule_lengths'] = meta['lengths']
                row['schedule_winner'] = meta['winner']
            validate_candidate(p,code)
            row.update(trace(p,code))
            cost=len(code)
            row.update(validation_status='valid',physical_length=cost,
                       physical_gap=cost-refs[p.id],candidate_hash=hashlib.sha256(
                           json.dumps(code,separators=(',',':')).encode()).hexdigest())
        except (TimeoutError,ValueError,RecursionError) as exc:
            row.update(validation_status='timeout' if isinstance(exc,TimeoutError) else 'error',
                       error=str(exc))
        finally:
            signal.setitimer(signal.ITIMER_PROF,0)
        row['cpu_seconds']=process_time()-tick
        if row['validation_status']=='valid':
            previous=local_best
            local_best=cost if local_best is None else min(local_best,cost)
            lengths.append(cost)
            ls,secs,uniq,gains=stats.get(strategy,([],0,set(),0))
            ls.append(cost)
            uniq.add(row['candidate_hash'])
            stats[strategy]=ls,secs+row['cpu_seconds'],uniq,gains+(max(0,previous-cost) if previous else 0)
            if cost<bests.get(p.id,float('inf')):
                bests[p.id]=cost
                append(RUN/'benchmarks/winners.jsonl',dict(row,id=p.id,program=code))
        row.update(best_so_far=local_best,cpu_elapsed=process_time()-start)
        append(RUN/group/'attempts.jsonl',row)
        trials.append(row)
        if policy=='adaptive' and len(lengths)>=18 and min(lengths[-12:])>=min(lengths[:-12]):
            break
        if policy=='individual' or row['validation_status']=='timeout':
            break
    return dict(id=p.id,group=group,policy=policy,physical=physical,cap=cap,
                max_attempts=max_attempts,attempts=len(trials),valid=len(lengths),
                best=local_best,median=statistics.median(lengths) if lengths else None,
                variance=statistics.pvariance(lengths) if lengths else None,cpu=process_time()-start)


def main():
    signal.signal(signal.SIGPROF,time_limit)
    practice=read_rows(ROOT/'practice_puzzles.csv')
    scored=read_rows(DATA/'cycle_43zo97pl/scored_eligible_puzzles.csv')
    elig=json.loads((RUN/'construction/cohort.json').read_text())
    assert len(set(elig))==15 and set(elig)<=set(r['id'] for r in scored)
    families=sorted({r['family'] for r in practice})
    cohort=[next(r for r in practice if r['family']==f) for f in families]
    tiny=[r for r in practice if r['family']=='tiny'][:2]
    for directory in ('multi_target','physical_search','multi_start','benchmarks'):
        (RUN/directory).mkdir(exist_ok=True)
    frozen=RUN/'benchmarks/search_protocol.json'
    frozen.open('x').write(json.dumps(dict(e2e3=[r['id'] for r in cohort],
        e4=[r['id'] for r in tiny],e5=elig,e2_cap=.7,e3_cap=1,e4_cap=2,e5_cap=5,
        promotion='see promotion.md',
        e4_design='same CPU ceiling with 1/10/100/100-adaptive starts; compare anytime curves at common consumed CPU',
        spill='count rematerializations of previously produced values absent from all registers',
        adaptive_stop='12 consecutive completed attempts without improvement after 6 exploration attempts',
        pressure='peak live operand registers by reverse liveness',seed=20261129),indent=2))
    refs={r['id']:len(json.loads(r['program'])) for split in ('practice','scored')
          for r in read_rows(REF/(split+'.csv'))}
    preds={r['puzzle_id']:dict(family=r['predicted_family'],confidence=float(r['confidence']),
        **{k:float(v) for k,v in r.items() if k.startswith('p_')})
        for r in read_rows(DATA/'cycle_g11_macro01/classification/scored_predictions.csv')}
    bests={}
    summaries=[]
    for r in cohort:
        p=Puzzle.from_dict(r)
        pred={'family':r['family'],'confidence':None}
        for strategy in ARMS:
            summaries.append(run_arm(p,'multi_target',strategy,.7,100,refs,pred,bests))
        for physical in (False,True):
            summaries.append(run_arm(p,'physical_search','hybrid',1,100,refs,pred,bests,
                                     physical=physical,schedule=True))
    for r in tiny:
        p=Puzzle.from_dict(r)
        for policy,n in [('hybrid',1),('hybrid',10),('hybrid',100),('adaptive',100)]:
            summaries.append(run_arm(p,'multi_start',policy,2,n,refs,{'family':'tiny'},bests))
    if not all(r['id'] in bests for r in cohort):
        raise ValueError('G0 failed')
    for r in scored:
        if r['id'] in elig:
            p=Puzzle.from_dict(r)
            summaries.append(run_arm(p,'benchmarks','adaptive',5,100,refs,preds[p.id],bests))
    (RUN/'benchmarks/search_summary.json').write_text(json.dumps(summaries,indent=2))

if __name__=='__main__':
    main()
