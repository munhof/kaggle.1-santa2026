"""Independent replay and deterministic consolidation of completed research portfolios."""
import argparse
import csv
import hashlib
import json
import platform
import resource
from collections import Counter
from pathlib import Path
from time import process_time

from elf_calculator.constructors.elf_baselines import MAX_BYTES, Puzzle, validate
from scripts.validate_submission import verify

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
CYCLE = HERE.parent
AGENTS = ('arithmetic', 'dag_lns', 'multistart', 'recombination', 'synthesis')
COLUMNS = ('id', 'program')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compact(value):
    return json.dumps(value, separators=(',', ':'), ensure_ascii=False)


def program_hash(program):
    return hashlib.sha256(compact(program).encode('utf-8')).hexdigest()


def load_program(raw):
    if len(raw.encode('utf-8')) > MAX_BYTES:
        raise ValueError('raw_oversize')
    program = json.loads(raw)
    if not isinstance(program, list):
        raise ValueError('expected a program list')
    return program


def audit_candidates(path, puzzles, baseline, sample):
    """Review all submitted rows; ambiguous duplicate IDs have no winner."""
    # Let CSV expose oversized cells so we can reject and log them individually.
    previous_limit = csv.field_size_limit(path.stat().st_size + 1)
    try:
        with path.open(newline='', encoding='utf-8') as fp:
            reader = csv.DictReader(fp, strict=True)
            if reader.fieldnames != list(COLUMNS):
                raise ValueError(f'{path}: expected id,program')
            rows = [(reader.line_num, row) for row in reader]
    finally:
        csv.field_size_limit(previous_limit)
    counts = Counter(row['id'] for _, row in rows)
    accepted = {}
    events = []
    for line, row in rows:
        key = row['id']
        raw = row['program']
        event = dict(id=key, line=line)
        if key not in puzzles:
            status = 'unknown_id'
        elif counts[key] != 1:
            status = 'duplicate_id'
        elif raw is None or None in row:
            status = 'malformed_row'
        else:
            try:
                program = load_program(raw)
                event.update(candidate_steps=len(program), baseline_steps=len(baseline[key]),
                             candidate_sha256=program_hash(program))
                if key not in sample:
                    status = 'outside_unchanged' if program == baseline[key] else 'outside_changed'
                else:
                    validate(puzzles[key], program)
                    if len(program) < len(baseline[key]):
                        status = 'accepted'
                        accepted[key] = program
                    elif len(program) == len(baseline[key]):
                        status = 'equal_length'
                    else:
                        status = 'longer'
            except (ValueError, TypeError, RecursionError) as exc:
                status = 'raw_oversize' if str(exc) == 'raw_oversize' else 'invalid_program'
                event['reason'] = str(exc)
        events.append(dict(event, status=status))
    return accepted, events


def consolidate(baseline, submissions):
    combined, details = {}, {}
    for key, original in baseline.items():
        choices = [(len(programs[key]), agent) for agent, programs in submissions.items() if key in programs]
        strict = [(steps, agent) for steps, agent in choices if steps < len(original)]
        length, winner = min(strict, default=(len(original), 'baseline'))
        combined[key] = original if winner == 'baseline' else submissions[winner][key]
        details[key] = dict(id=key, baseline_steps=len(original), final_steps=length,
                            saved=len(original)-length, selected_agent=winner,
                            tied_agents=sorted(agent for steps, agent in strict if steps == length),
                            baseline_program_sha256=program_hash(original),
                            final_program_sha256=program_hash(combined[key]))
    return combined, details


def check_hashes(hashes):
    for name, expected in hashes.items():
        path = ROOT / name
        if digest(path) != expected:
            raise ValueError(f'Hash mismatch for {path}')


def write_json(path, obj):
    with path.open('x', encoding='utf-8') as fp:
        fp.write(json.dumps(obj, ensure_ascii=False, indent=2) + '\n')


def write_portfolio(path, programs):
    with path.open('x', newline='', encoding='utf-8') as fp:
        writer = csv.writer(fp)
        writer.writerow(COLUMNS)
        writer.writerows((key, compact(program)) for key, program in programs.items())


