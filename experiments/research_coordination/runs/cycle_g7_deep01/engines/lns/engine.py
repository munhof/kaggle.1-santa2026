"""Adaptive restart portfolio over the existing native multi-target D4 DAG-LNS."""
from collections import Counter
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import resource
import subprocess
from time import process_time

from elf_calculator.constructors.elf_baselines import validate
from elf_calculator.optimizers.dag_lns_driver import (
    DagLnsConfig, _serialize_input, canonical_recipes, sha256_file,
)
from elf_calculator.optimizers.elf_partial import ordered, recipes
from scripts.experimental_recipe_transfer import checked

ROOT = Path(__file__).resolve().parents[6]
NATIVE = (ROOT / "experiments/research_coordination/runs/cycle_gemini_d4_milp"
          / "a1_d4/dag_lns_d4_multi")
VERSION = 1
RESTART_CAP = 24
MIN_NATIVE_CPU = .025
PERTURB_CAP = 5


def cpu_time():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return process_time() + usage.ru_utime + usage.ru_stime


def digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


@lru_cache(maxsize=1)
def engine_fingerprint():
    return [sha256_file(Path(__file__)), sha256_file(NATIVE)]


def compatibility(puzzle, incumbent, seed):
    return digest([VERSION, puzzle.id, puzzle.value_limit, puzzle.registers,
                   puzzle.starting_values, puzzle.targets, seed, incumbent,
                   engine_fingerprint()])


def rows_for(graph):
    return [list(row) for row in sorted(canonical_recipes(graph))]


def checked_graph(puzzle, rows):
    graph = {}
    seeds = set(puzzle.starting_values)
    for value, op, a, b in rows:
        if value in graph or value in seeds:
            raise ValueError("ingreso o productor repetido")
        if any(type(x) is not int or not 1 <= x <= puzzle.value_limit for x in (value, a, b)):
            raise ValueError("valor fuera de rango")
        if checked(op, a, b, puzzle.value_limit) != value:
            raise ValueError("productor incorrecto")
        if op in ("+", "*") and b < a:
            a, b = b, a
        graph[value] = (op, a, b)
    try:
        closure = ordered(seeds, puzzle.targets, graph)
    except KeyError as exc:
        raise ValueError("falta un productor") from exc
    if closure is None or len(closure) != len(graph):
        raise ValueError("DAG cíclico o fuera de clausura")
    return graph


def initialize(puzzle, incumbent, seed):
    validate(puzzle, incumbent)
    graph = recipes(puzzle, incumbent)
    closure = ordered(puzzle.starting_values, puzzle.targets, graph)
    base = rows_for({v: graph[v] for v in closure})
    return dict(fingerprint=compatibility(puzzle, incumbent, seed), best=base,
                working=base, seen=[digest(base)], restarts=0, idle=0,
                cpu=0.0, cpu_since_new=0.0, cpu_since_improvement=0.0)


def invoke(puzzle, graph, cfg):
    # D4-Multi understands the original driver protocol plus the two D4 flags.
    payload = _serialize_input(puzzle, graph, cfg).removesuffix("END\n")
    payload += "ENABLE_D4 1\nENABLE_D4_MULTI 1\nEND\n"
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    proc = subprocess.run([str(NATIVE)], input=payload, capture_output=True,
                          text=True, check=True, timeout=max(5, cfg.seconds * 5))
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    child_cpu = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
    result = [json.loads(line) for line in proc.stdout.splitlines() if line]
    candidates = [row for row in result if row.get("type") == "candidate"]
    summary = next((row for row in result if row.get("type") == "summary"), None)
    if summary is None:
        raise RuntimeError("D4 no produjo resumen")
    return candidates, summary, child_cpu


def restart_config(puzzle, seed, state, remaining):
    idx, idle = state["restarts"], state["idle"]
    if not idx:
        policy, delta, isolated, start = "hubs", 2, False, state["best"]
    elif idx % 4 == 0:
        policy, delta, isolated, start = "frequent", 2, False, state["best"]
    elif idx % 4 == 2:
        policy, delta, isolated, start = "hubs", PERTURB_CAP, True, state["working"]
    else:
        policy, delta, isolated, start = "random", min(2 + idle, PERTURB_CAP), False, state["working"]
    restart_seed = int(digest([seed, puzzle.id, idx])[:16], 16)
    cfg = DagLnsConfig(seconds=min(remaining, 2.0 if idle < 2 else 2.75),
                       seed=restart_seed, max_cluster_size=5 if idle >= 2 else 4,
                       beam_width=min(32, 16 + 4 * idle), max_depth=min(16, 10 + idle),
                       penalty_mode=policy, penalty_lambda=1.0, perturb_delta=delta,
                       enable_plateau=True, max_candidates_emit=40,
                       enable_d1=not isolated, enable_d2=not isolated, enable_d3=not isolated)
    return start, cfg


