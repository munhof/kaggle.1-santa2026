"""Independently audit frozen G7 checkpoints and replay experimental portfolios."""
import argparse
import csv
import hashlib
import json
import math
import resource
import sys
from collections import Counter, defaultdict
from pathlib import Path
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from scripts.validate_submission import verify

HERE = Path(__file__).resolve().parent
RUN = HERE.parent
ROOT = RUN.parents[3]
PREVIOUS = RUN.parent / 'cycle_g6a_7wdnoib5/validator'
sys.path.insert(0, str(PREVIOUS))
from validate_g6 import (audit_candidates, audit_dag, canonical, consolidate,
                         write_json, write_portfolio)

ENGINES = ('deep', 'shared', 'lns', 'exact')
ATTRIBUTION = ROOT / 'reports/public_frontier_128182/sources.csv'


def signature(content):
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def digest(path):
    with path.open('rb') as fp:
        return hashlib.file_digest(fp, 'sha256').hexdigest()


def checkpoint_binding(key, baseline, shared=RUN / 'manifest.json'):
    pid, engine = key
    files = [p for p in (RUN / 'engines' / engine).iterdir()
             if p.is_file() and p.suffix in ('.py', '.cpp')]
    return signature([pid, engine, digest(shared), digest(RUN / 'scheduler/runtime.py'),
                      signature(baseline), sorted((p.name, digest(p)) for p in files)])


def monotone(values):
    return all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values) and all(
        a <= b for a, b in zip(values, values[1:]))


def audit_checkpoint(record, key, puzzle, baseline, seed, binding):
    pid, engine = key
    if ((record['puzzle_id'], record['engine']) != key or record['seed'] != seed
            or record['binding'] != binding or record['baseline_hash'] != signature(baseline)):
        raise ValueError('checkpoint identity or binding mismatch')
    program = record['best_program']
    if not isinstance(program, list):
        raise ValueError('best_program must be a list')
    replay = validate(puzzle, program)
    if replay['steps'] > len(baseline):
        raise ValueError('physical regression')
    base_graph = recipes(puzzle, baseline)
    base_length = len(ordered(puzzle.starting_values, puzzle.targets, base_graph))
    lengths = {}
    for key_hash, raw in record['graphs'].items():
        graph, _ = audit_dag(puzzle.starting_values, puzzle.targets, raw, puzzle.value_limit)
        if signature(sorted(canonical(graph).items())) != key_hash:
            raise ValueError('retained DAG hash mismatch')
        lengths[key_hash] = len(graph)
    if record['best_dag'] != min([base_length, *lengths.values()]):
        raise ValueError('best DAG cost mismatches retained graphs')

    events = record['events']
    times = [event['cpu_seconds'] for event in events]
    if not events or not monotone(times) or times[-1] != record['cpu_seconds']:
        raise ValueError('event CPU counter inconsistent')
    seen_dags = set()
    seen_programs = {}
    seen_best = len(baseline)
    improvement_events = 0
    for index, event in enumerate(events):
        if (event['event_id'] != f'{pid}/{engine}/{index}' or event['puzzle_id'] != pid
                or event['engine'] != engine or event['seed'] != seed):
            raise ValueError('event duplicated or bound to another checkpoint')
        kind = event['event_type']
        hash_ = event['candidate_hash']
        if kind == 'new_dag':
            if hash_ in seen_dags or lengths.get(hash_) != event['dag_nodes']:
                raise ValueError('event DAG missing, invalid, or duplicated')
            seen_dags.add(hash_)
        elif kind == 'new_candidate':
            if hash_ in seen_programs or event['validation_status'] != 'valid':
                raise ValueError('event program invalid or duplicated')
            seen_programs[hash_] = event['physical_length']
        elif kind == 'physical_improvement':
            length = event['physical_length']
            if seen_programs.get(hash_) != length or length >= seen_best or event['validation_status'] != 'valid':
                raise ValueError('physical improvement event not bound to a strict candidate')
            seen_best = length
            improvement_events += 1
    if seen_dags != lengths.keys() or list(seen_programs) != record['programs']:
        raise ValueError('committed event journal differs from retained inventories')
    key_hash = signature(program)
    if replay['steps'] != seen_best or (program != baseline and (
            not improvement_events or key_hash != next(event['candidate_hash'] for event in reversed(events)
                                             if event['event_type'] == 'physical_improvement'))):
        raise ValueError('retained best program does not match final strict improvement event')

    trace = record['trace']
    for field in ('cpu', 'unique', 'states', 'physical_valid'):
        if not monotone([row[field] for row in trace]):
            raise ValueError(f'nonmonotone trace field {field}')
    expected = dict(cpu=record['cpu_seconds'], states=record['states'], unique=len(lengths),
                    physical_valid=len(seen_programs), best_dag=record['best_dag'],
                    best_physical=replay['steps'])
    if trace and any(trace[-1][field] != value for field, value in expected.items()):
        raise ValueError('final trace disagrees with retained checkpoint')
    if not trace and record['status'] != 'error':
        raise ValueError('missing progress trace')
    if not monotone([record['overhead_cpu']]):
        raise ValueError('invalid audit overhead counter')
    return dict(id=pid, engine=engine, saved=len(baseline)-replay['steps'],
                program_sha256=key_hash, baseline_steps=len(baseline),
                retained_program_replayed=True, programs_with_hash_only=len(seen_programs)-(key_hash in seen_programs),
                events=len(events), improvement_events=improvement_events, checkpoint_status=record['status'],
                overhead_cpu=record['overhead_cpu'], **expected)


