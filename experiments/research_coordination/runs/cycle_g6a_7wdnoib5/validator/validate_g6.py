"""Independent audit of G6-A frontier contracts, witnesses, and portfolios."""
import argparse
import csv
import json
import platform
import resource
import sys
from collections import Counter
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_a4 import _state
from elf_calculator.optimizers.elf_partial import recipes
from scripts.validate_submission import verify

HERE = Path(__file__).resolve().parent
CYCLE = HERE.parent
REPO = HERE.parents[4]
sys.path.append(str(CYCLE.parent / 'cycle_43zo97pl/validator'))
from validate_cycle import (audit_candidates, compact, consolidate, digest, load_program,
                            program_hash, write_json, write_portfolio)

ARMS = ('C0', 'C1', 'C2', 'C3', 'Z')
RECORD_ERRORS = (ValueError, TypeError, KeyError, AttributeError, RecursionError)
EXPECTED_IDS = {'practice': (20, 200), 'scored': (97, 97)}
VALID_PORTFOLIO_STATUSES = {'accepted', 'equal_length', 'longer', 'outside_unchanged'}
SOLVER_STATUSES = {0:'OPTIMAL', 1:'TIME_LIMIT', 2:'INFEASIBLE', 3:'UNBOUNDED', 4:'OTHER'}


def arithmetic(op, a, b):
    if op == '+':
        return a + b
    if op == '-':
        return a - b
    if op == '*':
        return a * b
    if op == '/' and a % b == 0:
        return a // b
    raise ValueError('arithmetic operation invalid or division inexact')


def canonical(graph):
    return {v: (op, min(a,b), max(a,b)) if op in ('+', '*') else (op, a, b)
            for v, (op, a, b) in graph.items()}


def parse_graph(raw, limit):
    if not isinstance(raw, list):
        raise ValueError('expected DAG as a list')
    graph = {}
    for v, op, a, b in raw:
        if any(type(n) is not int or not 1 <= n <= limit for n in (v,a,b)):
            raise ValueError('arithmetic value outside bounds')
        if v in graph:
            raise ValueError(f'duplicate producer {v}')
        if arithmetic(op, a, b) != v:
            raise ValueError(f'arithmetic producer does not compute {v}')
        graph[v] = (op, a, b)
    return graph


def reachable(graph, seeds, goals):
    pending = list(goals)
    live = set()
    boundary = set()
    while pending:
        value = pending.pop()
        if value in seeds:
            boundary.add(value)
        elif value not in live:
            if value not in graph:
                raise ValueError(f'missing dependency {value}')
            live.add(value)
            pending.extend(graph[value][1:])
    return {v: graph[v] for v in live}, boundary


def audit_dag(seeds, goals, raw, limit):
    graph = parse_graph(raw, limit)
    seeds = set(seeds)
    if set(graph) & seeds:
        raise ValueError('seed has a producer')
    dependencies = {v: set(rule[1:]) - seeds for v, rule in graph.items()}
    if any(values - graph.keys() for values in dependencies.values()):
        raise ValueError('missing dependency outside declared leaves')
    try:
        tuple(TopologicalSorter(dependencies).static_order())
    except CycleError as exc:
        raise ValueError('cycle in graph') from exc
    live, boundary = reachable(graph, seeds, goals)
    if set(graph) != set(live):
        raise ValueError('unreachable producer outside goal closure')
    return graph, boundary


def unique_values(raw):
    if not isinstance(raw,list) or any(type(v) is not int for v in raw):
        raise ValueError('expected list of integer values')
    values = set(raw)
    if len(raw) != len(values):
        raise ValueError('duplicate contract value')
    return values


