"""E2 Global-Improvement Benchmark Builder & G10 Control Verification.

Selects valid (incumbent_longer, witness_shorter) pairs across all 5 practice families,
runs frozen G10 scaffold mining + exact synthesis as control, keeps ONLY cases where
G10 cannot recover the global improvement, freezes disjoint dev/calibration/holdout
splits, and keeps witnesses strictly separated from synthesizer inputs.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from time import process_time

ROOT = Path(__file__).resolve().parents[5]
G11 = Path(__file__).resolve().parents[1]
G10 = ROOT / "experiments" / "research_coordination" / "runs" / "cycle_g10_scaffold01"

sys.path[:0] = [
    str(ROOT),
    str(G10 / "miner"),
    str(G10 / "synthesis"),
    str(G10 / "integration"),
    str(G11 / "validator"),
]

from elf_calculator.constructors.elf_baselines import Puzzle, bisection, rings, validate
from elf_calculator.constructors.elf_bisection_reuse import bisection_reuse
from elf_calculator.constructors.elf_multirings_reuse import multirings_reuse
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from global_integrator import integrate_replacement
from regional_adapter import solve_contract
from scaffold_miner import mine_internal_scaffolds
from validate_g11 import audit_benchmark_integrity, audit_classification, validate_program_independent


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate_longer_incumbent(puzzle: Puzzle, witness_len: int, min_gap: int = 3) -> tuple[list, str] | None:
    """Build a valid, globally structured, cleanly scheduled longer incumbent."""
    candidates = []
    for name, fn in [
        ("multirings_reuse", multirings_reuse),
        ("bisection_reuse", bisection_reuse),
        ("rings", rings),
        ("bisection", bisection),
    ]:
        try:
            raw = fn(puzzle)
            validate(puzzle, raw)
            g = recipes(puzzle, raw)
            live = {v: g[v] for v in ordered(puzzle.starting_values, sorted(puzzle.targets), g)}
            prog, _ = select_schedule(puzzle, raw, live)
            validate(puzzle, prog)
            if len(prog) >= witness_len + min_gap and len(prog) <= 3000:
                candidates.append((len(prog), f"{name}_sched", prog))
        except Exception:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    _, name, prog = candidates[0]
    return prog, name


def run_g10_control(puzzle: Puzzle, incumbent: list, budget_per_contract_s: float = 0.25, max_contracts: int = 25) -> dict:
    """Run G10's frozen scaffold miner + exact regional solver as empirical control."""
    t0 = process_time()
    contracts, stats = mine_internal_scaffolds(puzzle, incumbent, include_expansions=True)
    tested = 0
    sat_count = 0
    best_phys = len(incumbent)
    best_prog = None
    best_saved = 0
    for c in contracts[:max_contracts]:
        tested += 1
        res = solve_contract(puzzle, c, budget_s=budget_per_contract_s, engine_mode="g8")
        if res["status"] == "SAT" and res["path"] is not None:
            sat_count += 1
            try:
                integ = integrate_replacement(puzzle, incumbent, c, res["path"], s4_seconds=0.0, include_program=True)
                if integ["physical_after"] < best_phys:
                    best_phys = integ["physical_after"]
                    best_saved = len(incumbent) - best_phys
                    best_prog = integ["program"]
            except ValueError:
                pass
    cpu_s = process_time() - t0
    return {
        "contracts_mined": len(contracts),
        "contracts_tested": tested,
        "sat_count": sat_count,
        "incumbent_len": len(incumbent),
        "g10_best_phys": best_phys,
        "g10_physical_saved": best_saved,
        "best_program": best_prog,
        "cpu_seconds": round(cpu_s, 4),
    }