def inspect_dataset(kind, spec, policy, agents, out, events):
    start = process_time()
    check_hashes(spec['sha256'])
    puzzle_path, baseline_path = ROOT / spec['puzzles'], ROOT / spec['baseline']
    with puzzle_path.open(newline='', encoding='utf-8') as fp:
        puzzles = {}
        for row in csv.DictReader(fp):
            puzzle = Puzzle.from_dict(row)
            if puzzle.id in puzzles:
                raise ValueError(f'Duplicate puzzle definition: {puzzle.id}')
            puzzles[puzzle.id] = puzzle
    selected = json.loads((ROOT / spec['ids_file']).read_text())['selected_ids']
    if (selected != spec['ids'] or len(set(selected)) != len(selected)
            or len(selected) != {'practice': 20, 'scored': 97}[kind]
            or not set(selected) <= puzzles.keys()):
        raise ValueError(f'Frozen sample mismatch in {kind}')
    if kind == 'scored' and (set(selected) != puzzles.keys()
                             or set(selected) & set(policy['excluded_ids'])):
        raise ValueError('Scored input must be precisely the eligible cohort')
    baseline_replay = verify(puzzle_path, baseline_path)
    if baseline_replay != (spec['full_ids'], spec['full_baseline']):
        raise ValueError(f'Baseline replay mismatch in {kind}')
    with baseline_path.open(newline='', encoding='utf-8') as fp:
        baseline = {row['id']: load_program(row['program']) for row in csv.DictReader(fp)}
    subset_base = sum(len(baseline[key]) for key in selected)
    if subset_base != spec['subset_baseline']:
        raise ValueError(f'Frozen sample score mismatch in {kind}')

    submissions, per_agent = {}, {}
    for name in agents:
        path = CYCLE / name / (kind + '.csv')
        if not path.resolve().is_relative_to(CYCLE / name):
            raise ValueError(f'Unexpected candidate path {path}')
        frozen_hash = digest(path)
        accepted, audit = audit_candidates(path, puzzles, baseline, set(selected))
        if digest(path) != frozen_hash:
            raise ValueError(f'Candidate changed during replay: {path}')
        submissions[name] = accepted
        counts = Counter(event['status'] for event in audit)
        for event in audit:
            events.write(compact(dict(event, dataset=kind, agent=name)) + '\n')
        routine = ('accepted', 'outside_unchanged', 'equal_length', 'longer')
        per_agent[name] = dict(path=str(path.relative_to(ROOT)), sha256=frozen_hash,
                               rows=len(audit), accepted=len(accepted),
                               rejected=len(audit)-counts['accepted']-counts['outside_unchanged'],
                               invalid_rows=sum(n for status, n in counts.items() if status not in routine),
                               outcomes=dict(counts),
                               saved=sum(len(baseline[k])-len(p) for k,p in accepted.items()))

    combined, details = consolidate(baseline, submissions)
    output = out / ('combined_' + kind + '.csv')
    write_portfolio(output, combined)
    replay = verify(puzzle_path, output)
    expected = len(combined), sum(len(p) for p in combined.values())
    if replay != expected:
        raise ValueError(f'Consolidated replay mismatch in {kind}')
    check_hashes(spec['sha256'])
    for stat in per_agent.values():
        check_hashes({stat['path']: stat['sha256']})
    winners = Counter(row['selected_agent'] for row in details.values() if row['saved'])
    for agent, stat in per_agent.items():
        stat['wins_selected'] = winners[agent]
        stat['wins_tied_for_best'] = sum(agent in row['tied_agents'] for row in details.values())
        stat['wins_exclusive'] = sum(row['tied_agents'] == [agent] for row in details.values())
        stat['marginal_saved'] = sum(max(0, min(
            [len(baseline[key]), *(len(items[key]) for a,items in submissions.items()
                                   if a != agent and key in items)]
        ) - len(p)) for key,p in submissions[agent].items())
    saved = sum(row['saved'] for row in details.values())
    return (dict(baseline=baseline_replay[1], final=replay[1], valid_ids=replay[0],
                 subset_baseline=subset_base, subset_final=subset_base-saved,
                 subset_ids=len(selected), saved=saved, improved=sum(winners.values()),
                 excluded_from_s1=policy['excluded_from_s1'] if kind == 'scored' else [],
                 cpu_seconds=process_time()-start, agents=per_agent,
                 portfolio=output.name, portfolio_sha256=digest(output)),
            [dict(row, dataset=kind) for row in details.values()])


