"""Parallel experimental runner for the C++ Cluster DAG-LNS engine."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import random
import resource
import secrets
import subprocess
import sys
import time

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.dag_lns_driver import (
    DagLnsConfig,
    REPO_ROOT,
    ensure_binary,
    optimize_puzzle,
    sha256_file,
)
from elf_calculator.optimizers.elf_partial import ordered, recipes
from scripts.recipe_transfer_pilot import select as select_calibration20

DEFAULT_PUZZLES = REPO_ROOT / "practice_puzzles.csv"
DEFAULT_BASELINE = REPO_ROOT / "reports" / "practice_multi_schedule_5l2e52fb" / "portfolio_combined.csv"
SCORED_MAX_SAMPLE = 100

STRATA_ORDER = ("G1", "G2", "G3", "G4", "G5")


def assign_stratum(max_target: int) -> str:
    """Gapless, non-overlapping magnitude strata."""
    if max_target < 10**8:
        return "G1"
    if max_target < 10**12:
        return "G2"
    if max_target < 10**15:
        return "G3"
    if max_target < 10**17:
        return "G4"
    return "G5"


def compute_puzzle_features(rows: dict[str, dict], baseline: dict[str, list[list]]) -> dict[str, dict]:
    """Compute structural stratification features for each puzzle in the baseline."""
    feats: dict[str, dict] = {}
    for pid, row in rows.items():
        p = Puzzle.from_dict(row)
        prog = baseline[pid]
        seeds = set(p.starting_values)
        targets = set(p.targets)
        pending = targets - seeds
        recs = recipes(p, prog)
        order = ordered(seeds, p.targets, recs)
        if order is None:
            order = []
        uses: Counter[int] = Counter()
        for v in order:
            _, a, b = recs[v]
            uses[a] += 1
            uses[b] += 1
        aux_nodes = [v for v in order if v not in targets]
        priv_aux = sum(1 for v in aux_nodes if uses[v] == 1)
        hub_reuse = sum(1 for v in aux_nodes if uses[v] >= 2)
        aux_cnt = len(aux_nodes)
        t_cnt = len(pending)
        max_t = max(p.targets)
        feats[pid] = {
            "id": pid,
            "stratum": assign_stratum(max_t),
            "max_target": max_t,
            "target_count": t_cnt,
            "physical_len": len(prog),
            "dag_nodes": len(order),
            "aux_count": aux_cnt,
            "aux_per_target": round(aux_cnt / max(1, t_cnt), 4),
            "private_aux": priv_aux,
            "private_aux_pct": round(100.0 * priv_aux / max(1, aux_cnt), 2),
            "hub_reuse": hub_reuse,
        }
    return feats


def select_scored_stratified_sample(
    rows: dict[str, dict],
    baseline: dict[str, list[list]],
    sample_size: int = 100,
    seed: int = 42,
) -> tuple[list[str], dict[str, dict], dict]:
    """Deterministic stratified sample proportional to magnitude strata with High/Mid/Low difficulty bands."""
    feats = compute_puzzle_features(rows, baseline)
    by_stratum: dict[str, list[dict]] = {g: [] for g in STRATA_ORDER}
    for f in feats.values():
        by_stratum[f["stratum"]].append(f)

    total = len(feats)
    # Proportional quotas via largest-remainder method
    raw_quotas = {g: sample_size * len(by_stratum[g]) / total for g in STRATA_ORDER}
    quotas = {g: int(raw_quotas[g]) for g in STRATA_ORDER}
    rem = sample_size - sum(quotas.values())
    remainders = sorted(STRATA_ORDER, key=lambda g: (-(raw_quotas[g] - quotas[g]), g))
    for g in remainders[:rem]:
        quotas[g] += 1

    rng = random.Random(seed)
    selected: list[str] = []
    meta_by_stratum: dict[str, dict] = {}

    for g in STRATA_ORDER:
        items = by_stratum[g]
        # Deterministic sort by (aux_per_target, private_aux, physical_len) descending + seeded tie-breaker
        items.sort(
            key=lambda x: (
                -x["aux_per_target"],
                -x["private_aux"],
                -x["physical_len"],
                hashlib.sha256(f"s1-{seed}/{x['id']}".encode()).hexdigest(),
            )
        )
        k = quotas[g]
        n = len(items)
        if k >= n:
            picked = list(items)
            band_counts = {"high": len(picked), "mid": 0, "low": 0}
        else:
            # Partition sorted stratum into High / Mid / Low difficulty thirds
            t1 = n // 3
            t2 = (2 * n) // 3
            bands = [items[:t1], items[t1:t2], items[t2:]]
            band_names = ("high", "mid", "low")
            # Distribute quota k across the 3 bands (high, mid, low)
            b_quotas = [k // 3, k // 3, k // 3]
            for idx in range(k % 3):
                b_quotas[idx] += 1
            picked = []
            band_counts = {}
            for bname, band, bq in zip(band_names, bands, b_quotas):
                bq = min(bq, len(band))
                chosen = rng.sample(band, bq)
                chosen.sort(key=lambda x: x["id"])
                for item in chosen:
                    item["difficulty_band"] = bname
                picked.extend(chosen)
                band_counts[bname] = len(chosen)

        for item in picked:
            selected.append(item["id"])
        meta_by_stratum[g] = {
            "population": n,
            "quota": k,
            "selected": len(picked),
            "bands": band_counts,
        }

    selected.sort()
    assert len(selected) == sample_size and len(set(selected)) == sample_size
    return selected, feats, {"sample_size": sample_size, "seed": seed, "strata": meta_by_stratum}


def _worker_task(args: tuple) -> tuple[str, list[list], dict, str | None]:
    pid, p_row, incumbent, cfg_dict, bin_path = args
    p = Puzzle.from_dict(p_row)
    cfg = DagLnsConfig(**cfg_dict)
    try:
        best, rep = optimize_puzzle(p, incumbent, cfg, binary_path=bin_path)
        return pid, best, rep, None
    except Exception as exc:
        return pid, incumbent, {
            "id": pid,
            "initial_len": len(incumbent),
            "final_len": len(incumbent),
            "saved": 0,
            "error": str(exc),
        }, str(exc)


def load_puzzles(path: Path) -> tuple[dict[str, dict], list[str]]:
    rows = {}
    order = []
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            pid = row["id"]
            if pid in rows:
                raise ValueError(f"Duplicate puzzle ID in {path}: {pid}")
            rows[pid] = row
            order.append(pid)
    return rows, order


def load_portfolio(path: Path) -> dict[str, list[list]]:
    progs = {}
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            pid = row["id"]
            if pid in progs:
                raise ValueError(f"Duplicate portfolio ID in {path}: {pid}")
            progs[pid] = json.loads(row["program"])
    return progs


def _is_scored_dataset(puzzles_path: Path, order: list[str]) -> bool:
    return puzzles_path.name == "puzzles.csv" or any(pid.startswith("scored_") for pid in order[:5])


def select_ids(
    rows: dict[str, dict],
    order: list[str],
    baseline: dict[str, list[list]],
    subset: str,
    subset_file: str,
    seed: int,
) -> tuple[list[str], dict[str, dict], dict | None]:
    if subset_file:
        data = json.loads(Path(subset_file).read_text())
        ids = data["selected_ids"] if isinstance(data, dict) else list(data)
        missing = [pid for pid in ids if pid not in rows]
        if missing:
            raise ValueError(f"Unknown puzzle IDs in subset file: {missing[:5]}")
        feats = compute_puzzle_features(rows, baseline)
        return list(ids), feats, (data if isinstance(data, dict) else {"selected_ids": list(ids)})

    if subset == "all":
        return list(order), {}, None
    if subset == "calibration20":
        families = {pid: r["family"] for pid, r in rows.items()}
        return select_calibration20(families), {}, None
    if subset == "stratified100":
        ids, feats, meta = select_scored_stratified_sample(rows, baseline, sample_size=100, seed=seed)
        return ids, feats, meta

    requested = [s.strip() for s in subset.split(",") if s.strip()]
    missing = [pid for pid in requested if pid not in rows]
    if missing:
        raise ValueError(f"Unknown puzzle IDs: {missing}")
    feats = compute_puzzle_features(rows, baseline)
    return requested, feats, None


def run_experiment(args: argparse.Namespace) -> Path:
    puzzles_path = Path(args.puzzles).resolve()
    baseline_path = Path(args.baseline).resolve()

    rows, all_order = load_puzzles(puzzles_path)
    is_scored = _is_scored_dataset(puzzles_path, all_order)

    # Strict scored-puzzle safety checks (Experiment S1, Section 5)
    if is_scored:
        if not args.allow_scored_experiment:
            raise SystemExit(
                "Refusing to run on scored puzzles.csv without explicit --allow-scored-experiment."
            )
        if not args.baseline_explicit:
            raise SystemExit(
                "Scored experiment requires an explicit --baseline path."
            )
        if args.subset == "all" and not args.subset_file:
            raise SystemExit(
                "Scored experiment forbids --subset all; specify an explicit subset of <= 100 IDs."
            )
        if not args.subset and not args.subset_file:
            raise SystemExit(
                "Scored experiment requires an explicit --subset or --subset-file."
            )

    baseline = load_portfolio(baseline_path)
    if set(baseline.keys()) != set(all_order):
        raise SystemExit(
            f"Baseline IDs ({len(baseline)}) do not match puzzles IDs ({len(all_order)})."
        )

    target_ids, feats, selection_meta = select_ids(
        rows, all_order, baseline, args.subset, args.subset_file, args.seed
    )

    if is_scored and len(target_ids) > SCORED_MAX_SAMPLE:
        raise SystemExit(
            f"Scored experiment limits sample size to {SCORED_MAX_SAMPLE} IDs (got {len(target_ids)})."
        )

    puzzles_sha_before = sha256_file(puzzles_path)
    baseline_sha_before = sha256_file(baseline_path)

    bin_meta = ensure_binary(march_native=args.march_native)
    cfg = DagLnsConfig(
        seconds=args.seconds,
        seed=args.seed,
        max_cluster_size=args.max_cluster,
        beam_width=args.beam_width,
        max_depth=args.max_depth,
        max_dict_entries=args.max_dict,
        lambda_targets=args.lambda_targets,
        lambda_private=args.lambda_private,
        enable_d1=not args.no_d1,
        enable_d2=not args.no_d2,
        enable_d3=not args.no_d3,
        enable_hubs=not args.no_hubs,
        enable_division=not args.no_division,
        enable_plateau=args.plateau,
        march_native=args.march_native,
    )

    run_id = args.run_id or secrets.token_hex(4)
    prefix = "dag_lns_scored_pilot" if is_scored else "dag_lns"
    out_dir = Path(args.out_dir).resolve() if args.out_dir else (REPO_ROOT / "reports" / f"{prefix}_{run_id}")
    if out_dir == puzzles_path.parent or out_dir == baseline_path.parent:
        raise SystemExit("Refusing to write outputs into input file directory.")
    if out_dir.exists() and any(out_dir.iterdir()):
        raise SystemExit(f"Output directory already exists and is non-empty: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)

    # Freeze selected_ids.json BEFORE running optimizer
    selected_payload = {
        "sample_size": len(target_ids),
        "seed": args.seed,
        "selection_meta": selection_meta,
        "selected_ids": target_ids,
        "features": {pid: feats[pid] for pid in target_ids if pid in feats},
    }
    (out_dir / "selected_ids.json").write_text(json.dumps(selected_payload, indent=2))

    manifest = {
        "run_id": run_id,
        "arm_name": args.arm_name,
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
        "config": asdict(cfg),
        "binary": bin_meta,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))

    tasks = [
        (pid, rows[pid], baseline[pid], asdict(cfg), bin_meta["binary_path"])
        for pid in target_ids
    ]

    t_wall0 = time.perf_counter()
    final_progs = dict(baseline)
    reports_by_id: dict[str, dict] = {}
    errors: list[dict] = []

    if args.workers <= 1:
        for task in tasks:
            pid, best, rep, err = _worker_task(task)
            final_progs[pid] = best
            reports_by_id[pid] = rep
            if err:
                errors.append({"id": pid, "error": err})
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futs = [pool.submit(_worker_task, task) for task in tasks]
            for fut in as_completed(futs):
                pid, best, rep, err = fut.result()
                final_progs[pid] = best
                reports_by_id[pid] = rep
                if err:
                    errors.append({"id": pid, "error": err})

    wall_seconds = time.perf_counter() - t_wall0
    max_rss_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    child_rss_kib = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss

    # Strict invariants: no regressions, no changes outside target_ids
    target_set = set(target_ids)
    for pid in all_order:
        if pid not in target_set:
            assert final_progs[pid] == baseline[pid], f"Modified non-sample ID {pid}"
        else:
            assert len(final_progs[pid]) <= len(baseline[pid]), f"Regression on {pid}"

    # Export full portfolio CSV
    portfolio_name = "portfolio_experimental.csv" if is_scored else "portfolio.csv"
    portfolio_csv = out_dir / portfolio_name
    with portfolio_csv.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "program"])
        for pid in all_order:
            w.writerow([pid, json.dumps(final_progs[pid], separators=(",", ":"))])

    # Independent verification via validate_submission.py
    val_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "validate_submission.py"), str(portfolio_csv), "--puzzles", str(puzzles_path)],
        capture_output=True,
        text=True,
    )
    validation_ok = (val_proc.returncode == 0)
    validation_output = (val_proc.stdout + val_proc.stderr).strip()
    (out_dir / "validation.log").write_text(
        f"command: validate_submission.py {portfolio_csv} --puzzles {puzzles_path}\n"
        f"returncode: {val_proc.returncode}\n"
        f"output: {validation_output}\n"
    )

    # Verify input files were not mutated
    assert sha256_file(puzzles_path) == puzzles_sha_before, "Input puzzles.csv modified!"
    assert sha256_file(baseline_path) == baseline_sha_before, "Input baseline modified!"

    # Write results.csv, candidates.jsonl, events.jsonl
    results_csv = out_dir / "results.csv"
    candidates_jsonl = out_dir / "candidates.jsonl"
    events_jsonl = out_dir / "events.jsonl"

    subset_initial = 0
    subset_final = 0
    improved_ids = []
    tot_cpp_cpu = 0.0
    tot_compile_wall = 0.0
    tot_clusters = 0
    tot_d1 = tot_d2 = tot_d3 = 0
    tot_cand_gen = 0
    tot_cand_recv = 0
    tot_cand_comp = 0
    tot_struct_imp = 0
    tot_phys_imp = 0
    tot_div_cand = 0
    tot_div_imp = 0
    tot_hub_cand = 0
    tot_hub_imp = 0
    tot_pruned_safe = 0
    tot_pruned_budget = 0
    tot_valid_no_imp = 0
    tot_phys_no_imp = 0
    tot_invalid = 0
    sched_wins: dict[str, int] = {}
    destroy_win_counts: Counter[str] = Counter()
    stratum_stats: dict[str, dict] = {}

    with results_csv.open("w", newline="") as rf, \
         candidates_jsonl.open("w") as cf, \
         events_jsonl.open("w") as ef:
        rw = csv.writer(rf)
        rw.writerow([
            "puzzle_id", "stratum", "max_target", "target_count",
            "initial_instructions", "final_instructions", "saved",
            "aux_per_target", "private_auxiliaries",
            "clusters_evaluated", "destroy_d1", "destroy_d2", "destroy_d3",
            "dag_candidates", "structural_improvements", "physical_improvements",
            "scheduler_winner", "division_improvements", "hub_improvements",
            "cpp_cpu_s", "compilation_cpu_s", "validation_status",
            "id", "initial_len", "final_len", "error",
        ])
        for pid in target_ids:
            rep = reports_by_id[pid]
            cs = rep.get("cpp_summary") or {}
            finfo = feats.get(pid, {})
            init_l = rep["initial_len"]
            fin_l = rep["final_len"]
            saved = rep["saved"]
            subset_initial += init_l
            subset_final += fin_l
            wname = rep.get("scheduler_winner", "original")
            sched_wins[wname] = sched_wins.get(wname, 0) + 1

            st_name = finfo.get("stratum", "")
            if st_name:
                st_rec = stratum_stats.setdefault(st_name, {
                    "count": 0, "improved": 0, "initial_len": 0, "final_len": 0, "saved": 0, "cpp_cpu_s": 0.0
                })
                st_rec["count"] += 1
                st_rec["initial_len"] += init_l
                st_rec["final_len"] += fin_l
                st_rec["saved"] += saved
                if saved > 0:
                    st_rec["improved"] += 1

            if saved > 0:
                improved_ids.append({
                    "id": pid,
                    "stratum": st_name,
                    "initial_len": init_l,
                    "final_len": fin_l,
                    "saved": saved,
                    "winner": wname,
                    "aux_per_target": finfo.get("aux_per_target"),
                    "private_aux": finfo.get("private_aux"),
                })

            cpp_cpu = float(cs.get("cpu_seconds", rep.get("cpp_wall_s", 0.0)))
            comp_w = float(rep.get("compile_wall_s", 0.0))
            if st_name:
                stratum_stats[st_name]["cpp_cpu_s"] = round(stratum_stats[st_name]["cpp_cpu_s"] + cpp_cpu, 4)

            tot_cpp_cpu += cpp_cpu
            tot_compile_wall += comp_w
            tot_clusters += int(cs.get("clusters_evaluated", 0))
            tot_d1 += int(cs.get("d1_tries", 0))
            tot_d2 += int(cs.get("d2_tries", 0))
            tot_d3 += int(cs.get("d3_tries", 0))
            tot_cand_gen += int(cs.get("candidates_generated", 0))
            tot_cand_recv += int(rep.get("candidates_received", 0))
            tot_cand_comp += int(rep.get("candidates_compiled", 0))
            tot_struct_imp += int(cs.get("structural_improvements", 0))
            tot_phys_imp += int(rep.get("physical_improvements", 0))
            tot_div_cand += int(cs.get("division_candidates", 0))
            tot_div_imp += int(cs.get("division_improvements", 0))
            tot_hub_cand += int(cs.get("hub_candidates", 0))
            tot_hub_imp += int(cs.get("hub_improvements", 0))
            tot_pruned_safe += int(cs.get("pruned_safe_bound", 0))
            tot_pruned_budget += int(cs.get("pruned_budget", 0))
            tot_valid_no_imp += int(cs.get("valid_no_improvement", 0))
            tot_phys_no_imp += int(rep.get("candidates_physical_no_improve", 0))
            tot_invalid += int(cs.get("invalid_arithmetic", 0)) + int(cs.get("invalid_cycle_or_missing", 0))

            val_status = "ERROR" if rep.get("error") else "OK"
            rw.writerow([
                pid, st_name, finfo.get("max_target", ""), finfo.get("target_count", ""),
                init_l, fin_l, saved,
                finfo.get("aux_per_target", ""), finfo.get("private_aux", ""),
                cs.get("clusters_evaluated", 0),
                cs.get("d1_tries", 0), cs.get("d2_tries", 0), cs.get("d3_tries", 0),
                rep.get("candidates_received", 0),
                cs.get("structural_improvements", 0),
                rep.get("physical_improvements", 0),
                wname,
                cs.get("division_improvements", 0),
                cs.get("hub_improvements", 0),
                round(cpp_cpu, 4),
                round(comp_w, 4),
                val_status,
                pid, init_l, fin_l, rep.get("error", ""),
            ])

            ef.write(json.dumps({
                "id": pid,
                "stratum": st_name,
                "initial_len": init_l,
                "final_len": fin_l,
                "saved": saved,
                "scheduler_winner": wname,
                "cpp_summary": cs,
                "error": rep.get("error"),
            }) + "\n")

            for cand in rep.get("candidates", []):
                if cand.get("accepted_physical"):
                    destroy_win_counts[cand.get("destroy", "unknown")] += 1
                cf.write(json.dumps({"id": pid, **cand}) + "\n")

    full_baseline_total = sum(len(baseline[pid]) for pid in all_order)
    full_final_total = sum(len(final_progs[pid]) for pid in all_order)
    allocated_cpu_s = len(target_ids) * args.seconds
    subset_saved = subset_initial - subset_final

    summary = {
        "run_id": run_id,
        "arm_name": args.arm_name,
        "is_scored_experiment": is_scored,
        "subset": args.subset,
        "puzzles_count": len(target_ids),
        "workers": args.workers,
        "subset_initial_len": subset_initial,
        "subset_final_len": subset_final,
        "subset_saved": subset_saved,
        "subset_saved_pct": round(100.0 * subset_saved / max(1, subset_initial), 4),
        "full_baseline_total": full_baseline_total,
        "full_final_total": full_final_total,
        "full_saved": full_baseline_total - full_final_total,
        "improved_puzzles_count": len(improved_ids),
        "improvement_rate_pct": round(100.0 * len(improved_ids) / max(1, len(target_ids)), 2),
        "mean_saved_per_puzzle": round(subset_saved / max(1, len(target_ids)), 4),
        "mean_saved_among_improved": round(subset_saved / max(1, len(improved_ids)), 4) if improved_ids else 0.0,
        "cpp_cpu_per_saved": round(tot_cpp_cpu / subset_saved, 3) if subset_saved > 0 else None,
        "improved_puzzles": improved_ids,
        "stratum_stats": stratum_stats,
        "allocated_cpu_s": round(allocated_cpu_s, 3),
        "consumed_cpp_cpu_s": round(tot_cpp_cpu, 3),
        "consumed_compile_wall_s": round(tot_compile_wall, 3),
        "wall_seconds": round(wall_seconds, 3),
        "puzzles_per_sec": round(len(target_ids) / wall_seconds, 3) if wall_seconds > 0 else 0.0,
        "candidates_per_sec": round(tot_cand_gen / wall_seconds, 2) if wall_seconds > 0 else 0.0,
        "max_rss_self_kib": max_rss_kib,
        "max_rss_children_kib": child_rss_kib,
        "clusters_evaluated": tot_clusters,
        "destroy_counts": {"D1": tot_d1, "D2": tot_d2, "D3": tot_d3},
        "destroy_physical_wins": dict(destroy_win_counts),
        "candidates_generated": tot_cand_gen,
        "candidates_received": tot_cand_recv,
        "candidates_compiled": tot_cand_comp,
        "structural_improvements": tot_struct_imp,
        "physical_improvements": tot_phys_imp,
        "division_candidates": tot_div_cand,
        "division_improvements": tot_div_imp,
        "hub_candidates": tot_hub_cand,
        "hub_improvements": tot_hub_imp,
        "pruned_safe_bound": tot_pruned_safe,
        "pruned_budget": tot_pruned_budget,
        "valid_no_improvement": tot_valid_no_imp,
        "candidates_physical_no_improve": tot_phys_no_imp,
        "invalid_candidates": tot_invalid,
        "scheduler_wins": sched_wins,
        "errors_count": len(errors),
        "validation_ok": validation_ok,
        "validation_output": validation_output,
        "portfolio_path": str(portfolio_csv),
        "portfolio_sha256": sha256_file(portfolio_csv),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))

    report_lines = [
        f"# Reporte DAG-LNS ({run_id}{f' · {args.arm_name}' if args.arm_name else ''})",
        "",
        f"- **Dataset:** `{puzzles_path.name}` ({'SCORED PILOT' if is_scored else 'PRACTICE'}) | **Subset:** `{args.subset}` ({len(target_ids)} puzzles)",
        f"- **Configuración:** `seconds={args.seconds}`, `workers={args.workers}`, `seed={args.seed}`, `max_cluster={args.max_cluster}`, `beam={args.beam_width}`, `depth={args.max_depth}`",
        f"- **Cartera completa:** {full_baseline_total} → **{full_final_total}** (**ahorro neto: {full_baseline_total - full_final_total}** en **{len(improved_ids)}/{len(target_ids)}** puzzles, {summary['improvement_rate_pct']}%)",
        f"- **Muestra:** {subset_initial} → {subset_final} (−{subset_saved}, {summary['subset_saved_pct']}%)",
        f"- **CPU asignada:** {allocated_cpu_s:.1f}s | **CPU C++ consumida:** {tot_cpp_cpu:.2f}s | **Compilación S0/S1/S3:** {tot_compile_wall:.2f}s | **Pared:** {wall_seconds:.2f}s",
        f"- **Throughput:** {summary['puzzles_per_sec']} puzzles/s | **RSS máx (hijos):** {child_rss_kib} KiB",
        f"- **Clusters evaluados:** {tot_clusters} (D1={tot_d1}, D2={tot_d2}, D3={tot_d3}) | **Wins físicos por Destroy:** {dict(destroy_win_counts)}",
        f"- **Candidatos:** generados={tot_cand_gen}, recibidos={tot_cand_recv}, compilados={tot_cand_comp}, mejoras DAG={tot_struct_imp}, mejoras físicas={tot_phys_imp}",
        f"- **Divisiones backward:** candidatos={tot_div_cand}, mejoras DAG={tot_div_imp} | **Hubs:** candidatos={tot_hub_cand}, mejoras DAG={tot_hub_imp}",
        f"- **Schedulers ganadores:** {sched_wins}",
        f"- **Validación independiente:** `{'OK' if validation_ok else 'FAIL'}` ({validation_output})",
        "",
    ]
    if stratum_stats:
        report_lines.append("## Resultados por estrato de magnitud")
        report_lines.append("| Estrato | Puzzles | Mejorados | Inicial | Final | Ahorro | CPU C++ (s) |")
        report_lines.append("|---|---:|---:|---:|---:|---:|---:|")
        for g in STRATA_ORDER:
            if g in stratum_stats:
                s = stratum_stats[g]
                report_lines.append(
                    f"| {g} | {s['count']} | {s['improved']} | {s['initial_len']} | {s['final_len']} | {s['saved']} | {s['cpp_cpu_s']:.2f} |"
                )
        report_lines.append("")
    if improved_ids:
        report_lines.append("## Puzzles mejorados")
        report_lines.append("| ID | Estrato | Inicial | Final | Ahorro | Scheduler |")
        report_lines.append("|---|---|---:|---:|---:|---|")
        for row in sorted(improved_ids, key=lambda r: (-r["saved"], r["id"])):
            report_lines.append(
                f"| {row['id']} | {row['stratum']} | {row['initial_len']} | {row['final_len']} | {row['saved']} | {row['winner']} |"
            )
    (out_dir / "report.md").write_text("\n".join(report_lines) + "\n")

    print(json.dumps({
        "out_dir": str(out_dir),
        "arm": args.arm_name,
        "subset_saved": subset_saved,
        "full_final_total": full_final_total,
        "improved": len(improved_ids),
        "struct_imp": tot_struct_imp,
        "phys_imp": tot_phys_imp,
        "clusters": tot_clusters,
        "cand_gen": tot_cand_gen,
        "div_cand": tot_div_cand,
        "div_imp": tot_div_imp,
        "hub_cand": tot_hub_cand,
        "hub_imp": tot_hub_imp,
        "cpp_cpu_s": summary["consumed_cpp_cpu_s"],
        "wall_s": summary["wall_seconds"],
        "validation_ok": validation_ok,
    }))
    return out_dir


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Run C++ Cluster DAG-LNS with S0/S1/S3 scheduling.")
    ap.add_argument("--puzzles", default=str(DEFAULT_PUZZLES))
    ap.add_argument("--baseline", default=None)
    ap.add_argument("--subset", default="calibration20")
    ap.add_argument("--subset-file", default="")
    ap.add_argument("--seconds", type=float, default=5.0)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--max-cluster", type=int, default=4)
    ap.add_argument("--beam-width", type=int, default=16)
    ap.add_argument("--max-depth", type=int, default=10)
    ap.add_argument("--max-dict", type=int, default=120000)
    ap.add_argument("--lambda-targets", type=float, default=1.5)
    ap.add_argument("--lambda-private", type=float, default=0.5)
    ap.add_argument("--no-d1", action="store_true")
    ap.add_argument("--no-d2", action="store_true")
    ap.add_argument("--no-d3", action="store_true")
    ap.add_argument("--no-hubs", action="store_true")
    ap.add_argument("--no-division", action="store_true")
    ap.add_argument("--plateau", action="store_true")
    ap.add_argument("--march-native", action="store_true")
    ap.add_argument("--arm-name", default="")
    ap.add_argument("--run-id", default="")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--allow-scored-experiment", action="store_true")
    ns = ap.parse_args(argv)
    ns.baseline_explicit = ns.baseline is not None
    if ns.baseline is None:
        ns.baseline = str(DEFAULT_BASELINE)
    return ns


if __name__ == "__main__":
    run_experiment(parse_args())
