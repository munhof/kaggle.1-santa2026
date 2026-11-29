"""Select witnessed G9 grafts that contribute complementary producer rules."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
from itertools import combinations
import json
from pathlib import Path
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from region_integration import _live_graph, _parse_path, recombine
from scripts.global_regions import signature

HERE = Path(__file__).resolve().parent
RUN = HERE.parent
ROOT = RUN.parents[3]


def canonical(graph):
    return frozenset(
        (v, op, *sorted((a, b))) if op in "+*" else (v, op, a, b)
        for v, (op, a, b) in graph.items()
    )


def candidates_for(puzzle, original, rows):
    baseline = canonical(_live_graph(puzzle, original))
    unique, invalid = {}, []
    count = 0
    for row in rows:
        if row["method"] != "G9":
            continue
        if row["puzzle_id"] != puzzle.id or row["baseline"] != len(original):
            raise ValueError("G9 row bound to another incumbent")
        for trial in row.get("attempts", []):
            evaluation = trial.get("evaluation")
            if trial["status"] != "SAT" or not evaluation:
                continue
            count += 1
            try:
                graph = _parse_path(
                    puzzle, puzzle.starting_values, puzzle.targets, evaluation["graph"])
                if len(graph) > len(baseline):
                    raise ValueError("candidate increases producer count")
                if len(graph) != len(evaluation["graph"]):
                    raise ValueError("candidate has non-live producers")
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                invalid.append(dict(region=trial.get("region", {}).get("region_id"), error=str(exc)))
                continue
            key = canonical(graph)
            if key != baseline:
                unique.setdefault(key, [[v, *rule] for v, rule in graph.items()])
    keys = sorted(unique, key=lambda key: (len(key), sorted(key)))
    novel = {key: key - baseline for key in keys}
    eligible = [(a, b) for a, b in combinations(keys, 2)
                if novel[a] - novel[b] and novel[b] - novel[a]]
    selected = {key for pair in eligible for key in pair}
    status = "eligible" if eligible else ("fewer_than_two_distinct_grafts" if len(keys) < 2
                                          else "producer_union_already_available")
    report = dict(status=status, graft_rows=count, distinct_grafts=len(keys), invalid=invalid,
                  eligible_pairs=len(eligible), bank_grafts=len(selected),
                  new_rules=len(set().union(*(novel[key] for key in selected))),
                  graph_hashes=[signature(sorted(key)) for key in keys])
    return [unique[key] for key in keys if key in selected or not eligible], report


def _read_jsonl(path):
    with path.open() as stream:
        return [json.loads(line) for line in stream if line.strip()]


def _read_csv(path):
    with path.open(newline="") as stream:
        return {r["id"]: r for r in csv.DictReader(stream)}


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_frozen(dataset, sources):
    root_manifest = RUN / "manifest.json"
    manifest = json.loads(root_manifest.read_text())
    spec = manifest["datasets"][dataset]
    cohorts = RUN / "cohorts.json"
    sample = json.loads(cohorts.read_text())[dataset]["ids"]
    if (set(sample) & set(manifest["excluded"])
            or not set(sample) <= set(spec["ids"])):
        raise ValueError("case list outside frozen eligible cohort")
    if dataset == "scored":
        promotion = RUN / "promotion.json"
        if not json.loads(promotion.read_text())["promoted"]:
            raise ValueError("P3 promotion criterion unmet")
    for path in (spec["baseline"], spec["puzzles"]):
        if _digest(ROOT / path) != manifest["sha256"][path]:
            raise ValueError(f"baseline or puzzle hash changed: {path}")
    sequences = _read_csv(ROOT / spec["baseline"])
    puzzles = _read_csv(ROOT / spec["puzzles"])
    cases = [dict(id=pid, puzzle=puzzles[pid], incumbent=json.loads(sequences[pid]["program"]),
                  split=dataset) for pid in sample]
    public_hash = hashlib.sha256(json.dumps(cases,sort_keys=True).encode()).hexdigest()
    by_id = defaultdict(list)
    meta_paths = [root_manifest, cohorts, ROOT / spec["baseline"], ROOT / spec["puzzles"]]
    for source in sources:
        source_manifest = source.with_name("manifest.json")
        plan = json.loads(source_manifest.read_text())
        if (plan["parameters"]["phase"] != dataset or plan["cases"] != sample
                or plan["public_inputs_hash"] != public_hash):
            raise ValueError("results manifest differs from frozen baseline/cohort")
        rows = _read_jsonl(source)
        expected = {(pid, method) for pid in sample for method in plan["parameters"]["methods"]}
        found = {(row["puzzle_id"], row["method"]) for row in rows}
        if expected != found or len(found) != len(rows):
            raise ValueError("missing or duplicate result rows")
        for row in rows:
            if row["split"] != dataset or row["id"] != row["puzzle_id"]:
                raise ValueError("result does not match declared puzzle/phase")
            by_id[row["puzzle_id"]].append(dict(row, dataset=dataset, source=str(source)))
        meta_paths.extend((source,source_manifest))
    if dataset == "scored":
        meta_paths.append(promotion)
    return cases, by_id, meta_paths, public_hash


def run(dataset, sources, output, seconds):
    cases, by_id, meta_paths, _ = load_frozen(dataset, sources)
    sample = [r["id"] for r in cases]
    output.mkdir()
    meta_paths.extend([Path(__file__), HERE / "region_integration.py", HERE / "test_selective_m2.py"])
    with (output / "manifest.json").open("x") as stream:
        json.dump(dict(dataset=dataset, cases=sample, m2_cpu_budget_per_puzzle=seconds,
                       inputs_sha256={str(p.resolve().relative_to(ROOT)): _digest(p) for p in meta_paths}), stream,
                  indent=2)
    totals = Counter()
    with (output / "results.jsonl").open("x") as events, (output / "improved.csv").open("x", newline="") as programs:
        writer = csv.writer(programs)
        writer.writerow(("id", "program"))
        for case in cases:
            started = process_time()
            pid = case["id"]
            p = Puzzle.from_dict(case["puzzle"])
            original = case["incumbent"]
            candidates, evidence = candidates_for(p, original, by_id[pid])
            best_direct = original
            for row in by_id[pid]:
                if (code := row.get("program")) is not None:
                    validate(p, code)
                    if len(code) < len(best_direct):
                        best_direct = code
            best = best_direct
            model = None
            graph = None
            extra = {}
            if evidence["eligible_pairs"]:
                result = recombine(p, original, candidates, seconds=seconds, s4_seconds=.1)
                model, graph = result["model"], result["graph"]
                if len(result["program"]) < len(best):
                    best = result["program"]
                if graph is not None:
                    extra = {k: result[k] for k in (
                        "scheduler_lengths", "winner", "compile_cpu_seconds")}
            validate(p, best)
            saved = len(best_direct) - len(best)
            if saved:
                writer.writerow((pid, json.dumps(best, separators=(",", ":"))))
            cpu = process_time() - started
            event = dict(puzzle_id=pid, baseline=len(original), incumbent_direct=len(best_direct),
                         physical_after=len(best), marginal_physical_savings=saved, model=model,
                         graph=graph, model_cpu_seconds=model.get("cpu_seconds", 0) if model else 0,
                         evaluation_cpu_seconds=cpu, **evidence, **extra)
            events.write(json.dumps(event, separators=(",", ":")) + "\n")
            totals.update(puzzles=1, **{evidence["status"]: 1}, graft_rows=evidence["graft_rows"],
                          distinct_grafts=evidence["distinct_grafts"], marginal_physical_savings=saved,
                          cpu_seconds=cpu, model_cpu_seconds=event["model_cpu_seconds"])
    with (output / "summary.json").open("x") as stream:
        json.dump(dict(dataset=dataset, **totals), stream, indent=2)
    print(dataset, dict(totals), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=("practice", "scored"))
    parser.add_argument("source", type=Path, nargs="+")
    parser.add_argument("--output", required=True)
    parser.add_argument("--seconds", type=float, default=1.)
    args = parser.parse_args()
    output = HERE / args.output
    if output.parent != HERE or output.name in (".", "..") or not 0 < args.seconds <= 1:
        parser.error("select a new output name under integration and a budget in (0,1]")
    run(args.dataset, args.source, output, args.seconds)


if __name__ == "__main__":
    main()
