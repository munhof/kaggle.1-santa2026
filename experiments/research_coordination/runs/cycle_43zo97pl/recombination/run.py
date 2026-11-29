"""Run exact structural recombination on a frozen pair of samples."""
import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from resource import RUSAGE_SELF, getrusage
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_a4 import _state
from elf_calculator.optimizers.elf_partial import ordered
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from scripts.experimental_recipe_transfer import checked

from exact import neighborhoods, optimize, pool_of
from milp_backend import choose
import numpy
import scipy

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
PUBLIC = ROOT/'reports/public_frontier_128182/sources.csv'
SCORED_DONORS = (
    'artifacts/submission_shared_factors_156294.csv',
    'artifacts/submission_backward_188917.csv',
    'reports/tail_cross_scored/portfolio.csv',
    'reports/four_backward_scored/portfolio.csv',
)
WIDTH = 6
WINDOWS = 6
GRAPH_CAP = 20


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as fp:
        for chunk in iter(lambda: fp.read(1024*1024), b''):
            h.update(chunk)
    return h.hexdigest()


def graph_key(graph):
    return tuple(sorted(graph.items()))


def normalize(value, op, a, b):
    if op in ('+', '*') and a > b:
        a, b = b, a
    return value, (op, a, b)


def load_programs(path, ids):
    with path.open() as fp:
        return {r['id']:json.loads(r['program']) for r in csv.DictReader(fp) if r['id'] in ids}


def live_graph(puzzle, graph):
    order = ordered(puzzle.starting_values, puzzle.targets, graph)
    if order is None:
        return None
    return {value:graph[value] for value in order}


def trace_program(puzzle, code):
    validate(puzzle, code)
    state = _state(puzzle, code)
    first = {}
    every = defaultdict(set)
    seeds = set(puzzle.starting_values)
    for i,(op,a,b,dest) in enumerate(code):
        value, rule = normalize(state[i+1][dest],op,state[i][a],state[i][b])
        if value not in seeds:
            first.setdefault(value, rule)
            every[value].add(rule)
    return live_graph(puzzle,first), every


def archived_sources(dataset, ids):
    banks = sorted((ROOT/'reports').glob('dag_lns_multistart_*/candidate_bank.jsonl')) if dataset=='practice' else []
    portfolios = (
        [p.parent/'portfolio_experimental.csv' for p in banks] if dataset=='practice'
        else [ROOT/path for path in SCORED_DONORS]
    )
    programs, dags = defaultdict(list), defaultdict(list)
    paths = []
    for path in banks:
        if not path.stat().st_size:
            continue
        paths.append(path)
        with path.open() as fp:
            for line in fp:
                rec = json.loads(line)
                if rec['puzzle_id'] in ids:
                    graph = dict(normalize(*r) for r in rec['dag_recipes'])
                    origin = str(path.relative_to(ROOT))+'#'+rec['candidate_id']
                    dags[rec['puzzle_id']].append((origin,graph))
    for path in portfolios:
        if path.is_file():
            paths.append(path)
            for pid,program in load_programs(path,ids).items():
                programs[pid].append((str(path.relative_to(ROOT)),program))
    return programs, dags, paths