def audit_region(puzzle, incumbent, row):
    if row['puzzle_id'] != puzzle.id or not isinstance(row['region_id'], str):
        raise ValueError('region identifier mismatch')
    goals = unique_values(row['goals'])
    if not 2 <= len(goals) <= 12 or not goals <= set(puzzle.targets):
        raise ValueError('unsupported block of goals')
    seeds = set(puzzle.starting_values)
    survivor, _ = audit_dag(seeds, set(puzzle.targets)-goals, row['survivor'], puzzle.value_limit)
    removed = parse_graph(row['removed'], puzzle.value_limit)
    if (survivor.keys() & removed.keys() or
            canonical(survivor | removed) != canonical(incumbent)):
        raise ValueError('partition disagrees with the reachable incumbent DAG')
    if not unique_values(row['frontier']) <= survivor.keys():
        raise ValueError('frontier value has no surviving producer')
    outputs = unique_values(row['outputs'])
    if not outputs or outputs != goals - seeds - survivor.keys():
        raise ValueError('outputs disagree with unavailable selected goals')
    incoming = {(x,v) for v, rule in removed.items() for x in rule[1:] if x not in removed}
    outgoing = {(x,v) for v, rule in survivor.items() for x in rule[1:] if x in removed}
    if 'incoming' in row and unique_values(row['incoming']) != {x for x,v in incoming}:
        raise ValueError('incoming values do not match cut')
    for key, edges in (('incoming_edges', incoming), ('outgoing_edges', outgoing)):
        if key in row and {tuple(edge) for edge in row[key]} != edges:
            raise ValueError(f'{key} do not match cut')
    return survivor


def audit_bank_record(puzzle, region, row):
    if (row['puzzle_id'] != puzzle.id or row['region_id'] != region['region_id']
            or row['constructor'] not in ('A', 'B') or type(row['anchored']) is not bool):
        raise ValueError('bank record provenance or arm mismatch')
    seeds = set(puzzle.starting_values)
    frontier = set(region['frontier']) if row['anchored'] else set()
    local, boundary = audit_dag(seeds | frontier, region['outputs'],
                               row['regional_recipes'], puzzle.value_limit)
    if unique_values(row['used_frontier']) != boundary - seeds:
        raise ValueError('used frontier does not match regional leaves')
    full, _ = audit_dag(seeds, puzzle.targets, row['dag_recipes'], puzzle.value_limit)
    survivor = parse_graph(region['survivor'], puzzle.value_limit)
    graft, _ = reachable(local | survivor, seeds, puzzle.targets)
    if canonical(graft) != canonical(full):
        raise ValueError('full DAG does not match the priority-preserving graft')
    return full


def replay_arm(path, puzzles, baseline, sample):
    try:
        return audit_candidates(path, puzzles, baseline, sample)
    except (OSError, csv.Error, *RECORD_ERRORS) as exc:
        return {}, [dict(id=None, status='portfolio_unreadable', reason=str(exc))]


def jsonl(path, audit, callback):
    counts = Counter()
    try:
        with path.open(encoding='utf-8') as stream:
            for line, raw in enumerate(stream, 1):
                row = None
                try:
                    row = json.loads(raw)
                    if not isinstance(row,dict):
                        raise ValueError('expected JSON object')
                    details = callback(row)
                    status, details = 'valid', details or {}
                except RECORD_ERRORS as exc:
                    status, details = 'invalid', {'reason': str(exc)}
                event = dict(path=str(path.relative_to(REPO)), line=line, status=status, **details)
                if isinstance(row,dict):
                    event.update(puzzle_id=row.get('puzzle_id'), region_id=row.get('region_id'))
                print(compact(event), file=audit)
                counts[status] += 1
    except (OSError, UnicodeError) as exc:
        print(compact(dict(path=str(path.relative_to(REPO)), status='unreadable',
                           reason=str(exc))), file=audit)
        counts['unreadable'] += 1
    return dict(counts)


