"""Python wrapper for the C++20 Bidirectional Arithmetic Synthesis engine.

Part of G11 — Family-Aware Macro Arithmetic Synthesis (Subagent A3).
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

BINARY_PATH = Path(__file__).resolve().parent / "bidirectional_synth"
SOURCE_PATH = Path(__file__).resolve().parent / "bidirectional_synth.cpp"

VALID_MODES = {"independent", "shared", "mixed", "multiplicative", "tiny", "auto"}


def canonical_candidate_hash(producers: Sequence[Sequence[Any]]) -> str:
    """Compute deterministic SHA-256 hex digest of a candidate DAG's producers."""
    payload = json.dumps(
        [[int(v), str(op), int(a), int(b)] for v, op, a, b in producers],
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def verify_dag_python(
    starting_values: Sequence[int],
    targets: Sequence[int],
    value_limit: int,
    producers: Sequence[Sequence[Any]],
) -> Tuple[bool, str]:
    """Independent Python forward-replay verifier (arbitrary-precision ints).

    Enforces:
    - Acyclicity (every operand a, b must already be in known before producing v)
    - No free backward values (only starting_values are initially known)
    - Exact arithmetic (+, -, *, / with positive results and exact division)
    - Strict bounds 1 <= v <= value_limit
    - No duplicate productions
    - 100% coverage of targets
    """
    if value_limit < 1:
        return False, "value_limit < 1"
    known = set()
    for s in starting_values:
        s_int = int(s)
        if not (1 <= s_int <= value_limit):
            return False, f"starting value {s_int} out of bounds [1, {value_limit}]"
        known.add(s_int)

    for idx, prod in enumerate(producers):
        if len(prod) != 4:
            return False, f"producer {idx} does not have 4 fields"
        v, op, a, b = int(prod[0]), str(prod[1]), int(prod[2]), int(prod[3])
        if not (1 <= v <= value_limit):
            return False, f"producer {idx}: v={v} out of bounds [1, {value_limit}]"
        if v in known:
            return False, f"producer {idx}: duplicate production of v={v}"
        if a not in known or b not in known:
            return False, f"producer {idx}: operand not yet known (a={a}, b={b} -> v={v})"
        if op == "+":
            res = a + b
        elif op == "-":
            if a <= b:
                return False, f"producer {idx}: non-positive subtraction {a} - {b}"
            res = a - b
        elif op == "*":
            res = a * b
        elif op == "/":
            if b <= 0 or a % b != 0:
                return False, f"producer {idx}: non-exact division {a} / {b}"
            res = a // b
        else:
            return False, f"producer {idx}: invalid op {op!r}"
        if res != v or not (1 <= res <= value_limit):
            return False, f"producer {idx}: arithmetic mismatch {a} {op} {b} = {res} != {v}"
        known.add(v)

    missing = [int(t) for t in targets if int(t) not in known]
    if missing:
        return False, f"missing targets: {missing[:5]} (total {len(missing)})"
    return True, "ok"


def ensure_binary(binary_path: Path = BINARY_PATH) -> Path:
    """Ensure the C++20 binary exists (compile if missing)."""
    if binary_path.exists() and os.access(binary_path, os.X_OK):
        return binary_path
    if not SOURCE_PATH.exists():
        raise FileNotFoundError(f"Missing C++ source: {SOURCE_PATH}")
    cmd = [
        "g++",
        "-std=c++20",
        "-O3",
        "-march=native",
        "-Wall",
        "-Wextra",
        "-o",
        str(binary_path),
        str(SOURCE_PATH),
    ]
    subprocess.run(cmd, check=True)
    return binary_path


def synthesize_bidirectional(
    starting_values: Sequence[int],
    targets: Sequence[int],
    value_limit: int,
    *,
    puzzle_id: str = "unknown",
    family: str = "auto",
    budget_ms: int = 500,
    max_candidates: int = 5,
    binary_path: Path = BINARY_PATH,
    verify: bool = True,
) -> Dict[str, Any]:
    """Run the C++20 bidirectional synthesis engine and return standardized G11 results.

    Returns a dict with:
      - status, cpu_seconds, forward_states, backward_obligations, mitm_hits
      - candidates: list of standardized G11 candidate dicts sorted by global_dag_cost
    """
    exe = ensure_binary(binary_path)
    mode = family if family in VALID_MODES else "auto"

    start_vals = [int(x) for x in starting_values]
    target_vals = [int(x) for x in targets]
    unique_targets = sorted(set(target_vals))

    stdin_lines = [
        f"value_limit {int(value_limit)}",
        f"budget_ms {int(budget_ms)}",
        f"mode {mode}",
        f"max_candidates {int(max_candidates)}",
        "starting_values " + " ".join(str(x) for x in start_vals),
        "targets " + " ".join(str(x) for x in unique_targets),
    ]
    stdin_payload = "\n".join(stdin_lines) + "\n"

    timeout_s = max(5.0, (budget_ms / 1000.0) * 4.0 + 3.0)
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [str(exe)],
            input=stdin_payload,
            text=True,
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        elapsed = time.perf_counter() - t0
        return {
            "puzzle_id": puzzle_id,
            "family": mode,
            "status": "timeout",
            "cpu_seconds": elapsed,
            "forward_states": 0,
            "backward_obligations": 0,
            "mitm_hits": 0,
            "candidates": [],
        }

    wall_s = time.perf_counter() - t0
    if proc.returncode != 0 or not proc.stdout.strip():
        return {
            "puzzle_id": puzzle_id,
            "family": mode,
            "status": f"error_rc_{proc.returncode}",
            "stderr": proc.stderr[:500],
            "cpu_seconds": wall_s,
            "forward_states": 0,
            "backward_obligations": 0,
            "mitm_hits": 0,
            "candidates": [],
        }

    raw = json.loads(proc.stdout)
    cpu_s = float(raw.get("cpu_seconds", wall_s))
    fwd_states = int(raw.get("forward_states", 0))
    bwd_obls = int(raw.get("backward_obligations", 0))
    mitm_hits = int(raw.get("mitm_hits", 0))

    standardized: List[Dict[str, Any]] = []
    for cand in raw.get("candidates", []):
        prods = [[int(v), str(op), int(a), int(b)] for v, op, a, b in cand.get("producers", [])]
        if verify:
            ok, reason = verify_dag_python(start_vals, unique_targets, int(value_limit), prods)
            if not ok:
                raise RuntimeError(
                    f"C++ bidirectional engine emitted invalid DAG for {puzzle_id}: {reason}"
                )
        schedule = str(cand.get("schedule", "unknown"))
        shared_hubs = [int(h) for h in cand.get("shared_hubs", [])]
        standardized.append(
            {
                "puzzle_id": puzzle_id,
                "method": "bidirectional_cpp",
                "schedule": schedule,
                "family": mode,
                "producers": prods,
                "target_count": len(unique_targets),
                "shared_hubs": shared_hubs,
                "global_dag_cost": len(prods),
                "candidate_hash": canonical_candidate_hash(prods),
                "cpu_seconds": cpu_s,
                "status": "ok",
                "mitm_hits": mitm_hits,
                "forward_states": fwd_states,
                "backward_obligations": bwd_obls,
            }
        )

    standardized.sort(key=lambda c: (c["global_dag_cost"], c["candidate_hash"]))
    return {
        "puzzle_id": puzzle_id,
        "family": mode,
        "status": "ok" if standardized else str(raw.get("status", "failed")),
        "cpu_seconds": cpu_s,
        "forward_states": fwd_states,
        "backward_obligations": bwd_obls,
        "mitm_hits": mitm_hits,
        "candidates": standardized,
    }


def parse_puzzle_row(row: Dict[str, str]) -> Dict[str, Any]:
    """Parse a CSV row from practice_puzzles.csv or scored_eligible_puzzles.csv."""
    return {
        "puzzle_id": row["id"],
        "starting_values": [int(x) for x in ast.literal_eval(row["starting_values"])],
        "targets": [int(x) for x in ast.literal_eval(row["targets"])],
        "value_limit": int(row["value_limit"]),
        "family": row.get("family", "auto") or "auto",
        "lower_bound": int(row["lower_bound"]) if row.get("lower_bound") else None,
    }


def synthesize_puzzle_row(
    row: Dict[str, str],
    *,
    budget_ms: int = 500,
    max_candidates: int = 5,
    family_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Convenience wrapper to run bidirectional synthesis directly on a puzzle CSV row."""
    parsed = parse_puzzle_row(row)
    return synthesize_bidirectional(
        parsed["starting_values"],
        parsed["targets"],
        parsed["value_limit"],
        puzzle_id=parsed["puzzle_id"],
        family=family_override or parsed["family"],
        budget_ms=budget_ms,
        max_candidates=max_candidates,
    )


if __name__ == "__main__":
    import argparse
    import csv

    parser = argparse.ArgumentParser(description="Run C++20 Bidirectional Arithmetic Synthesis")
    parser.add_argument("--puzzles", type=str, required=True, help="Path to puzzles CSV")
    parser.add_argument("--ids", type=str, default="", help="Comma-separated puzzle IDs (default: first 3)")
    parser.add_argument("--budget-ms", type=int, default=400)
    parser.add_argument("--max-candidates", type=int, default=3)
    args = parser.parse_args()

    wanted = {s.strip() for s in args.ids.split(",") if s.strip()}
    with open(args.puzzles, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if wanted:
        rows = [r for r in rows if r["id"] in wanted]
    else:
        rows = rows[:3]

    for row in rows:
        res = synthesize_puzzle_row(row, budget_ms=args.budget_ms, max_candidates=args.max_candidates)
        best = res["candidates"][0] if res["candidates"] else None
        summary = {
            "puzzle_id": res["puzzle_id"],
            "family": res["family"],
            "status": res["status"],
            "cpu_seconds": round(res["cpu_seconds"], 4),
            "best_dag_cost": best["global_dag_cost"] if best else None,
            "best_schedule": best["schedule"] if best else None,
            "shared_hubs_count": len(best["shared_hubs"]) if best else 0,
            "mitm_hits": res["mitm_hits"],
            "num_candidates": len(res["candidates"]),
        }
        print(json.dumps(summary))
