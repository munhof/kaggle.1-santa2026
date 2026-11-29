"""Run the isolated arithmetic synthesis pilot over the frozen eligible cohorts."""
import argparse
import csv
import hashlib
import json
import platform
import resource
from pathlib import Path
from time import perf_counter, process_time

from bidirectional import optimize
from elf_calculator.constructors.elf_baselines import Puzzle, validate


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
SOURCES = (
    'scripts/experimental_recipe_transfer.py',
    'scripts/dag_scheduling_experiment.py',
    'elf_calculator/optimizers/elf_partial.py',
    'elf_calculator/optimizers/elf_schedule_select.py',
    'elf_calculator/constructors/elf_baselines.py',
)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump_json(path, obj):
    with path.open('x') as stream:
        json.dump(obj, stream, indent=2, ensure_ascii=False)
        stream.write('\n')


def run_dataset(name, entry, out, seconds):
    started, cpu = perf_counter(), process_time()
    for file, expected in entry['sha256'].items():
        if digest(ROOT/file) != expected:
            raise ValueError(f'SHA-256 inesperado: {file}')
    ids = entry['ids']
    if ids != json.loads((ROOT/entry['ids_file']).read_text())['selected_ids']:
        raise ValueError('IDs distintos del manifiesto')
    if len(ids) != (20 if name == 'practice' else 97) or len(set(ids)) != len(ids):
        raise ValueError('Cohorte inesperada')
    with (ROOT/entry['puzzles']).open() as file:
        puzzles = {row['id']: Puzzle.from_dict(row) for row in csv.DictReader(file) if row['id'] in ids}
    with (ROOT/entry['baseline']).open() as file:
        baseline = {row['id']: json.loads(row['program']) for row in csv.DictReader(file) if row['id'] in ids}
    if sum(map(len, baseline.values())) != entry['subset_baseline']:
        raise ValueError('Longitud de incumbentes distinta del manifiesto')
    output = out/f'{name}.csv'
    counts = dict(candidates=0, evaluated=0, shortened_dags=0, physical_candidates=0,
                  saved=0, improved=0, roots=0, deadlines=0, errors=0)
    improvements = {}
    with output.open('x', newline='') as programs, (out/f'{name}_attempts.jsonl').open('x') as logs:
        writer = csv.writer(programs)
        writer.writerow(('id', 'program'))
        for pid in ids:
            counts['evaluated'] += 1
            try:
                winner, info = optimize(puzzles[pid], baseline[pid], seconds)
                validate(puzzles[pid], winner)
            except (ValueError, RecursionError, KeyError, IndexError) as exc:
                counts['errors'] += 1
                logs.write(json.dumps(dict(id=pid, error=str(exc)))+'\n')
                continue
            logs.write(json.dumps(dict(id=pid, **info), separators=(',', ':'))+'\n')
            counts['candidates'] += len(info['attempts'])
            counts['shortened_dags'] += sum(a['status']!='no_dag_reduction' for a in info['attempts'])
            counts['physical_candidates'] += sum(a['status']=='shorter' for a in info['attempts'])
            counts['roots'] += info['roots']
            counts['deadlines'] += info['deadline_hit']
            if len(winner) < len(baseline[pid]):
                writer.writerow((pid, json.dumps(winner, separators=(',', ':'))))
                counts['saved'] += info['saved']
                counts['improved'] += 1
                improvements[pid] = [info['before'], info['after']]
    with output.open() as file:
        seen = set()
        for row in csv.DictReader(file):
            pid, code = row['id'], json.loads(row['program'])
            if pid in seen or len(code) >= len(baseline[pid]):
                raise ValueError(f'Exportación inválida: {pid}')
            validate(puzzles[pid], code)
            seen.add(pid)
    assert seen == set(improvements)
    return dict(**counts, by_id=improvements, cpu_seconds=process_time()-cpu,
                wall_seconds=perf_counter()-started, max_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                export_sha256=digest(output), baseline_subset=entry['subset_baseline'],
                final_subset=entry['subset_baseline']-counts['saved'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=HERE)
    parser.add_argument('--seconds', type=float, default=2)
    args = parser.parse_args()
    out = args.output.resolve()
    if not out.is_relative_to(HERE) or args.seconds <= 0:
        parser.error('Salida fuera de synthesis o presupuesto inválido')
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = HERE.parent/'manifest_eligible.json'
    manifest = json.loads(manifest_path.read_text())
    dump_json(out/'manifest.json',
              dict(input_manifest=str(manifest_path.relative_to(ROOT)), input_manifest_sha256=digest(manifest_path),
                   input_scope={key: m['ids'] for key, m in manifest['datasets'].items()},
                   python=platform.python_version(), workers=1, seconds=args.seconds,
                   rounds=2, forward_seed_cap=28, checks_per_root=8, max_patch=3, seed=None,
                   file_sha256={str(p.relative_to(ROOT)): digest(p) for p in
                                [Path(__file__), HERE/'bidirectional.py', HERE/'test_bidirectional.py',
                                 *(ROOT/x for x in SOURCES)]}))
    summary = {}
    for name, entry in manifest['datasets'].items():
        summary[name] = run_dataset(name, entry, out, args.seconds)
        print(name, summary[name], flush=True)
    dump_json(out/'summary.json', summary)


if __name__ == '__main__':
    main()
