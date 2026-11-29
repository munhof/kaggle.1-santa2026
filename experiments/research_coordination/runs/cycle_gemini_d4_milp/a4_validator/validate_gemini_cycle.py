"""Independent replay, provenance check, and deterministic consolidation for cycle_gemini_d4_milp."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform
import resource
import subprocess
import sys
from collections import Counter
from pathlib import Path
from time import process_time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elf_calculator.constructors.elf_baselines import MAX_BYTES, Puzzle, validate  # noqa: E402

COLUMNS = ('id', 'program')

DEFAULT_PRACTICE_PUZZLES = ROOT / 'practice_puzzles.csv'
DEFAULT_PRACTICE_BASELINE = (
    ROOT / 'experiments/research_coordination/runs/cycle_43zo97pl/validator/expanded/combined_practice.csv'
)
DEFAULT_SCORED_PUZZLES = (
    ROOT / 'experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv'
)
DEFAULT_SCORED_BASELINE = (
    ROOT / 'experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_baseline.csv'
)
DEFAULT_SOURCES_CSV = ROOT / 'reports/public_frontier_128182/sources.csv'
VALIDATE_SUBMISSION_SCRIPT = ROOT / 'validate_submission.py'

# Frozen list of all 36 scored IDs attributed to tkm2261 in reports/public_frontier_128182/sources.csv.
# Includes the 3 S1 IDs: scored_0223, scored_0287, scored_0369.
TKM2261_EXCLUDED_IDS: frozenset[str] = frozenset({
    'scored_0033', 'scored_0075', 'scored_0146', 'scored_0160', 'scored_0172', 'scored_0183',
    'scored_0203', 'scored_0218', 'scored_0223', 'scored_0257', 'scored_0268', 'scored_0269',
    'scored_0283', 'scored_0287', 'scored_0369', 'scored_0373', 'scored_0397', 'scored_0428',
    'scored_0433', 'scored_0438', 'scored_0508', 'scored_0526', 'scored_0536', 'scored_0592',
    'scored_0632', 'scored_0640', 'scored_0647', 'scored_0725', 'scored_0766', 'scored_0774',
    'scored_0780', 'scored_0788', 'scored_0808', 'scored_0864', 'scored_0899', 'scored_0998',
})


class ProvenanceError(ValueError):
    """Raised when any excluded tkm2261 ID appears in a scored dataset or candidate file."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def compact_json(value: object) -> str:
    return json.dumps(value, separators=(',', ':'), ensure_ascii=False)


def program_sha256(program: list) -> str:
    return hashlib.sha256(compact_json(program).encode('utf-8')).hexdigest()


def load_excluded_ids(sources_csv: Path | None = DEFAULT_SOURCES_CSV) -> frozenset[str]:
    excluded = set(TKM2261_EXCLUDED_IDS)
    if sources_csv is not None and sources_csv.exists():
        with sources_csv.open(newline='', encoding='utf-8') as fp:
            for row in csv.DictReader(fp):
                source = (row.get('source') or '').lower()
                if 'tkm2261' in source:
                    excluded.add(row['id'])
    return frozenset(excluded)


def check_provenance_ids(ids: set[str] | list[str], excluded_ids: frozenset[str], label: str) -> None:
    forbidden = sorted(set(ids) & excluded_ids)
    if forbidden:
        raise ProvenanceError(
            f'Provenance violation in {label}: excluded tkm2261 IDs present: {forbidden}'
        )


def load_program(raw: str) -> list:
    if len(raw.encode('utf-8')) > MAX_BYTES:
        raise ValueError('raw_oversize')
    program = json.loads(raw)
    if not isinstance(program, list):
        raise ValueError('expected a program list')
    return program