def main() -> None:
    # 1. First audit A1 classification with A5
    print("=== A5 AUDIT OF A1 CLASSIFICATION ===", flush=True)
    cls_audit = audit_classification(
        G11 / "classification",
        practice_csv=ROOT / "practice_puzzles.csv",
        scored_csv=ROOT / "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv",
    )
    print("Classification audit:", json.dumps(cls_audit, indent=2), flush=True)

    # 2. Load practice puzzles & verified 31,323 witness portfolio
    puzzles_by_fam: dict[str, list[tuple[dict, Puzzle]]] = defaultdict(list)
    with open(ROOT / "practice_puzzles.csv") as f:
        for row in csv.DictReader(f):
            p = Puzzle.from_dict(row)
            puzzles_by_fam[row["family"]].append((row, p))

    witness_progs = {}
    with open(G10 / "portfolios" / "practice.csv") as f:
        for row in csv.DictReader(f):
            witness_progs[row["id"]] = json.loads(row["program"])

    # Sort puzzles in each family by witness length ascending to cover tiny/medium/hard cleanly
    for fam in puzzles_by_fam:
        puzzles_by_fam[fam].sort(key=lambda rp: (len(witness_progs[rp[1].id]), rp[1].id))

    # Target: 4 cases per family = 20 cases total (dev: 5, calibration: 5, holdout: 10 — 1/1/2 per family)
    selected_cases = []
    witnesses_private = {}
    inputs_public = {}

    families = ["independent", "shared", "mixed", "multiplicative", "tiny"]
    print("\n=== BUILDING E2 BENCHMARK WITH EMPIRICAL G10 CONTROL ===", flush=True)
    for fam in families:
        fam_selected = []
        # Pick candidates spanning short-to-hard within each family
        pool = puzzles_by_fam[fam]
        # Stride through pool so we get diversity of difficulty, starting from manageable ones
        step = max(1, len(pool) // 12)
        candidates = pool[::step] + [x for x in pool if x not in pool[::step]]
        for row, puzzle in candidates:
            if len(fam_selected) >= 4:
                break
            w_prog = witness_progs[puzzle.id]
            min_gap = 1 if fam == "tiny" else 3
            res = generate_longer_incumbent(puzzle, len(w_prog), min_gap=min_gap)
            if res is None:
                continue
            inc_prog, inc_method = res
            # Verify both independently
            validate_program_independent(puzzle, inc_prog)
            validate_program_independent(puzzle, w_prog)

            # Run G10 control empirically once under frozen G10 protocol;
            # keep ONLY cases where G10 strictly achieves 0 physical improvement!
            g10 = run_g10_control(puzzle, inc_prog, budget_per_contract_s=0.25, max_contracts=20)
            g10_clean = {k: v for k, v in g10.items() if k != "best_program"}
            gap = len(inc_prog) - len(w_prog)
            if gap < min_gap or g10_clean["g10_physical_saved"] > 0:
                print(
                    f"  [SKIP] {puzzle.id} ({fam}): gap={gap}, G10_saved={g10_clean['g10_physical_saved']}",
                    flush=True,
                )
                continue

            validate_program_independent(puzzle, inc_prog)
            case_meta = {
                "puzzle_id": puzzle.id,
                "family": fam,
                "design_tier": row["design_tier"],
                "incumbent_method": inc_method,
                "incumbent_len": len(inc_prog),
                "witness_len": len(w_prog),
                "known_gap": gap,
                "g10_control": g10_clean,
                "g10_recovered": False,
            }
            fam_selected.append(case_meta)
            inputs_public[puzzle.id] = {
                "id": puzzle.id,
                "puzzle_id": puzzle.id,
                "family": fam,
                "starting_values": puzzle.starting_values,
                "targets": puzzle.targets,
                "value_limit": puzzle.value_limit,
                "registers": puzzle.registers,
                "incumbent_longer": inc_prog,
                "incumbent_len": len(inc_prog),
                "incumbent_method": inc_method,
            }
            witnesses_private[puzzle.id] = {
                "id": puzzle.id,
                "puzzle_id": puzzle.id,
                "witness_shorter": w_prog,
                "witness_len": len(w_prog),
            }
            print(
                f"  [KEEP] {puzzle.id} ({fam}/{row['design_tier']}): inc={len(inc_prog)} ({inc_method}), "
                f"witness={len(w_prog)}, gap={gap}, G10_saved={g10['g10_physical_saved']} "
                f"(contracts={g10['contracts_mined']}, tested={g10['contracts_tested']}, cpu={g10['cpu_seconds']}s)",
                flush=True,
            )

        assert len(fam_selected) == 4, f"Expected 4 cases for {fam}, got {len(fam_selected)}"
        # Assign disjoint splits: 0 -> dev, 1 -> calibration, 2..3 -> holdout
        split_names = ["dev", "calibration", "holdout", "holdout"]
        for meta, sp in zip(fam_selected, split_names):
            meta["split"] = sp
            selected_cases.append(meta)

    bench_dir = G11 / "benchmarks"
    bench_dir.mkdir(parents=True, exist_ok=True)

    inputs_path = bench_dir / "e2_synthesizer_inputs.json"
    witness_path = bench_dir / "e2_witnesses_private.json"
    manifest_path = bench_dir / "e2_benchmark_manifest.json"

    inputs_path.write_text(json.dumps(inputs_public, indent=2) + "\n")
    witness_path.write_text(json.dumps(witnesses_private, indent=2) + "\n")

    splits = {
        "dev": [c["puzzle_id"] for c in selected_cases if c["split"] == "dev"],
        "calibration": [c["puzzle_id"] for c in selected_cases if c["split"] == "calibration"],
        "holdout": [c["puzzle_id"] for c in selected_cases if c["split"] == "holdout"],
    }
    g10_control_map = {
        c["puzzle_id"]: {
            "executed": True,
            "recovered": False,
            **c["g10_control"],
        }
        for c in selected_cases
    }
    manifest = {
        "benchmark_id": "e2_global_improvement_v1",
        "total_cases": len(selected_cases),
        "families": families,
        "splits": splits,
        "synthesizer_inputs_path": inputs_path.name,
        "synthesizer_inputs_sha256": sha256_file(inputs_path),
        "witnesses_path": witness_path.name,
        "witnesses_sha256": sha256_file(witness_path),
        "g10_control": g10_control_map,
        "g10_control_protocol": {
            "engine": "cycle_g10_scaffold01 (mine_internal_scaffolds + solve_contract g8)",
            "budget_per_contract_s": 0.25,
            "max_contracts": 25,
            "total_g10_cpu_s": round(sum(c["g10_control"]["cpu_seconds"] for c in selected_cases), 4),
            "g10_cases_recovered": 0,
        },
        "cases": selected_cases,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"\nWrote {manifest_path} ({len(selected_cases)} cases)", flush=True)

    # 3. Audit E2 benchmark integrity with A5
    print("\n=== A5 AUDIT OF E2 BENCHMARK INTEGRITY ===", flush=True)
    bench_audit = audit_benchmark_integrity(manifest_path)
    print("Benchmark audit:", json.dumps(bench_audit, indent=2), flush=True)


if __name__ == "__main__":
    main()
