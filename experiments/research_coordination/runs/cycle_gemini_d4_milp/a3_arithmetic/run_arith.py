"""CLI runner for A3 multi-target arithmetic synthesis (bank emission + compilation)."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import resource
import signal
import sys
from collections import Counter
from pathlib import Path
from time import process_time

REPO_ROOT = Path(__file__).resolve().parents[5]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from elf_calculator.constructors.elf_baselines import validate
from scripts.global_region_pilot import programs, puzzles
from scripts.validate_submission import verify

from multi_target_synth import synthesize_multi_target

EXCLUDED_SCORED_IDS = frozenset({'scored_0223', 'scored_0287', 'scored_0369'})

DATASET_SPECS = {
    'practice': {
        'puzzles': REPO_ROOT / 'practice_puzzles.csv',
        'baseline': REPO_ROOT / 'experiments/research_coordination/runs/cycle_43zo97pl/validator/expanded/combined_practice.csv',
        'ids_file': REPO_ROOT / 'experiments/research_coordination/runs/cycle_43zo97pl/practice_ids.json',
        'expected_full_ids': 200,
    },
    'scored': {
        'puzzles': REPO_ROOT / 'experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv',
        'baseline': REPO_ROOT / 'experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_baseline.csv',
        'ids_file': REPO_ROOT / 'experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_ids.json',
        'expected_full_ids': 97,
    },
}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _on_timeout(*_):
    raise TimeoutError('CPU time limit exceeded')


def evaluate_puzzle(
    p,
    incumbent,
    *,
    seconds: float,
    delta: int,
    max_bank: int,
    max_compile: int,
):
    started = process_time()
    hard_limit = max(seconds * 1.25 + 0.5, seconds + 1.0)
    signal.setitimer(signal.ITIMER_PROF, hard_limit)
    try:
        proposed, bank_entries, diagnostics = synthesize_multi_target(
            p,
            incumbent,
            seconds=seconds,
            delta=delta,
            max_bank=max_bank,
            max_compile=max_compile,
        )
    except TimeoutError:
        proposed, bank_entries, diagnostics = incumbent, [], {'timeout': True}
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)

    try:
        validate(p, proposed)
    except (ValueError, TypeError, IndexError, ZeroDivisionError) as exc:
        proposed = incumbent
        diagnostics = dict(diagnostics, validation_error=str(exc))

    if len(proposed) >= len(incumbent):
        proposed = incumbent

    diagnostics = dict(
        diagnostics,
        cpu_seconds=process_time() - started,
        saved=len(incumbent) - len(proposed),
    )
    return proposed, bank_entries, diagnostics


def run_dataset(
    dataset: str,
    out_dir: Path,
    *,
    seconds: float = 2.0,
    delta: int = 2,
    max_bank: int = 64,
    max_compile: int = 24,
    override_ids: list[str] | None = None,
) -> dict:
    if dataset not in DATASET_SPECS:
        raise ValueError(f'Unknown dataset: {dataset}')
    spec = DATASET_SPECS[dataset]
    puzzles_path = spec['puzzles']
    baseline_path = spec['baseline']
    ids_path = spec['ids_file']

    ps = puzzles(puzzles_path)
    base = programs(baseline_path)
    selected_ids = json.loads(ids_path.read_text())['selected_ids']

    if dataset == 'scored':
        if len(selected_ids) != 97:
            raise ValueError(f'Expected 97 eligible scored IDs, got {len(selected_ids)}')
        if set(ps) != set(selected_ids) or set(base) != set(selected_ids):
            raise ValueError('Scored dataset must contain strictly the 97 eligible IDs')
        if EXCLUDED_SCORED_IDS & (set(ps) | set(base) | set(selected_ids)):
            raise ValueError('Excluded provenance IDs detected in scored dataset')

    if override_ids is not None:
        missing = [pid for pid in override_ids if pid not in ps or pid not in base]
        if missing:
            raise ValueError(f'Unknown override IDs: {missing}')
        if dataset == 'scored' and (EXCLUDED_SCORED_IDS & set(override_ids)):
            raise ValueError('Excluded provenance ID requested')
        run_ids = list(override_ids)
    else:
        run_ids = list(selected_ids)

    if len(set(run_ids)) != len(run_ids):
        raise ValueError('Duplicate puzzle IDs in run list')

    out_dir.mkdir(parents=True, exist_ok=True)
    bank_path = out_dir / f'{dataset}_arith_bank.jsonl'
    csv_path = out_dir / f'{dataset}_arith_improved.csv'
    summary_path = out_dir / f'{dataset}_arith_summary.json'

    started = process_time()
    output = dict(base)
    wins: dict[str, int] = {}
    totals = Counter()
    per_puzzle: list[dict] = []

    full_baseline_instructions = sum(len(code) for code in base.values())
    subset_baseline_instructions = sum(len(base[pid]) for pid in run_ids)

    with bank_path.open('w') as bank_f:
        for pid in run_ids:
            p, incumbent = ps[pid], base[pid]
            validate(p, incumbent)
            best, bank_entries, diag = evaluate_puzzle(
                p,
                incumbent,
                seconds=seconds,
                delta=delta,
                max_bank=max_bank,
                max_compile=max_compile,
            )
            output[pid] = best
            saved = len(incumbent) - len(best)
            if saved > 0:
                wins[pid] = saved
                totals['improved_puzzles'] += 1
                totals['saved_instructions'] += saved

            for idx, entry in enumerate(bank_entries):
                record = {
                    'puzzle_id': pid,
                    'candidate_id': f'{pid}_arith_{idx:03d}_{entry["tag"]}',
                    'source': 'arith_synth',
                    'dag_nodes': entry['dag_nodes'],
                    'dag_recipes': entry['dag_recipes'],
                }
                bank_f.write(json.dumps(record, separators=(',', ':')) + '\n')

            totals['bank_candidates'] += len(bank_entries)
            for k in (
                'proposals',
                'cyclic',
                'invalid',
                'too_large',
                'duplicate',
                'emitted',
                'strictly_improving_dags',
                'compiled',
                'expired',
                'timeout',
            ):
                totals[k] += int(diag.get(k, 0))
            per_puzzle.append(
                {
                    'puzzle_id': pid,
                    'baseline_len': len(incumbent),
                    'final_len': len(best),
                    'saved': saved,
                    'base_dag_nodes': diag.get('base_dag_nodes'),
                    'bank_emitted': len(bank_entries),
                    'strictly_improving_dags': diag.get('strictly_improving_dags', 0),
                    'cpu_seconds': round(float(diag.get('cpu_seconds', 0.0)), 4),
                    'winning_patch': diag.get('winning_patch'),
                }
            )

    with csv_path.open('w', newline='') as csv_f:
        writer = csv.writer(csv_f)
        writer.writerow(['id', 'program'])
        for pid, code in output.items():
            writer.writerow([pid, json.dumps(code, separators=(',', ':'))])

    valid_count, full_final_instructions = verify(puzzles_path, csv_path)
    expected_saved = sum(wins.values())
    if valid_count != spec['expected_full_ids']:
        raise AssertionError(f'Expected {spec["expected_full_ids"]} valid programs, got {valid_count}')
    if full_final_instructions != full_baseline_instructions - expected_saved:
        raise AssertionError(
            f'Instruction total mismatch: {full_final_instructions} vs {full_baseline_instructions - expected_saved}'
        )

    summary = {
        'dataset': dataset,
        'evaluated_puzzles': len(run_ids),
        'full_portfolio_puzzles': valid_count,
        'subset_baseline_instructions': subset_baseline_instructions,
        'subset_final_instructions': subset_baseline_instructions - expected_saved,
        'full_baseline_instructions': full_baseline_instructions,
        'full_final_instructions': full_final_instructions,
        'saved_instructions': expected_saved,
        'improved_puzzles': len(wins),
        'wins_by_puzzle': wins,
        'totals': dict(totals),
        'parameters': {
            'seconds': seconds,
            'delta': delta,
            'max_bank': max_bank,
            'max_compile': max_compile,
            'override_ids': override_ids,
        },
        'inputs_sha256': {
            str(puzzles_path.relative_to(REPO_ROOT)): sha256_file(puzzles_path),
            str(baseline_path.relative_to(REPO_ROOT)): sha256_file(baseline_path),
            str(ids_path.relative_to(REPO_ROOT)): sha256_file(ids_path),
            str(Path(__file__).relative_to(REPO_ROOT)): sha256_file(Path(__file__)),
            str((THIS_DIR / 'multi_target_synth.py').relative_to(REPO_ROOT)): sha256_file(
                THIS_DIR / 'multi_target_synth.py'
            ),
        },
        'outputs_sha256': {
            bank_path.name: sha256_file(bank_path),
            csv_path.name: sha256_file(csv_path),
        },
        'cpu_seconds': round(process_time() - started, 4),
        'max_rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        'python': platform.python_version(),
        'per_puzzle': per_puzzle,
    }
    summary_path.write_text(json.dumps(summary, indent=2) + '\n')
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', choices=('practice', 'scored'), required=True)
    parser.add_argument('--seconds', type=float, default=2.0)
    parser.add_argument('--delta', type=int, default=2)
    parser.add_argument('--out-dir', type=Path, required=True)
    parser.add_argument('--max-bank', type=int, default=64)
    parser.add_argument('--max-compile', type=int, default=24)
    parser.add_argument('--ids', type=str, default=None, help='Optional comma-separated subset of IDs')
    args = parser.parse_args()

    signal.signal(signal.SIGPROF, _on_timeout)
    override_ids = [s.strip() for s in args.ids.split(',') if s.strip()] if args.ids else None
    summary = run_dataset(
        args.dataset,
        args.out_dir,
        seconds=args.seconds,
        delta=args.delta,
        max_bank=args.max_bank,
        max_compile=args.max_compile,
        override_ids=override_ids,
    )
    print(
        json.dumps(
            {
                'dataset': summary['dataset'],
                'evaluated_puzzles': summary['evaluated_puzzles'],
                'saved_instructions': summary['saved_instructions'],
                'improved_puzzles': summary['improved_puzzles'],
                'bank_candidates': summary['totals']['bank_candidates'],
                'strictly_improving_dags': summary['totals']['strictly_improving_dags'],
                'full_final_instructions': summary['full_final_instructions'],
                'cpu_seconds': summary['cpu_seconds'],
            }
        ),
        flush=True,
    )


if __name__ == '__main__':
    main()