def load_puzzles(puzzles_path: Path) -> dict[str, Puzzle]:
    puzzles: dict[str, Puzzle] = {}
    with puzzles_path.open(newline='', encoding='utf-8') as fp:
        for row in csv.DictReader(fp):
            puzzle = Puzzle.from_dict(row)
            if puzzle.id in puzzles:
                raise ValueError(f'Duplicate puzzle definition: {puzzle.id}')
            puzzles[puzzle.id] = puzzle
    return puzzles


def load_and_verify_baseline(
    puzzles_path: Path,
    baseline_path: Path,
    puzzles: dict[str, Puzzle],
    excluded_ids: frozenset[str],
    check_provenance: bool,
) -> dict[str, list]:
    previous_limit = csv.field_size_limit(max(csv.field_size_limit(), baseline_path.stat().st_size + 1))
    try:
        with baseline_path.open(newline='', encoding='utf-8') as fp:
            reader = csv.DictReader(fp, strict=True)
            if reader.fieldnames != list(COLUMNS):
                raise ValueError(f'{baseline_path}: expected columns id,program')
            rows = list(reader)
    finally:
        csv.field_size_limit(previous_limit)

    if check_provenance:
        check_provenance_ids([r['id'] for r in rows], excluded_ids, str(baseline_path))

    baseline: dict[str, list] = {}
    for row in rows:
        key = row['id']
        if key in baseline:
            raise ValueError(f'Duplicate baseline ID: {key}')
        if key not in puzzles:
            raise ValueError(f'Baseline ID not in puzzles: {key}')
        if row['program'] is None or None in row:
            raise ValueError(f'Malformed baseline row: {key}')
        program = load_program(row['program'])
        validate(puzzles[key], program)
        baseline[key] = program

    missing = puzzles.keys() - baseline.keys()
    if missing:
        raise ValueError(f'Baseline missing {len(missing)} puzzle IDs, e.g. {min(missing)}')

    run_validate_submission_subprocess(puzzles_path, baseline_path)
    return baseline


