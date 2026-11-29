"""Practice-only fixed-DAG recompilation and replay of archived, rejected candidates."""
import csv
import gzip
import json
import platform
from collections import Counter
from itertools import combinations
from pathlib import Path
from tempfile import mkdtemp
from time import process_time

from scripts.dag_scheduling_experiment import plan, trace, load_cases, consumers
from scripts.recipe_transfer_pilot import BASE, DATA, ROOT, exp, digest, programs, export_verified
from scripts.tail_cross import CONFIG, PLANS, unique
from elf_calculator.constructors.elf_baselines import Puzzle, validate
from scripts.validate_submission import verify
from scripts.cross_puzzle_segments import _transfer

REPORTS = ROOT/'reports'
HIST = REPORTS/'cross_puzzle_segments_practice_b6fztq3q'
SINGLE = REPORTS/'cross_puzzle_practice_8j8f10qr/portfolio.csv'
POLISH = REPORTS/'planner_polish/practice.csv'
TAIL = REPORTS/'tail_cross_practice'
SCHEDULERS = ('S0', 'S1', 'S3')


def closure(p, graph):
    order = exp.ordered(p.starting_values, p.targets, graph)
    if order is None:
        raise ValueError('Reachable cycle')
    return {v:graph[v] for v in order}


def graph_id(graph):
    # DFS visits the left operand first, even for commutative operators.
    return digest(repr(sorted(graph.items())).encode())


def audit(p, code):
    """Match actual original producers against the live value DAG, before attribution."""
    validate(p, code)
    graph = closure(p, exp.recipes(p, code))
    regs = list(p.starting_values)+[None]*(48-len(p.starting_values))
    initial = set(p.starting_values)
    seen = initial.copy()
    stats = dict(different_producer=0, seed_emissions=0, dead_emissions=0, repeated_values=0)
    for op,i,j,d in code:
        a,b = regs[i],regs[j]
        v = exp.checked(op,a,b,p.value_limit)
        regs[d] = v
        if v in initial:
            stats['seed_emissions'] += 1
        elif v not in graph:
            stats['dead_emissions'] += 1
        elif graph[v] != (op,a,b) and not (op in ('+','*') and graph[v] == (op,b,a)):
            stats['different_producer'] += 1
        stats['repeated_values'] += v in seen
        seen.add(v)
    stats['pure'] = not any(stats[k] for k in ('different_producer','seed_emissions','dead_emissions'))
    return graph, stats


def compare(p, graph, witness, fallback):
    validate(p, fallback)
    best = fallback
    row = dict(puzzle_id=p.id, original_instructions=len(fallback), dag_nodes=len(graph),
               best_strategy='original', validation_status='valid', candidate_id=graph_id(graph))
    start = process_time()
    for arm in SCHEDULERS:
        field = arm.lower()+'_instructions'
        try:
            code, metadata = plan(arm,p,graph,witness)
            log = trace(p,graph,code)  # independent replay and producer identity
        except (ValueError, TypeError, KeyError, IndexError, RecursionError) as e:
            row[field] = None
            row[arm+'_error'] = repr(e)
            continue
        if arm == 'S1' and metadata:
            row['s1_variant'] = metadata['chosen']
            row['witness_only_instructions'] = metadata['lengths']['witness']
        row[field] = len(code)
        row[arm+'_recomputations'] = sum(r['recomputation'] for r in log)
        row[arm+'_peak'] = max((max(len(r['live_values_before']),len(r['live_values_after']))
                               for r in log), default=0)
        if len(code) < len(best):
            best = code
            row['best_strategy'] = arm
    row.update(best_instructions=len(best), saved_instructions=len(fallback)-len(best),
               cpu_time=process_time()-start)
    return best, row


def archive_candidates(p, polished, planner, reference, observed):
    """Recover persisted planner alternatives and identified donors of the E3 schedules."""
    k = p.id
    donor_programs = [polished]
    for capacity, policy in CONFIG:
        filename = PLANS/f'{k}-{capacity}-{policy}.json'
        payload = json.loads(filename.read_text())
        code = payload['code']
        donor_programs.append(code)
        if len(code) < len(planner) or code == planner:
            continue
        graph, stats = audit(p,code)
        # Confirm reconstruction preserves the native producer set.
        if stats['pure'] and len(graph) == payload['dag'] and len(graph) < reference['planner']:
            yield 'target_planner', filename.name, planner, graph, len(code)
    rows = observed['rows']
    for index,code in enumerate(unique(donor_programs)):
        prefix = f'donante{index}/'
        trials = [r for r in rows if r[0].startswith(prefix) and r[1] is not None]
        if not trials:
            continue
        previous = min(len(code), *(r[1] for r in trials))
        if previous < len(polished) or trials[0][2] >= reference['tail']:
            continue
        # E3 explicitly scheduled recipes(p, code), even when the donor trace was normalized.
        graph = closure(p,exp.recipes(p,code))
        if {r[2] for r in trials} != {len(graph)}:
            raise ValueError('Archived E3 closure size mismatch')
        yield 'tail_E3', prefix.rstrip('/'), polished, graph, previous


