"""Independent evaluation, contract auditing, and portfolio consolidation for Santa 2026 G6-B.

Standard library + elf_calculator.constructors.elf_baselines only.
Does NOT implement any heuristics or modify any frozen baselines/official files.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
from collections import Counter
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CYCLE = HERE.parent
REPO = HERE.parents[4]

if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from elf_calculator.constructors.elf_baselines import (  # noqa: E402
    MAX_BYTES,
    MAX_STEPS,
    Puzzle,
    validate as baseline_validate,
)

NUM_REGISTERS = 48
VALID_OPS = frozenset(('+', '-', '*', '/'))
CSV_COLUMNS = ('id', 'program')


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 digest of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compact_json(obj: Any) -> str:
    """Serialize JSON canonically without extraneous whitespace."""
    return json.dumps(obj, separators=(',', ':'), ensure_ascii=False)


def _resolve_path(path_like: str | Path, base_dir: Path = REPO) -> Path:
    p = Path(path_like)
    return p if p.is_absolute() else (base_dir / p)


def _exact_arithmetic(op: Any, a: Any, b: Any, value_limit: int) -> int:
    """Evaluate a single exact calculator operation and enforce domain rules."""
    if op not in VALID_OPS:
        raise ValueError(f'Invalid operator: {op!r}')
    if type(a) is not int or type(b) is not int:
        raise ValueError(f'Operands must be exact ints, got {type(a).__name__}, {type(b).__name__}')
    if not (1 <= a <= value_limit) or not (1 <= b <= value_limit):
        raise ValueError(f'Operands ({a}, {b}) outside [1, {value_limit}]')

    if op == '+':
        val = a + b
    elif op == '-':
        if a <= b:
            raise ValueError(f'Subtraction must be strictly positive: {a} - {b}')
        val = a - b
    elif op == '*':
        val = a * b
    else:  # '/'
        if b == 0 or a % b != 0:
            raise ValueError(f'Division must be exact with 0 remainder: {a} / {b}')
        val = a // b

    if not (1 <= val <= value_limit):
        raise ValueError(f'Result {val} outside [1, {value_limit}]')
    return val


def _canonical_rule(op: str, a: int, b: int) -> tuple[str, int, int]:
    if op in ('+', '*'):
        return (op, a, b) if a <= b else (op, b, a)
    return (op, a, b)


def _normalize_graph(
    raw_graph: Any,
    value_limit: int,
    *,
    allow_empty: bool = True,
) -> dict[int, tuple[str, int, int]]:
    """Parse a DAG from either a list of [v, op, a, b] or a dict {v: (op, a, b)}.

    Validates exact arithmetic, integer bounds, and uniqueness of producers.
    """
    graph: dict[int, tuple[str, int, int]] = {}

    if isinstance(raw_graph, dict):
        items = []
        for v, rule in raw_graph.items():
            if not isinstance(rule, (list, tuple)) or len(rule) != 3:
                raise ValueError(f'Malformed rule for value {v!r}: {rule!r}')
            op, a, b = rule
            items.append((v, op, a, b))
    elif isinstance(raw_graph, (list, tuple)):
        items = []
        for entry in raw_graph:
            if not isinstance(entry, (list, tuple)) or len(entry) != 4:
                raise ValueError(f'Malformed recipe entry: {entry!r}')
            items.append(tuple(entry))
    else:
        raise ValueError(f'Expected DAG as list or dict, got {type(raw_graph).__name__}')

    for v, op, a, b in items:
        if type(v) is not int or not (1 <= v <= value_limit):
            raise ValueError(f'Produced value {v!r} outside [1, {value_limit}]')
        if v in graph:
            raise ValueError(f'Duplicate producer for value {v}')
        computed = _exact_arithmetic(op, a, b, value_limit)
        if computed != v:
            raise ValueError(
                f'Arithmetic mismatch for {v}: {a} {op} {b} = {computed} != {v}'
            )
        graph[v] = (op, a, b)

    if not allow_empty and not graph:
        raise ValueError('DAG is unexpectedly empty')
    return graph


def _check_acyclic(graph: dict[int, tuple[str, int, int]], seeds: set[int]) -> list[int]:
    """Verify graph has no cycles and no missing dependencies outside seeds."""
    deps: dict[int, set[int]] = {}
    for v, (_, a, b) in graph.items():
        missing = [x for x in (a, b) if x not in seeds and x not in graph]
        if missing:
            raise ValueError(f'Missing dependency for {v}: {missing}')
        deps[v] = {x for x in (a, b) if x not in seeds}
    try:
        order = list(TopologicalSorter(deps).static_order())
    except CycleError as exc:
        raise ValueError(f'Cycle detected in DAG: {exc}') from exc
    return order


def _load_csv_ids(path: Path) -> list[str]:
    with path.open(newline='', encoding='utf-8') as fp:
        reader = csv.DictReader(fp)
        if not reader.fieldnames or 'id' not in reader.fieldnames:
            raise ValueError(f'{path}: missing id column')
        return [row['id'] for row in reader]


def _load_excluded_ids(sources_csv: Path, excluded_source: str) -> set[str]:
    with sources_csv.open(newline='', encoding='utf-8') as fp:
        reader = csv.DictReader(fp)
        if not reader.fieldnames or 'id' not in reader.fieldnames or 'source' not in reader.fieldnames:
            raise ValueError(f'{sources_csv}: expected id and source columns')
        return {row['id'] for row in reader if row['source'] == excluded_source}


def verify_provenance_and_baselines(manifest_path: str | Path, base_dir: Path = REPO) -> dict[str, Any]:
    """Verify SHA-256 of every frozen input file and confirm 0 excluded tkm2261 IDs.

    Checks:
      - SHA-256 of `sources.csv` (`input_policy.source_attributions`).
      - Exact excluded source count (e.g. 36 `tkm2261` IDs) and `excluded_from_s1` subset.
      - SHA-256 of every frozen file declared in `datasets[*].sha256` (including
        `practice_puzzles.csv`, `practice_best.csv`, `scored_eligible_puzzles.csv`,
        `scored_eligible_baseline.csv`, and ID manifests).
      - 0 excluded IDs present in any puzzles CSV, baseline CSV, or selected IDs file.
    """
    mpath = Path(manifest_path)
    manifest = json.loads(mpath.read_text(encoding='utf-8'))

    policy = manifest.get('input_policy')
    if not isinstance(policy, dict):
        raise ValueError('Manifest missing input_policy section')

    sources_rel = policy['source_attributions']
    sources_path = _resolve_path(sources_rel, base_dir)
    if not sources_path.is_file():
        raise ValueError(f'Missing source attributions file: {sources_path}')
    actual_attr_sha = sha256_file(sources_path)
    expected_attr_sha = policy['attribution_sha256']
    if actual_attr_sha != expected_attr_sha:
        raise ValueError(
            f'SHA-256 mismatch for {sources_rel}: expected {expected_attr_sha}, got {actual_attr_sha}'
        )

    excluded_source = policy.get('excluded_source', 'tkm2261')
    excluded_ids = _load_excluded_ids(sources_path, excluded_source)
    expected_excluded_count = policy.get('excluded_count')
    if expected_excluded_count is not None and len(excluded_ids) != expected_excluded_count:
        raise ValueError(
            f'Excluded source {excluded_source!r} count mismatch: '
            f'expected {expected_excluded_count}, got {len(excluded_ids)}'
        )

    excluded_from_s1 = set(policy.get('excluded_from_s1', []))
    if not excluded_from_s1 <= excluded_ids:
        raise ValueError(
            f'excluded_from_s1 not subset of {excluded_source} IDs: {sorted(excluded_from_s1 - excluded_ids)}'
        )

    verified_sha256: dict[str, str] = {str(sources_rel): actual_attr_sha}
    cohorts_report: dict[str, Any] = {}

    datasets = manifest.get('datasets', {})
    if not isinstance(datasets, dict) or not datasets:
        raise ValueError('Manifest missing datasets section')

    for dataset_name, spec in datasets.items():
        # Verify every SHA-256 listed for this dataset
        sha_map = spec.get('sha256', {})
        for rel_path, expected_hash in sha_map.items():
            fpath = _resolve_path(rel_path, base_dir)
            if not fpath.is_file():
                raise ValueError(f'Frozen input file missing: {fpath}')
            actual_hash = sha256_file(fpath)
            if actual_hash != expected_hash:
                raise ValueError(
                    f'SHA-256 mismatch for {rel_path}: expected {expected_hash}, got {actual_hash}'
                )
            verified_sha256[str(rel_path)] = actual_hash

        # Ensure puzzles and baseline files were covered by sha_map
        for required_key in ('puzzles', 'baseline'):
            rel_path = spec[required_key]
            if rel_path not in sha_map:
                raise ValueError(f'Manifest missing sha256 entry for {dataset_name}.{required_key}: {rel_path}')

        puzzles_path = _resolve_path(spec['puzzles'], base_dir)
        baseline_path = _resolve_path(spec['baseline'], base_dir)
        puzzle_ids = _load_csv_ids(puzzles_path)
        baseline_ids = _load_csv_ids(baseline_path)

        if len(puzzle_ids) != len(set(puzzle_ids)):
            raise ValueError(f'Duplicate puzzle IDs in {puzzles_path}')
        if len(baseline_ids) != len(set(baseline_ids)):
            raise ValueError(f'Duplicate baseline IDs in {baseline_path}')

        puzzles_set = set(puzzle_ids)
        baseline_set = set(baseline_ids)

        if puzzles_set != baseline_set:
            raise ValueError(
                f'ID mismatch between puzzles and baseline for {dataset_name}: '
                f'puzzles-only={len(puzzles_set - baseline_set)}, '
                f'baseline-only={len(baseline_set - puzzles_set)}'
            )

        if 'full_ids' in spec and len(puzzle_ids) != spec['full_ids']:
            raise ValueError(
                f'Cohort size mismatch for {dataset_name}: expected {spec["full_ids"]}, got {len(puzzle_ids)}'
            )

        # Check 0 excluded IDs in puzzles and baseline
        leaked_puzzles = sorted(puzzles_set & excluded_ids)
        if leaked_puzzles:
            raise ValueError(
                f'Excluded {excluded_source} IDs found in {dataset_name} puzzles: {leaked_puzzles}'
            )
        leaked_baseline = sorted(baseline_set & excluded_ids)
        if leaked_baseline:
            raise ValueError(
                f'Excluded {excluded_source} IDs found in {dataset_name} baseline: {leaked_baseline}'
            )

        selected_count = None
        if 'ids_file' in spec:
            ids_path = _resolve_path(spec['ids_file'], base_dir)
            selected_raw = json.loads(ids_path.read_text(encoding='utf-8'))
            selected_ids = selected_raw['selected_ids'] if isinstance(selected_raw, dict) else selected_raw
            if len(selected_ids) != len(set(selected_ids)):
                raise ValueError(f'Duplicate IDs in {ids_path}')
            selected_set = set(selected_ids)
            leaked_selected = sorted(selected_set & excluded_ids)
            if leaked_selected:
                raise ValueError(
                    f'Excluded {excluded_source} IDs found in {dataset_name} selected IDs: {leaked_selected}'
                )
            if not selected_set <= puzzles_set:
                raise ValueError(f'Selected IDs in {ids_path} not subset of {puzzles_path}')
            if 'subset_ids' in spec and len(selected_ids) != spec['subset_ids']:
                raise ValueError(
                    f'Subset size mismatch for {dataset_name}: expected {spec["subset_ids"]}, got {len(selected_ids)}'
                )
            selected_count = len(selected_ids)

        cohorts_report[dataset_name] = {
            'puzzles_count': len(puzzle_ids),
            'baseline_count': len(baseline_ids),
            'selected_count': selected_count,
            'excluded_found': 0,
        }

    return {
        'verified': True,
        'manifest_path': str(mpath),
        'excluded_source': excluded_source,
        'excluded_count': len(excluded_ids),
        'excluded_ids_found_in_cohorts': 0,
        'sha256': verified_sha256,
        'cohorts': cohorts_report,
    }


def validate_dag_independently(puzzle: Puzzle, dag_recipes: Any) -> dict[str, Any]:
    """Independently validate an arithmetic DAG against puzzle rules.

    Checks:
      - Exact integer arithmetic (+, -, *, /).
      - 1 <= v <= puzzle.value_limit for all operands and outputs.
      - Strictly positive subtraction and exact division with 0 remainder.
      - No seed has a producer.
      - No duplicate producers.
      - Every dependency is defined (in seeds or produced by DAG).
      - Full acyclicity (topological sort).
      - 100% coverage of puzzle.targets.
    """
    seeds = set(puzzle.starting_values)
    targets = set(puzzle.targets)
    if any(type(x) is not int or not (1 <= x <= puzzle.value_limit) for x in seeds | targets):
        raise ValueError('Puzzle seeds or targets outside [1, value_limit]')

    graph = _normalize_graph(dag_recipes, puzzle.value_limit, allow_empty=True)

    seed_producers = sorted(seeds & set(graph.keys()))
    if seed_producers:
        raise ValueError(f'Seed value(s) have producers in DAG: {seed_producers}')

    order = _check_acyclic(graph, seeds)

    available = seeds | set(graph.keys())
    missing_targets = sorted(targets - available)
    if missing_targets:
        raise ValueError(f'DAG missing required target(s): {missing_targets[:10]}')

    return {
        'valid': True,
        'puzzle_id': puzzle.id,
        'nodes': len(graph),
        'covered_targets': len(targets),
        'topological_order': order,
    }


def _contract_get(contract: Any, *keys: str, default: Any = None) -> Any:
    for key in keys:
        if isinstance(contract, dict) and key in contract:
            return contract[key]
        if hasattr(contract, key):
            return getattr(contract, key)
    return default


def _as_int_set(raw: Any, name: str, value_limit: int | None = None) -> set[int]:
    if raw is None:
        return set()
    if not isinstance(raw, (list, tuple, set, frozenset)):
        raise ValueError(f'{name} must be a collection of ints, got {type(raw).__name__}')
    out: set[int] = set()
    for x in raw:
        if type(x) is not int:
            raise ValueError(f'{name} contains non-int value: {x!r}')
        if value_limit is not None and not (1 <= x <= value_limit):
            raise ValueError(f'{name} value {x} outside [1, {value_limit}]')
        out.add(x)
    return out


def validate_frontier_contract_independently(
    puzzle: Puzzle,
    inc_graph: Any,
    contract: Any,
) -> dict[str, Any]:
    """Independently validate a flexible frontier contract (F0/F1/F2).

    Verifies:
      - Valid arithmetic and bounds in incumbent graph (if provided) and survivor graph.
      - No seed has a producer in survivor.
      - Survivor closure from seeds (every survivor dependency is in survivor | seeds).
      - No cycles in survivor.
      - Survivor nodes match incumbent graph rules (canonically) when inc_graph is supplied.
      - No dangling external dependencies: every external target (and every puzzle target)
        is either in `survivor | seeds` or in `outputs`.
      - `frontier_kept <= survivor_keys - seeds`.
    """
    seeds = set(puzzle.starting_values)
    targets = set(puzzle.targets)

    incumbent: dict[int, tuple[str, int, int]] | None = None
    if inc_graph is not None:
        incumbent = _normalize_graph(inc_graph, puzzle.value_limit, allow_empty=True)
        if seeds & set(incumbent.keys()):
            raise ValueError(f'Incumbent graph has producer for seed(s): {sorted(seeds & set(incumbent.keys()))}')

    raw_survivor = _contract_get(contract, 'survivor', 'survivor_recipes', 'survivor_graph')
    if raw_survivor is None:
        raise ValueError('Frontier contract missing survivor graph')
    survivor = _normalize_graph(raw_survivor, puzzle.value_limit, allow_empty=True)
    survivor_keys = set(survivor.keys())

    if seeds & survivor_keys:
        raise ValueError(f'Survivor graph has producer for seed(s): {sorted(seeds & survivor_keys)}')

    # Survivor closure from seeds + acyclicity
    order = _check_acyclic(survivor, seeds)

    # Check consistency with incumbent graph if supplied
    if incumbent is not None:
        for v, rule in survivor.items():
            if v not in incumbent:
                raise ValueError(f'Survivor node {v} not present in incumbent graph')
            if _canonical_rule(*rule) != _canonical_rule(*incumbent[v]):
                raise ValueError(f'Survivor rule for {v} disagrees with incumbent graph')

    raw_removed = _contract_get(contract, 'removed', 'removed_recipes', 'removed_graph')
    if raw_removed is not None:
        removed = _normalize_graph(raw_removed, puzzle.value_limit, allow_empty=True)
        overlap = sorted(survivor_keys & set(removed.keys()))
        if overlap:
            raise ValueError(f'Survivor and removed graphs overlap on: {overlap[:10]}')

    raw_outputs = _contract_get(contract, 'outputs')
    if raw_outputs is None:
        raise ValueError('Frontier contract missing outputs')
    outputs = _as_int_set(raw_outputs, 'outputs', puzzle.value_limit)

    raw_goals = _contract_get(contract, 'goals')
    goals = _as_int_set(raw_goals, 'goals', puzzle.value_limit) if raw_goals is not None else set()

    raw_external = _contract_get(contract, 'external_targets')
    if raw_external is not None:
        external_targets = _as_int_set(raw_external, 'external_targets', puzzle.value_limit)
    else:
        external_targets = targets - goals

    covered_by_contract = survivor_keys | seeds | outputs

    dangling_external = sorted(external_targets - covered_by_contract)
    if dangling_external:
        raise ValueError(
            f'Dangling external target(s) not in survivor | seeds | outputs: {dangling_external[:10]}'
        )

    uncovered_targets = sorted(targets - covered_by_contract)
    if uncovered_targets:
        raise ValueError(
            f'Puzzle target(s) not covered by survivor | seeds | outputs: {uncovered_targets[:10]}'
        )

    raw_frontier_kept = _contract_get(contract, 'frontier_kept', 'frontier')
    if raw_frontier_kept is None:
        raise ValueError('Frontier contract missing frontier_kept / frontier')
    frontier_kept = _as_int_set(raw_frontier_kept, 'frontier_kept', puzzle.value_limit)

    allowed_frontier = survivor_keys - seeds
    invalid_frontier = sorted(frontier_kept - allowed_frontier)
    if invalid_frontier:
        raise ValueError(
            f'frontier_kept not subset of survivor_keys - seeds: {invalid_frontier[:10]}'
        )

    raw_frontier_removed = _contract_get(contract, 'frontier_removed', 'removed_anchors')
    if raw_frontier_removed is not None:
        frontier_removed = _as_int_set(raw_frontier_removed, 'frontier_removed', puzzle.value_limit)
        if frontier_removed & frontier_kept:
            raise ValueError(
                f'frontier_removed overlaps frontier_kept: {sorted(frontier_removed & frontier_kept)}'
            )

    return {
        'valid': True,
        'puzzle_id': puzzle.id,
        'survivor_nodes': len(survivor),
        'survivor_order': order,
        'frontier_kept_count': len(frontier_kept),
        'outputs_count': len(outputs),
    }


def validate_program_independently(puzzle: Puzzle, program: Any) -> dict[str, Any]:
    """Independently replay a 48-register physical program and cross-check with baseline validate().

    Checks:
      - 48 registers (0..47).
      - Exact integer arithmetic (+, -, *, /), strictly positive subtraction, exact division.
      - 1 <= v <= puzzle.value_limit at every step.
      - len(program) <= 4096.
      - Compact UTF-8 JSON bytes <= 131072.
      - Historical coverage of all puzzle.targets.
      - Cross-check agreement with elf_calculator.constructors.elf_baselines.validate(puzzle, program).
    """
    if puzzle.registers != NUM_REGISTERS:
        raise ValueError(f'Expected {NUM_REGISTERS} registers, got {puzzle.registers}')
    if not (1 <= len(puzzle.starting_values) <= NUM_REGISTERS):
        raise ValueError('Invalid number of starting values')
    if puzzle.value_limit < 1 or not puzzle.targets:
        raise ValueError('Invalid puzzle value_limit or empty targets')
    if any(type(x) is not int or not (1 <= x <= puzzle.value_limit)
           for x in list(puzzle.starting_values) + list(puzzle.targets)):
        raise ValueError('Puzzle starting_values or targets outside [1, value_limit]')

    if not isinstance(program, list):
        raise ValueError(f'Program must be a list, got {type(program).__name__}')
    if len(program) > MAX_STEPS:
        raise ValueError(f'Program length {len(program)} exceeds MAX_STEPS ({MAX_STEPS})')

    encoded = compact_json(program).encode('utf-8')
    if len(encoded) > MAX_BYTES:
        raise ValueError(f'Program UTF-8 JSON size {len(encoded)} exceeds MAX_BYTES ({MAX_BYTES})')

    regs: list[int | None] = list(puzzle.starting_values) + [None] * (NUM_REGISTERS - len(puzzle.starting_values))
    seen: set[int] = set(puzzle.starting_values)

    for step, inst in enumerate(program, start=1):
        if not isinstance(inst, list) or len(inst) != 4:
            raise ValueError(f'Step {step}: malformed instruction {inst!r}')
        op, i, j, d = inst
        if op not in VALID_OPS:
            raise ValueError(f'Step {step}: invalid operator {op!r}')
        for idx_name, idx in (('i', i), ('j', j), ('d', d)):
            if type(idx) is not int or not (0 <= idx < NUM_REGISTERS):
                raise ValueError(f'Step {step}: register {idx_name}={idx!r} outside [0, {NUM_REGISTERS - 1}]')

        a = regs[i]
        b = regs[j]
        if a is None or b is None:
            raise ValueError(f'Step {step}: undefined source register (i={i}->{a}, j={j}->{b})')

        val = _exact_arithmetic(op, a, b, puzzle.value_limit)
        regs[d] = val
        seen.add(val)

    targets_set = set(puzzle.targets)
    missing = sorted(targets_set - seen)
    if missing:
        raise ValueError(f'Program missing target(s): {missing[:10]}')

    # Independent cross-check with reference validator
    ref_result = baseline_validate(puzzle, program)
    if not ref_result.get('valid') or ref_result.get('steps') != len(program):
        raise ValueError(f'Cross-check mismatch with elf_baselines.validate: {ref_result}')

    return {
        'id': puzzle.id,
        'steps': len(program),
        'bytes': len(encoded),
        'covered': len(targets_set),
        'valid': True,
    }


def _load_puzzles_csv(puzzles_csv: Path) -> dict[str, Puzzle]:
    puzzles: dict[str, Puzzle] = {}
    with puzzles_csv.open(newline='', encoding='utf-8') as fp:
        for row in csv.DictReader(fp):
            puzzle = Puzzle.from_dict(row)
            if puzzle.id in puzzles:
                raise ValueError(f'Duplicate puzzle ID in {puzzles_csv}: {puzzle.id}')
            puzzles[puzzle.id] = puzzle
    return puzzles


def _load_programs_csv(csv_path: Path) -> dict[str, list[Any]]:
    previous_limit = csv.field_size_limit(max(csv_path.stat().st_size + 1, 131072 * 2))
    try:
        programs: dict[str, list[Any]] = {}
        with csv_path.open(newline='', encoding='utf-8') as fp:
            reader = csv.DictReader(fp, strict=True)
            if reader.fieldnames != list(CSV_COLUMNS):
                raise ValueError(f'{csv_path}: expected columns {list(CSV_COLUMNS)}, got {reader.fieldnames}')
            for row in reader:
                pid = row['id']
                if pid in programs:
                    raise ValueError(f'Duplicate ID in {csv_path}: {pid}')
                raw = row['program']
                if raw is None or len(raw.encode('utf-8')) > MAX_BYTES:
                    raise ValueError(f'{csv_path}: program cell missing or oversized for {pid}')
                prog = json.loads(raw)
                if not isinstance(prog, list):
                    raise ValueError(f'{csv_path}: program for {pid} is not a list')
                programs[pid] = prog
        return programs
    finally:
        csv.field_size_limit(previous_limit)


def _write_portfolio_csv(path: Path, programs: dict[str, list[Any]]) -> None:
    with path.open('w', newline='', encoding='utf-8') as fp:
        writer = csv.writer(fp)
        writer.writerow(CSV_COLUMNS)
        for pid, prog in programs.items():
            writer.writerow((pid, compact_json(prog)))


def _audit_arm_csv(
    arm_csv: Path,
    puzzles: dict[str, Puzzle],
    baseline: dict[str, list[Any]],
    excluded_ids: set[str],
) -> tuple[dict[str, list[Any]], dict[str, Any]]:
    """Audit all candidate rows in an arm CSV, accepting only valid strict improvements."""
    previous_limit = csv.field_size_limit(max(arm_csv.stat().st_size + 1, 131072 * 2))
    try:
        with arm_csv.open(newline='', encoding='utf-8') as fp:
            reader = csv.DictReader(fp, strict=True)
            if reader.fieldnames != list(CSV_COLUMNS):
                raise ValueError(f'{arm_csv}: expected columns {list(CSV_COLUMNS)}, got {reader.fieldnames}')
            rows = [(reader.line_num, row) for row in reader]
    finally:
        csv.field_size_limit(previous_limit)

    id_counts = Counter(row['id'] for _, row in rows)
    accepted: dict[str, list[Any]] = {}
    counts: Counter[str] = Counter()
    rejected_details: list[dict[str, Any]] = []

    for line_no, row in rows:
        pid = row['id']
        raw = row['program']
        if pid in excluded_ids:
            counts['rejected_excluded'] += 1
            rejected_details.append({'id': pid, 'line': line_no, 'status': 'rejected_excluded'})
            continue
        if pid not in puzzles or pid not in baseline:
            counts['rejected_unknown'] += 1
            rejected_details.append({'id': pid, 'line': line_no, 'status': 'rejected_unknown'})
            continue
        if id_counts[pid] != 1:
            counts['rejected_duplicate'] += 1
            rejected_details.append({'id': pid, 'line': line_no, 'status': 'rejected_duplicate'})
            continue
        if raw is None or None in row:
            counts['rejected_invalid'] += 1
            rejected_details.append({'id': pid, 'line': line_no, 'status': 'rejected_invalid', 'reason': 'malformed_row'})
            continue
        if len(raw.encode('utf-8')) > MAX_BYTES:
            counts['rejected_invalid'] += 1
            rejected_details.append({'id': pid, 'line': line_no, 'status': 'rejected_invalid', 'reason': 'raw_oversize'})
            continue

        try:
            cand = json.loads(raw)
            validate_program_independently(puzzles[pid], cand)
        except (ValueError, TypeError, RecursionError) as exc:
            counts['rejected_invalid'] += 1
            rejected_details.append({'id': pid, 'line': line_no, 'status': 'rejected_invalid', 'reason': str(exc)})
            continue

        base_len = len(baseline[pid])
        cand_len = len(cand)
        if cand_len < base_len:
            accepted[pid] = cand
            counts['accepted'] += 1
        elif cand_len == base_len:
            counts['rejected_equal'] += 1
        else:
            counts['rejected_longer'] += 1
            rejected_details.append({
                'id': pid,
                'line': line_no,
                'status': 'rejected_longer',
                'baseline_steps': base_len,
                'candidate_steps': cand_len,
            })

    audit = {
        'rows_read': len(rows),
        'accepted': counts['accepted'],
        'rejected_equal': counts['rejected_equal'],
        'rejected_longer': counts['rejected_longer'],
        'rejected_invalid': counts['rejected_invalid'],
        'rejected_unknown': counts['rejected_unknown'],
        'rejected_duplicate': counts['rejected_duplicate'],
        'rejected_excluded': counts['rejected_excluded'],
        'rejected_details': rejected_details,
    }
    return accepted, audit


def consolidate_portfolios(
    dataset: str,
    puzzles_csv: str | Path,
    baseline_csv: str | Path,
    arm_csvs_dict: dict[str, str | Path],
    out_dir: str | Path,
    manifest_path: str | Path | None = None,
    *,
    base_dir: Path = REPO,
    excluded_ids_override: set[str] | None = None,
) -> dict[str, Any]:
    """Consolidate validated arm portfolios against frozen baseline and run external replay.

    - Starts from frozen `baseline_csv` (verifying immutability before and after).
    - Validates every candidate program with `validate_program_independently`.
    - Rejects any invalid program OR any regression (`len(cand) >= len(base)`).
    - Writes `{dataset}_{arm}.csv` for each arm and `{dataset}_best.csv`.
    - Runs `python3 validate_submission.py <best_csv> --puzzles <puzzles_csv>` as an external replay check.
    - Computes SHA-256 of all output CSVs and writes `verification.json`.
    """
    puzzles_path = Path(puzzles_csv)
    baseline_path = Path(baseline_csv)
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    provenance_report: dict[str, Any] = {'verified': False, 'excluded_ids_found': 0}
    excluded_ids: set[str] = set(excluded_ids_override) if excluded_ids_override is not None else set()

    if manifest_path is not None:
        provenance_report = verify_provenance_and_baselines(manifest_path, base_dir=base_dir)
        manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))
        policy = manifest['input_policy']
        sources_path = _resolve_path(policy['source_attributions'], base_dir)
        excluded_ids |= _load_excluded_ids(sources_path, policy.get('excluded_source', 'tkm2261'))

    puzzles_sha_before = sha256_file(puzzles_path)
    baseline_sha_before = sha256_file(baseline_path)

    puzzles = _load_puzzles_csv(puzzles_path)
    baseline = _load_programs_csv(baseline_path)

    if set(puzzles.keys()) != set(baseline.keys()):
        raise ValueError('Puzzles CSV and baseline CSV do not have identical ID sets')

    leaked = sorted((set(puzzles.keys()) | set(baseline.keys())) & excluded_ids)
    if leaked:
        raise ValueError(f'Excluded tkm2261 IDs present in dataset {dataset}: {leaked}')

    # Validate baseline programs independently
    for pid, prog in baseline.items():
        validate_program_independently(puzzles[pid], prog)

    baseline_total = sum(len(p) for p in baseline.values())
    sorted_arms = sorted(arm_csvs_dict.keys())

    accepted_by_arm: dict[str, dict[str, list[Any]]] = {}
    arms_report: dict[str, Any] = {}
    output_sha256: dict[str, str] = {}

    for arm in sorted_arms:
        arm_csv_path = Path(arm_csvs_dict[arm])
        arm_input_sha = sha256_file(arm_csv_path)
        accepted, audit = _audit_arm_csv(arm_csv_path, puzzles, baseline, excluded_ids)
        accepted_by_arm[arm] = accepted

        arm_portfolio = {
            pid: accepted.get(pid, baseline[pid])
            for pid in baseline
        }
        arm_out_csv = out_path / f'{dataset}_{arm}.csv'
        _write_portfolio_csv(arm_out_csv, arm_portfolio)
        arm_out_sha = sha256_file(arm_out_csv)
        output_sha256[arm_out_csv.name] = arm_out_sha

        arm_total = sum(len(p) for p in arm_portfolio.values())
        arms_report[arm] = {
            'input_csv': str(arm_csv_path),
            'input_sha256': arm_input_sha,
            'output_csv': str(arm_out_csv),
            'output_sha256': arm_out_sha,
            'total_instructions': arm_total,
            'saved': baseline_total - arm_total,
            'improved': len(accepted),
            'audit': audit,
        }

    # Build combined best portfolio across all arms
    best_portfolio: dict[str, list[Any]] = {}
    savings_by_puzzle: dict[str, dict[str, Any]] = {}
    for pid, base_prog in baseline.items():
        base_len = len(base_prog)
        strict_choices = [
            (len(accepted_by_arm[arm][pid]), arm)
            for arm in sorted_arms
            if pid in accepted_by_arm[arm] and len(accepted_by_arm[arm][pid]) < base_len
        ]
        if strict_choices:
            best_len, winner = min(strict_choices)
            tied = sorted(arm for length, arm in strict_choices if length == best_len)
            best_portfolio[pid] = accepted_by_arm[winner][pid]
        else:
            best_len, winner, tied = base_len, 'baseline', []
            best_portfolio[pid] = base_prog

        savings_by_puzzle[pid] = {
            'baseline_steps': base_len,
            'final_steps': best_len,
            'saved': base_len - best_len,
            'selected_arm': winner,
            'tied_arms': tied,
        }

    best_out_csv = out_path / f'{dataset}_best.csv'
    _write_portfolio_csv(best_out_csv, best_portfolio)
    best_out_sha = sha256_file(best_out_csv)
    output_sha256[best_out_csv.name] = best_out_sha

    best_total = sum(len(p) for p in best_portfolio.values())
    improved_puzzles = {pid: info for pid, info in savings_by_puzzle.items() if info['saved'] > 0}

    # External replay check via validate_submission.py
    validator_script = base_dir / 'validate_submission.py'
    cmd = [sys.executable, str(validator_script), str(best_out_csv), '--puzzles', str(puzzles_path)]
    proc = subprocess.run(
        cmd,
        cwd=str(base_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f'External replay via validate_submission.py failed (rc={proc.returncode}): '
            f'{proc.stderr or proc.stdout}'
        )

    # Confirm frozen inputs were not mutated
    if sha256_file(puzzles_path) != puzzles_sha_before or sha256_file(baseline_path) != baseline_sha_before:
        raise RuntimeError('Frozen puzzles or baseline CSV changed during consolidation')

    verification = {
        'dataset': dataset,
        'puzzles_csv': str(puzzles_path),
        'puzzles_sha256': puzzles_sha_before,
        'baseline_csv': str(baseline_path),
        'baseline_sha256': baseline_sha_before,
        'provenance': provenance_report,
        'baseline_total_instructions': baseline_total,
        'best_total_instructions': best_total,
        'total_saved': baseline_total - best_total,
        'improved_count': len(improved_puzzles),
        'arms': arms_report,
        'best': {
            'output_csv': str(best_out_csv),
            'output_sha256': best_out_sha,
            'total_instructions': best_total,
            'saved': baseline_total - best_total,
            'improved': len(improved_puzzles),
            'external_replay': {
                'command': cmd,
                'returncode': proc.returncode,
                'stdout': proc.stdout.strip(),
                'stderr': proc.stderr.strip(),
            },
        },
        'output_sha256': output_sha256,
        'improved_puzzles': improved_puzzles,
        'savings_by_puzzle': savings_by_puzzle,
    }

    verification_path = out_path / 'verification.json'
    verification_path.write_text(json.dumps(verification, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return verification


def _discover_arm_csvs(benchmarks_dir: Path, dataset: str, known_arms: list[str]) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for arm in known_arms:
        candidates = [
            benchmarks_dir / f'{arm}.csv',
            benchmarks_dir / f'{dataset}_{arm}.csv',
            benchmarks_dir / dataset / f'{arm}.csv',
            benchmarks_dir / dataset / f'{dataset}_{arm}.csv',
        ]
        for cand in candidates:
            if cand.is_file():
                found[arm] = cand
                break
    if not found and benchmarks_dir.is_dir():
        for csv_file in sorted(benchmarks_dir.glob('*.csv')):
            stem = csv_file.stem
            if stem.endswith('_best') or 'baseline' in stem or 'puzzles' in stem:
                continue
            found[stem] = csv_file
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Independent G6-B validation and portfolio consolidation.')
    parser.add_argument('--dataset', required=True, choices=('practice', 'scored'), help='Dataset cohort to validate')
    parser.add_argument('--benchmarks-dir', required=True, type=Path, help='Directory containing arm candidate CSVs')
    parser.add_argument('--out-dir', required=True, type=Path, help='Output directory for consolidated portfolios')
    parser.add_argument(
        '--manifest',
        type=Path,
        default=CYCLE / 'manifest.json',
        help='Path to frozen G6-B manifest.json',
    )
    args = parser.parse_args(argv)

    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    spec = manifest['datasets'][args.dataset]
    puzzles_csv = _resolve_path(spec['puzzles'], REPO)
    baseline_csv = _resolve_path(spec['baseline'], REPO)
    known_arms = list(manifest.get('arms', {}).keys()) or ['B0', 'B1', 'B2', 'B3', 'B4']

    arm_csvs = _discover_arm_csvs(args.benchmarks_dir, args.dataset, known_arms)
    if not arm_csvs:
        raise SystemExit(f'No arm CSVs found in {args.benchmarks_dir} for dataset {args.dataset}')

    result = consolidate_portfolios(
        dataset=args.dataset,
        puzzles_csv=puzzles_csv,
        baseline_csv=baseline_csv,
        arm_csvs_dict=arm_csvs,
        out_dir=args.out_dir,
        manifest_path=args.manifest,
    )
    print(
        f"[{args.dataset}] baseline={result['baseline_total_instructions']} "
        f"best={result['best_total_instructions']} saved={result['total_saved']} "
        f"improved={result['improved_count']} replay=OK"
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
