"""Benchmark S4 Beam Compiler vs S0 / S1 / S3 on the exact 4 frozen MILP-improved DAGs.

Exports (strictly inside experiments/research_coordination/runs/cycle_gemini_s4_g5/s4_compiler/):
  - s4_improved.csv
  - s4_summary.json
  - s4_report.md

Every compiled program is independently verified via validate() and trace().
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path
from time import process_time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
for p in (str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from scripts.dag_scheduling_experiment import plan, trace
from s4_beam_compiler import s4_compile

FOUR_DAGS_PATH = HERE / "four_dags.json"
BASELINE_CSV = ROOT / "experiments/research_coordination/runs/cycle_gemini_d4_milp/a4_validator/final/combined_practice.csv"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def evaluate_code(puzzle: Puzzle, graph: dict[int, tuple[str, int, int]], code: list) -> dict:
    validate(puzzle, code)
    rows = trace(puzzle, graph, code)
    reemissions = sum(1 for r in rows if r["recomputation"])
    logical_peak = max((len(r["logical_live"]) for r in rows), default=0)
    physical_peak = max((max(len(r["live_values_before"]), r["register_pressure"]) for r in rows), default=0)
    return {
        "steps": len(code),
        "reemissions": reemissions,
        "logical_peak": logical_peak,
        "physical_peak": physical_peak,
        "validated": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark S0/S1/S3/S4 on four_dags.json.")
    parser.add_argument("--beam-width", type=int, default=24)
    parser.add_argument("--branch-factor", type=int, default=5)
    parser.add_argument("--cpu-budget", type=float, default=15.0)
    args = parser.parse_args()

    frozen = json.loads(FOUR_DAGS_PATH.read_text())
    target_ids = frozen["target_ids"]

    with BASELINE_CSV.open() as fp:
        baselines = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(fp) if r["id"] in set(target_ids)}

    rows_summary: list[dict] = []
    improved_programs: list[tuple[str, list]] = []
    total_latent = 0
    total_saved = 0
    total_s4_cpu = 0.0

    for pid in target_ids:
        entry = frozen["dags"][pid]
        puzzle = Puzzle(pid, entry["starting_values"], entry["targets"], entry["value_limit"])
        graph = {int(k): (v[0], int(v[1]), int(v[2])) for k, v in entry["dag"].items()}
        base_code = baselines[pid]
        validate(puzzle, base_code)

        base_len = len(base_code)
        dag_nodes = len(graph)
        latent = base_len - dag_nodes
        total_latent += latent

        arm_results: dict[str, dict] = {}
        for arm in ("S0", "S1", "S3"):
            t0 = process_time()
            code, _ = plan(arm, puzzle, graph, base_code)
            dt = round(process_time() - t0, 4)
            metrics = evaluate_code(puzzle, graph, code)
            metrics["cpu_s"] = dt
            arm_results[arm] = metrics

        # S4 Beam Compiler
        t0 = process_time()
        s4_code, s4_info = s4_compile(
            puzzle,
            graph,
            base_code,
            beam_width=args.beam_width,
            branch_factor=args.branch_factor,
            cpu_budget=args.cpu_budget,
        )
        s4_dt = round(process_time() - t0, 4)
        total_s4_cpu += s4_dt
        s4_metrics = evaluate_code(puzzle, graph, s4_code)
        s4_metrics["cpu_s"] = s4_dt
        s4_metrics["winning_mode"] = s4_info["winning_mode"]
        s4_metrics["passes"] = s4_info["passes"]
        arm_results["S4"] = s4_metrics

        saved = max(0, base_len - s4_metrics["steps"])
        total_saved += saved
        if s4_metrics["steps"] < base_len:
            validate(puzzle, s4_code)
            improved_programs.append((pid, s4_code))

        row = {
            "id": pid,
            "baseline_steps": base_len,
            "dag_nodes": dag_nodes,
            "latent_steps": latent,
            "dag_sha256": entry["dag_sha256"],
            "s4_saved": saved,
            "arms": arm_results,
        }
        rows_summary.append(row)
        print(
            f"{pid}: base={base_len} dag={dag_nodes} | "
            f"S0={arm_results['S0']['steps']} S1={arm_results['S1']['steps']} "
            f"S3={arm_results['S3']['steps']} S4={s4_metrics['steps']} "
            f"(re={s4_metrics['reemissions']}, lpeak={s4_metrics['logical_peak']}, "
            f"saved={saved}, mode={s4_metrics['winning_mode']}, cpu={s4_dt}s)"
        )

    # Export s4_improved.csv
    csv_path = HERE / "s4_improved.csv"
    with csv_path.open("w", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(("id", "program"))
        for pid, code in improved_programs:
            writer.writerow((pid, json.dumps(code, separators=(",", ":"))))

    # Export s4_summary.json
    summary = {
        "benchmark": "S4 Beam Compiler vs S0/S1/S3 on 4 frozen MILP DAGs",
        "config": {
            "beam_width": args.beam_width,
            "branch_factor": args.branch_factor,
            "cpu_budget_s": args.cpu_budget,
        },
        "inputs": {
            "four_dags_json": str(FOUR_DAGS_PATH.relative_to(ROOT)),
            "four_dags_sha256": sha256_file(FOUR_DAGS_PATH),
            "baseline_csv": str(BASELINE_CSV.relative_to(ROOT)),
            "baseline_csv_sha256": sha256_file(BASELINE_CSV),
        },
        "totals": {
            "puzzles": len(target_ids),
            "total_latent_steps": total_latent,
            "converted_physical_savings": total_saved,
            "conversion_rate": round(total_saved / total_latent, 4) if total_latent else 0.0,
            "improved_puzzles": len(improved_programs),
            "new_practice_total": 31329 - total_saved,
            "total_s4_cpu_s": round(total_s4_cpu, 4),
        },
        "puzzles": rows_summary,
        "outputs": {
            "s4_improved_csv": str(csv_path.relative_to(ROOT)),
            "s4_improved_csv_sha256": sha256_file(csv_path),
        },
    }
    summary_path = HERE / "s4_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n")

    # Export s4_report.md
    lines = [
        "# Línea 1 — S4 Beam Compiler Benchmark Report",
        "",
        "## Summary",
        "",
        f"- **Target cohort:** 4 frozen MILP-improved DAGs from `cycle_gemini_d4_milp` (`four_dags.json`, SHA-256 `{summary['inputs']['four_dags_sha256'][:12]}`).",
        f"- **Baseline:** `combined_practice.csv` (`31,329` instructions over 200 practice puzzles).",
        f"- **S4 configuration:** `beam_width={args.beam_width}`, `branch_factor={args.branch_factor}`, `cpu_budget={args.cpu_budget}s/puzzle`.",
        f"- **Converted physical savings:** **`{total_saved} / {total_latent}` latent steps** ({len(improved_programs)}/4 puzzles strictly improved, all programs independently validated via `validate()`).",
        f"- **Projected practice total (if merged):** `31,329 → {31329 - total_saved}` instructions.",
        f"- **Total S4 CPU:** `{round(total_s4_cpu, 4)}s`.",
        "",
        "## Per-Puzzle Comparison (S0 / S1 / S3 / S4 on Identical Frozen DAGs)",
        "",
        "| Puzzle | Base | DAG | Latent | S0 (re / lpeak) | S1 (re / lpeak) | S3 (re / lpeak) | **S4 (re / lpeak)** | Saved | S4 CPU (s) | Winning Mode |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for r in rows_summary:
        a = r["arms"]
        lines.append(
            f"| `{r['id']}` | {r['baseline_steps']} | {r['dag_nodes']} | {r['latent_steps']} | "
            f"{a['S0']['steps']} ({a['S0']['reemissions']} / {a['S0']['logical_peak']}) | "
            f"{a['S1']['steps']} ({a['S1']['reemissions']} / {a['S1']['logical_peak']}) | "
            f"{a['S3']['steps']} ({a['S3']['reemissions']} / {a['S3']['logical_peak']}) | "
            f"**{a['S4']['steps']}** ({a['S4']['reemissions']} / {a['S4']['logical_peak']}) | "
            f"**{r['s4_saved']}** | {a['S4']['cpu_s']:.2f} | `{a['S4']['winning_mode']}` |"
        )
    lines.extend([
        "",
        "## Artifacts & Checksums",
        "",
        f"- `four_dags.json`: `{summary['inputs']['four_dags_sha256']}`",
        f"- `s4_improved.csv`: `{summary['outputs']['s4_improved_csv_sha256']}` ({len(improved_programs)} improved programs)",
        f"- `s4_summary.json`: detailed per-arm metrics and pass logs",
        "",
    ])
    report_path = HERE / "s4_report.md"
    report_path.write_text("\n".join(lines))
    print(f"\nConverted {total_saved}/{total_latent} latent steps -> wrote {csv_path.name}, {summary_path.name}, {report_path.name}")


if __name__ == "__main__":
    main()