def read_baseline(manifest, cohort):
    prefix = 'practice_' if cohort == 'practice' else ''
    puzzle_file = ROOT / manifest[prefix+'puzzles']
    program_file = ROOT / manifest[prefix+'baseline']
    with puzzle_file.open(newline='', encoding='utf-8') as fp:
        puzzles = {row['id']: Puzzle.from_dict(row) for row in csv.DictReader(fp)}
    with program_file.open(newline='', encoding='utf-8') as fp:
        programs = {row['id']:json.loads(row['program']) for row in csv.DictReader(fp)}
    expected = (200, manifest['practice_total']) if prefix else (97, manifest['baseline_total'])
    if verify(puzzle_file, program_file) != expected or puzzles.keys() != programs.keys():
        raise ValueError(f'frozen {cohort} replay or ID coverage mismatch')
    return puzzles, programs, puzzle_file


def audit_hashes(hashes):
    for relative, expected in hashes.items():
        if digest(ROOT / relative) != expected:
            raise ValueError(f'hash mismatch for {relative}')


def collect_engine_manifest_hashes(inputs):
    for engine in ENGINES:
        path = RUN / 'engines' / engine / 'manifest.json'
        if not path.is_file():
            continue
        inputs[str(path.relative_to(ROOT))] = digest(path)
        data = json.loads(path.read_text())
        for field in ('sha256','hashes','inputs_sha256','code_sha256'):
            hashes = data.get(field)
            if isinstance(hashes, dict):
                audit_hashes(hashes)
                inputs.update(hashes)


def audit_attribution(path, expected_steps, expected_ids):
    with path.open(newline='', encoding='utf-8') as fp:
        rows = {row['id']:(int(row['instructions']), row['source']) for row in csv.DictReader(fp)}
    if len(rows) != expected_ids or sum(steps for steps, _ in rows.values()) != expected_steps:
        raise ValueError('historical attribution total mismatch')
    return {pid for pid, (_, source) in rows.items() if source == 'tkm2261'}


def audit_merge(folder, puzzles, baseline, selected, accepted):
    """Replay strict merge winners and confirm their costs versus the saved incumbents."""
    winners, rows = audit_candidates(folder/'scored.csv', puzzles, baseline, selected)
    if any(row['status'] != 'accepted' for row in rows):
        raise ValueError(f'invalid merge export: {rows}')
    metrics = {}
    witness_count = 0
    with (folder/'metrics.jsonl').open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            pid = row['puzzle_id']
            if pid in metrics or pid not in selected:
                raise ValueError('merge metrics duplicated or outside scope')
            metrics[pid] = row
            if row.get('dag') is not None:
                puzzle = puzzles[pid]
                audit_dag(puzzle.starting_values, puzzle.targets, row['dag'], puzzle.value_limit)
                witness_count += 1
    if metrics.keys() != selected or set(winners) != {pid for pid,r in metrics.items() if r.get('saved',0)>0}:
        raise ValueError('merge witness coverage or accepted row mismatch')
    for pid, program in winners.items():
        previous = min(len(baseline[pid]), *(len(items.get(pid, baseline[pid])) for items in accepted.values()),
                       len(baseline[pid]))
        if metrics[pid].get('dag') is None or previous - len(program) != metrics[pid]['saved']:
            raise ValueError(f'{pid} is not strictly shorter than the pre-merge incumbent')
    return winners, dict(metrics_rows=len(metrics), witnesses_replayed=witness_count, accepted=len(winners),
                         by_status=dict(Counter(r.get('milp_status', r.get('status', 'unknown')) for r in metrics.values())))


