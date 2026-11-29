"""Python driver for the C++ Cluster DAG-LNS engine with S0/S1/S3 scheduling and Phase 2.1 multi-start diversity bank."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from elf_calculator.constructors.elf_baselines import ConstructionError, Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule

REPO_ROOT = Path(__file__).resolve().parents[2]
CPP_SOURCE = REPO_ROOT / "cpp" / "dag_lns.cpp"
BIN_DIR = REPO_ROOT / "reports" / ".bin"


@dataclass(frozen=True)
class DagLnsConfig:
    seconds: float = 5.0
    seed: int = 42
    max_cluster_size: int = 4
    beam_width: int = 16
    max_depth: int = 10
    max_dict_entries: int = 120000
    lambda_targets: float = 1.5
    lambda_private: float = 0.5
    penalty_mode: str = "none"  # "none", "hubs", "frequent", "random"
    penalty_lambda: float = 0.0
    perturb_delta: int = 0
    max_plateau_states: int = 24
    max_candidates_emit: int = 40
    enable_d1: bool = True
    enable_d2: bool = True
    enable_d3: bool = True
    enable_hubs: bool = True
    enable_division: bool = True
    enable_plateau: bool = False
    march_native: bool = False


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_recipes(graph: dict[int, tuple[str, int, int]]) -> set[tuple[int, str, int, int]]:
    """Return set of normalized recipes (output_value, op, a, b) with commutative ops sorted."""
    out: set[tuple[int, str, int, int]] = set()
    for v, (op, a, b) in graph.items():
        if op in ("+", "*") and a > b:
            a, b = b, a
        out.add((int(v), str(op), int(a), int(b)))
    return out


def canonical_dag_hash(graph: dict[int, tuple[str, int, int]]) -> str:
    """Deterministic SHA-256 hash over sorted normalized recipes."""
    items = sorted(canonical_recipes(graph))
    payload = json.dumps(items, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def structural_distance(
    r1: set[tuple[int, str, int, int]],
    r2: set[tuple[int, str, int, int]],
) -> float:
    """Jaccard structural distance d(G1, G2) = 1 - |R1 ∩ R2| / |R1 ∪ R2|."""
    if not r1 and not r2:
        return 0.0
    union_sz = len(r1 | r2)
    if union_sz == 0:
        return 0.0
    return 1.0 - (len(r1 & r2) / union_sz)


def extract_hubs(graph: dict[int, tuple[str, int, int]], targets: set[int]) -> set[int]:
    """Auxiliaries (non-target nodes in graph) consumed by >= 2 producers."""
    uses: Counter[int] = Counter()
    for _, a, b in graph.values():
        uses[a] += 1
        uses[b] += 1
    return {v for v in graph if v not in targets and uses[v] >= 2}


def ensure_binary(march_native: bool = False) -> dict:
    """Compile cpp/dag_lns.cpp if needed and return binary path + provenance metadata."""
    if not CPP_SOURCE.exists():
        raise FileNotFoundError(f"C++ source not found: {CPP_SOURCE}")
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    src_hash = sha256_file(CPP_SOURCE)
    flags = ["-O3", "-std=c++20"]
    if march_native:
        flags.append("-march=native")
    tag = hashlib.sha256(f"{src_hash}:{' '.join(flags)}".encode()).hexdigest()[:12]
    bin_path = BIN_DIR / f"dag_lns_{tag}"

    ver_proc = subprocess.run(["g++", "--version"], capture_output=True, text=True, check=True)
    compiler_version = ver_proc.stdout.splitlines()[0].strip() if ver_proc.stdout else "unknown"

    if not bin_path.exists():
        tmp_path = BIN_DIR / f"dag_lns_{tag}.{os.getpid()}.tmp"
        cmd = ["g++", *flags, "-o", str(tmp_path), str(CPP_SOURCE)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise RuntimeError(f"g++ compilation failed:\n{proc.stderr}")
        os.replace(tmp_path, bin_path)

    return {
        "binary_path": str(bin_path),
        "source_path": str(CPP_SOURCE),
        "source_sha256": src_hash,
        "binary_sha256": sha256_file(bin_path),
        "compiler": "g++",
        "compiler_version": compiler_version,
        "flags": flags,
    }


def _serialize_input(p: Puzzle, graph: dict[int, tuple[str, int, int]], cfg: DagLnsConfig) -> str:
    lines = [
        f"LIMIT {p.value_limit}",
        f"SECONDS {cfg.seconds:.4f}",
        f"SEED {cfg.seed}",
        f"MAX_CLUSTER {cfg.max_cluster_size}",
        f"BEAM_WIDTH {cfg.beam_width}",
        f"MAX_DEPTH {cfg.max_depth}",
        f"MAX_DICT {cfg.max_dict_entries}",
        f"LAMBDA_TARGETS {cfg.lambda_targets:.4f}",
        f"LAMBDA_PRIVATE {cfg.lambda_private:.4f}",
        f"PENALTY_MODE {cfg.penalty_mode}",
        f"PENALTY_LAMBDA {cfg.penalty_lambda:.4f}",
        f"PERTURB_DELTA {cfg.perturb_delta}",
        f"MAX_PLATEAU {cfg.max_plateau_states}",
        f"MAX_EMIT {cfg.max_candidates_emit}",
        f"ENABLE_D1 {1 if cfg.enable_d1 else 0}",
        f"ENABLE_D2 {1 if cfg.enable_d2 else 0}",
        f"ENABLE_D3 {1 if cfg.enable_d3 else 0}",
        f"ENABLE_HUBS {1 if cfg.enable_hubs else 0}",
        f"ENABLE_DIVISION {1 if cfg.enable_division else 0}",
        f"ENABLE_PLATEAU {1 if cfg.enable_plateau else 0}",
        "SEEDS " + " ".join(str(v) for v in p.starting_values),
        "TARGETS " + " ".join(str(v) for v in p.targets),
    ]
    for v, (op, a, b) in graph.items():
        lines.append(f"RECIPE {v} {op} {a} {b}")
    lines.append("END")
    return "\n".join(lines) + "\n"


def _run_cpp_once(
    p: Puzzle,
    live_graph: dict[int, tuple[str, int, int]],
    cfg: DagLnsConfig,
    binary_path: str,
) -> tuple[list[dict], dict, float]:
    payload = _serialize_input(p, live_graph, cfg)
    timeout_s = max(5.0, cfg.seconds + 15.0)
    t0 = time.perf_counter()
    proc = subprocess.run(
        [binary_path],
        input=payload,
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    wall = time.perf_counter() - t0
    if proc.returncode != 0:
        raise RuntimeError(f"dag_lns exited with {proc.returncode}: {proc.stderr.strip()}")

    raw_cands: list[dict] = []
    summary: dict = {}
    for raw_line in proc.stdout.splitlines():
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        msg = json.loads(raw_line)
        mtype = msg.get("type")
        if mtype == "summary":
            summary = msg
        elif mtype == "error":
            raise RuntimeError(f"dag_lns reported error: {msg.get('message')}")
        elif mtype == "candidate":
            raw_cands.append(msg)
    return raw_cands, summary, wall


def optimize_puzzle(
    p: Puzzle,
    incumbent: list[list],
    cfg: DagLnsConfig = DagLnsConfig(),
    binary_path: str | None = None,
) -> tuple[list[list], dict]:
    """Run single-start Cluster DAG-LNS on a puzzle and return (best_valid_program, report_dict)."""
    validate(p, incumbent)
    t0 = time.perf_counter()

    if binary_path is None:
        meta = ensure_binary(march_native=cfg.march_native)
        binary_path = meta["binary_path"]

    orig_graph = recipes(p, incumbent)
    initial_seeds = set(p.starting_values)
    live = ordered(initial_seeds, p.targets, orig_graph)
    if live is None:
        raise ValueError(f"Incumbent DAG has cycle for {p.id}")
    live_graph = {v: orig_graph[v] for v in live}

    raw_cands, cpp_summary, cpp_wall = _run_cpp_once(p, live_graph, cfg, binary_path)

    best_prog = incumbent
    best_len = len(incumbent)
    best_winner = "original"
    best_dag_nodes = len(live_graph)

    candidate_records: list[dict] = []
    candidates_compiled = 0
    candidates_physical_no_improve = 0
    physical_improvements = 0

    compile_t0 = time.perf_counter()
    for msg in raw_cands:
        cand_graph = {int(v): (str(op), int(a), int(b)) for v, op, a, b in msg["recipes"]}
        cand_order = ordered(initial_seeds, p.targets, cand_graph)
        rec = {
            "dag_nodes": int(msg["dag_nodes"]),
            "signature": msg["signature"],
            "destroy": msg["destroy"],
            "order": msg["order"],
            "used_hub": bool(msg["used_hub"]),
            "used_division": bool(msg["used_division"]),
            "is_plateau": bool(msg.get("is_plateau", False)),
            "is_uphill": bool(msg.get("is_uphill", False)),
            "compiled_len": None,
            "scheduler_winner": None,
            "accepted_physical": False,
            "error": None,
        }

        if cand_order is None or len(cand_order) != len(cand_graph):
            rec["error"] = "python_closure_mismatch_or_cycle"
            candidate_records.append(rec)
            continue

        if len(cand_order) >= best_len and not rec["is_plateau"]:
            rec["error"] = "pruned_dag_ge_best_len"
            candidate_records.append(rec)
            continue

        candidates_compiled += 1
        try:
            compiled, sched_stats = select_schedule(p, best_prog, cand_graph, enabled=True)
            validate(p, compiled)
            rec["compiled_len"] = len(compiled)
            rec["scheduler_winner"] = sched_stats["winner"]
            rec["scheduler_candidates"] = sched_stats["candidates"]
            if len(compiled) < best_len:
                best_prog = compiled
                best_len = len(compiled)
                best_winner = sched_stats["winner"]
                best_dag_nodes = len(cand_order)
                rec["accepted_physical"] = True
                physical_improvements += 1
            else:
                candidates_physical_no_improve += 1
        except (ConstructionError, ValueError, KeyError, TypeError, IndexError, RecursionError) as exc:
            rec["error"] = str(exc)

        candidate_records.append(rec)

    compile_wall = time.perf_counter() - compile_t0
    total_wall = time.perf_counter() - t0

    validate(p, best_prog)
    assert len(best_prog) <= len(incumbent), "Non-regression invariant violated"

    report = {
        "id": p.id,
        "initial_len": len(incumbent),
        "final_len": best_len,
        "saved": len(incumbent) - best_len,
        "initial_dag_nodes": len(live_graph),
        "final_dag_nodes": best_dag_nodes,
        "cpp_best_dag_nodes": cpp_summary.get("best_dag_nodes", len(live_graph)),
        "scheduler_winner": best_winner,
        "candidates_received": len(candidate_records),
        "candidates_compiled": candidates_compiled,
        "candidates_physical_no_improve": candidates_physical_no_improve,
        "physical_improvements": physical_improvements,
        "cpp_wall_s": round(cpp_wall, 4),
        "compile_wall_s": round(compile_wall, 4),
        "total_wall_s": round(total_wall, 4),
        "cpp_summary": cpp_summary,
        "candidates": candidate_records,
        "config": asdict(cfg),
    }
    return best_prog, report


def select_diversity_bank(
    candidates: list[dict],
    max_bank_size: int = 30,
    min_pair_distance: float = 0.01,
) -> list[dict]:
    """Select up to `max_bank_size` diverse DAGs balancing structural quality, physical validity, and Jaccard distance."""
    if not candidates:
        return []

    # Sort pool by quality first (physically valid, lower structural cost, higher distance to incumbent)
    pool = sorted(
        candidates,
        key=lambda c: (
            0 if c["validation_status"] == "VALID_PHYSICAL" else 1,
            c["structural_cost"],
            -c["distance_to_incumbent"],
            c["dag_hash"],
        ),
    )

    bank: list[dict] = []
    remaining = list(pool)

    while remaining and len(bank) < max_bank_size:
        best_idx = -1
        best_score = -1e18
        for i, cand in enumerate(remaining):
            if not bank:
                min_d = cand["distance_to_incumbent"]
            else:
                min_d = min(structural_distance(cand["_rset"], b["_rset"]) for b in bank)
                if min_d < min_pair_distance:
                    continue
            valid_bonus = 2.0 if cand["validation_status"] == "VALID_PHYSICAL" else 0.0
            hub_bonus = 0.15 * len(cand["new_hubs"])
            # Favor lower structural cost + higher diversity
            score = (
                valid_bonus
                + 10.0 * min_d
                + 5.0 * cand["distance_to_incumbent"]
                + hub_bonus
                - 0.5 * cand["structural_cost"]
            )
            if score > best_score:
                best_score = score
                best_idx = i

        if best_idx < 0:
            break
        chosen = remaining.pop(best_idx)
        chosen_min_d = (
            chosen["distance_to_incumbent"]
            if not bank
            else min(structural_distance(chosen["_rset"], b["_rset"]) for b in bank)
        )
        chosen["min_distance_to_bank"] = round(chosen_min_d, 4)
        bank.append(chosen)

    return bank


def run_multistart_puzzle(
    p: Puzzle,
    incumbent: list[list],
    *,
    arm_name: str = "M1",
    total_seconds: float = 10.0,
    base_seed: int = 42,
    n_restarts: int = 4,
    penalty_mode: str = "hubs",
    penalty_lambda: float = 1.0,
    perturb_delta: int = 0,
    enable_plateau: bool = True,
    max_cluster_size: int = 4,
    beam_width: int = 16,
    max_depth: int = 10,
    max_dict_entries: int = 120000,
    max_bank_size: int = 30,
    max_bank_compile: int = 10,
    binary_path: str | None = None,
) -> tuple[list[list], dict]:
    """Run multi-start penalized DAG-LNS under a fixed total CPU budget and build a diverse DAG bank."""
    validate(p, incumbent)
    t0 = time.perf_counter()

    if binary_path is None:
        binary_path = ensure_binary(march_native=False)["binary_path"]

    orig_graph = recipes(p, incumbent)
    initial_seeds = set(p.starting_values)
    target_set = set(p.targets)
    live = ordered(initial_seeds, p.targets, orig_graph)
    if live is None:
        raise ValueError(f"Incumbent DAG has cycle for {p.id}")
    inc_graph = {v: orig_graph[v] for v in live}
    inc_rset = canonical_recipes(inc_graph)
    inc_hubs = extract_hubs(inc_graph, target_set)
    inc_hash = canonical_dag_hash(inc_graph)
    inc_vals = set(inc_graph.keys())

    per_restart_s = total_seconds / max(1, n_restarts)

    best_prog = incumbent
    best_len = len(incumbent)
    best_winner = "original"

    restart_records: list[dict] = []
    unique_cands: dict[str, dict] = {}
    cand_counter = 0

    for r_idx in range(n_restarts):
        r_seed = base_seed + 1009 * r_idx
        cfg = DagLnsConfig(
            seconds=per_restart_s,
            seed=r_seed,
            max_cluster_size=max_cluster_size,
            beam_width=beam_width,
            max_depth=max_depth,
            max_dict_entries=max_dict_entries,
            penalty_mode=penalty_mode,
            penalty_lambda=penalty_lambda,
            perturb_delta=perturb_delta,
            enable_plateau=enable_plateau,
        )
        raw_cands, cpp_sum, cpp_wall = _run_cpp_once(p, inc_graph, cfg, binary_path)

        r_valid = 0
        for msg in raw_cands:
            cand_graph = {int(v): (str(op), int(a), int(b)) for v, op, a, b in msg["recipes"]}
            cand_order = ordered(initial_seeds, p.targets, cand_graph)
            if cand_order is None or len(cand_order) != len(cand_graph):
                continue
            r_valid += 1
            chash = canonical_dag_hash(cand_graph)
            if chash == inc_hash or chash in unique_cands:
                continue

            rset = canonical_recipes(cand_graph)
            dist_inc = structural_distance(inc_rset, rset)
            if dist_inc <= 1e-6:
                continue

            c_hubs = extract_hubs(cand_graph, target_set)
            new_hubs = sorted(c_hubs - inc_hubs)
            excl_producers = len(rset - inc_rset)
            excl_values = len(set(cand_graph.keys()) - inc_vals)
            cand_counter += 1
            unique_cands[chash] = {
                "puzzle_id": p.id,
                "candidate_id": f"{p.id}_{arm_name}_c{cand_counter:03d}",
                "source_seed": r_seed,
                "source_strategy": arm_name,
                "restart_id": r_idx,
                "destroy": msg.get("destroy", ""),
                "order": msg.get("order", ""),
                "is_plateau": bool(msg.get("is_plateau", False)),
                "is_uphill": bool(msg.get("is_uphill", False)),
                "used_hub": bool(msg.get("used_hub", False)),
                "used_division": bool(msg.get("used_division", False)),
                "dag_hash": chash,
                "structural_cost": len(cand_graph),
                "physical_cost": None,
                "scheduler_winner": None,
                "distance_to_incumbent": round(dist_inc, 4),
                "min_distance_to_bank": None,
                "new_hubs": new_hubs,
                "new_hubs_count": len(new_hubs),
                "exclusive_producers": excl_producers,
                "exclusive_values": excl_values,
                "validation_status": "STRUCTURAL_ONLY",
                "dag_recipes": [[int(v), op, int(a), int(b)] for v, (op, a, b) in cand_graph.items()],
                "_graph": cand_graph,
                "_rset": rset,
            }

        restart_records.append({
            "puzzle_id": p.id,
            "arm": arm_name,
            "restart_id": r_idx,
            "seed": r_seed,
            "lambda": penalty_lambda,
            "delta": perturb_delta,
            "clusters_evaluated": int(cpp_sum.get("clusters_evaluated", 0)),
            "states_visited": int(cpp_sum.get("states_visited", 0)),
            "plateau_moves": int(cpp_sum.get("plateau_moves", 0)),
            "uphill_moves": int(cpp_sum.get("uphill_moves", 0)),
            "tabu_rejections": int(cpp_sum.get("tabu_rejections", 0)),
            "candidate_dags": len(raw_cands),
            "valid_dags": r_valid,
            "cpp_cpu_s": round(float(cpp_sum.get("cpu_seconds", cpp_wall)), 4),
            "invalid_cycle": int(cpp_sum.get("invalid_cycle", 0)),
            "invalid_missing_dep": int(cpp_sum.get("invalid_missing_dep", 0)),
        })

    # Selective physical compilation via S0/S1/S3:
    # 1) Always compile every candidate with structural_cost < best_len
    # 2) Compile up to max_bank_compile top diverse candidates for bank validation
    all_cands = list(unique_cands.values())
    to_compile: list[dict] = []
    seen_compile: set[str] = set()
    for c in sorted(all_cands, key=lambda x: (x["structural_cost"], -x["distance_to_incumbent"])):
        if c["structural_cost"] < best_len:
            to_compile.append(c)
            seen_compile.add(c["dag_hash"])
    for c in sorted(all_cands, key=lambda x: (x["structural_cost"], -x["distance_to_incumbent"])):
        if len(to_compile) >= max_bank_compile and c["structural_cost"] >= best_len:
            break
        if c["dag_hash"] not in seen_compile:
            to_compile.append(c)
            seen_compile.add(c["dag_hash"])

    compile_t0 = time.perf_counter()
    compiled_count = 0
    physical_improvements = 0
    for c in to_compile:
        compiled_count += 1
        try:
            compiled, sched_stats = select_schedule(p, best_prog, c["_graph"], enabled=True)
            validate(p, compiled)
            # Only attribute physical cost to this candidate if one of S0/S1/S3 actually compiled it
            # (select_schedule includes 'original' as fallback!).
            sched_cands = {k: v for k, v in sched_stats["candidates"].items() if k != "original"}
            if sched_cands:
                best_sched_name = min(sched_cands, key=lambda k: sched_cands[k])
                c["physical_cost"] = int(sched_cands[best_sched_name])
                c["scheduler_winner"] = best_sched_name
                c["validation_status"] = "VALID_PHYSICAL"
                if len(compiled) < best_len:
                    best_prog = compiled
                    best_len = len(compiled)
                    best_winner = sched_stats["winner"]
                    physical_improvements += 1
            else:
                c["validation_status"] = "COMPILE_FAILED"
        except (ConstructionError, ValueError, KeyError, TypeError, IndexError, RecursionError):
            c["validation_status"] = "COMPILE_FAILED"
    compile_wall = time.perf_counter() - compile_t0

    bank = select_diversity_bank(all_cands, max_bank_size=max_bank_size, min_pair_distance=0.01)

    # Strip internal helper objects before serialization
    def _clean(c: dict) -> dict:
        return {k: v for k, v in c.items() if not k.startswith("_")}

    clean_all = [_clean(c) for c in all_cands]
    clean_bank = [_clean(c) for c in bank]

    dists = [c["distance_to_incumbent"] for c in clean_bank]
    mean_div = round(sum(dists) / len(dists), 4) if dists else 0.0
    max_div = round(max(dists), 4) if dists else 0.0

    validate(p, best_prog)
    assert len(best_prog) <= len(incumbent), "Non-regression invariant violated"

    report = {
        "puzzle_id": p.id,
        "arm": arm_name,
        "initial_len": len(incumbent),
        "best_instructions": best_len,
        "saved": len(incumbent) - best_len,
        "scheduler_winner": best_winner,
        "n_restarts": n_restarts,
        "lambda": penalty_lambda,
        "delta": perturb_delta,
        "penalty_mode": penalty_mode,
        "enable_plateau": enable_plateau,
        "clusters_evaluated": sum(r["clusters_evaluated"] for r in restart_records),
        "states_visited": sum(r["states_visited"] for r in restart_records),
        "plateau_moves": sum(r["plateau_moves"] for r in restart_records),
        "uphill_moves": sum(r["uphill_moves"] for r in restart_records),
        "tabu_rejections": sum(r["tabu_rejections"] for r in restart_records),
        "candidate_dags": sum(r["candidate_dags"] for r in restart_records),
        "valid_dags": len(clean_all),
        "compiled_candidates": compiled_count,
        "physical_improvements": physical_improvements,
        "bank_size": len(clean_bank),
        "valid_physical_in_bank": sum(1 for c in clean_bank if c["validation_status"] == "VALID_PHYSICAL"),
        "mean_diversity": mean_div,
        "max_diversity": max_div,
        "total_new_hubs_in_bank": len({h for c in clean_bank for h in c["new_hubs"]}),
        "total_exclusive_producers_in_bank": len({
            tuple(rec) for c in clean_bank for rec in c["dag_recipes"]
        } - {(v, op, a, b) for v, (op, a, b) in inc_graph.items()}),
        "cpp_cpu_s": round(sum(r["cpp_cpu_s"] for r in restart_records), 4),
        "compile_wall_s": round(compile_wall, 4),
        "total_wall_s": round(time.perf_counter() - t0, 4),
        "restarts": restart_records,
        "diverse_dags": clean_all,
        "bank": clean_bank,
    }
    return best_prog, report