def select_graphs(witnesses, incumbent, cap):
    """Retain short graphs plus graphs with uncommon producers."""
    choices = sorted(witnesses.items(), key=lambda item: (len(item[1][1]), item[1][0]))
    selected = [item[1][1] for item in choices[:cap//2]]
    already = {r for graph in [incumbent,*selected] for r in graph.items()}
    rest = [(frozenset(key),graph) for key,(_,graph) in choices[cap//2:]]
    while rest and len(selected)<cap:
        idx = max(range(len(rest)), key=lambda i: len(rest[i][0]-already)/max(1,len(rest[i][0])))
        _, graph = rest.pop(idx)
        selected.append(graph)
        already.update(graph.items())
    return selected


def independent_donors(puzzle, anchors, archives, baseline):
    best_code, best_source = baseline, 'baseline'
    compiled, invalid = 0, 0
    graph, incumbent_ops = trace_program(puzzle, baseline)
    witnesses = {graph_key(graph):('baseline',graph)}
    for src, code in anchors:
        try:
            donor, _ = trace_program(puzzle,code)
        except ValueError:
            invalid += 1
            continue
        witnesses.setdefault(graph_key(donor),(src,donor))
        if len(code)<len(best_code):
            best_code, best_source = code, src
    for src, donor in archives:
        try:
            if any(checked(*rule,puzzle.value_limit)!=v for v,rule in donor.items()):
                invalid += 1
                continue
            full = live_graph(puzzle,donor)
            if full is not None:
                witnesses.setdefault(graph_key(full),(src,full))
            else:
                invalid += 1
        except (ValueError,KeyError):
            invalid += 1
    selected = select_graphs(witnesses, graph, GRAPH_CAP)
    for donor in selected:
        if len(donor)>=len(best_code):
            continue
        code, stats = select_schedule(puzzle, best_code, donor)
        compiled += 1
        if len(code)<len(best_code):
            best_code = code
            best_source = witnesses[graph_key(donor)][0]+'@'+stats['winner']
    return selected, witnesses, graph, incumbent_ops, best_code, best_source, compiled, invalid


def search_puzzle(puzzle, baseline, anchors, archives, seconds):
    started = process_time()
    selected, witnesses, graph, incumbent_ops, direct, source, standalone_compiles, invalid = independent_donors(
        puzzle, anchors, archives, baseline)
    shortest = min(selected, key=len)
    pool_sets = pool_of([graph,*selected])
    pool = {v:tuple(sorted(set(rs)|set(incumbent_ops.get(v,())))) for v,rs in pool_sets.items()}
    # Alternate occurrences can require ancestors absent from the first-producer graph.
    pool.update({v:tuple(sorted(rules)) for v,rules in incumbent_ops.items() if v not in pool})
    seed_values = set(puzzle.starting_values)
    proof = Counter()
    found = {}
    deadline = started + seconds
    branch_deadline = started + seconds*0.28
    for window in neighborhoods(pool, shortest, seed_values, puzzle.targets, WIDTH, WINDOWS):
        time_left = branch_deadline-process_time()
        if time_left <= 0.025:
            break
        _, stats = optimize(seed_values, puzzle.targets, window, shortest,
                            seconds=min(seconds*0.045,time_left), state_cap=1800)
        for candidate in stats.pop('discoveries'):
            found.setdefault(graph_key(candidate),candidate)
        proof['local_searches'] += 1
        proof['local_proven'] += stats.pop('proven')
        proof.update(stats)
    warm = min((shortest,*found.values()),key=len)
    time_left = max(0,deadline-process_time()-seconds*0.08)
    model_best, milp_stats = choose(seed_values, puzzle.targets, pool, warm, time_left)
    full_proven = milp_stats['milp_status'] in (0,2)
    if len(model_best)<len(warm):
        model_live = live_graph(puzzle,model_best)
        if model_live is None or len(model_live)!=len(model_best):
            raise ValueError('unexpected MILP incumbent')
        found.setdefault(graph_key(model_live),model_live)
    best = direct
    best_graph = None
    winner = source
    compilations = 0
    mixed = [g for k,g in found.items() if k not in witnesses and len(g)<len(direct)]
    for candidate in sorted(mixed, key=len)[:GRAPH_CAP]:
        if len(candidate) >= len(best):
            break
        program, outcome = select_schedule(puzzle, best, candidate)
        compilations += 1
        if len(program) < len(best):
            validate(puzzle, program)
            best, best_graph, winner = program, candidate, outcome['winner']
    metrics = dict(
        id=puzzle.id, original=len(baseline), standalone=len(direct), final=len(best),
        standalone_origin=source, winner=winner, origin='mixed' if best_graph is not None else source,
        pool_values=len(pool), pool_rules=sum(map(len,pool.values())), archive_invalid=invalid,
        original_dag_nodes=len(graph), standalone_dag_nodes=len(shortest),
        minimal_found_dag_nodes=min(map(len,(shortest,*found.values()))),
        witnesses=len(witnesses), used_graphs=len(selected), structural_candidates=len(found),
        mixed_candidates=len(mixed), standalone_compiles=standalone_compiles,
        compiled_mixed=compilations, certified_full_pool=full_proven,
        cpu_seconds=process_time()-started, **proof, **milp_stats)
    return best, best_graph, metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=float, default=2.0)
    parser.add_argument('--output', type=Path, default=HERE)
    args = parser.parse_args()
    if args.seconds<=0:
        parser.error('seconds must be positive')
    source_manifest = HERE.parent/'manifest_eligible.json'
    shared = json.loads(source_manifest.read_text())
    output=args.output
    output.mkdir(exist_ok=True)
    blocked = set()
    with PUBLIC.open() as fp:
        for row in csv.DictReader(fp):
            if 'tkm2261' in row['source']:
                blocked.add(row['id'])
    manifest = dict(shared_manifest_sha256=digest(source_manifest),
                    source_sha256={p.name:digest(p) for p in [Path(__file__),HERE/'exact.py',HERE/'milp_backend.py',HERE/'test_exact.py']},
                    dependencies_sha256={path:digest(ROOT/path) for path in (
                        'elf_calculator/optimizers/elf_schedule_select.py',
                        'elf_calculator/optimizers/elf_partial.py',
                        'elf_calculator/constructors/elf_baselines.py',
                        'scripts/dag_scheduling_experiment.py')},
                    parameters=dict(seconds=args.seconds,width=WIDTH,windows=WINDOWS,
                                    graph_cap=GRAPH_CAP, workers=1, seed=None),
                    solver={'scipy':scipy.__version__,'numpy':numpy.__version__},
                    datasets={}, provenance_audit=str(PUBLIC.relative_to(ROOT)),
                    provenance_audit_sha256=digest(PUBLIC))
    summary = {}
    for dataset, config in shared['datasets'].items():
        start = process_time()
        targets = config['ids']
        ids = list(targets)
        if set(ids) & blocked:
            raise ValueError('Forbidden scored ID in eligible manifest')
        original = json.loads((HERE.parent/'manifest.json').read_text())['datasets'][dataset]['ids']
        skip = sorted(set(original)-set(ids))
        for path,h in config['sha256'].items():
            if digest(ROOT/path)!=h:
                raise ValueError(f'Input changed: {path}')
        baseline = load_programs(ROOT/config['baseline'], set(ids))
        with (ROOT/config['puzzles']).open() as fp:
            puzzles = {r['id']:Puzzle.from_dict(r) for r in csv.DictReader(fp) if r['id'] in ids}
        programs,dags,paths = archived_sources(dataset, set(ids))
        manifest['datasets'][dataset] = dict(ids=ids, excluded_provenance=skip,
                                            inputs=config['sha256'],
                                            donors={str(p.relative_to(ROOT)):digest(p) for p in paths})
        counts = Counter()
        with (output/(dataset+'.csv')).open('x',newline='') as csv_fp, (
                output/(dataset+'_results.jsonl')).open('x') as events:
            csv_out = csv.writer(csv_fp)
            csv_out.writerow(('id','program'))
            for k,pid in enumerate(ids,1):
                try:
                    program,graph,row = search_puzzle(puzzles[pid],baseline[pid],programs[pid],dags[pid],args.seconds)
                    if len(program)<len(baseline[pid]):
                        validate(puzzles[pid],program)
                        csv_out.writerow((pid,json.dumps(program,separators=(',',':'))))
                        counts['saved'] += len(baseline[pid])-len(program)
                        counts['improved'] += 1
                    if graph is not None:
                        row['mixed_dag'] = graph
                    counts['standalone_saved'] += len(baseline[pid])-row['standalone']
                    counts['incremental_mixed_saved'] += row['standalone']-len(program)
                    counts['mixed_improved'] += row['standalone']>len(program)
                    counts['evaluated'] += 1
                    counts['milp_status_'+str(row['milp_status'])] += 1
                    for metric in ('witnesses','structural_candidates','mixed_candidates','compiled_mixed',
                                   'certified_full_pool','states','local_searches','local_proven','archive_invalid'):
                        counts[metric] += row.get(metric,0)
                except (ValueError,KeyError,IndexError,RecursionError) as exc:
                    counts['errors'] += 1
                    row = dict(id=pid,error=str(exc),original=len(baseline[pid]))
                print(json.dumps(row,separators=(',',':')), file=events,flush=True)
                if k % 10 == 0:
                    print(dataset,k,len(ids),'saved',counts['saved'],flush=True)
        summary[dataset] = dict(
            {**dict.fromkeys(('saved','improved','standalone_saved','mixed_improved','incremental_mixed_saved'),0),**counts},
            cpu_seconds=process_time()-start, max_rss_kib=getrusage(RUSAGE_SELF).ru_maxrss,
            excluded_provenance=skip, baseline_full=config['full_baseline'], baseline_subset=config['subset_baseline'],
            size_cap=args.seconds)
        print(dataset, summary[dataset], flush=True)
    with (output/'manifest.json').open('x') as fp:
        json.dump(manifest,fp,indent=2)
    with (output/'summary.json').open('x') as fp:
        json.dump(summary,fp,indent=2)


if __name__=='__main__':
    main()
