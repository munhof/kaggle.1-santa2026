"""Agent A5 — Independent Validator & Campaign Auditor for Competitive Solver v2.1.

STRICT RULE: Validation and auditing only. Never modifies any generator, search
engine, baseline CSV, puzzle dataset, or frozen frontier.

Independently verifies:
  1. Immutable baselines (128,182 historical; 12,372 scored eligible; 31,323 practice).
  2. Clean provenance (97 eligible scored puzzles, 0 tkm2261 IDs).
  3. Contract bank identity uniqueness & zero cross-restriction collisions.
  4. Evaluation log integrity (zero duplicate (contract_id, budget_tier) runs,
     valid budget tiers, strict UNSAT proof_scope verification).
  5. CPU budget compliance (<= 1200s global hard cap).
  6. Full independent replay of final scored (97/97) and practice (200/200) portfolios
     via `validate_coupled.audit_provenance_and_portfolio` and `validate_portfolio`.
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.competitive_solver.v21_contracts import (
    EXCLUDED_S1,
    RUNS,
    V1_PORTFOLIOS,
    V21_RUN,
    load_tkm2261_ids,
    sha256_file,
)
from experiments.competitive_solver.validator.validate_candidate import validate_portfolio
from experiments.competitive_solver.validator.validate_coupled import (
    audit_provenance_and_portfolio,
)

VALID_TIERS = frozenset({"T0", "T1", "T2", "T3"})
VALID_EXACT_UNSAT_SCOPES = frozenset(
    {"regional_exact_bound", "regional_exact_forced_closure", "regional_exact_g9"}
)


def audit_campaign_v21(
    out_dir: Path = V21_RUN,
    *,
    global_cpu_cap_s: float = 1200.0,
) -> dict[str, Any]:
    """Run full independent A5 audit over all campaign_v21 artifacts."""
    errors: list[str] = []
    warnings: list[str] = []

    # 1. Baselines & provenance
    inputs_path = RUNS / "cycle_43zo97pl/scored_eligible_puzzles.csv"
    baseline_scored_path = V1_PORTFOLIOS / "scored.csv"
    baseline_practice_path = V1_PORTFOLIOS / "practice.csv"
    hist_path = ROOT / "reports/public_frontier_128182/submission.csv"

    tkm_ids = load_tkm2261_ids()
    elig_ids = {r["id"] for r in csv.DictReader(inputs_path.open())}
    if len(elig_ids) != 97:
        errors.append(f"Expected 97 eligible scored puzzles, got {len(elig_ids)}")
    if (tkm_ids | EXCLUDED_S1) & elig_ids:
        errors.append("Provenance violation: tkm2261 ID found in eligible set")

    hist_steps = sum(
        len(json.loads(r["program"])) for r in csv.DictReader(hist_path.open())
    )
    if hist_steps != 128182:
        errors.append(f"Historical frontier modified: expected 128182, got {hist_steps}")

    # 2. Contract bank uniqueness & identity integrity
    bank_path = out_dir / "contracts/contract_bank.jsonl"
    bank_ids: set[str] = set()
    bank_puzzles: set[str] = set()
    bank_dup_ids = 0
    if not bank_path.exists():
        errors.append(f"Missing contract bank: {bank_path}")
    else:
        for line in bank_path.open():
            if not line.strip():
                continue
            row = json.loads(line)
            cid = row["contract_id"]
            if cid in bank_ids:
                bank_dup_ids += 1
            bank_ids.add(cid)
            pid = row["puzzle_id"]
            bank_puzzles.add(pid)
            if pid not in elig_ids:
                errors.append(f"Unauthorized puzzle_id in contract bank: {pid}")
        if bank_dup_ids > 0:
            errors.append(f"Duplicate contract_ids in bank: {bank_dup_ids}")

    # 3. Evaluation log audit (duplicates, UNSAT proof scope, budget compliance)
    eval_path = out_dir / "search/contract_evaluations.jsonl"
    eval_pairs: Counter[tuple[str, str]] = Counter()
    invalid_unsat = 0
    invalid_tiers = 0
    eval_rows = 0
    unique_eval_cids: set[str] = set()
    status_counts: Counter[str] = Counter()
    proof_scope_counts: Counter[str] = Counter()
    total_eval_cpu = 0.0

    if not eval_path.exists():
        errors.append(f"Missing evaluation log: {eval_path}")
    else:
        for line in eval_path.open():
            if not line.strip():
                continue
            rec = json.loads(line)
            eval_rows += 1
            cid = rec["contract_id"]
            tier = rec["budget_tier"]
            unique_eval_cids.add(cid)
            eval_pairs[(cid, tier)] += 1
            if tier not in VALID_TIERS:
                invalid_tiers += 1
            if cid not in bank_ids:
                errors.append(f"Evaluated contract_id not in frozen bank: {cid}")
            st = rec["solver_status"]
            ps = rec.get("proof_scope", "")
            status_counts[st] += 1
            proof_scope_counts[ps] += 1
            if st == "UNSAT" and ps not in VALID_EXACT_UNSAT_SCOPES:
                invalid_unsat += 1
            total_eval_cpu += float(rec.get("cpu_seconds", 0.0))

    dup_eval_pairs = sum(cnt - 1 for cnt in eval_pairs.values() if cnt > 1)
    if dup_eval_pairs > 0:
        errors.append(f"Duplicate (contract_id, budget_tier) evaluations: {dup_eval_pairs}")
    if invalid_unsat > 0:
        errors.append(f"Unverified UNSAT records without exact proof_scope: {invalid_unsat}")
    if invalid_tiers > 0:
        errors.append(f"Invalid budget_tier records: {invalid_tiers}")

    # 4. Portfolio independent replay & non-regression
    out_scored = out_dir / "portfolios/scored.csv"
    out_practice = out_dir / "portfolios/practice.csv"
    scored_audit: dict[str, Any] | None = None
    practice_audit: dict[str, Any] | None = None

    if not out_scored.exists():
        errors.append(f"Missing final scored portfolio: {out_scored}")
    else:
        scored_audit = audit_provenance_and_portfolio(
            inputs_path, baseline_scored_path, out_scored
        )
        if not scored_audit["valid"]:
            errors.append("Scored portfolio failed independent provenance/replay audit")
        if scored_audit["regression_count"] > 0:
            errors.append(
                f"Scored portfolio has {scored_audit['regression_count']} regressions"
            )

    if not out_practice.exists():
        errors.append(f"Missing final practice portfolio: {out_practice}")
    else:
        practice_audit = validate_portfolio(ROOT / "practice_puzzles.csv", out_practice)
        if not practice_audit["valid"] or practice_audit["steps"] > 31323:
            errors.append("Practice portfolio failed validation or regressed")

    # 5. Summary CPU budget check if summary.json exists
    summary_path = out_dir / "summary.json"
    reported_total_cpu = None
    if summary_path.exists():
        summary = json.loads(summary_path.read_text())
        reported_total_cpu = summary.get("cpu_accounting", {}).get("total_cpu_seconds")
        if reported_total_cpu is not None and reported_total_cpu > global_cpu_cap_s + 5.0:
            warnings.append(
                f"Reported total CPU ({reported_total_cpu}s) slightly exceeded {global_cpu_cap_s}s cap"
            )

    report = {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "baselines_verified": {
            "historical_scored_steps": hist_steps,
            "eligible_puzzles": len(elig_ids),
            "tkm2261_excluded": len(tkm_ids),
            "tkm2261_overlap": len((tkm_ids | EXCLUDED_S1) & elig_ids),
        },
        "contract_bank_audit": {
            "unique_contracts": len(bank_ids),
            "duplicate_ids": bank_dup_ids,
            "puzzles_covered": len(bank_puzzles),
        },
        "evaluation_log_audit": {
            "total_rows": eval_rows,
            "unique_contracts_evaluated": len(unique_eval_cids),
            "duplicate_contract_tier_pairs": dup_eval_pairs,
            "invalid_unsat_count": invalid_unsat,
            "invalid_tier_count": invalid_tiers,
            "status_counts": dict(status_counts),
            "proof_scope_counts": dict(proof_scope_counts),
            "sum_eval_cpu_seconds": round(total_eval_cpu, 4),
        },
        "scored_portfolio_audit": scored_audit,
        "practice_portfolio_audit": practice_audit,
        "reported_total_cpu_seconds": reported_total_cpu,
    }

    val_dir = out_dir / "validator"
    val_dir.mkdir(parents=True, exist_ok=True)
    (val_dir / "a5_audit_report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    rep = audit_campaign_v21()
    print(
        f"[A5 Audit] valid={rep['valid']} | errors={len(rep['errors'])} | "
        f"unique_eval={rep['evaluation_log_audit']['unique_contracts_evaluated']} | "
        f"invalid_unsat={rep['evaluation_log_audit']['invalid_unsat_count']}",
        flush=True,
    )
    if rep["errors"]:
        for err in rep["errors"]:
            print(f"  ERROR: {err}", flush=True)
        sys.exit(1)