def run(label, outputs, strict, checkpoints, include_merge):
    start = process_time()
    shared = RUN/'manifest.json'
    manifest = json.loads(shared.read_text())
    inputs = manifest['sha256'] | {str(shared.relative_to(ROOT)): digest(shared)}
    audit_hashes(inputs)
    blocked = audit_attribution(ATTRIBUTION, manifest['scored_historical'], 1000)
    puzzles, baseline, scored_puzzles = read_baseline(manifest, 'scored')
    _, practice, practice_puzzles = read_baseline(manifest, 'practice')
    selected = set(manifest['ids'])
    if (len(manifest['ids']) != 12 or len(selected) != 12 or len(blocked) != 36
          or blocked != set(manifest['blocked']) or blocked & puzzles.keys() or not selected <= puzzles.keys()):
        raise ValueError('cohort or provenance mismatch')
    collect_engine_manifest_hashes(inputs)
    expected = {(pid, engine) for pid in selected for engine in ENGINES}
    accepted = defaultdict(dict)
    events = []
    for path in sorted(checkpoints.glob('*.json')):
        got = path.read_bytes()
        fhash = hashlib.sha256(got).hexdigest()
        inputs[str(path.relative_to(ROOT))] = fhash
        try:
            record = json.loads(got)
            key = record['puzzle_id'], record['engine']
            if key not in expected or path.name != '_'.join(key)+'.json':
                raise ValueError('checkpoint ID outside frozen scope or duplicate')
            expected.remove(key)
            pid, engine = key
            row = audit_checkpoint(record, key, puzzles[pid], baseline[pid],
                                   manifest['seed'], checkpoint_binding(key, baseline[pid]))
            if row['saved']:
                accepted[engine][pid] = record['best_program']
            events.append(dict(file=path.name, sha256=fhash, result='accepted',
                               **row))
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            events.append(dict(file=path.name, sha256=fhash, result='rejected', reason=str(exc)))
    rejected = [event for event in events if event['result'] == 'rejected']
    if strict and (rejected or expected):
        raise ValueError(f'final checkpoint audit failed: rejected={rejected}, missing={sorted(expected)}')

    merge = None
    if include_merge:
        folder = RUN/'benchmarks/merge'
        for path in (folder/'metrics.jsonl', folder/'scored.csv', RUN/'scheduler/merge.py'):
            inputs[str(path.relative_to(ROOT))] = digest(path)
        merged, merge = audit_merge(folder, puzzles, baseline, selected, accepted)
        if merged:
            accepted['merge'] = merged
    out = HERE / label
    out.mkdir(exist_ok=False)
    combined, ledger = consolidate(baseline, accepted)
    valid_rows = [event for event in events if event['result'] == 'accepted']
    summary = dict(
        label=label, merge=merge, checklist=dict(checkpoint_count=len(events), accepted=len(valid_rows),
          rejected=len(rejected), missing=sorted(expected), validated_dags=sum(row['unique'] for row in valid_rows),
          checkpoint_programs_replayed=len(valid_rows),
          physical_programs_with_hash_only=sum(row['programs_with_hash_only'] for row in valid_rows)),
        winners=[row for row in ledger.values() if row['saved']],
        engine_savings={engine:sum(len(baseline[k])-len(p) for k,p in rows.items())
                        for engine, rows in accepted.items()})
    exports = {}
    if outputs:
        folder = RUN/'portfolios'/label
        folder.mkdir(exist_ok=False)
        for name, programs, data in [('scored',combined,scored_puzzles), ('practice',practice,practice_puzzles)]:
            path = folder/(name+'.csv')
            write_portfolio(path, programs)
            count, steps = verify(data, path)
            if (count, steps) != (len(programs), sum(map(len, programs.values()))):
                raise ValueError(f'{name} exported replay mismatch')
            exports[name] = dict(path=str(path.relative_to(ROOT)), ids=count,
                                steps=steps, sha256=digest(path))
    with (out/'checkpoint_audit.jsonl').open('x', encoding='utf-8') as fp:
        for event in events:
            print(json.dumps(event, sort_keys=True, separators=(',', ':')), file=fp)
    with (out/'savings_by_puzzle.csv').open('x', newline='', encoding='utf-8') as fp:
        w = csv.DictWriter(fp, fieldnames=list(next(iter(ledger.values()))))
        w.writeheader()
        for key in sorted(ledger):
            row = ledger[key]
            w.writerow(row | {'tied_agents':json.dumps(row['tied_agents'], separators=(',',':'))})
    audit_hashes(inputs)
    summary.update(exports=exports, cpu_seconds=process_time()-start,
                   peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    write_json(out/'summary.json',summary)
    code = [Path(__file__), HERE/'test_validate_g7.py', PREVIOUS/'validate_g6.py',
            RUN.parent/'cycle_43zo97pl/validator/validate_cycle.py',
            RUN/'scheduler/runtime.py', ROOT/'scripts/validate_submission.py',
            ROOT/'elf_calculator/constructors/elf_baselines.py']
    write_json(out/'manifest.json',dict(inputs_sha256=inputs,
               code_sha256={str(path.relative_to(ROOT)):digest(path) for path in code},
               output_sha256={p.name:digest(p) for p in sorted(out.iterdir())},
               portfolio_sha256={x['path']:x['sha256'] for x in exports.values()}))
    checklist=summary['checklist']
    lines=['# Auditoría independiente G7', '',
           f"Se aceptaron {checklist['accepted']}/{checklist['checkpoint_count']} checkpoints. "
           f"Se validaron {checklist['validated_dags']} DAG retenidos y "
           f"se repitió el replay de {checklist['checkpoint_programs_replayed']} programas retenidos.",
           '',
           f"El journal guarda sólo el hash de {checklist['physical_programs_with_hash_only']} "
           "programas candidatos sin copia física retenida. Los ahorros consolidados se basan "
           "en programas con contenido completo que pasó replay.",
           '',
           '| Cartera | IDs válidos | Instrucciones |', '|---|---:|---:|']
    for name,data in exports.items():
        lines.append(f"| {name} | {data['ids']} | {data['steps']} |")
    lines += ['', f"El ahorro puntuable verificado fue de {sum(row['saved'] for row in ledger.values())} "
              f"instrucciones en {len(summary['winners'])} puzzles. La validación requirió "
              f"{summary['cpu_seconds']:.3f} s de CPU y un pico RSS de {summary['peak_rss_kib']} KiB.",
              '', "El manifiesto fija hashes de insumos, código de replay y salidas. "
              "El total histórico de 128182 se corroboró con la atribución por ID y el CSV histórico se identificó por hash. "
              "El replay puntuable usa "
              "los 97 programas de la cohorte elegible y las mejoras sólo pueden proceder de los 12 IDs congelados.", '']
    with (out/'report.md').open('x', encoding='utf-8') as fp:
        fp.write('\n'.join(lines))
    print(json.dumps(summary,indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('label')
    parser.add_argument('--export',action='store_true')
    parser.add_argument('--strict',action='store_true')
    parser.add_argument('--include-merge',action='store_true')
    parser.add_argument('--snapshot',choices=('t1_snapshot','t2_snapshot'))
    args = parser.parse_args()
    if Path(args.label).name != args.label or args.label in ('.','..'):
        parser.error('label must be a single new directory name')
    checkpoints = RUN/'benchmarks'/args.snapshot if args.snapshot else RUN/'checkpoints'
    run(args.label, args.export, args.strict, checkpoints, args.include_merge)


if __name__ == '__main__':
    main()