def frozen_inputs(spec, kind, blocked):
    source = REPO / spec['puzzles']
    portfolio = REPO / spec['baseline']
    for path, expected in spec['sha256'].items():
        if digest(REPO/path) != expected:
            raise ValueError(f'frozen input hash mismatch {path}')
    with source.open(newline='', encoding='utf-8') as stream:
        puzzles = {r['id']: Puzzle.from_dict(r) for r in csv.DictReader(stream)}
    expected_subset, expected_total = EXPECTED_IDS[kind]
    ids = spec['ids']
    sample = set(ids)
    frozen_ids = json.loads((REPO/spec['ids_file']).read_text())['selected_ids']
    if (ids != frozen_ids or len(ids) != len(sample) or len(ids) != expected_subset
            or len(puzzles) != expected_total or not sample <= puzzles.keys()
            or sample & blocked or (kind == 'scored' and sample != puzzles.keys())):
        raise ValueError(f'frozen IDs or provenance mismatch for {kind}')
    if verify(source, portfolio) != (spec['full_ids'], spec['full_baseline']):
        raise ValueError(f'frozen baseline replay mismatch for {kind}')
    with portfolio.open(newline='', encoding='utf-8') as stream:
        baseline = {r['id']: load_program(r['program']) for r in csv.DictReader(stream)}
    if sum(len(baseline[key]) for key in sample) != spec['subset_baseline']:
        raise ValueError(f'frozen subset cost mismatch for {kind}')
    return puzzles, baseline, sample, source


def checked_region_and_banks(kind, puzzles, baseline, sample, stream):
    incumbents = {}
    for key in sample:
        puzzle = puzzles[key]
        graph = recipes(puzzle, baseline[key])
        incumbents[key], _ = reachable(graph, set(puzzle.starting_values), puzzle.targets)
    regions = {}

    def add_region(row):
        key, region = row['puzzle_id'], row['region_id']
        if key not in sample or (key,region) in regions:
            raise ValueError('region outside cohort or duplicated')
        audit_region(puzzles[key], incumbents[key], row)
        regions[key,region] = row
        return dict(removed=len(row['removed']), frontier=len(row['frontier']))

    def check_bank(row):
        key = row['puzzle_id']
        region = regions.get((key,row['region_id']))
        if region is None:
            raise ValueError('bank row references unvalidated region')
        graph = audit_bank_record(puzzles[key], region, row)
        return dict(dag_nodes=len(graph), constructor=row['constructor'],
                    anchored=row['anchored'], used_frontier=len(row['used_frontier']))

    region_stats = jsonl(CYCLE/'macro'/f'{kind}_regions.jsonl', stream, add_region)
    bank_stats = jsonl(CYCLE/'synthesis'/f'{kind}_bank.jsonl', stream, check_bank)
    return dict(regions=region_stats, bank=bank_stats, regions_by_puzzle=len({key for key,_ in regions}))


def checked_solver_dags(witness_file, puzzles, sample, stream, certified=None, arm=None):
    links = {}

    def check(row):
        key = row['puzzle_id']
        if key not in sample:
            raise ValueError('solver DAG outside cohort')
        puzzle = puzzles[key]
        graph, _ = audit_dag(puzzle.starting_values,puzzle.targets,row['dag_recipes'],puzzle.value_limit)
        if row.get('dag_nodes',len(graph)) != len(graph):
            raise ValueError('wrong claimed DAG node count')
        if row.get('selected_for_export'):
            if key in links:
                links[key] = None
                raise ValueError('ambiguous selected DAG for puzzle')
            links[key] = (row.get('program_sha256'),row.get('physical_steps'),graph)
        if certified is not None:
            print(compact(dict(row,arm=arm,verified='arithmetic_and_closure')),file=certified)
        return dict(dag_nodes=len(graph), selected=bool(row.get('selected_for_export')))

    stats = jsonl(witness_file, stream, check)
    return links, stats


def program_realizes_graph(puzzle, program, graph):
    """Check normalized value-level producers on the trace of a replayed program."""
    states = _state(puzzle,program)
    expected = canonical(graph)
    seen = set()
    for index, (op,i,j,dest) in enumerate(program):
        value = states[index+1][dest]
        a,b = states[index][i],states[index][j]
        if op in ('+','*'):
            a,b = sorted((a,b))
        if expected.get(value) != (op,a,b):
            return False
        seen.add(value)
    return seen == expected.keys()