def step(puzzle, incumbent, seed, state, seconds):
    """Advance a checkpointed multi-start process within a requested CPU slice."""
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("presupuesto de CPU inválido")
    start = cpu_time()
    if state is None:
        current = initialize(puzzle, incumbent, seed)
    else:
        if state.get("fingerprint") != compatibility(puzzle, incumbent, seed):
            raise ValueError("checkpoint incompatible")
        current = dict(state)
    seen = set(current["seen"])
    new_dags = []
    counts = Counter()
    restart_log = []
    remaining = seconds - (cpu_time() - start)
    while remaining >= MIN_NATIVE_CPU and len(restart_log) < RESTART_CAP and current["best"]:
        initial, cfg = restart_config(puzzle, seed, current, remaining)
        old_best = len(current["best"])
        starts_best = initial == current["best"]
        graph = checked_graph(puzzle, initial)
        rows, summary, child_cpu = invoke(puzzle, graph, cfg)
        gained = []
        for item in rows:
            try:
                row = rows_for(checked_graph(puzzle, item["recipes"]))
            except (KeyError, TypeError, ValueError):
                counts["rejected"] += 1
                continue
            key = digest(row)
            if key in seen:
                counts["duplicates"] += 1
                continue
            seen.add(key)
            gained.append(row)
            new_dags.append(row)
            if len(row) < len(current["best"]):
                current["best"] = row
        working = [row for row in gained if len(row) <= len(current["best"]) + PERTURB_CAP]
        if working:
            current["working"] = working[-1]
        elif len(current["working"]) > len(current["best"]) + PERTURB_CAP:
            current["working"] = current["best"]
        current["restarts"] += 1
        current["idle"] = 0 if gained else current["idle"] + 1
        for key in ("clusters_evaluated", "states_visited", "plateau_moves", "uphill_moves",
                    "tabu_rejections", "dict_builds", "internal_restarts", "d4_multi_tries"):
            # The native process counts the initial DAG as one visit.
            value = int(summary.get(key, 0))
            counts[key] += max(0, value - 1) if key == "states_visited" else value
        counts["child_cpu"] += child_cpu
        counts["native_search_cpu"] += float(summary.get("cpu_seconds", 0.0))
        improved = len(current["best"]) < old_best
        restart_log.append(dict(seed=cfg.seed, initial=digest(initial), starts_best=starts_best,
                                requested_native_cpu=cfg.seconds, child_cpu=child_cpu,
                                penalty=cfg.penalty_mode, delta=cfg.perturb_delta, depth=cfg.max_depth,
                                beam=cfg.beam_width, d4_only=not cfg.enable_d1,
                                new_dags=len(gained), improved=improved,
                                native_visited=summary.get("states_visited", 0),
                                early_exit=(summary.get("cpu_seconds", 0.0) < .85 * cfg.seconds)))
        remaining = seconds - (cpu_time() - start)
    used = cpu_time() - start
    current["cpu"] += used
    current["cpu_since_new"] = 0 if new_dags else current["cpu_since_new"] + used
    current["cpu_since_improvement"] = (0 if any(row["improved"] for row in restart_log)
                                        else current["cpu_since_improvement"] + used)
    current["seen"] = sorted(seen)
    metrics = dict(counts, restarts=restart_log, restart_total=current["restarts"],
                   cpu_seconds=used, unique_dags_total=len(seen) - 1,
                   best_dag_nodes=len(current["best"]), idle_restarts=current["idle"],
                   cpu_since_new=current["cpu_since_new"],
                   cpu_since_improvement=current["cpu_since_improvement"],
                   state_kind="persisted_multistart_dags_and_cursor",
                   child_rss_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
    status = "exhausted" if not current["best"] else "stalled" if current["idle"] >= 3 else "running"
    return dict(state=current, states=counts["states_visited"], dags=new_dags,
                programs=[], unique=len(new_dags), status=status, metrics=metrics)
