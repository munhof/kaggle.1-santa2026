"""Independent audit of exported A1 (D4) and A3 (Arithmetic) DAG candidate banks."""
from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path
from time import process_time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
for p in (str(HERE), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from elf_calculator.optimizers.elf_partial import ordered, recipes  # noqa: E402
from validate_gemini_cycle import (  # noqa: E402
    DEFAULT_PRACTICE_BASELINE,
    DEFAULT_PRACTICE_PUZZLES,
    DEFAULT_SCORED_BASELINE,
    DEFAULT_SCORED_PUZZLES,
    load_excluded_ids,
    load_program,
    load_puzzles,
    sha256_file,
)

CYCLE_DIR = HERE.parent
PRACTICE_COHORT_JSON = ROOT / 'experiments/research_coordination/runs/cycle_43zo97pl/practice_ids.json'
SCORED_COHORT_JSON = ROOT / 'experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_ids.json'

BANKS = [
    {
        'name': 'practice_d4',
        'dataset': 'practice',
        'arm': 'a1_d4',
        'path': CYCLE_DIR / 'a1_d4/out_practice/practice_d4_bank.jsonl',
        'puzzles_path': DEFAULT_PRACTICE_PUZZLES,
        'cohort_path': PRACTICE_COHORT_JSON,
        'baseline_path': DEFAULT_PRACTICE_BASELINE,
        'expected_baseline_total': 31334,
    },
    {
        'name': 'scored_d4',
        'dataset': 'scored',
        'arm': 'a1_d4',
        'path': CYCLE_DIR / 'a1_d4/out_scored/scored_d4_bank.jsonl',
        'puzzles_path': DEFAULT_SCORED_PUZZLES,
        'cohort_path': SCORED_COHORT_JSON,
        'baseline_path': DEFAULT_SCORED_BASELINE,
        'expected_baseline_total': 12372,
    },
    {
        'name': 'practice_arith',
        'dataset': 'practice',
        'arm': 'a3_arithmetic',
        'path': CYCLE_DIR / 'a3_arithmetic/out_practice/practice_arith_bank.jsonl',
        'puzzles_path': DEFAULT_PRACTICE_PUZZLES,
        'cohort_path': PRACTICE_COHORT_JSON,
        'baseline_path': DEFAULT_PRACTICE_BASELINE,
        'expected_baseline_total': 31334,
    },
    {
        'name': 'scored_arith',
        'dataset': 'scored',
        'arm': 'a3_arithmetic',
        'path': CYCLE_DIR / 'a3_arithmetic/out_scored/scored_arith_bank.jsonl',
        'puzzles_path': DEFAULT_SCORED_PUZZLES,
        'cohort_path': SCORED_COHORT_JSON,
        'baseline_path': DEFAULT_SCORED_BASELINE,
        'expected_baseline_total': 12372,
    },
]


def norm_producer(v: int, op: str, a: int, b: int) -> tuple[int, str, int, int]:
    if op in ('+', '*') and a > b:
        a, b = b, a
    return (v, op, a, b)


def load_baseline_map(path: Path) -> dict[str, list]:
    prev = csv.field_size_limit(max(csv.field_size_limit(), path.stat().st_size + 1))
    try:
        with path.open(newline='', encoding='utf-8') as fp:
            return {row['id']: load_program(row['program']) for row in csv.DictReader(fp)}
    finally:
        csv.field_size_limit(prev)


def validate_dag_record(puzzle, dag_recipes: list) -> tuple[bool, str | None, set[tuple[int, str, int, int]]]:
    if not isinstance(dag_recipes, list):
        return False, 'dag_recipes is not a list', set()

    initial = set(puzzle.starting_values)
    limit = puzzle.value_limit
    graph: dict[int, tuple[str, int, int]] = {}
    producers: set[tuple[int, str, int, int]] = set()

    for idx, entry in enumerate(dag_recipes):
        if not isinstance(entry, list) or len(entry) != 4:
            return False, f'malformed recipe at index {idx}', set()
        v, op, a, b = entry
        if not (type(v) is int and type(a) is int and type(b) is int):
            return False, f'non-integer operand/value at index {idx}', set()
        if op not in ('+', '-', '*', '/'):
            return False, f'invalid operator {op!r} at index {idx}', set()
        if not (1 <= v <= limit and 1 <= a <= limit and 1 <= b <= limit):
            return False, f'value out of [1, {limit}] at index {idx}: ({v}, {op}, {a}, {b})', set()

        if op == '+':
            if a + b != v:
                return False, f'bad addition at index {idx}: {a}+{b}!={v}', set()
        elif op == '-':
            if a - b != v or v < 1:
                return False, f'bad subtraction at index {idx}: {a}-{b}!={v}', set()
        elif op == '*':
            if a * b != v:
                return False, f'bad multiplication at index {idx}: {a}*{b}!={v}', set()
        else:
            if b <= 0 or a % b != 0 or a // b != v:
                return False, f'non-exact division at index {idx}: {a}/{b}!={v}', set()

        if v in graph and graph[v] != (op, a, b):
            return False, f'conflicting duplicate recipe for value {v}', set()
        if v not in initial:
            graph[v] = (op, a, b)
            producers.add(norm_producer(v, op, a, b))

    defined = initial | graph.keys()
    missing_targets = [t for t in puzzle.targets if t not in defined]
    if missing_targets:
        return False, f'missing targets: {missing_targets[:5]}', set()

    # Check all operand dependencies exist
    for v, (op, a, b) in graph.items():
        if a not in defined or b not in defined:
            return False, f'undefined operand for {v}: ({op}, {a}, {b})', set()

    # Check acyclicity on target-reachable subgraph via ordered()
    target_order = ordered(initial, puzzle.targets, graph)
    if target_order is None:
        return False, 'cycle detected in target-reachable DAG', set()

    # Also check acyclicity across all nodes in graph
    full_order = ordered(initial, list(graph.keys()), graph)
    if full_order is None:
        return False, 'cycle detected in full DAG', set()

    return True, None, producers


def main() -> int:
    start = process_time()
    excluded_ids = load_excluded_ids()

    # Cache puzzles, cohorts, and baseline normalized producers per dataset
    cache: dict[str, dict] = {}
    for dataset in ('practice', 'scored'):
        spec = next(b for b in BANKS if b['dataset'] == dataset)
        puzzles = load_puzzles(spec['puzzles_path'])
        cohort = set(json.loads(spec['cohort_path'].read_text(encoding='utf-8'))['selected_ids'])
        baseline = load_baseline_map(spec['baseline_path'])
        baseline_total = sum(len(p) for p in baseline.values())
        if baseline_total != spec['expected_baseline_total']:
            raise ValueError(
                f'{dataset} baseline total mismatch: {baseline_total} != {spec["expected_baseline_total"]}'
            )
        base_prods: dict[str, set[tuple[int, str, int, int]]] = {}
        for pid in cohort:
            rec = recipes(puzzles[pid], baseline[pid])
            base_prods[pid] = {norm_producer(v, op, a, b) for v, (op, a, b) in rec.items()}
        cache[dataset] = {
            'puzzles': puzzles,
            'cohort': cohort,
            'baseline_total': baseline_total,
            'base_prods': base_prods,
        }

    bank_reports = {}
    union_producers: dict[str, dict[str, set[tuple[int, str, int, int]]]] = {
        'practice': defaultdict(set),
        'scored': defaultdict(set),
    }

    for spec in BANKS:
        bstart = process_time()
        path = spec['path']
        ds = cache[spec['dataset']]
        puzzles = ds['puzzles']
        cohort = ds['cohort']
        base_prods = ds['base_prods']

        total_candidates = 0
        valid_candidates = 0
        invalid_candidates = 0
        tkm2261_hits: list[str] = []
        out_of_cohort_hits: list[str] = []
        invalid_samples: list[dict] = []
        puzzles_seen: set[str] = set()
        bank_prods: dict[str, set[tuple[int, str, int, int]]] = defaultdict(set)

        with path.open(encoding='utf-8') as fp:
            for lineno, raw_line in enumerate(fp, start=1):
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                total_candidates += 1
                try:
                    rec = json.loads(raw_line)
                except json.JSONDecodeError as exc:
                    invalid_candidates += 1
                    if len(invalid_samples) < 20:
                        invalid_samples.append({'line': lineno, 'reason': f'json decode error: {exc}'})
                    continue

                pid = rec.get('puzzle_id')
                if pid in excluded_ids:
                    tkm2261_hits.append(pid)
                    invalid_candidates += 1
                    if len(invalid_samples) < 20:
                        invalid_samples.append({'line': lineno, 'puzzle_id': pid, 'reason': 'tkm2261_excluded_id'})
                    continue

                if pid not in cohort or pid not in puzzles:
                    out_of_cohort_hits.append(str(pid))
                    invalid_candidates += 1
                    if len(invalid_samples) < 20:
                        invalid_samples.append({'line': lineno, 'puzzle_id': pid, 'reason': 'out_of_cohort_id'})
                    continue

                ok, reason, prods = validate_dag_record(puzzles[pid], rec.get('dag_recipes'))
                if not ok:
                    invalid_candidates += 1
                    if len(invalid_samples) < 20:
                        invalid_samples.append({
                            'line': lineno,
                            'puzzle_id': pid,
                            'candidate_id': rec.get('candidate_id'),
                            'reason': reason,
                        })
                    continue

                valid_candidates += 1
                puzzles_seen.add(pid)
                bank_prods[pid].update(prods)
                union_producers[spec['dataset']][pid].update(prods)

        total_unique_prods = sum(len(s) for s in bank_prods.values())
        new_prods = sum(len(bank_prods[pid] - base_prods[pid]) for pid in bank_prods)
        baseline_prods_covered = sum(len(base_prods[pid]) for pid in bank_prods)

        bank_reports[spec['name']] = {
            'path': str(path.relative_to(ROOT)),
            'dataset': spec['dataset'],
            'arm': spec['arm'],
            'sha256': sha256_file(path),
            'size_bytes': path.stat().st_size,
            'cohort_size': len(cohort),
            'puzzles_covered': len(puzzles_seen),
            'missing_cohort_puzzles': sorted(cohort - puzzles_seen),
            'total_candidates': total_candidates,
            'valid_candidates': valid_candidates,
            'invalid_candidates': invalid_candidates,
            'tkm2261_violations': sorted(set(tkm2261_hits)),
            'out_of_cohort_ids': sorted(set(out_of_cohort_hits)),
            'total_unique_normalized_producers': total_unique_prods,
            'baseline_producers_on_covered': baseline_prods_covered,
            'new_producers_vs_baseline': new_prods,
            'invalid_samples': invalid_samples,
            'provenance_pass': len(tkm2261_hits) == 0 and len(out_of_cohort_hits) == 0,
            'all_valid': invalid_candidates == 0 and total_candidates > 0,
            'cpu_seconds': round(process_time() - bstart, 4),
        }

    combined_union = {}
    for dataset in ('practice', 'scored'):
        base_prods = cache[dataset]['base_prods']
        u = union_producers[dataset]
        combined_union[dataset] = {
            'puzzles_covered': len(u),
            'cohort_size': len(cache[dataset]['cohort']),
            'total_unique_normalized_producers': sum(len(s) for s in u.values()),
            'new_producers_vs_baseline': sum(len(u[pid] - base_prods[pid]) for pid in u),
        }

    audit = {
        'provenance_policy': {
            'excluded_tkm2261_count': len(excluded_ids),
            'excluded_s1_ids': ['scored_0223', 'scored_0287', 'scored_0369'],
        },
        'banks': bank_reports,
        'combined_union_by_dataset': combined_union,
        'all_banks_clean': all(
            r['provenance_pass'] and r['all_valid'] for r in bank_reports.values()
        ),
        'total_cpu_seconds': round(process_time() - start, 4),
    }

    out_path = HERE / 'bank_audit.json'
    out_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(audit, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