def audit_solver_result(row, sample, baseline, programs):
    key = row['puzzle_id']
    if key not in sample:
        raise ValueError('solver result outside cohort')
    result = row.get('solver_status')
    reported = row['milp_status']
    if (result is not None and reported != SOLVER_STATUSES.get(result,'OTHER') or
            result is None and reported not in ('SKIPPED','PREPROCESS_LIMIT','INFEASIBLE')):
        raise ValueError('solver termination mismatch')
    before, after = len(baseline[key]), len(programs.get(key,baseline[key]))
    if (row['baseline_len'],row['final_len'],row['saved'],row['cutoff']) != (
            before,after,before-after,before-1):
        raise ValueError('solver result inconsistent with independent replay')
    return reported


def replay_solver_arm(folder, arm, puzzles, baseline, sample, audit, artifact_error, certified=None):
    if artifact_error:
        return {}, [dict(id=None,status='unverified_artifacts',reason=artifact_error)], {}
    links, dags = checked_solver_dags(folder/f'{arm}_dags.jsonl',puzzles,sample,audit,certified,arm)
    programs, rows = replay_arm(folder/f'{arm}.csv',puzzles,baseline,sample)
    for event in rows:
        if event['status'] == 'accepted':
            key = event['id']
            expected = (event['candidate_sha256'],event['candidate_steps'])
            linked = links.get(key)
            if linked is None or linked[:2] != expected:
                event['status'] = 'missing_or_bad_dag_link'
                programs.pop(key)
            elif not program_realizes_graph(puzzles[key],programs[key],linked[2]):
                event['status'] = 'program_dag_mismatch'
                programs.pop(key)
    return programs, rows, dags


def verify_portfolios(kind, puzzles, baseline, sample, source, audit, out, summary, artifact_errors,
                      certified):
    submissions = {}
    rows_for_ledger = []
    for arm in ARMS:
        folder = CYCLE/'milp'/kind
        artifact_error = artifact_errors.get(arm)
        programs, rows, dags = replay_solver_arm(folder,arm,puzzles,baseline,sample,audit,
                                                artifact_error,certified)
        for event in rows:
            print(compact(dict(dataset=kind, arm=arm, **event)), file=audit)
        submissions[arm] = programs
        counts = Counter(row['status'] for row in rows)
        solver_statuses, seen = Counter(), set()

        def check_result(row):
            result = audit_solver_result(row, sample, baseline, programs)
            key = row['puzzle_id']
            if key in seen:
                raise ValueError('duplicate solver result')
            seen.add(key)
            solver_statuses[result] += 1
            return dict(milp_status=result)

        solver_stats = jsonl(folder/f'{arm}_results.jsonl',audit,check_result) if not artifact_error else {}
        summary[arm] = dict(dags=dags, exported_candidate_outcomes=dict(counts),
                            rejected_invalid=sum(n for s,n in counts.items() if s not in VALID_PORTFOLIO_STATUSES),
                            audited_solver_statuses=dict(solver_statuses), solver_rows=solver_stats,
                            solver_missing_ids=sorted(sample-seen))
    for arm in (*ARMS,'best'):
        selection = {arm: submissions[arm]} if arm != 'best' else submissions
        portfolio, details = consolidate(baseline,selection)
        path = out/f'{kind}_{arm}.csv'
        write_portfolio(path,portfolio)
        ids, physical = verify(source,path)
        if ids != len(baseline) or physical != sum(map(len,portfolio.values())):
            raise ValueError('consolidated replay count mismatch')
        saved = sum(row['saved'] for row in details.values())
        summary.setdefault(arm,{}).update(valid_ids=ids, instructions=physical, saved=saved,
                    improved=sum(row['saved']>0 for row in details.values()), sha256=digest(path))
        rows_for_ledger.extend(dict(dataset=kind, arm=arm, **details[key]) for key in sorted(sample))
    return rows_for_ledger