def segment_candidates(p, base, donors, stats):
    """Only IDs with historical shorter closures and no accepted move, practice donors only."""
    initial = set(p.starting_values)
    own = exp.recipes(p,base)
    live = closure(p,own)
    uses = consumers(live)
    seen = set()
    for donor_id, donor in donors:
        if donor_id.split('/')[0] == p.id:
            continue
        patches = []
        for root in live.keys() & donor.keys():
            if own[root] != donor[root]:
                patch = _transfer(root,donor,own,initial)
                if patch is not None:
                    patches.append((root,patch))
        patches.sort(key=lambda pair:(-len(uses.get(pair[0],())),len(pair[1]),pair[0]))
        for (a,l),(b,r) in combinations(patches[:16],2):
            if not ((l.keys()-{a}) & (r.keys()-{b})):
                continue
            updated = own | l | r
            order = exp.ordered(initial,p.targets,updated)
            stats['shared_pair_instances_replayed'] += 1
            if order is None or len(order) >= len(live):
                continue
            graph = {v:updated[v] for v in order}
            sig = graph_id(graph)
            if sig in seen:
                continue
            seen.add(sig)
            original = exp._allocate_candidate(p,graph,order)
            if original is not None:
                validate(p,original)
            previous = None if original is None else len(original)
            if previous is not None and previous < len(base):
                raise ValueError('Historical unmodified ID now has a shortening segment')
            stats['reconstructed_pairs'] += 1
            yield 'segments', f'{donor_id}/{a}/{b}', base, graph, previous


