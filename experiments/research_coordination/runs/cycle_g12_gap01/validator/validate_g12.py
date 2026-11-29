"""Independent auditing, validation, and portfolio consolidation suite for Santa 2026 G12.

STRICT RULE: This module is validation- and auditing-only. It never modifies any
search algorithm, baseline file, or frozen frontier.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[5]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_G11_VALIDATOR_PATH = (
    ROOT
    / "experiments"
    / "research_coordination"
    / "runs"
    / "cycle_g11_macro01"
    / "validator"
    / "validate_g11.py"
)


def _load_g11_module():
    spec = importlib.util.spec_from_file_location("_validate_g11_shared", _G11_VALIDATOR_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load G11 validator module from {_G11_VALIDATOR_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_g11 = _load_g11_module()

from elf_calculator.constructors.elf_baselines import Puzzle

# Re-exported constants and core independent validators from G11
NUM_REGISTERS = _g11.NUM_REGISTERS
ALLOWED_OPS = _g11.ALLOWED_OPS
EXCLUDED_SOURCE = _g11.EXCLUDED_SOURCE
EXPECTED_EXCLUDED_COUNT = _g11.EXPECTED_EXCLUDED_COUNT
WITNESS_LEAKAGE_KEYS = frozenset(
    set(_g11.WITNESS_LEAKAGE_KEYS)
    | {
        "witness_len",
        "witness_length",
        "witness_saving",
        "witness_savings",
        "known_gap",
    }
)

sha256_file = _g11.sha256_file
validate_dag_independent = _g11.validate_dag_independent
validate_program_independent = _g11.validate_program_independent
audit_provenance = _g11.audit_provenance

_resolve_path = _g11._resolve_path
_load_records_file = _g11._load_records_file
_pair_key = _g11._pair_key
_puzzle_from_record = _g11._puzzle_from_record
_load_puzzles_csv = _g11._load_puzzles_csv

DEFAULT_SMALL_GAP_MIN = 1
DEFAULT_SMALL_GAP_MAX = 10


# ---------------------------------------------------------------------------
# 1. Live DAG and canonical DAG extraction from 48-register programs
# ---------------------------------------------------------------------------


def _parse_program(program: list[list[Any]] | str) -> list[list[Any]]:
    if isinstance(program, str):
        parsed = json.loads(program)
    else:
        parsed = program
    if not isinstance(parsed, list):
        raise ValueError("Program must be a list of instructions")
    return parsed


def live_dag(
    puzzle: Puzzle,
    program: list[list[Any]] | str,
) -> dict[int, tuple[str, int, int]]:
    """Replay a 48-register program independently and extract its live value DAG.

    Each key is a unique non-seed integer value reachable backward from
    `puzzle.targets`, mapped to its first producing `(op, a, b)` rule.

    Note:
      - Dead instructions produce values not reachable from targets, so
        `len(live_dag(puzzle, program)) < len(program)`.
      - Scheduling-only / spill-rematerialization instructions recompute an
        already-known value (seed or previously produced value), so
        `len(live_dag(puzzle, program)) < len(program)`.
      - Therefore, `len(program) == len(live_dag(puzzle, program))` certifies
        ZERO dead instructions and ZERO scheduling-only/rematerialization waste.
    """
    validate_program_independent(puzzle, program)
    parsed = _parse_program(program)

    seeds = set(puzzle.starting_values)
    regs: list[int | None] = list(puzzle.starting_values) + [None] * (
        NUM_REGISTERS - len(puzzle.starting_values)
    )
    producers: dict[int, tuple[str, int, int]] = {}

    for instr in parsed:
        op, i, j, d = instr
        a = regs[i]
        b = regs[j]
        assert a is not None and b is not None
        if op == "+":
            val = a + b
        elif op == "-":
            val = a - b
        elif op == "*":
            val = a * b
        else:
            val = a // b
        regs[d] = val
        if val not in seeds and val not in producers:
            producers[val] = (op, a, b)

    target_set = set(puzzle.targets)
    live_values: set[int] = set()
    stack = [t for t in target_set if t in producers]
    while stack:
        cur = stack.pop()
        if cur in live_values:
            continue
        live_values.add(cur)
        _, a, b = producers[cur]
        if a in producers and a not in live_values:
            stack.append(a)
        if b in producers and b not in live_values:
            stack.append(b)

    return {v: producers[v] for v in sorted(live_values)}


def canonical_dag(
    puzzle: Puzzle,
    program: list[list[Any]] | str,
) -> dict[int, tuple[str, int, int]]:
    """Extract a register- and operand-order-invariant canonical live DAG.

    Commutative operators (`+`, `*`) have their operands sorted `(min(a, b), max(a, b))`.
    Non-commutative operators (`-`, `/`) preserve `(a, b)`.
    """
    dag = live_dag(puzzle, program)
    canonical: dict[int, tuple[str, int, int]] = {}
    for v, (op, a, b) in sorted(dag.items()):
        if op in ("+", "*"):
            canonical[v] = (op, min(a, b), max(a, b))
        else:
            canonical[v] = (op, a, b)
    return canonical


# ---------------------------------------------------------------------------
# 2. Small-gap benchmark integrity audit
# ---------------------------------------------------------------------------


def _contains_witness_leakage_keys(obj: Any) -> list[str]:
    found: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            k_str = str(k)
            k_low = k_str.lower()
            if k_low in WITNESS_LEAKAGE_KEYS or k_low.startswith("witness"):
                found.append(k_str)
            found.extend(_contains_witness_leakage_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(_contains_witness_leakage_keys(item))
    return found


def _extract_g10_control_map(
    manifest: dict[str, Any],
    base_dir: Path,
    inputs_by_id: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    g10_by_id: dict[str, dict[str, Any]] = {}
    if manifest.get("g10_control_path"):
        g10_path = _resolve_path(manifest["g10_control_path"], base_dir=base_dir)
        if not g10_path.is_file():
            raise ValueError(f"G10 control file not found: {g10_path}")
        for rec in _load_records_file(g10_path):
            g10_by_id[_pair_key(rec)] = rec
    elif isinstance(manifest.get("g10_control"), dict):
        for k, v in manifest["g10_control"].items():
            if isinstance(v, dict):
                g10_by_id[str(k)] = v
    elif isinstance(manifest.get("g10_control"), list):
        for rec in manifest["g10_control"]:
            g10_by_id[_pair_key(rec)] = rec
    else:
        # Fallback: check if per-case g10_control metadata is attached on inputs
        for pid, rec in inputs_by_id.items():
            if isinstance(rec.get("g10_control"), dict):
                g10_by_id[pid] = rec["g10_control"]
            elif "g10_executed" in rec:
                g10_by_id[pid] = rec
    if not g10_by_id:
        raise ValueError("Small-gap benchmark manifest missing G10 control records")
    return g10_by_id


def audit_small_gap_benchmark(
    manifest_path: str | Path,
    *,
    min_gap: int = DEFAULT_SMALL_GAP_MIN,
    max_gap: int = DEFAULT_SMALL_GAP_MAX,
    require_g10_unrecovered: bool = False,
    sources_csv: str | Path = "reports/public_frontier_128182/sources.csv",
) -> dict[str, Any]:
    """Audit G12 small-gap benchmark manifest, splits, witness isolation, DAG purity, and G10 control.

    Verifies:
      1. Disjoint `dev`, `calibration`, and `holdout` splits (no overlap, no duplicates).
      2. Strict witness isolation: separate inputs & witnesses files, zero witness keys in
         `small_gap_inputs.json` (or configured inputs file).
      3. Independent 48-register replay of EVERY `incumbent_longer` and `witness_shorter`:
         - Strict small-gap range: `min_gap <= len(incumbent_longer) - len(witness_shorter) <= max_gap`
           (defaults: `1 <= gap <= 10`).
         - Zero dead instructions and zero scheduling-only degradation:
           `len(incumbent_longer) == len(live_dag(incumbent_longer))` AND
           `len(witness_shorter) == len(live_dag(witness_shorter))`.
         - Genuine structural difference: `canonical_dag(incumbent) != canonical_dag(witness)`.
      4. Empirical G10 control execution on every case (`g10_executed is True` or `executed is True`,
         with positive execution evidence such as `cpu_seconds > 0` or `contracts_tested > 0`).
      5. Zero `tkm2261` provenance overlap across all benchmark puzzle IDs.
    """
    mpath = _resolve_path(manifest_path)
    if not mpath.is_file():
        raise ValueError(f"Small-gap benchmark manifest not found: {mpath}")
    base_dir = mpath.parent
    manifest = json.loads(mpath.read_text(encoding="utf-8"))

    # 1. Disjoint splits: dev, calibration, holdout
    splits_raw = manifest.get("splits")
    if not isinstance(splits_raw, dict):
        raise ValueError("Small-gap benchmark manifest missing 'splits' dict")
    required_splits = ("dev", "calibration", "holdout")
    split_sets: dict[str, set[str]] = {}
    for sname in required_splits:
        if sname not in splits_raw or not isinstance(splits_raw[sname], list):
            raise ValueError(f"Small-gap benchmark manifest missing split list '{sname}'")
        items = [str(x) for x in splits_raw[sname]]
        if len(items) != len(set(items)):
            raise ValueError(f"Duplicate IDs within small-gap benchmark split '{sname}'")
        split_sets[sname] = set(items)

    for i, s1 in enumerate(required_splits):
        for s2 in required_splits[i + 1 :]:
            overlap = sorted(split_sets[s1] & split_sets[s2])
            if overlap:
                raise ValueError(
                    f"Small-gap benchmark splits '{s1}' and '{s2}' are not disjoint: "
                    f"overlap={overlap[:10]}"
                )

    all_split_ids = split_sets["dev"] | split_sets["calibration"] | split_sets["holdout"]
    if not all_split_ids:
        raise ValueError("Small-gap benchmark splits contain zero cases")

    # 2. Strict witness isolation
    inputs_rel = (
        manifest.get("small_gap_inputs_path")
        or manifest.get("synthesizer_inputs_path")
        or manifest.get("inputs_path")
        or manifest.get("public_inputs_path")
    )
    witnesses_rel = (
        manifest.get("small_gap_witnesses_path")
        or manifest.get("witnesses_path")
        or manifest.get("witness_path")
        or manifest.get("private_witnesses_path")
    )
    if not inputs_rel or not witnesses_rel:
        raise ValueError(
            "Small-gap benchmark manifest must specify separate inputs and witnesses paths"
        )
    inputs_path = _resolve_path(inputs_rel, base_dir=base_dir)
    witnesses_path = _resolve_path(witnesses_rel, base_dir=base_dir)
    if not inputs_path.is_file():
        raise ValueError(f"Small-gap inputs file not found: {inputs_path}")
    if not witnesses_path.is_file():
        raise ValueError(f"Small-gap witnesses file not found: {witnesses_path}")
    if inputs_path.resolve() == witnesses_path.resolve():
        raise ValueError("Witness leakage: inputs path and witnesses path are identical")

    raw_inputs = json.loads(inputs_path.read_text(encoding="utf-8"))
    leak_keys = _contains_witness_leakage_keys(raw_inputs)
    if leak_keys:
        raise ValueError(
            f"Witness leakage detected in {inputs_path.name}: keys={sorted(set(leak_keys))}"
        )

    input_records = _load_records_file(inputs_path)
    witness_records = _load_records_file(witnesses_path)
    inputs_by_id = {_pair_key(r): r for r in input_records}
    witnesses_by_id = {_pair_key(r): r for r in witness_records}

    if set(inputs_by_id.keys()) != all_split_ids:
        raise ValueError(
            f"Small-gap input IDs do not match split IDs: "
            f"missing={sorted(all_split_ids - set(inputs_by_id))[:5]}, "
            f"extra={sorted(set(inputs_by_id) - all_split_ids)[:5]}"
        )
    if set(witnesses_by_id.keys()) != all_split_ids:
        raise ValueError(
            f"Small-gap witness IDs do not match split IDs: "
            f"missing={sorted(all_split_ids - set(witnesses_by_id))[:5]}, "
            f"extra={sorted(set(witnesses_by_id) - all_split_ids)[:5]}"
        )

    puzzle_lookup: dict[str, Puzzle] = {}
    puzzles_csv_rel = manifest.get("puzzles_csv")
    if puzzles_csv_rel:
        pcsv = _resolve_path(puzzles_csv_rel, base_dir=base_dir)
        if not pcsv.is_file():
            raise ValueError(f"Referenced puzzles_csv not found: {pcsv}")
        _, puzzle_lookup = _load_puzzles_csv(pcsv)

    g10_by_id = _extract_g10_control_map(manifest, base_dir, inputs_by_id)

    # 3. Independent replay, small-gap check, DAG purity, structural difference, G10 control
    checked_puzzle_ids: list[str] = []
    total_incumbent_steps = 0
    total_witness_steps = 0
    g10_recovered_count = 0
    case_summaries: list[dict[str, Any]] = []

    for cid in sorted(all_split_ids):
        in_rec = inputs_by_id[cid]
        wit_rec = witnesses_by_id[cid]
        puzzle = _puzzle_from_record(in_rec, puzzle_lookup)
        checked_puzzle_ids.append(puzzle.id)

        incumbent = in_rec.get("incumbent_longer")
        if incumbent is None:
            raise ValueError(f"Case {cid} missing 'incumbent_longer' in inputs file")
        witness = wit_rec.get("witness_shorter")
        if witness is None:
            raise ValueError(f"Case {cid} missing 'witness_shorter' in witnesses file")

        inc_audit = validate_program_independent(puzzle, incumbent)
        wit_audit = validate_program_independent(puzzle, witness)

        inc_len = inc_audit["steps"]
        wit_len = wit_audit["steps"]
        gap = inc_len - wit_len
        if not (min_gap <= gap <= max_gap):
            raise ValueError(
                f"Case {cid} gap={gap} outside strict small-gap range [{min_gap}, {max_gap}] "
                f"(incumbent={inc_len}, witness={wit_len})"
            )

        # Verify ZERO dead instructions and ZERO scheduling-only degradation
        inc_live = live_dag(puzzle, incumbent)
        wit_live = live_dag(puzzle, witness)
        if inc_len != len(inc_live):
            raise ValueError(
                f"Case {cid} incumbent_longer has dead ops or scheduling-only degradation: "
                f"len(incumbent_longer)={inc_len} != len(live_dag)={len(inc_live)}"
            )
        if wit_len != len(wit_live):
            raise ValueError(
                f"Case {cid} witness_shorter has dead ops or scheduling-only degradation: "
                f"len(witness_shorter)={wit_len} != len(live_dag)={len(wit_live)}"
            )

        # Verify genuine structural difference
        inc_canon = canonical_dag(puzzle, incumbent)
        wit_canon = canonical_dag(puzzle, witness)
        if inc_canon == wit_canon:
            raise ValueError(
                f"Case {cid} lacks genuine structural difference: "
                f"canonical_dag(incumbent) == canonical_dag(witness)"
            )

        # Verify empirical G10 control execution
        if cid not in g10_by_id:
            raise ValueError(f"Missing G10 control record for case {cid}")
        g10 = g10_by_id[cid]
        if "g10_executed" in g10:
            executed_flag = g10.get("g10_executed")
        else:
            executed_flag = g10.get("executed")
        if executed_flag is not True:
            raise ValueError(f"G10 control was not empirically executed for case {cid}: {g10!r}")

        cpu_s = g10.get("cpu_seconds", g10.get("g10_cpu_seconds", 0.0))
        contracts_run = g10.get(
            "contracts_tested",
            g10.get("contracts_evaluated", g10.get("contracts_mined", 0)),
        )
        has_cpu = isinstance(cpu_s, (int, float)) and not isinstance(cpu_s, bool) and cpu_s > 0
        has_contracts = (
            isinstance(contracts_run, int)
            and not isinstance(contracts_run, bool)
            and contracts_run > 0
        )
        if not (has_cpu or has_contracts):
            raise ValueError(
                f"G10 control for case {cid} lacks execution evidence "
                f"(cpu_seconds={cpu_s!r}, contracts={contracts_run!r})"
            )

        g10_best = g10.get("g10_best_steps", g10.get("g10_best_phys", g10.get("best_steps")))
        recovered = bool(
            g10.get("recovered_improvement") is True
            or g10.get("recovered") is True
            or (type(g10_best) is int and g10_best < inc_len)
        )
        if recovered:
            g10_recovered_count += 1
            if require_g10_unrecovered:
                raise ValueError(
                    f"G10 control recovered improvement on case {cid} (g10_best={g10_best}, inc={inc_len})"
                )

        total_incumbent_steps += inc_len
        total_witness_steps += wit_len
        case_summaries.append(
            {
                "case_id": cid,
                "puzzle_id": puzzle.id,
                "incumbent_steps": inc_len,
                "witness_steps": wit_len,
                "gap": gap,
                "incumbent_live_dag": len(inc_live),
                "witness_live_dag": len(wit_live),
                "g10_executed": True,
                "g10_best_steps": g10_best,
                "g10_recovered": recovered,
            }
        )

    prov = audit_provenance(checked_puzzle_ids, sources_csv=sources_csv)

    return {
        "valid": True,
        "manifest_path": str(mpath),
        "manifest_sha256": sha256_file(mpath),
        "split_counts": {k: len(v) for k, v in split_sets.items()},
        "splits_disjoint": True,
        "witness_leakage_free": True,
        "dag_purity_verified": True,
        "structural_difference_verified": True,
        "g10_control_verified": True,
        "g10_recovered_count": g10_recovered_count,
        "case_count": len(case_summaries),
        "min_gap_observed": min(c["gap"] for c in case_summaries),
        "max_gap_observed": max(c["gap"] for c in case_summaries),
        "total_incumbent_steps": total_incumbent_steps,
        "total_witness_steps": total_witness_steps,
        "total_gap": total_incumbent_steps - total_witness_steps,
        "inputs_sha256": sha256_file(inputs_path),
        "witnesses_sha256": sha256_file(witnesses_path),
        "provenance": prov,
    }


# ---------------------------------------------------------------------------
# 3. Structural vs physical gap metrics audit
# ---------------------------------------------------------------------------


def _is_strict_int(val: Any) -> bool:
    return type(val) is int


def audit_gap_metrics(
    records_jsonl_path: str | Path,
    *,
    sources_csv: str | Path = "reports/public_frontier_128182/sources.csv",
) -> dict[str, Any]:
    """Audit G12 experiment JSONL records for structural/physical gap discipline and provenance.

    Verifies for every record:
      1. Structural gap identity:
         - If `global_dag_cost is None`: `structural_gap` MUST be `None`.
         - If `global_dag_cost is not None`: `structural_gap == global_dag_cost - incumbent_dag_cost`.
      2. Physical gap separation (NEVER conflated with structural gap):
         - If `physical_length is None`:
           `physical_gap` MUST be `None` AND `validation_status != "valid"`.
         - If `physical_length is not None`:
           `physical_gap == physical_length - incumbent_length`.
      3. Provenance: 0 overlap with the 36 excluded `tkm2261` IDs across all record puzzle IDs.
    """
    rpath = _resolve_path(records_jsonl_path)
    if not rpath.is_file():
        raise ValueError(f"Records file not found: {rpath}")

    records = _load_records_file(rpath)
    if not records:
        raise ValueError(f"Records file contains zero records: {rpath}")

    puzzle_ids: list[str] = []
    compiled_count = 0
    uncompiled_count = 0

    for idx, rec in enumerate(records, start=1):
        if not isinstance(rec, dict):
            raise ValueError(f"Record #{idx} in {rpath.name} is not a JSON object")

        pid = rec.get("puzzle_id") or rec.get("id")
        if pid is not None:
            puzzle_ids.append(str(pid))

        # 1. Structural gap verification
        for req in ("global_dag_cost", "incumbent_dag_cost", "structural_gap"):
            if req not in rec:
                raise ValueError(f"Record #{idx} ({pid}) missing required field '{req}'")

        g_dag = rec["global_dag_cost"]
        inc_dag = rec["incumbent_dag_cost"]
        s_gap = rec["structural_gap"]

        if g_dag is None:
            if s_gap is not None:
                raise ValueError(
                    f"Record #{idx} ({pid}) has global_dag_cost=None but structural_gap={s_gap!r}"
                )
        else:
            if not _is_strict_int(g_dag) or not _is_strict_int(inc_dag) or not _is_strict_int(s_gap):
                raise ValueError(
                    f"Record #{idx} ({pid}) has non-integer structural gap fields: "
                    f"global_dag_cost={g_dag!r}, incumbent_dag_cost={inc_dag!r}, structural_gap={s_gap!r}"
                )
            expected_sgap = g_dag - inc_dag
            if s_gap != expected_sgap:
                raise ValueError(
                    f"Record #{idx} ({pid}) structural_gap mismatch: "
                    f"got {s_gap}, expected global_dag_cost ({g_dag}) - incumbent_dag_cost ({inc_dag}) = {expected_sgap}"
                )

        # 2. Physical gap verification (never conflated with structural gap)
        for req in ("physical_length", "physical_gap", "incumbent_length", "validation_status"):
            if req not in rec:
                raise ValueError(f"Record #{idx} ({pid}) missing required field '{req}'")

        p_len = rec["physical_length"]
        p_gap = rec["physical_gap"]
        inc_len = rec["incumbent_length"]
        val_status = rec["validation_status"]

        if p_len is None:
            uncompiled_count += 1
            if p_gap is not None:
                raise ValueError(
                    f"Record #{idx} ({pid}) conflates structural/physical gap: "
                    f"physical_length is None but physical_gap={p_gap!r}"
                )
            if isinstance(val_status, str) and val_status.strip().lower() == "valid":
                raise ValueError(
                    f"Record #{idx} ({pid}) has physical_length=None but validation_status='valid'"
                )
        else:
            compiled_count += 1
            if not _is_strict_int(p_len) or not _is_strict_int(inc_len) or not _is_strict_int(p_gap):
                raise ValueError(
                    f"Record #{idx} ({pid}) has non-integer physical gap fields: "
                    f"physical_length={p_len!r}, incumbent_length={inc_len!r}, physical_gap={p_gap!r}"
                )
            expected_pgap = p_len - inc_len
            if p_gap != expected_pgap:
                raise ValueError(
                    f"Record #{idx} ({pid}) physical_gap mismatch (possible structural/physical conflation): "
                    f"got {p_gap}, expected physical_length ({p_len}) - incumbent_length ({inc_len}) = {expected_pgap}"
                )

    # 3. Provenance audit across all puzzle IDs present
    prov = audit_provenance(puzzle_ids, sources_csv=sources_csv)

    return {
        "valid": True,
        "records_path": str(rpath),
        "records_sha256": sha256_file(rpath),
        "record_count": len(records),
        "compiled_count": compiled_count,
        "uncompiled_count": uncompiled_count,
        "provenance": prov,
    }


# ---------------------------------------------------------------------------
# 4. Portfolio consolidation & external verification (wrapped from G11)
# ---------------------------------------------------------------------------


def consolidate_and_verify_portfolios(
    baseline_practice_csv: str | Path,
    baseline_scored_csv: str | Path,
    improved_practice: dict[str, Any] | None,
    improved_scored: dict[str, Any] | None,
    out_dir: str | Path,
    practice_puzzles_csv: str | Path = "practice_puzzles.csv",
    scored_puzzles_csv: str | Path = "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv",
    *,
    sources_csv: str | Path = "reports/public_frontier_128182/sources.csv",
) -> dict[str, Any]:
    """Consolidate improved candidates onto frozen G12 baselines and verify externally.

    Delegates to the verified G11 portfolio consolidator, preserving frozen
    baselines (pre/post SHA-256 immutability check), enforcing strict per-puzzle
    non-regression and 0 `tkm2261` overlap, running external
    `python3 validate_submission.py <csv> --puzzles <puzzles_csv>` on both
    practice and scored portfolios, and writing `verification.json`.
    """
    return _g11.consolidate_and_verify_portfolios(
        baseline_practice_csv=baseline_practice_csv,
        baseline_scored_csv=baseline_scored_csv,
        improved_practice=improved_practice,
        improved_scored=improved_scored,
        out_dir=out_dir,
        practice_puzzles_csv=practice_puzzles_csv,
        scored_puzzles_csv=scored_puzzles_csv,
        sources_csv=sources_csv,
    )