def load_controls():
    shared = CYCLE/'manifest.json'
    manifest = json.loads(shared.read_text(encoding='utf-8'))
    provenance = manifest['input_policy']
    source = REPO/provenance['source_attributions']
    if digest(source) != provenance['attribution_sha256']:
        raise ValueError('attribution hash mismatch')
    with source.open(newline='',encoding='utf-8') as stream:
        blocked = {r['id'] for r in csv.DictReader(stream) if r['source'] == 'tkm2261'}
    if len(blocked) != 36 or blocked != set(provenance['excluded_ids']):
        raise ValueError('attribution and exclusion list mismatch')
    return shared, manifest, blocked


def check_solver_manifest(kind, manifest):
    folder = CYCLE/'milp'/kind
    path = folder/'manifest.json'
    data = json.loads(path.read_text())
    if data['dataset'] != kind or data['ids'] != manifest['datasets'][kind]['ids']:
        raise ValueError('solver manifest dataset or ID provenance mismatch')
    roots = [CYCLE, REPO/manifest['prior_g5'], REPO/manifest['prior_cycle'],
             CYCLE.parent/'cycle_gemini_d4_milp']
    for name, expected in data['input_sha256'].items():
        source = (REPO/name).resolve()
        if name.endswith('.jsonl') and not (any(source.is_relative_to(base) for base in roots)
              or (source.parent.parent == REPO/'reports'
                  and source.parent.name.startswith('dag_lns_multistart_')
                  and source.name == 'candidate_bank.jsonl')):
            raise ValueError(f'unauthorized solver bank {name}')
        if digest(source) != expected:
            raise ValueError(f'stale solver input {name}')
    errors = {}
    for arm in ARMS:
        for name in (f'{arm}.csv',f'{arm}_dags.jsonl',f'{arm}_results.jsonl'):
            file = folder/name
            if not file.is_file() or data['output_sha256'].get(name) != digest(file):
                errors[arm] = f'missing or stale solver output {name}'
                break
    return data['input_sha256'], errors


def write_report(out, summary):
    lines = ['# Validación independiente de G6-A', '',
             '| Cohorte | Brazo | IDs válidos | Instrucciones | Ahorro | Puzzles mejorados |',
             '|---|---|---:|---:|---:|---:|']
    for kind in summary['datasets']:
        for arm in (*ARMS,'best'):
            row = summary['datasets'][kind][arm]
            lines.append(f"| {kind} | {arm} | {row['valid_ids']} | {row['instructions']} | "
                         f"{row['saved']} | {row['improved']} |")
    lines += ['', 'Cada región se contrasta con la partición de productores del incumbente. '
               'La síntesis debe cerrar el contrato con semillas y las fronteras autorizadas. '
               'El DAG completo se comprueba desde semillas originales, conservando los productores sobrevivientes.',
               '', 'Los archivos propios de multiarranque antiguos contienen filas de una muestra anterior de 100. '
               'La carga de bancos de MILP limita los productores a los mismos 97 IDs elegibles. '
               'El generador histórico recibe por trabajador únicamente el puzzle y el programa base del mismo ID. '
               'Los hashes del manifiesto de MILP comprueban las entradas y las trazas de cada brazo.',
               '', 'Los brazos reemplazan únicamente programas más cortos cuyo hash y productores ejecutados '
               'coinciden con su DAG válido. '
               'Se revalidan las carteras completas exportadas. El registro conserva rechazos y empates por ID. '
               'Cada banco certificado incluye los testigos cuya aritmética y cierre se comprobaron.',
               '', 'La auditoría comprueba la correspondencia entre los códigos de terminación de HiGHS y los '
               'estados publicados por puzzle. Los cortes certificados se limitan al conjunto de productores de cada brazo.',
               '', f"La auditoría consumió {summary['cpu_seconds']:.3f} s de CPU y llegó a "
               f"{summary['max_rss_kib']} KiB de RSS.", '',
               'Desde la raíz del repositorio, con un directorio de salida nuevo', '',
               '```bash',
               f'PYTHONPATH=. python -B -m unittest discover -s {HERE.relative_to(REPO)} -v',
               f'PYTHONPATH=. python -B {Path(__file__).relative_to(REPO)} --output replica',
               '```', '']
    with (out/'report.md').open('x',encoding='utf-8') as stream:
        stream.write('\n'.join(lines))


