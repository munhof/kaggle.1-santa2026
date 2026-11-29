"""Phase 2.1 experimental runner: Multi-start penalized DAG-LNS, plateaus, perturbations, and diversity bank."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
import json
from pathlib import Path
import resource
import secrets
import statistics
import subprocess
import sys
import time

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.dag_lns_driver import (
    REPO_ROOT,
    ensure_binary,
    run_multistart_puzzle,
    sha256_file,
)
from scripts.run_dag_lns import (
    SCORED_MAX_SAMPLE,
    _is_scored_dataset,
    load_portfolio,
    load_puzzles,
    select_ids,
)

DEFAULT_PRACTICE_PUZZLES = REPO_ROOT / "practice_puzzles.csv"
DEFAULT_PRACTICE_BASELINE = REPO_ROOT / "reports" / "dag_lns_f6862a7f" / "portfolio.csv"

ARM_PRESETS = {
    "M0": {"penalty_mode": "none", "penalty_lambda": 0.0, "enable_plateau": False, "perturb_delta": 0, "n_restarts": 1},
    "M1": {"penalty_mode": "hubs", "penalty_lambda": 1.0, "enable_plateau": True, "perturb_delta": 0, "n_restarts": 4},
    "M2": {"penalty_mode": "frequent", "penalty_lambda": 1.0, "enable_plateau": True, "perturb_delta": 2, "n_restarts": 4},
    "M3": {"penalty_mode": "random", "penalty_lambda": 1.0, "enable_plateau": True, "perturb_delta": 5, "n_restarts": 4},
}


def _worker_multistart(args: tuple) -> tuple[str, list[list], dict, str | None]:
    pid, p_row, incumbent, kwargs, bin_path = args
    p = Puzzle.from_dict(p_row)
    try:
        best, rep = run_multistart_puzzle(p, incumbent, binary_path=bin_path, **kwargs)
        return pid, best, rep, None
    except Exception as exc:
        return pid, incumbent, {
            "puzzle_id": pid,
            "arm": kwargs.get("arm_name", ""),
            "initial_len": len(incumbent),
            "best_instructions": len(incumbent),
            "saved": 0,
            "error": str(exc),
            "restarts": [],
            "diverse_dags": [],
            "bank": [],
        }, str(exc)


def run_multistart_experiment(args: argparse.Namespace) -> Path:
    puzzles_path = Path(args.puzzles).resolve()
    baseline_path = Path(args.baseline).resolve()
    rows, all_order = load_puzzles(puzzles_path)
    is_scored = _is_scored_dataset(puzzles_path, all_order)

    if is_scored:
        if not args.allow_scored_experiment:
            raise SystemExit("Refusing to run on scored puzzles.csv without --allow-scored-experiment.")
        if not args.baseline_explicit:
            raise SystemExit("Scored experiment requires explicit --baseline.")
        if args.subset == "all" and not args.subset_file:
            raise SystemExit("Scored experiment forbids --subset all.")
        if not args.subset and not args.subset_file:
            raise SystemExit("Scored experiment requires --subset or --subset-file.")

    baseline = load_portfolio(baseline_path)
    if set(baseline.keys()) != set(all_order):
        raise SystemExit("Baseline IDs do not match puzzles IDs.")

    target_ids, _, _ = select_ids(rows, all_order, baseline, args.subset, args.subset_file, args.seed)
    if is_scored and len(target_ids) > SCORED_MAX_SAMPLE:
        raise SystemExit(f"Scored experiment limits sample size to {SCORED_MAX_SAMPLE} IDs (got {len(target_ids)}).")

    puzzles_sha_before = sha256_file(puzzles_path)
    baseline_sha_before = sha256_file(baseline_path)
    bin_meta = ensure_binary(march_native=args.march_native)

    preset = dict(ARM_PRESETS[args.arm])
    if args.penalty_lambda is not None:
        preset["penalty_lambda"] = args.penalty_lambda
    if args.delta is not None:
        preset["perturb_delta"] = args.delta
    if args.restarts is not None:
        preset["n_restarts"] = args.restarts

    worker_kwargs = {
        "arm_name": args.arm,
        "total_seconds": args.seconds,
        "base_seed": args.seed,
        "n_restarts": preset["n_restarts"],
        "penalty_mode": preset["penalty_mode"],
        "penalty_lambda": preset["penalty_lambda"],
        "perturb_delta": preset["perturb_delta"],
        "enable_plateau": preset["enable_plateau"],
        "max_cluster_size": args.max_cluster,
        "beam_width": args.beam_width,
        "max_depth": args.max_depth,
        "max_dict_entries": args.max_dict,
        "max_bank_size": args.max_bank,
        "max_bank_compile": args.max_bank_compile,
    }

    run_id = args.run_id or secrets.token_hex(4)
    out_dir = Path(args.out_dir).resolve() if args.out_dir else (REPO_ROOT / "reports" / f"dag_lns_multistart_{run_id}")
    if out_dir == puzzles_path.parent or out_dir == baseline_path.parent:
        raise SystemExit("Refusing to write outputs into input file directory.")
    if out_dir.exists() and any(out_dir.iterdir()):
        raise SystemExit(f"Output directory already exists and is non-empty: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "run_id": run_id,
        "arm": args.arm,
        "is_scored_experiment": is_scored,
        "puzzles_path": str(puzzles_path),
        "puzzles_sha256": puzzles_sha_before,
        "baseline_path": str(baseline_path),
        "baseline_sha256": baseline_sha_before,
        "subset": args.subset,
        "subset_file": args.subset_file or None,
        "target_ids_count": len(target_ids),
        "target_ids": target_ids,
        "workers": args.workers,
        "worker_kwargs": worker_kwargs,
        "binary": bin_meta,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))

    tasks = [(pid, rows[pid], baseline[pid], worker_kwargs, bin_meta["binary_path"]) for pid in target_ids]

    t_wall0 = time.perf_counter()
    final_progs = dict(baseline)
    reports_by_id: dict[str, dict] = {}
    errors: list[dict] = []

    if args.workers <= 1:
        for task in tasks:
            pid, best, rep, err = _worker_multistart(task)
            final_progs[pid] = best
            reports_by_id[pid] = rep
            if err:
                errors.append({"id": pid, "error": err})
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futs = [pool.submit(_worker_multistart, task) for task in tasks]
            for fut in as_completed(futs):
                pid, best, rep, err = fut.result()
                final_progs[pid] = best
                reports_by_id[pid] = rep
                if err:
                    errors.append({"id": pid, "error": err})

    wall_seconds = time.perf_counter() - t_wall0
    child_rss_kib = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss

    # Strict invariants
    target_set = set(target_ids)
    for pid in all_order:
        if pid not in target_set:
            assert final_progs[pid] == baseline[pid], f"Modified non-sample ID {pid}"
        else:
            assert len(final_progs[pid]) <= len(baseline[pid]), f"Regression on {pid}"

    portfolio_csv = out_dir / "portfolio_experimental.csv"
    with portfolio_csv.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "program"])
        for pid in all_order:
            w.writerow([pid, json.dumps(final_progs[pid], separators=(",", ":"))])

    val_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "validate_submission.py"), str(portfolio_csv), "--puzzles", str(puzzles_path)],
        capture_output=True,
        text=True,
    )
    validation_ok = (val_proc.returncode == 0)
    validation_output = (val_proc.stdout + val_proc.stderr).strip()

    assert sha256_file(puzzles_path) == puzzles_sha_before
    assert sha256_file(baseline_path) == baseline_sha_before

    results_csv = out_dir / "results.csv"
    events_jsonl = out_dir / "events.jsonl"
    diverse_jsonl = out_dir / "diverse_dags.jsonl"
    bank_jsonl = out_dir / "candidate_bank.jsonl"

    subset_initial = 0
    subset_final = 0
    improved_ids = []
    puzzles_with_alts = 0
    puzzles_with_valid_phys_alts = 0
    total_unique_dags = 0
    total_bank_dags = 0
    total_valid_phys_bank = 0
    total_new_hubs = 0
    total_excl_prods = 0
    total_cpp_cpu = 0.0
    total_compile_wall = 0.0
    total_clusters = 0
    total_states = 0
    total_plateau = 0
    total_uphill = 0
    total_tabu = 0
    all_bank_dists: list[float] = []

    with results_csv.open("w", newline="") as rf, \
         events_jsonl.open("w") as ef, \
         diverse_jsonl.open("w") as df, \
         bank_jsonl.open("w") as bf:
        rw = csv.writer(rf)
        rw.writerow([
            "puzzle_id", "arm", "restart_id", "seed", "lambda", "delta",
            "clusters_evaluated", "states_visited", "plateau_moves", "uphill_moves",
            "tabu_rejections", "candidate_dags", "valid_dags", "compiled_candidates",
            "physical_improvements", "best_instructions", "bank_size",
            "mean_diversity", "max_diversity", "cpu_seconds", "saved",
        ])

        for pid in target_ids:
            rep = reports_by_id[pid]
            init_l = rep["initial_len"]
            fin_l = rep["best_instructions"]
            saved = rep["saved"]
            subset_initial += init_l
            subset_final += fin_l
            if saved > 0:
                improved_ids.append({
                    "id": pid,
                    "initial_len": init_l,
                    "final_len": fin_l,
                    "saved": saved,
                    "winner": rep.get("scheduler_winner"),
                })

            bsize = int(rep.get("bank_size", 0))
            vphys = int(rep.get("valid_physical_in_bank", 0))
            if bsize > 0:
                puzzles_with_alts += 1
            if vphys > 0:
                puzzles_with_valid_phys_alts += 1
            total_unique_dags += int(rep.get("valid_dags", 0))
            total_bank_dags += bsize
            total_valid_phys_bank += vphys
            total_new_hubs += int(rep.get("total_new_hubs_in_bank", 0))
            total_excl_prods += int(rep.get("total_exclusive_producers_in_bank", 0))
            total_cpp_cpu += float(rep.get("cpp_cpu_s", 0.0))
            total_compile_wall += float(rep.get("compile_wall_s", 0.0))
            total_clusters += int(rep.get("clusters_evaluated", 0))
            total_states += int(rep.get("states_visited", 0))
            total_plateau += int(rep.get("plateau_moves", 0))
            total_uphill += int(rep.get("uphill_moves", 0))
            total_tabu += int(rep.get("tabu_rejections", 0))

            # Write summary row (restart_id = -1) plus per-restart rows in events.jsonl
            rw.writerow([
                pid, args.arm, "all", args.seed,
                preset["penalty_lambda"], preset["perturb_delta"],
                rep.get("clusters_evaluated", 0),
                rep.get("states_visited", 0),
                rep.get("plateau_moves", 0),
                rep.get("uphill_moves", 0),
                rep.get("tabu_rejections", 0),
                rep.get("candidate_dags", 0),
                rep.get("valid_dags", 0),
                rep.get("compiled_candidates", 0),
                rep.get("physical_improvements", 0),
                fin_l, bsize,
                rep.get("mean_diversity", 0.0),
                rep.get("max_diversity", 0.0),
                rep.get("cpp_cpu_s", 0.0),
                saved,
            ])

            ef.write(json.dumps({
                "puzzle_id": pid,
                "arm": args.arm,
                "initial_len": init_l,
                "best_instructions": fin_l,
                "saved": saved,
                "bank_size": bsize,
                "valid_physical_in_bank": vphys,
                "mean_diversity": rep.get("mean_diversity", 0.0),
                "max_diversity": rep.get("max_diversity", 0.0),
                "restarts": rep.get("restarts", []),
                "error": rep.get("error"),
            }) + "\n")

            for drec in rep.get("diverse_dags", []):
                df.write(json.dumps(drec) + "\n")
            for brec in rep.get("bank", []):
                all_bank_dists.append(float(brec["distance_to_incumbent"]))
                bf.write(json.dumps(brec) + "\n")

    full_baseline_total = sum(len(baseline[pid]) for pid in all_order)
    full_final_total = sum(len(final_progs[pid]) for pid in all_order)
    subset_saved = subset_initial - subset_final
    allocated_cpu_s = len(target_ids) * args.seconds

    summary = {
        "run_id": run_id,
        "arm": args.arm,
        "is_scored_experiment": is_scored,
        "puzzles_count": len(target_ids),
        "workers": args.workers,
        "n_restarts": preset["n_restarts"],
        "penalty_mode": preset["penalty_mode"],
        "penalty_lambda": preset["penalty_lambda"],
        "perturb_delta": preset["perturb_delta"],
        "enable_plateau": preset["enable_plateau"],
        "subset_initial_len": subset_initial,
        "subset_final_len": subset_final,
        "subset_saved": subset_saved,
        "full_baseline_total": full_baseline_total,
        "full_final_total": full_final_total,
        "improved_puzzles_count": len(improved_ids),
        "improved_puzzles": improved_ids,
        "puzzles_with_alternatives": puzzles_with_alts,
        "puzzles_with_valid_physical_alternatives": puzzles_with_valid_phys_alts,
        "unique_diverse_dags": total_unique_dags,
        "bank_dags_total": total_bank_dags,
        "bank_valid_physical_total": total_valid_phys_bank,
        "mean_distance_to_incumbent": round(statistics.mean(all_bank_dists), 4) if all_bank_dists else 0.0,
        "median_distance_to_incumbent": round(statistics.median(all_bank_dists), 4) if all_bank_dists else 0.0,
        "max_distance_to_incumbent": round(max(all_bank_dists), 4) if all_bank_dists else 0.0,
        "total_new_hubs_in_bank": total_new_hubs,
        "total_exclusive_producers_in_bank": total_excl_prods,
        "clusters_evaluated": total_clusters,
        "states_visited": total_states,
        "plateau_moves": total_plateau,
        "uphill_moves": total_uphill,
        "tabu_rejections": total_tabu,
        "allocated_cpu_s": round(allocated_cpu_s, 2),
        "consumed_cpp_cpu_s": round(total_cpp_cpu, 3),
        "consumed_compile_wall_s": round(total_compile_wall, 3),
        "wall_seconds": round(wall_seconds, 3),
        "cpu_per_diverse_dag": round(total_cpp_cpu / total_bank_dags, 3) if total_bank_dags > 0 else None,
        "cpu_per_saved_instruction": round(total_cpp_cpu / subset_saved, 3) if subset_saved > 0 else None,
        "max_rss_children_kib": child_rss_kib,
        "errors_count": len(errors),
        "validation_ok": validation_ok,
        "validation_output": validation_output,
        "portfolio_sha256": sha256_file(portfolio_csv),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))

    report_lines = [
        f"# Reporte Multi-Start DAG-LNS ({run_id} · {args.arm})",
        "",
        f"- **Dataset:** `{puzzles_path.name}` ({len(target_ids)} puzzles) | **Arm:** `{args.arm}` (`mode={preset['penalty_mode']}`, `lambda={preset['penalty_lambda']}`, `delta={preset['perturb_delta']}`, `plateau={preset['enable_plateau']}`, `restarts={preset['n_restarts']}`)",
        f"- **Cartera:** {full_baseline_total} → **{full_final_total}** (**ahorro físico: {subset_saved}** en **{len(improved_ids)}/{len(target_ids)}** puzzles)",
        f"- **Diversidad (banco):** `{puzzles_with_alts}/{len(target_ids)}` puzzles con alternativas (`{puzzles_with_valid_phys_alts}` físicamente válidas) | `{total_bank_dags}` DAGs en banco (`{total_valid_phys_bank}` físicos válidos) | `{total_unique_dags}` únicos",
        f"- **Distancias al incumbente:** media=`{summary['mean_distance_to_incumbent']}`, mediana=`{summary['median_distance_to_incumbent']}`, máx=`{summary['max_distance_to_incumbent']}`",
        f"- **Productores / hubs nuevos en banco:** `{total_excl_prods}` productores exclusivos, `{total_new_hubs}` hubs nuevos",
        f"- **Movimientos exploratorios:** estados=`{total_states}`, mesetas=`{total_plateau}`, uphill=`{total_uphill}`, tabu=`{total_tabu}`",
        f"- **Cómputo:** asignada=`{allocated_cpu_s:.1f}s` | C++=`{total_cpp_cpu:.2f}s` | compilación=`{total_compile_wall:.2f}s` | pared=`{wall_seconds:.2f}s` | RSS hijos=`{child_rss_kib}` KiB",
        f"- **Validación independiente:** `{'OK' if validation_ok else 'FAIL'}` ({validation_output})",
        "",
    ]
    (out_dir / "report.md").write_text("\n".join(report_lines) + "\n")

    print(json.dumps({
        "out_dir": str(out_dir),
        "arm": args.arm,
        "saved": subset_saved,
        "improved": len(improved_ids),
        "puzzles_with_alts": puzzles_with_alts,
        "puzzles_with_phys_alts": puzzles_with_valid_phys_alts,
        "bank_dags": total_bank_dags,
        "bank_phys": total_valid_phys_bank,
        "mean_dist": summary["mean_distance_to_incumbent"],
        "new_hubs": total_new_hubs,
        "excl_prods": total_excl_prods,
        "plateau": total_plateau,
        "uphill": total_uphill,
        "cpp_cpu_s": summary["consumed_cpp_cpu_s"],
        "wall_s": summary["wall_seconds"],
        "validation_ok": validation_ok,
    }))
    return out_dir


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Phase 2.1 Multi-Start Penalized DAG-LNS runner.")
    ap.add_argument("--puzzles", default=str(DEFAULT_PRACTICE_PUZZLES))
    ap.add_argument("--baseline", default=None)
    ap.add_argument("--subset", default="calibration20")
    ap.add_argument("--subset-file", default="")
    ap.add_argument("--arm", choices=sorted(ARM_PRESETS.keys()), default="M1")
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--lambda", dest="penalty_lambda", type=float, default=None)
    ap.add_argument("--delta", type=int, default=None)
    ap.add_argument("--restarts", type=int, default=None)
    ap.add_argument("--max-cluster", type=int, default=4)
    ap.add_argument("--beam-width", type=int, default=16)
    ap.add_argument("--max-depth", type=int, default=10)
    ap.add_argument("--max-dict", type=int, default=120000)
    ap.add_argument("--max-bank", type=int, default=30)
    ap.add_argument("--max-bank-compile", type=int, default=10)
    ap.add_argument("--march-native", action="store_true")
    ap.add_argument("--run-id", default="")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--allow-scored-experiment", action="store_true")
    ns = ap.parse_args(argv)
    ns.baseline_explicit = ns.baseline is not None
    if ns.baseline is None:
        ns.baseline = str(DEFAULT_PRACTICE_BASELINE)
    return ns


if __name__ == "__main__":
    run_multistart_experiment(parse_args())