def run_validate_submission_subprocess(puzzles_path: Path, submission_path: Path) -> dict:
    env = os.environ.copy()
    existing_pp = env.get('PYTHONPATH', '')
    env['PYTHONPATH'] = f'{ROOT}:{existing_pp}' if existing_pp else str(ROOT)
    cmd = [
        sys.executable,
        str(VALIDATE_SUBMISSION_SCRIPT),
        str(submission_path),
        '--puzzles',
        str(puzzles_path),
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise ValueError(
            f'validate_submission.py failed (rc={proc.returncode}) on {submission_path}: '
            f'{proc.stderr.strip() or proc.stdout.strip()}'
        )
    return {
        'command': cmd,
        'returncode': proc.returncode,
        'stdout': proc.stdout.strip(),
        'stderr': proc.stderr.strip(),
    }


def parse_candidate_specs(specs: list[str]) -> list[tuple[str, Path]]:
    parsed: list[tuple[str, Path]] = []
    seen_names: set[str] = set()
    for raw in specs:
        if '=' not in raw:
            raise ValueError(f'Candidate spec must be <name=path>, got: {raw!r}')
        name, path_str = raw.split('=', 1)
        name = name.strip()
        path_str = path_str.strip()
        if not name or not path_str:
            raise ValueError(f'Candidate spec has empty name or path: {raw!r}')
        if name == 'baseline':
            raise ValueError('Candidate name "baseline" is reserved')
        if name in seen_names:
            raise ValueError(f'Duplicate candidate name: {name!r}')
        path = Path(path_str).resolve()
        if not path.is_file():
            raise FileNotFoundError(f'Candidate file not found for {name}: {path}')
        seen_names.add(name)
        parsed.append((name, path))
    return sorted(parsed, key=lambda item: item[0])


def audit_candidates(
    path: Path,
    puzzles: dict[str, Puzzle],
    baseline: dict[str, list],
    excluded_ids: frozenset[str],
    enforce_provenance: bool = True,
) -> tuple[dict[str, list], list[dict]]:
    """Review all candidate rows; fail immediately on provenance violation; quarantine duplicates."""
    previous_limit = csv.field_size_limit(max(csv.field_size_limit(), path.stat().st_size + 1))
    try:
        with path.open(newline='', encoding='utf-8') as fp:
            reader = csv.DictReader(fp, strict=True)
            if reader.fieldnames != list(COLUMNS):
                raise ValueError(f'{path}: expected columns id,program')
            rows = [(reader.line_num, row) for row in reader]
    finally:
        csv.field_size_limit(previous_limit)

    if enforce_provenance:
        check_provenance_ids([row['id'] for _, row in rows], excluded_ids, str(path))

    counts = Counter(row['id'] for _, row in rows)
    accepted: dict[str, list] = {}
    events: list[dict] = []

    for line, row in rows:
        key = row['id']
        raw = row['program']
        event: dict = {'id': key, 'line': line}
        if key not in puzzles:
            status = 'unknown_id'
            event['reason'] = f'ID {key!r} is not in the target puzzle set'
        elif counts[key] != 1:
            status = 'duplicate_id'
            event['reason'] = f'Duplicate ID {key!r} ({counts[key]} rows)'
        elif raw is None or None in row:
            status = 'malformed_row'
            event['reason'] = 'Missing or extra CSV columns'
        else:
            try:
                program = load_program(raw)
                base_len = len(baseline[key])
                cand_len = len(program)
                event.update(
                    candidate_steps=cand_len,
                    baseline_steps=base_len,
                    candidate_sha256=program_sha256(program),
                )
                validate(puzzles[key], program)
                if cand_len < base_len:
                    status = 'accepted'
                    accepted[key] = program
                elif cand_len == base_len:
                    status = 'equal_length'
                    event['reason'] = f'No improvement: {cand_len} == baseline {base_len}'
                else:
                    status = 'regressive_longer'
                    event['reason'] = f'Regression rejected: {cand_len} > baseline {base_len}'
            except (ValueError, TypeError, RecursionError, AttributeError) as exc:
                status = 'raw_oversize' if str(exc) == 'raw_oversize' else 'invalid_program'
                event['reason'] = str(exc)
        event['status'] = status
        events.append(event)

    return accepted, events


def consolidate(
    puzzles: dict[str, Puzzle],
    baseline: dict[str, list],
    submissions: dict[str, dict[str, list]],
) -> tuple[dict[str, list], dict[str, dict]]:
    """Deterministically select minimum-length valid program; enforce strict non-regression."""
    combined: dict[str, list] = {}
    details: dict[str, dict] = {}
    for key, original in baseline.items():
        base_len = len(original)
        choices = [
            (len(programs[key]), agent)
            for agent, programs in sorted(submissions.items())
            if key in programs
        ]
        strict = [(steps, agent) for steps, agent in choices if steps < base_len]
        length, winner = min(strict, default=(base_len, 'baseline'))
        chosen = original if winner == 'baseline' else submissions[winner][key]

        # Independent strict non-regression & validity check on the chosen program.
        if len(chosen) > base_len:
            raise ValueError(f'Non-regression violated for {key}: {len(chosen)} > {base_len}')
        replay_info = validate(puzzles[key], chosen)
        if replay_info['steps'] != length:
            raise ValueError(f'Step count mismatch on replay for {key}')

        combined[key] = chosen
        details[key] = {
            'id': key,
            'baseline_steps': base_len,
            'final_steps': length,
            'saved': base_len - length,
            'selected_agent': winner,
            'tied_agents': sorted(agent for steps, agent in strict if steps == length),
            'baseline_program_sha256': program_sha256(original),
            'final_program_sha256': program_sha256(chosen),
        }
    return combined, details


def write_portfolio(path: Path, programs: dict[str, list]) -> None:
    with path.open('w', newline='', encoding='utf-8') as fp:
        writer = csv.writer(fp)
        writer.writerow(COLUMNS)
        writer.writerows((key, compact_json(program)) for key, program in programs.items())


def write_json(path: Path, obj: object) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def rel_or_abs(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path.resolve())


def evaluate_dataset(
    kind: str,
    puzzles_path: Path,
    baseline_path: Path,
    candidate_specs: list[tuple[str, Path]],
    excluded_ids: frozenset[str],
    expected_count: int | None,
    out_dir: Path,
    events_fp,
) -> tuple[dict, list[dict], dict[str, str]]:
    start = process_time()
    puzzles_path = puzzles_path.resolve()
    baseline_path = baseline_path.resolve()

    input_hashes: dict[str, str] = {
        rel_or_abs(puzzles_path): sha256_file(puzzles_path),
        rel_or_abs(baseline_path): sha256_file(baseline_path),
    }

    puzzles = load_puzzles(puzzles_path)
    if expected_count is not None and len(puzzles) != expected_count:
        raise ValueError(
            f'{kind}: expected {expected_count} puzzles in {puzzles_path}, found {len(puzzles)}'
        )

    # Always check provenance on scored puzzles & baseline (and candidates).
    if kind == 'scored':
        check_provenance_ids(list(puzzles.keys()), excluded_ids, str(puzzles_path))

    baseline = load_and_verify_baseline(
        puzzles_path,
        baseline_path,
        puzzles,
        excluded_ids,
        check_provenance=(kind == 'scored'),
    )
    baseline_total = sum(len(prog) for prog in baseline.values())

    submissions: dict[str, dict[str, list]] = {}
    per_agent: dict[str, dict] = {}

    for name, cand_path in candidate_specs:
        frozen_hash = sha256_file(cand_path)
        accepted, audit = audit_candidates(
            cand_path,
            puzzles,
            baseline,
            excluded_ids,
            enforce_provenance=True,
        )
        if sha256_file(cand_path) != frozen_hash:
            raise ValueError(f'Candidate file changed during replay: {cand_path}')

        input_hashes[rel_or_abs(cand_path)] = frozen_hash
        submissions[name] = accepted
        counts = Counter(event['status'] for event in audit)
        rejections = [
            {
                'id': ev['id'],
                'line': ev['line'],
                'status': ev['status'],
                'reason': ev.get('reason', ''),
            }
            for ev in audit
            if ev['status'] != 'accepted'
        ]
        for event in audit:
            events_fp.write(compact_json(dict(event, dataset=kind, agent=name)) + '\n')

        routine = ('accepted', 'equal_length', 'regressive_longer')
        per_agent[name] = {
            'path': rel_or_abs(cand_path),
            'sha256': frozen_hash,
            'rows': len(audit),
            'accepted': len(accepted),
            'rejected': len(audit) - counts['accepted'],
            'invalid_rows': sum(n for status, n in counts.items() if status not in routine),
            'regressive_rows': counts['regressive_longer'],
            'outcomes': dict(counts),
            'saved': sum(len(baseline[k]) - len(p) for k, p in accepted.items()),
            'rejection_samples': rejections[:25],
        }

    combined, details = consolidate(puzzles, baseline, submissions)
    output_csv = out_dir / f'combined_{kind}.csv'
    write_portfolio(output_csv, combined)

    # Independent verification #1: reload written CSV and replay every program via validate().
    reloaded = load_and_verify_baseline(
        puzzles_path,
        output_csv,
        puzzles,
        excluded_ids,
        check_provenance=(kind == 'scored'),
    )
    if len(reloaded) != len(puzzles):
        raise ValueError(f'Reloaded {kind} portfolio count mismatch: {len(reloaded)} != {len(puzzles)}')
    for key, prog in reloaded.items():
        if len(prog) > len(baseline[key]):
            raise ValueError(f'Post-write non-regression check failed for {key}')

    # Independent verification #2: subprocess call to validate_submission.py.
    subprocess_check = run_validate_submission_subprocess(puzzles_path, output_csv)

    # Verify input immutability during evaluation.
    for path_key, expected_hash in input_hashes.items():
        actual_path = Path(path_key) if Path(path_key).is_absolute() else ROOT / path_key
        if sha256_file(actual_path) != expected_hash:
            raise ValueError(f'Input file modified during validation: {actual_path}')

    final_total = sum(len(prog) for prog in combined.values())
    saved_total = baseline_total - final_total
    winners = Counter(row['selected_agent'] for row in details.values() if row['saved'] > 0)

    for agent, stat in per_agent.items():
        stat['wins_selected'] = winners[agent]
        stat['wins_tied_for_best'] = sum(agent in row['tied_agents'] for row in details.values())
        stat['wins_exclusive'] = sum(row['tied_agents'] == [agent] for row in details.values())
        stat['marginal_saved'] = sum(
            max(
                0,
                min(
                    [
                        len(baseline[key]),
                        *(
                            len(items[key])
                            for other, items in submissions.items()
                            if other != agent and key in items
                        ),
                    ]
                )
                - len(prog),
            )
            for key, prog in submissions[agent].items()
        )

    dataset_summary = {
        'puzzles_path': rel_or_abs(puzzles_path),
        'baseline_path': rel_or_abs(baseline_path),
        'valid_ids': len(combined),
        'baseline_steps': baseline_total,
        'final_steps': final_total,
        'saved': saved_total,
        'improved_puzzles': sum(winners.values()),
        'non_regression_verified': True,
        'provenance_verified': True,
        'validate_submission_subprocess': subprocess_check,
        'cpu_seconds': round(process_time() - start, 6),
        'agents': per_agent,
        'portfolio': output_csv.name,
        'portfolio_sha256': sha256_file(output_csv),
    }
    savings_rows = [dict(row, dataset=kind) for row in details.values()]
    return dataset_summary, savings_rows, input_hashes


def write_validation_report(out_dir: Path, summary: dict) -> Path:
    datasets = summary['datasets']
    lines = [
        '# Validación Independiente y Consolidación — `cycle_gemini_d4_milp`',
        '',
        '## Resumen de Carteras Consolidadas',
        '',
        '| Conjunto | IDs válidos | Baseline | Final | Ahorro | Puzzles mejorados | No-regresión | Procedencia | CPU (s) |',
        '|---|---:|---:|---:|---:|---:|:---:|:---:|---:|',
    ]
    for kind in ('practice', 'scored'):
        d = datasets[kind]
        lines.append(
            f"| {kind} | {d['valid_ids']} | {d['baseline_steps']} | {d['final_steps']} | "
            f"{d['saved']} | {d['improved_puzzles']} | "
            f"{'PASS' if d['non_regression_verified'] else 'FAIL'} | "
            f"{'PASS' if d['provenance_verified'] else 'FAIL'} | {d['cpu_seconds']:.4f} |"
        )

    lines += [
        '',
        '## Verificación Independiente (`validate_submission.py` vía subproceso)',
        '',
    ]
    for kind in ('practice', 'scored'):
        sub = datasets[kind]['validate_submission_subprocess']
        lines.append(f"- **{kind}**: `{sub['stdout']}` (rc={sub['returncode']})")

    lines += [
        '',
        '## Procedencia y No-Regresión',
        '',
        f"- **IDs `tkm2261` excluidos verificados:** {summary['provenance']['excluded_count']} IDs "
        f"(incluye `scored_0223`, `scored_0287`, `scored_0369`). Ningún ID excluido presente en puzzles, baselines ni candidatos.",
        '- **No-regresión estricta:** todo programa final cumple `len(final) <= len(baseline)` y aprueba `validate()` + `validate_submission.py`.',
        '- **Desempate determinista:** menor longitud física; en empate, nombre de agente en orden lexicográfico.',
        '',
        '## Auditoría por Brazo Candidato',
        '',
        '| Conjunto | Agente | Filas | Aceptados | Rechazados | Inválidos | Regresiones | Ahorro verificado | Ahorro marginal |',
        '|---|---|---:|---:|---:|---:|---:|---:|---:|',
    ]
    any_agent = False
    for kind in ('practice', 'scored'):
        for agent, stat in datasets[kind]['agents'].items():
            any_agent = True
            lines.append(
                f"| {kind} | {agent} | {stat['rows']} | {stat['accepted']} | {stat['rejected']} | "
                f"{stat['invalid_rows']} | {stat['regressive_rows']} | {stat['saved']} | {stat['marginal_saved']} |"
            )
    if not any_agent:
        lines.append('| - | (sin candidatos externos; solo verificación de baselines) | 0 | 0 | 0 | 0 | 0 | 0 | 0 |')

    lines += [
        '',
        f"CPU total de validación: **{summary['cpu_seconds']:.4f} s** · RSS máximo: **{summary['max_rss_kib']} KiB**.",
        'Todos los hashes SHA-256 de entradas, código y artefactos de salida constan en `manifest.json`.',
        '',
    ]
    report_path = out_dir / 'validation_report.md'
    report_path.write_text('\n'.join(lines), encoding='utf-8')
    return report_path


def run_validation(
    practice_puzzles: Path,
    practice_baseline: Path,
    scored_puzzles: Path,
    scored_baseline: Path,
    practice_candidates: list[tuple[str, Path]],
    scored_candidates: list[tuple[str, Path]],
    out_dir: Path,
    sources_csv: Path | None = DEFAULT_SOURCES_CSV,
    expected_practice_count: int | None = 200,
    expected_scored_count: int | None = 97,
) -> dict:
    start = process_time()
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    excluded_ids = load_excluded_ids(sources_csv)
    report: dict[str, dict] = {}
    savings: list[dict] = []
    all_input_hashes: dict[str, str] = {}
    if sources_csv is not None and sources_csv.exists():
        all_input_hashes[rel_or_abs(sources_csv)] = sha256_file(sources_csv)

    events_path = out_dir / 'replay_events.jsonl'
    with events_path.open('w', encoding='utf-8') as events_fp:
        p_summary, p_rows, p_hashes = evaluate_dataset(
            kind='practice',
            puzzles_path=practice_puzzles,
            baseline_path=practice_baseline,
            candidate_specs=practice_candidates,
            excluded_ids=excluded_ids,
            expected_count=expected_practice_count,
            out_dir=out_dir,
            events_fp=events_fp,
        )
        report['practice'] = p_summary
        savings.extend(p_rows)
        all_input_hashes.update(p_hashes)

        s_summary, s_rows, s_hashes = evaluate_dataset(
            kind='scored',
            puzzles_path=scored_puzzles,
            baseline_path=scored_baseline,
            candidate_specs=scored_candidates,
            excluded_ids=excluded_ids,
            expected_count=expected_scored_count,
            out_dir=out_dir,
            events_fp=events_fp,
        )
        report['scored'] = s_summary
        savings.extend(s_rows)
        all_input_hashes.update(s_hashes)

    savings_path = out_dir / 'savings_by_id.csv'
    fieldnames = [
        'dataset',
        'id',
        'baseline_steps',
        'final_steps',
        'saved',
        'selected_agent',
        'tied_agents',
        'baseline_program_sha256',
        'final_program_sha256',
    ]
    with savings_path.open('w', newline='', encoding='utf-8') as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()
        for row in savings:
            writer.writerow(dict(row, tied_agents=compact_json(row['tied_agents'])))

    summary = {
        'datasets': report,
        'provenance': {
            'excluded_count': len(excluded_ids),
            'excluded_s1_ids': ['scored_0223', 'scored_0287', 'scored_0369'],
            'excluded_ids_sha256': hashlib.sha256(
                compact_json(sorted(excluded_ids)).encode('utf-8')
            ).hexdigest(),
        },
        'cpu_seconds': round(process_time() - start, 6),
        'max_rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }
    summary_path = out_dir / 'validation_summary.json'
    write_json(summary_path, summary)

    report_path = write_validation_report(out_dir, summary)

    code_paths = [
        Path(__file__).resolve(),
        VALIDATE_SUBMISSION_SCRIPT.resolve(),
        (ROOT / 'scripts/validate_submission.py').resolve(),
        (ROOT / 'elf_calculator/constructors/elf_baselines.py').resolve(),
    ]
    test_file = HERE / 'test_validator.py'
    if test_file.exists():
        code_paths.append(test_file.resolve())

    output_paths = [
        out_dir / 'combined_practice.csv',
        out_dir / 'combined_scored.csv',
        savings_path,
        summary_path,
        events_path,
        report_path,
    ]

    manifest = {
        'python': platform.python_version(),
        'platform': platform.platform(),
        'tie_break': 'minimum physical length, then lexicographic agent name',
        'inputs_sha256': dict(sorted(all_input_hashes.items())),
        'code_sha256': {rel_or_abs(p): sha256_file(p) for p in code_paths},
        'outputs_sha256': {p.name: sha256_file(p) for p in output_paths},
    }
    write_json(out_dir / 'manifest.json', manifest)
    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--practice-puzzles',
        type=Path,
        default=DEFAULT_PRACTICE_PUZZLES,
        help='Practice puzzles CSV (default: practice_puzzles.csv)',
    )
    parser.add_argument(
        '--practice-baseline',
        type=Path,
        default=DEFAULT_PRACTICE_BASELINE,
        help='Practice baseline portfolio CSV',
    )
    parser.add_argument(
        '--scored-puzzles',
        type=Path,
        default=DEFAULT_SCORED_PUZZLES,
        help='Scored eligible puzzles CSV (97 IDs, excluding tkm2261)',
    )
    parser.add_argument(
        '--scored-baseline',
        type=Path,
        default=DEFAULT_SCORED_BASELINE,
        help='Scored eligible baseline portfolio CSV (97 IDs)',
    )
    parser.add_argument(
        '--sources-csv',
        type=Path,
        default=DEFAULT_SOURCES_CSV,
        help='Public frontier sources CSV for tkm2261 provenance audit',
    )
    parser.add_argument(
        '--practice-candidates',
        nargs='*',
        default=[],
        metavar='name=path',
        help='Zero or more practice candidate CSVs as <name=path>',
    )
    parser.add_argument(
        '--scored-candidates',
        nargs='*',
        default=[],
        metavar='name=path',
        help='Zero or more scored candidate CSVs as <name=path>',
    )
    parser.add_argument(
        '--expected-practice-count',
        type=int,
        default=200,
        help='Expected number of practice puzzles (default: 200)',
    )
    parser.add_argument(
        '--expected-scored-count',
        type=int,
        default=97,
        help='Expected number of scored eligible puzzles (default: 97)',
    )
    parser.add_argument(
        '--out-dir',
        type=Path,
        required=True,
        help='Output directory for consolidated portfolios, manifest, and reports',
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    practice_candidates = parse_candidate_specs(args.practice_candidates)
    scored_candidates = parse_candidate_specs(args.scored_candidates)
    summary = run_validation(
        practice_puzzles=args.practice_puzzles,
        practice_baseline=args.practice_baseline,
        scored_puzzles=args.scored_puzzles,
        scored_baseline=args.scored_baseline,
        practice_candidates=practice_candidates,
        scored_candidates=scored_candidates,
        out_dir=args.out_dir,
        sources_csv=args.sources_csv,
        expected_practice_count=args.expected_practice_count,
        expected_scored_count=args.expected_scored_count,
    )
    p = summary['datasets']['practice']
    s = summary['datasets']['scored']
    print(
        f"practice: {p['valid_ids']} valid, {p['baseline_steps']} -> {p['final_steps']} (saved {p['saved']}); "
        f"scored: {s['valid_ids']} valid, {s['baseline_steps']} -> {s['final_steps']} (saved {s['saved']})"
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