def dump_csv(path, rows):
    fields = dict.fromkeys(k for r in rows for k in r)
    with path.open('x', newline='') as f:
        w = csv.DictWriter(f,fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def original_peak(p,code):
    regs = list(p.starting_values)+[None]*(48-len(p.starting_values))
    reads = []
    for op,i,j,d in code:
        reads.append((regs[i],regs[j]))
        regs[d] = exp.checked(op,regs[i],regs[j],p.value_limit)
    live = {}
    peak = 0
    for (_,i,j,d),(a,b) in zip(reversed(code),reversed(reads)):
        live.pop(d,None)
        live.update(((i,a),(j,b)))
        peak = max(peak,len(set(live.values())))
    return peak


def pure_portfolio(rows, base, optimized):
    result = base.copy()
    for row in rows:
        if row.get('pure'):
            k = row['puzzle_id']
            result[k] = optimized[k]
    return result


def prior_paths(reports):
    return sorted(p for p in reports.glob('*practice*/*.csv')
                  if not p.parent.name.startswith('practice_multi_schedule_'))


def known_lengths(puzzles,base):
    """Validated per-ID minima from saved practice CSV programs (including partial banks)."""
    known = {k:len(c) for k,c in base.items()}
    paths = prior_paths(REPORTS) + [POLISH]
    for path in paths:
        with path.open() as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != ['id','program']:
                continue
            for r in reader:
                k = r['id']
                if k not in known:
                    continue
                code = json.loads(r['program'])
                if len(code) < known[k]:
                    try:
                        validate(puzzles[k],code)
                    except (TypeError,ValueError):
                        continue
                    known[k] = len(code)
    previous = REPORTS/'dag_schedule_0005_ldz7bzjb'
    for f in previous.glob('*/S?.json'):
        code = json.loads(f.read_text())
        validate(puzzles['practice_0005'],code)
        known['practice_0005'] = min(known['practice_0005'],len(code))
    return known


def main():
    seconds = process_time()
    base = programs(BASE)
    assert verify(DATA,BASE) == (200,31830)
    assert verify(DATA,HIST/'portfolio.csv') == (200,32793)
    with DATA.open() as f:
        puzzles = {p.id:p for p in map(Puzzle.from_dict,csv.DictReader(f))}
    out = Path(mkdtemp(prefix='practice_multi_schedule_',dir=REPORTS))
    print(out, flush=True)
    prior = known_lengths(puzzles,base)
    reference_hash = digest(BASE.read_bytes())
    rows_a, rows_b, errors = [], [], []
    a_port = base.copy()
    b_port = base.copy()
    a_graphs = {}
    for k,p in puzzles.items():
        try:
            graph, details = audit(p,base[k])
            a_graphs[k] = graph
            code,row = compare(p,graph,base[k],base[k])
            arm = row['best_strategy']
            row.update(details, recomputations=(details['repeated_values'] if arm=='original'
                                                else row[arm+'_recomputations']),
                       peak_live_values=(original_peak(p,code) if arm=='original' else row[arm+'_peak']))
            rows_a.append(row)
            a_port[k] = code
        except Exception as e:
            errors.append(('A',k,repr(e)))
            rows_a.append(dict(puzzle_id=k,original_instructions=len(base[k]),best_instructions=len(base[k]),
                               saved_instructions=0,best_strategy='original',validation_status='error/fallback'))
    dump_csv(out/'experiment_a.csv',rows_a)
    segments = programs(SINGLE)
    historical = programs(POLISH)
    planners = programs(PLANS/'portfolio.csv')
    with (HIST/'comparison.csv').open() as f:
        focus = [r['id'] for r in csv.DictReader(f) if int(r['saved'])==0
                 and 0 < json.loads(r['search_stats'])['shorter_candidates']
                 and json.loads(r['search_stats'])['trials'] < 3000]
    donors = []
    for arm in ('E1','E2','E3','E4'):
        for k,c in programs(REPORTS/f'four_backward_practice/{arm}.csv').items():
            donors.append((k+'/'+arm, closure(puzzles[k],exp.recipes(puzzles[k],c))))
    pilot_p, _, _, pilot_graphs = load_cases()
    stats = Counter()
    with gzip.open(out/'recovered_dags.jsonl.gz','wt') as archive:
        for k,p in puzzles.items():
            seen = {}
            try:
                n = {name:len(closure(p,exp.recipes(p,src))) for name,src in (
                    ('planner',planners[k]),('tail',historical[k]),('segments',segments[k]),
                    ('pilot',base[k]))}
                candidates = list(archive_candidates(p,historical[k],planners[k],n,
                                   json.loads((TAIL/f'{k}-E3.json').read_text())))
                if k in focus:
                    candidates.extend(segment_candidates(p,segments[k],donors,stats))
                if k == pilot_p.id:
                    candidates.extend(('pilot',sig,base[k],g,288) for sig,g in pilot_graphs.items())
            except Exception as e:
                errors.append(('B source',k,repr(e)))
                continue
            for source, label, historical_base, graph, previous in candidates:
                sig = graph_id(graph)
                nodes_before = n[{'tail_E3':'tail','target_planner':'planner'}.get(source,source)]
                try:
                    cached = sig in seen
                    if not cached:
                        code,row = compare(p,graph,base[k],base[k])
                        seen[sig] = code,row
                        archive.write(json.dumps(dict(puzzle_id=k,id=sig,graph=graph))+'\n')
                    code,row = seen[sig]
                    valid_arms = [a for a in SCHEDULERS if row[a.lower()+'_instructions'] is not None]
                    winner = min(valid_arms,key=lambda a:row[a.lower()+'_instructions'])
                    length = row[winner.lower()+'_instructions']
                    rows_b.append(row | dict(source=source,label=label, reused_result=cached,
                        cpu_time=0 if cached else row['cpu_time'], historical_length=len(historical_base),
                        historical_candidate_length=previous, original_dag_nodes=nodes_before,
                        candidate_dag_nodes=len(graph),structural_savings=nodes_before-len(graph),
                        delta_vs_strong_dag=len(a_graphs[k])-len(graph),candidate_best=length,
                        candidate_strategy=winner, recomputations=row[winner+'_recomputations'],
                        register_pressure=row[winner+'_peak'], physical_savings=len(base[k])-length,
                        delta_vs_A=len(a_port[k])-length, previous_known=prior[k],
                        delta_vs_best_known=min(len(a_port[k]),prior[k])-length))
                    if len(code) < len(b_port[k]):
                        b_port[k] = code
                except Exception as e:
                    errors.append(('B candidate',k,sig,repr(e)))
    dump_csv(out/'experiment_b.csv',rows_b)
    combined = {k:min((a_port[k],b_port[k]),key=len) for k in puzzles}
    portfolios = {name:export_verified(out/f'{name}.csv',base,bank) for name,bank in (
        ('portfolio_a',a_port),('portfolio_a_pure',pure_portfolio(rows_a,base,a_port)),
        ('portfolio_b',b_port),('portfolio_combined',combined))}
    summary = dict(totals=portfolios, baseline=31830,
        wins_A=sum(len(a_port[k])<len(base[k]) for k in puzzles),
        wins_B=sum(len(b_port[k])<len(base[k]) for k in puzzles),
        wins_B_over_A=sum(len(b_port[k])<len(a_port[k]) for k in puzzles),
        B_unique=len({(r['puzzle_id'],r['candidate_id']) for r in rows_b}),
        B_ids=len({r['puzzle_id'] for r in rows_b}),eligible_pair_ids=len(focus),
        stats=stats,errors=errors,cpu_seconds=process_time()-seconds)
    pure_rows = [r for r in rows_a if r.get('pure')]
    summary.update(
        pure_audited=len(pure_rows), pure_saved=sum(r['saved_instructions'] for r in pure_rows),
        pure_wins=sum(r['saved_instructions'] > 0 for r in pure_rows),
        repeated_before=sum(r.get('repeated_values',0) for r in rows_a),
        repeated_after=sum(r.get('recomputations',0) for r in rows_a),
        selected_A=dict(Counter(r['best_strategy'] for r in rows_a)),
        sources_B=dict(Counter(r['source'] for r in rows_b)),
        distribution_A=dict(sorted(Counter(r['saved_instructions'] for r in rows_a).items())),
        cpu_A=sum(r.get('cpu_time',0) for r in rows_a),
        cpu_B=sum(r['cpu_time'] for r in rows_b))
    if digest(BASE.read_bytes()) != reference_hash:
        raise RuntimeError('Baseline changed during run')
    (out/'summary.json').write_text(json.dumps(summary,indent=2))
    files = [DATA,BASE,HIST/'portfolio.csv',HIST/'comparison.csv',SINGLE,POLISH,PLANS/'portfolio.csv',
             Path(__file__),ROOT/'scripts/dag_scheduling_experiment.py']
    # Include archived evidence and the exact prior inputs used for comparisons.
    files.extend(prior_paths(REPORTS))
    files.extend(PLANS/f'{k}-{n}-{i}.json' for k in puzzles for n,i in CONFIG)
    files.extend(TAIL/f'{k}-E3.json' for k in puzzles)
    files.extend((REPORTS/'dag_schedule_0005_ldz7bzjb').glob('*/S?.json'))
    files.extend([REPORTS/'parameterized_recipes/runs/pilot_sj750l7s/events.jsonl.gz',
                  ROOT/'scripts/tail_cross.py', ROOT/'scripts/experimental_recipe_transfer.py',
                  ROOT/'scripts/recipe_transfer_pilot.py', ROOT/'scripts/cross_puzzle_segments.py',
                  ROOT/'scripts/validate_submission.py', ROOT/'elf_calculator/optimizers/elf_partial.py',
                  ROOT/'elf_calculator/constructors/elf_baselines.py'])
    (out/'manifest.json').write_text(json.dumps(dict(strategies=SCHEDULERS,tie_order=['original',*SCHEDULERS],
            sha256={str(f.resolve().relative_to(ROOT)):digest(f.read_bytes()) for f in files},
            python=platform.python_version(), seed=None,segment_focus=focus),indent=2))
    table = ['# Recompilación de práctica', '',
             '| Cartera | Instrucciones | Ahorro sobre 31.830 | IDs válidos |',
             '|---|---:|---:|---:|']
    for name,total in portfolios.items():
        table.append(f'| {name} | {total} | {31830-total} | 200 |')
    table += ['', f"A mejoró {summary['wins_A']} IDs, de los cuales {summary['pure_wins']} "
              f"conservan todos los productores. Ahorro estricto: {summary['pure_saved']}.",
              f"B reevaluó {summary['B_unique']} DAG únicos en {summary['B_ids']} IDs. "
              f"Ganó a A en {summary['wins_B_over_A']} IDs.",
              '', 'Los CSV de comparación incluyen fallos, empates, presión, recomputaciones y procedencia.',
              '[Informe técnico](../../docs/research/dag-scheduling-experiment.md)']
    (out/'report.md').write_text('\n'.join(table)+'\n')
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