def run(agents, out):
    start = process_time()
    shared = CYCLE / 'manifest_eligible.json'
    manifest = json.loads(shared.read_text())
    report = {}
    savings = []
    with (out / 'replay_events.jsonl').open('x', encoding='utf-8') as events:
        for kind, spec in manifest['datasets'].items():
            report[kind], rows = inspect_dataset(kind, spec, manifest['input_policy'], agents, out, events)
            savings.extend(rows)
    with (out / 'savings_by_id.csv').open('x', newline='', encoding='utf-8') as fp:
        writer = csv.DictWriter(fp, fieldnames=list(savings[0]))
        writer.writeheader()
        writer.writerows(dict(row, tied_agents=compact(row['tied_agents'])) for row in savings)
    summary = dict(datasets=report, agents=agents, cpu_seconds=process_time()-start,
                   max_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    write_json(out/'summary.json', summary)
    artifacts = [out / name for name in ('combined_practice.csv', 'combined_scored.csv', 'summary.json',
                                         'savings_by_id.csv', 'replay_events.jsonl')]
    sources = [Path(__file__), HERE/'test_validator.py', shared, ROOT/'scripts/validate_submission.py',
               ROOT/'elf_calculator/constructors/elf_baselines.py']
    frozen = {str(p.relative_to(ROOT)): digest(p) for p in sources + artifacts}
    for kind, spec in manifest['datasets'].items():
        frozen.update(spec['sha256'])
        frozen.update({item['path']:item['sha256'] for item in report[kind]['agents'].values()})
    write_json(out/'manifest.json', dict(shared_manifest=str(shared.relative_to(ROOT)), agents=agents,
               python=platform.python_version(), platform=platform.platform(), sha256=frozen,
               tie_break='minimum physical length, then lexicographic agent name'))
    write_report(out, summary)


def write_report(out, summary):
    datasets = summary['datasets']
    lines = ['# Replay independiente y consolidación', '',
             f"Agentes evaluados en esta corrida: {', '.join(summary['agents'])}.", '',
             '| Conjunto | IDs válidos | Base de la muestra | Final de la muestra | Base de la cartera | Final de la cartera | Ahorro | Puzzles mejorados | CPU (s) |',
             '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for kind, row in datasets.items():
        lines.append(f"| {kind} | {row['valid_ids']} | {row['subset_baseline']} | {row['subset_final']} | "
                     f"{row['baseline']} | {row['final']} | {row['saved']} | {row['improved']} | "
                     f"{row['cpu_seconds']:.4f} |")
    lines += ['', 'La cartera puntuable contiene los 97 IDs elegibles de S1. La atribución histórica '
                  'excluyó 0223, 0287 y 0369. Cada cartera conserva la versión de referencia de sus demás IDs.',
              '', 'Cada fila candidata pasó los controles de esquema, tamaño bruto y alcance. El replay '
                  'revisó el uso de los registros, cada operación y la cobertura de objetivos de las filas '
                  'seleccionadas. La consolidación retuvo únicamente ahorros estrictos y volvió a ejecutar '
                  'el validador sobre ambos CSV completos. Para longitudes empatadas ganó el nombre de '
                  'agente anterior en orden lexicográfico. El CSV por ID registra todos los empates.',
              '', '| Agente | Conjunto | Aceptados | Fuera de alcance sin cambio | Rechazados | Filas inválidas | Ahorro verificado | Ahorro marginal |',
              '|---|---|---:|---:|---:|---:|---:|---:|']
    for kind, row in datasets.items():
        for agent, s in row['agents'].items():
            lines.append(f"| {agent} | {kind} | {s['accepted']} | {s['outcomes'].get('outside_unchanged',0)} | "
                         f"{s['rejected']} | {s['invalid_rows']} | {s['saved']} | {s['marginal_saved']} |")
    script = (HERE / 'validate_cycle.py').relative_to(ROOT)
    tests = HERE.relative_to(ROOT)
    lines += ['', 'El ahorro marginal mide la diferencia entre la cartera combinada y una consolidación '
                  'que prescinde del agente. Los rechazos incluyen empates con la referencia y programas más largos.',
              '', f"El proceso de validación consumió {summary['cpu_seconds']:.4f} s de CPU y alcanzó "
                  f"{summary['max_rss_kib']} KiB de RSS. Los hashes fijan entradas, código y salidas.",
              '', 'Para repetir desde la raíz con un directorio de salida nuevo', '',
              '```bash',
              f'PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python -m unittest discover -s {tests} -v',
              f'PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python {script} --agents {" ".join(summary["agents"])} --output repeat',
              '```', '']
    with (out/'report.md').open('x', encoding='utf-8') as fp:
        fp.write('\n'.join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--agents', nargs='+', choices=(*AGENTS, 'recombination/joint'), default=AGENTS)
    parser.add_argument('--output', required=True, help='new directory name under this validator')
    args = parser.parse_args()
    out = HERE / args.output
    if out.parent != HERE or out.name in ('', '.', '..'):
        parser.error('expected a new directory name under the validator')
    out.mkdir(exist_ok=False)
    run(sorted(set(args.agents)), out)
    print(out)


if __name__ == '__main__':
    main()