def run(out, selected):
    start = process_time()
    shared, manifest, blocked = load_controls()
    summary = dict(datasets={})
    inputs = {str(shared.relative_to(REPO)): digest(shared)}
    ledger = []
    with (out/'audit.jsonl').open('x',encoding='utf-8') as audit:
        for kind in selected:
            spec = manifest['datasets'][kind]
            puzzles, baseline, sample, source = frozen_inputs(spec,kind,blocked)
            expected = [CYCLE/'macro'/f'{kind}_regions.jsonl',CYCLE/'synthesis'/f'{kind}_bank.jsonl']
            expected.extend(path
                for arm in ARMS
                for path in (CYCLE/'milp'/kind/f'{arm}.csv',CYCLE/'milp'/kind/f'{arm}_dags.jsonl',
                             CYCLE/'milp'/kind/f'{arm}_results.jsonl'))
            hashed = {str(p.relative_to(REPO)):digest(p) for p in expected if p.is_file()}
            solver_manifest = CYCLE/'milp'/kind/'manifest.json'
            try:
                solver_inputs, errors = check_solver_manifest(kind,manifest)
                inputs.update(solver_inputs)
                hashed[str(solver_manifest.relative_to(REPO))] = digest(solver_manifest)
            except (OSError, *RECORD_ERRORS) as exc:
                errors = dict.fromkeys(ARMS,str(exc))
            summary['datasets'][kind] = stats = checked_region_and_banks(kind,puzzles,baseline,sample,audit)
            stats.update(baseline=spec['full_baseline'],subset_baseline=spec['subset_baseline'],
                         missing_input_files=[str(p.relative_to(REPO)) for p in expected if not p.is_file()])
            with (out/f'{kind}_certified_dags.jsonl').open('x',encoding='utf-8') as certified:
                ledger.extend(verify_portfolios(kind,puzzles,baseline,sample,source,audit,out,stats,
                                                errors,certified))
            inputs.update(spec['sha256'])
            inputs.update(hashed)
    with (out/'savings_by_puzzle.csv').open('x', newline='',encoding='utf-8') as stream:
        writer = csv.DictWriter(stream,fieldnames=list(ledger[0]))
        writer.writeheader()
        writer.writerows(dict(row,tied_agents=compact(row['tied_agents'])) for row in ledger)
    if any(digest(REPO/path) != h for path,h in inputs.items()):
        raise ValueError('input changed during independent audit')
    summary.update(cpu_seconds=process_time()-start,max_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    write_json(out/'summary.json',summary)
    write_report(out,summary)
    modules = [Path(__file__),HERE/'test_validation.py',Path(sys.modules['validate_cycle'].__file__),
               REPO/'scripts/validate_submission.py',REPO/'elf_calculator/constructors/elf_baselines.py',
               REPO/'elf_calculator/optimizers/elf_partial.py',REPO/'elf_calculator/optimizers/elf_a4.py']
    write_json(out/'manifest.json',dict(python=platform.python_version(),datasets=list(selected),
        inputs_sha256=inputs, code_sha256={str(p.relative_to(REPO)):digest(p) for p in modules},
        outputs_sha256={p.name:digest(p) for p in sorted(out.iterdir())}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset',choices=(*EXPECTED_IDS,'both'),default='both')
    parser.add_argument('--output',required=True,help='new directory name under validator')
    args = parser.parse_args()
    out = HERE/args.output
    if out.parent != HERE or out.name in ('','.','..'):
        parser.error('expected a single directory name')
    out.mkdir(exist_ok=False)
    selected = tuple(EXPECTED_IDS) if args.dataset=='both' else (args.dataset,)
    run(out,selected)


if __name__ == '__main__':
    main()
