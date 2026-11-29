"""Reproducible paired test of a shared-auxiliary destruction neighborhood."""
import argparse
from collections import Counter
import csv
from dataclasses import asdict, replace
import json
from pathlib import Path
import resource
import subprocess
from time import perf_counter

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.dag_lns_driver import DagLnsConfig, _serialize_input, sha256_file
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule

HERE = Path(__file__).resolve().parent


def cpu_usage():
    ranks = [resource.getrusage(rank) for rank in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
    return sum(r.ru_utime + r.ru_stime for r in ranks)


def optimize(binary, p, incumbent, graph, cfg, d4):
    start = cpu_usage()
    payload = _serialize_input(p, graph, cfg)
    if d4:
        payload = 'ENABLE_D4 1\n' + payload
    proc = subprocess.run([binary], input=payload, capture_output=True, text=True,
                          check=True, timeout=max(20., 4*cfg.seconds))
    messages = list(map(json.loads, proc.stdout.splitlines()))
    assert messages and messages[-1]['type'] == 'summary'
    candidates = []
    best = incumbent
    for event in messages[:-1]:
        assert event['type'] == 'candidate'
        alternative = {out: (op, a, b) for out, op, a, b in event['recipes']}
        try:
            program, scheduling = select_schedule(p, incumbent, alternative)
            if validate(p, program)['steps'] < len(best):
                best = program
            candidates.append(dict(event, steps=len(program), scheduling=scheduling))
        except (ValueError, KeyError, IndexError, TypeError, RecursionError) as exc:
            candidates.append(dict(event, error=str(exc)))
    return best, dict(cpu_seconds=cpu_usage()-start, search=messages[-1], candidates=candidates)


def load_sample(path, ids):
    required = set(ids)
    sample = {}
    with Path(path).open(newline='') as handle:
        for row in csv.DictReader(handle):
            if row['id'] in required:
                if row['id'] in sample:
                    raise ValueError(f'Duplicate sample ID {row["id"]}')
                sample[row['id']] = row
    if set(sample) != required:
        raise ValueError(f'Incomplete sample in {path}')
    return sample


def experiment(binary, manifest, out, config):
    report = {}
    arms = ('D1-D3', 'D4')
    for name, data in manifest['datasets'].items():
        start = cpu_usage()
        wall = perf_counter()
        ids = data['ids']
        if name == 'practice':
            assert len(ids) == len(set(ids)) == 20
        else:
            assert len(ids) == len(set(ids)) == data['full_ids'] <= 100
        assert all(id_.startswith(name + '_') for id_ in ids)
        for path, sha in data['sha256'].items():
            if sha256_file(Path(path)) != sha:
                raise ValueError(f'Changed input {path}')
        assert ids == json.loads(Path(data['ids_file']).read_text())['selected_ids']
        puzzle_rows = load_sample(data['puzzles'], ids)
        baseline = load_sample(data['baseline'], ids)
        selected = {}
        stats = {arm: Counter() for arm in arms}
        with (out/(name+'_events.jsonl')).open('x') as log:
            for idx, pid in enumerate(ids):
                puzzle = Puzzle.from_dict(puzzle_rows[pid])
                incumbent = json.loads(baseline[pid]['program'])
                validate(puzzle, incumbent)
                all_recipes = recipes(puzzle, incumbent)
                live = ordered(puzzle.starting_values, puzzle.targets, all_recipes)
                graph = {v: all_recipes[v] for v in live}
                best = incumbent
                for arm in (arms if idx % 2 == 0 else arms[::-1]):
                    d4 = arm == 'D4'
                    cfg = replace(config, enable_d1=not d4, enable_d2=not d4, enable_d3=not d4)
                    program, record = optimize(binary, puzzle, incumbent, graph, cfg, d4)
                    delta = len(incumbent)-len(program)
                    stats[arm].update(cpu_seconds=record['cpu_seconds'], evaluated=1, improved=int(delta>0),
                                      saved=delta, candidates=len(record['candidates']),
                                      generated=record['search']['candidates_generated'],
                                      clusters=record['search']['clusters_evaluated'],
                                      invalid_cycle=record['search']['invalid_cycle'],
                                      invalid_missing=record['search']['invalid_missing_dep'],
                                      invalid_arithmetic=record['search']['invalid_arithmetic'])
                    record.update(id=pid, arm=arm, baseline=len(incumbent), length=len(program))
                    if delta:
                        record['program'] = program
                    print(json.dumps(record, separators=(',', ':')), file=log, flush=True)
                    if len(program) < len(best):
                        best = program
                if len(best) < len(incumbent):
                    validate(puzzle,best)
                    selected[pid] = best
        with (out/(name+'.csv')).open('x', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(('id', 'program'))
            for pid, program in selected.items():
                writer.writerow((pid, json.dumps(program, separators=(',', ':'))))
        report[name] = dict(
            evaluated=len(ids), candidates=sum(s['candidates'] for s in stats.values()),
            improved=len(selected), saved=sum(len(json.loads(baseline[pid]['program']))-len(program)
                                             for pid, program in selected.items()),
            arms=stats, cpu_seconds=cpu_usage()-start, wall_seconds=perf_counter()-wall,
            max_rss_kib=max(resource.getrusage(rank).ru_maxrss
                            for rank in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)),
            output_sha256=sha256_file(out/(name+'.csv')))
        print(name, json.dumps(report[name]), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    opt = parser.parse_args()
    out = opt.out.resolve()
    if not out.is_relative_to(HERE):
        parser.error('Output directory must be in DAG-LNS research scope')
    out.mkdir(exist_ok=True)
    lock = out/'manifest.json'
    if lock.exists():
        raise FileExistsError(lock)
    source_manifest = HERE.parent/'manifest_eligible.json'
    manifest = json.loads(source_manifest.read_text())
    binary = HERE/'dag_lns'
    config = DagLnsConfig(seconds=manifest['budget']['nominal_cpu_s_per_puzzle']*0.475,
                          seed=manifest['budget']['seed'])
    inputs = [source_manifest, binary, HERE/'dag_lns_d4.patch', HERE/'benchmark.py',
              Path('cpp/dag_lns.cpp'), Path('elf_calculator/optimizers/dag_lns_driver.py'),
              Path('elf_calculator/optimizers/elf_schedule_select.py'),
              Path('scripts/dag_scheduling_experiment.py')]
    frozen = dict(shared_manifest=str(source_manifest), config=asdict(config), workers=1,
                  compiler=subprocess.check_output(['g++','--version'],text=True).splitlines()[0],
                  flags=['-O3','-std=c++20'], sha256={str(f):sha256_file(f) for f in inputs},
                  notes='Individual process CPU. 0.95 s per arm, plus scheduling and replay overhead.')
    with lock.open('x') as file:
        json.dump(frozen,file,indent=2)
    result = experiment(binary, manifest, out, config)
    with (out/'summary.json').open('x') as file:
        json.dump(result,file,indent=2)


if __name__ == '__main__':
    main()
