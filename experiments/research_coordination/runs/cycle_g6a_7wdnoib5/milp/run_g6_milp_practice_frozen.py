"""Evaluate global producer pools under the physical incumbent's strict cost cutoff."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import resource
import sys
from time import process_time
import warnings

HERE = Path(__file__).resolve().parent
CYCLE = HERE.parent
ROOT = CYCLE.parents[3]
G5 = CYCLE.parent / "cycle_gemini_s4_g5"
PRIOR = CYCLE.parent / "cycle_gemini_d4_milp"
RECOMB = CYCLE.parent / "cycle_43zo97pl/recombination"
sys.path[:0] = [str(ROOT), str(RECOMB), str(G5/"eval_milp"), str(G5/"s4_compiler")]
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from milp_backend import build_model, milp
from run_eval_s4_g5 import apply_exact, canon_set, jaccard_dist, normalize, sha256_file, trace_program
from s4_beam_compiler import s4_compile
import scipy

ARMS = {"C0": (), "C1": ("G6-A",), "C2": ("G6-B",), "C3": ("G6-A", "G6-B"),
        "Z": ("seed-A", "seed-B")}
STATUSES = {0: "OPTIMAL", 1: "TIME_LIMIT", 2: "INFEASIBLE", 3: "UNBOUNDED", 4: "OTHER"}


def checked_graph(puzzle, raw):
    seeds = set(puzzle.starting_values)
    graph = {}
    for v, op, a, b in raw:
        if any(type(x) is not int for x in (v, a, b)) or apply_exact(op, a, b, puzzle.value_limit) != v:
            raise ValueError("invalid arithmetic")
        if v in seeds:
            raise ValueError("seed has a producer")
        if v in graph:
            raise ValueError("duplicate producer")
        graph[v] = normalize(v, op, a, b)[1]
    try:
        complete = ordered(seeds, list(graph), graph)
        indices = ordered(seeds, puzzle.targets, graph)
    except KeyError as exc:
        raise ValueError("missing producer") from exc
    if complete is None or indices is None:
        raise ValueError("cycle")
    return {v: graph[v] for v in indices}


def solve_pool(puzzle, pool, cutoff, seconds):
    """Use existing SCC model with cutoff L-1, where L is physical baseline cost."""
    start = process_time()
    initial = set(puzzle.starting_values)
    info = dict(cutoff=cutoff, valid_witness=False)
    if not set(puzzle.targets) - initial:
        return None, dict(info, milp_status="SKIPPED", reason="seed targets only", milp_cpu=0.0)
    rules, objective, integer, bounds, constraint = build_model(initial, puzzle.targets, pool, cutoff)
    remaining = seconds - (process_time() - start)
    if remaining <= 0:
        return None, dict(info, milp_status="PREPROCESS_LIMIT", milp_cpu=process_time()-start)
    if not rules:
        return None, dict(info, milp_status="INFEASIBLE", reason="no eligible rule", milp_cpu=process_time()-start)
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Unrecognized options detected")
        result = milp(objective, integrality=integer, bounds=bounds, constraints=constraint,
                      options=dict(time_limit=remaining, threads=1, parallel=False, mip_rel_gap=0.0))
    graph = None
    note = None
    if result.x is not None:
        chosen = result.x[:len(rules)]
        if any(not math.isfinite(x) or min(abs(x), abs(x-1)) > 1e-5 for x in chosen):
            note = "nonintegral producer selection"
        else:
            raw = [(v, *r) for (v, r), x in zip(rules, chosen) if x > 0.5]
            try:
                if len(raw) > cutoff:
                    raise ValueError("physical cutoff exceeded")
                graph = checked_graph(puzzle, raw)
            except ValueError as exc:
                note = str(exc)
    info.update(milp_status=STATUSES.get(result.status, "OTHER"), solver_status=result.status,
                solver_message=str(result.message), milp_cpu=process_time()-start,
                valid_witness=graph is not None, invalid_witness=note)
    for key in ("mip_gap", "mip_dual_bound", "mip_node_count"):
        value = getattr(result, key, None)
        info[key] = float(value) if value is not None and math.isfinite(value) else None
    return graph, info


def graph_key(graph):
    return tuple(sorted((v, *rule) for v, rule in graph.items()))


def compile_graph(puzzle, baseline, graph):
    start = process_time()
    code, info = select_schedule(puzzle, baseline, graph)
    validate(puzzle, code)
    return code, info["winner"], dict(info, compile_cpu=process_time()-start)


def source_paths(dataset):
    paths = []
    for path in sorted((ROOT/"reports").glob("dag_lns_multistart_*/candidate_bank.jsonl")):
        meta = json.loads(path.with_name("manifest.json").read_text())
        if bool(meta["is_scored_experiment"]) == (dataset == "scored"):
            paths.append(("historical", path))
    paths.extend([
        ("historical", PRIOR/f"a1_d4/out_{dataset}/{dataset}_d4_bank.jsonl"),
        ("historical", PRIOR/f"a3_arithmetic/out_{dataset}/{dataset}_arith_bank.jsonl"),
        ("G5-A", G5/f"g5a_scaffolds/out_{dataset}/{dataset}_g5a_bank.jsonl"),
        ("G5-B", G5/f"g5b_hubs/out_{dataset}/{dataset}_g5b_bank.jsonl"),
        ("G6", CYCLE/f"synthesis/{dataset}_bank.jsonl"),
    ])
    return paths


def load_inputs(dataset, run_manifest):
    spec = run_manifest["datasets"][dataset]
    for path, expected in spec["sha256"].items():
        if sha256_file(ROOT/path) != expected:
            raise ValueError(f"Input hash differs: {path}")
    with (ROOT/spec["puzzles"]).open() as f:
        puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(f)}
    with (ROOT/spec["baseline"]).open() as f:
        baseline = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(f)}
    ids = spec["ids"]
    if len(set(ids)) != len(ids) or not set(ids) <= baseline.keys() & puzzles.keys():
        raise ValueError("Invalid cohort")
    attribution = ROOT/run_manifest["input_policy"]["source_attributions"]
    if sha256_file(attribution) != run_manifest["input_policy"]["attribution_sha256"]:
        raise ValueError("Attribution hash differs")
    with attribution.open() as f:
        excluded = {r["id"] for r in csv.DictReader(f) if r["source"] == "tkm2261"}
    if len(excluded) != 36 or set(ids) & excluded:
        raise ValueError("Forbidden IDs in experiment")
    if dataset == "scored" and not (set(ids) == puzzles.keys() == baseline.keys() and len(ids) == 97):
        raise ValueError("Scored data must be limited to 97 frozen IDs")
    return puzzles, baseline, ids


def load_banks(puzzles, ids, paths):
    by_id = defaultdict(lambda: defaultdict(dict))
    metrics = Counter()
    files = {}
    ids = set(ids)
    for label, path in paths:
        files[str(path.relative_to(ROOT))] = sha256_file(path)
        with path.open() as f:
            for line in f:
                row = json.loads(line)
                pid = row["puzzle_id"]
                if pid not in ids:
                    metrics["outside_scope"] += 1
                    continue
                family = label
                if label == "G6":
                    constructor = row["constructor"]
                    anchored = row["anchored"]
                    if constructor not in {"A", "B"} or type(anchored) is not bool:
                        raise ValueError("Unknown G6 source")
                    family = ("G6-" if anchored else "seed-") + constructor
                try:
                    graph = checked_graph(puzzles[pid], row["dag_recipes"])
                except (ValueError, TypeError, KeyError) as exc:
                    metrics[f"invalid {family}: {exc}"] += 1
                    continue
                by_id[pid][family].setdefault(graph_key(graph), (graph, row.get("region_id")))
                metrics[family] += 1
    return by_id, dict(metrics), files


def to_pool(rules):
    pool = defaultdict(list)
    for v, op, a, b in sorted(rules):
        pool[v].append((op, a, b))
    return pool


def assess_arm(puzzle, baseline, inc_graph, base_rules, direct, additional, seconds, s4_seconds, direct_cap, producer_labels=None):
    start = process_time()
    base_set = canon_set(inc_graph)
    new_by_family = defaultdict(set)
    source_records = ((key, label) for label, bank in producer_labels.items() for key in bank
                      ) if producer_labels is not None else ((key, info[1]) for key, info in additional.items())
    for key, label in source_records:
        new_by_family[label].update(rule for rule in key if rule not in base_rules)
    new_rules = set().union(*new_by_family.values())
    pool = to_pool(base_rules | new_rules)
    witness, stats = solve_pool(puzzle, pool, len(baseline)-1, seconds)
    short_direct = [(key, info) for key, info in {**additional, **direct}.items()
                    if len(key) < len(baseline)]
    short_direct.sort(key=lambda item: (len(item[0]), item[0]))
    choices = {key: (info[0], info[1], info[2])
               for key, info in short_direct[:direct_cap]}
    minimum = min([len(inc_graph), *(len(key) for key, _ in short_direct),
                   *([len(witness)] if witness is not None else [])])
    if witness is not None:
        choices[graph_key(witness)] = (witness, "MILP", None)

    winner_code = baseline
    winner_key = None
    scheduler = "original"
    witness_rows = []
    s4_used = False
    compile_cpu = 0.0
    for key, (graph, source, region) in sorted(choices.items(), key=lambda item: (len(item[0]), item[0])):
        code, winner, details = compile_graph(puzzle, baseline, graph)
        compile_cpu += details["compile_cpu"]
        if not s4_used and s4_seconds and len(graph) < len(code):
            s4_used = True
            # Keep the measured S0/S1/S3 alternatives. S4 shares the same cutoff.
            s4_started = process_time()
            try:
                alternative, s4_info = s4_compile(puzzle, graph, baseline, cpu_budget=s4_seconds)
                validate(puzzle, alternative)
                details["candidates"]["S4"] = len(alternative)
                details["s4_meta"] = s4_info
                if len(alternative) < len(code):
                    code, winner = alternative, "S4"
            except (ValueError, RuntimeError, TypeError, IndexError, KeyError) as exc:
                details["errors"]["S4"] = str(exc)
            elapsed = process_time() - s4_started
            details["compile_cpu"] += elapsed
            compile_cpu += elapsed
        if len(code) < len(winner_code):
            winner_code, winner_key, scheduler = code, key, winner
        witness_rows.append(dict(puzzle_id=puzzle.id, dag_recipes=key, dag_nodes=len(key),
                                 source=source, region_id=region, baseline_nodes=len(inc_graph),
                                 physical_steps=len(code), scheduler=winner,
                                 jaccard=jaccard_dist(base_set, set(key)),
                                 selected_new_producers=len(set(key)&new_rules), **details))
    for row in witness_rows:
        row["selected_for_export"] = row["dag_recipes"] == winner_key
        if row["selected_for_export"]:
            encoded = json.dumps(winner_code, separators=(",", ":"), ensure_ascii=False).encode()
            row["program_sha256"] = hashlib.sha256(encoded).hexdigest()

    witness_rules = set(graph_key(witness)) if witness is not None else set()
    row = dict(puzzle_id=puzzle.id, baseline_len=len(baseline), final_len=len(winner_code),
               saved=len(baseline)-len(winner_code), baseline_dag=len(inc_graph), minimal_dag=minimum,
               structural_saved=len(inc_graph)-minimum, competitive_witnesses=len(witness_rows),
               pool_rules=len(base_rules)+len(new_rules), new_producers=len(new_rules),
               new_producers_milp=len(witness_rules & new_rules),
               new_by_family={label:len(rules) for label, rules in new_by_family.items()},
               new_shared_between_families=(len(set.intersection(*new_by_family.values()))
                                            if len(new_by_family)>1 else 0),
               new_by_family_milp={label:len(rules & witness_rules) for label, rules in new_by_family.items()},
               new_producers_export=len(set(winner_key or ()) & new_rules), winner=scheduler,
               valid_dags=len(additional), compile_cpu=compile_cpu,
               mean_jaccard=sum(jaccard_dist(base_set, set(k)) for k in additional)/len(additional) if additional else None,
               cpu_s=process_time()-start, **stats)
    return winner_code, row, witness_rows


def evaluate_cohort(dataset, args, out):
    base_manifest = CYCLE/"manifest.json"
    run_manifest = json.loads(base_manifest.read_text())
    puzzles, baseline, ids = load_inputs(dataset, run_manifest)
    loaded = process_time()
    banks, bank_diagnostics, files = load_banks(puzzles, ids, source_paths(dataset))
    load_cpu = process_time()-loaded
    source_files = [Path(__file__), HERE/"test_g6_milp.py", base_manifest,
                    Path(sys.modules["milp_backend"].__file__), Path(sys.modules["run_eval_s4_g5"].__file__),
                    Path(sys.modules["s4_beam_compiler"].__file__)]
    files.update({str(p.relative_to(ROOT)): sha256_file(p) for p in source_files})
    files.update(run_manifest["datasets"][dataset]["sha256"])
    candidates = defaultdict(dict)
    results = defaultdict(list)
    witnesses = defaultdict(list)
    for index, pid in enumerate(ids, start=1):
        p, code, families = puzzles[pid], baseline[pid], banks[pid]
        inc_graph, inc_every = trace_program(p, code)
        common = {key: (g, family, region) for family in ("historical", "G5-A", "G5-B")
                  for key, (g, region) in families[family].items()}
        c0_rules = {rule for key in common for rule in key}
        c0_rules.update((v, *r) for v, rs in inc_every.items() for r in rs)
        for arm, labels in ARMS.items():
            added = {key: (g, family, region) for family in labels
                     for key, (g, region) in families[family].items()}
            final, row, dag_rows = assess_arm(p, code, inc_graph, c0_rules, common, added,
                                              args.seconds, args.s4_seconds, args.direct_cap,
                                              producer_labels={label:families[label] for label in labels})
            for i, dag_row in enumerate(dag_rows):
                dag_row["candidate_id"] = f"{dataset}/{arm}/{pid}/{i}"
            results[arm].append(row)
            witnesses[arm].extend(dag_rows)
            if row["saved"]:
                candidates[arm][pid] = final
        if index % 5 == 0 or index == len(ids):
            print(f"{dataset} {index}/{len(ids)}: "+
                  " ".join(f"{arm} {sum(r['saved'] for r in results[arm])}" for arm in ARMS), flush=True)
    summaries = {}
    for arm, rows in results.items():
        with (out/f"{arm}.csv").open("x", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(("id", "program"))
            for pid, code in candidates[arm].items():
                writer.writerow((pid, json.dumps(code, separators=(",", ":"))))
        for kind, records in (("results", rows), ("dags", witnesses[arm])):
            with (out/f"{arm}_{kind}.jsonl").open("x") as f:
                for row in records:
                    print(json.dumps(row), file=f)
        def total(key):
            return sum(r[key] for r in rows)

        def total_families(key):
            totals = Counter()
            for row in rows:
                totals.update(row[key])
            return dict(totals)
        dists = [(r["mean_jaccard"], r["valid_dags"]) for r in rows if r["valid_dags"]]
        summaries[arm] = dict(ids=len(rows), baseline=total("baseline_len"), final=total("final_len"), saved=total("saved"),
                              physical_improvements=len(candidates[arm]), structural_improvements=sum(r["structural_saved"]>0 for r in rows),
                              statuses=dict(Counter(r["milp_status"] for r in rows)),
                              schedulers=dict(Counter(r["winner"] for r in rows)),
                              valid_g6_circuits=total("valid_dags"), pool_rules=total("pool_rules"), new_producers=total("new_producers"),
                              new_producers_milp=total("new_producers_milp"), new_producers_export=total("new_producers_export"),
                              new_by_family=total_families("new_by_family"),
                              new_shared_between_families=total("new_shared_between_families"),
                              new_by_family_milp=total_families("new_by_family_milp"),
                              mean_jaccard=sum(x*y for x,y in dists)/sum(y for _,y in dists) if dists else None,
                              elapsed_cpu=total("cpu_s"), milp_cpu=total("milp_cpu"), compile_cpu=total("compile_cpu"))
    for path, expected in files.items():
        if sha256_file(ROOT/path) != expected:
            raise ValueError(f"Input changed during benchmark: {path}")
    with (out/"summary.json").open("x") as f:
        json.dump(dict(dataset=dataset, arm=summaries, bank_cpu=load_cpu, bank_diagnostics=bank_diagnostics,
                       peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss), f, indent=2)
    with (out/"manifest.json").open("x") as f:
        json.dump(dict(dataset=dataset, ids=ids, args=vars(args), python=platform.python_version(),
                       scipy=scipy.__version__, input_sha256=files,
                       output_sha256={p.name:sha256_file(p) for p in sorted(out.iterdir()) if p.is_file()},
                       cutoff="physical baseline minus 1", workers=1,
                       solver="HiGHS MILP with SCC acyclicity constraints"), f, indent=2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True, choices=("practice", "scored"))
    parser.add_argument("--seconds", type=float, default=2.0)
    parser.add_argument("--s4-seconds", type=float, default=0.7)
    parser.add_argument("--direct-cap", type=int, default=3)
    args = parser.parse_args()
    if args.seconds <= 0 or args.s4_seconds < 0 or args.direct_cap < 0:
        parser.error("invalid budget")
    out = HERE/args.dataset
    out.mkdir()
    evaluate_cohort(args.dataset, args, out)


if __name__ == "__main__":
    main()
