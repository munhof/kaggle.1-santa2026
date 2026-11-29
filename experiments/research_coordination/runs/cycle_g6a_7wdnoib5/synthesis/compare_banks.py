"""Measure paired opportunity, structural cost and frontier use from frozen banks."""
import argparse
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from statistics import mean, median
import json


def measure(directory, dataset):
    bank = directory / f"{dataset}_bank.jsonl"
    attempts = directory / f"{dataset}_events.jsonl"
    with bank.open() as stream:
        rows = [json.loads(line) for line in stream]
    with attempts.open() as stream:
        events = [json.loads(line) for line in stream]
    opportunities = {(r["puzzle_id"], r["region_id"], r["constructor"]) for r in events}
    witnessed = defaultdict(set)
    by_size = defaultdict(Counter)
    for event in events:
        key = (event["puzzle_id"], event["region_id"], event["constructor"])
        if event["valid_distinct"]:
            witnessed[key].add(event["anchored"])
        by_size[event["goals"]].update(
            attempts=1, emitted=event["native_emitted"], valid=event["valid_distinct"],
        )
        by_size[event["goals"]].update(event["failures"])
    pairs = defaultdict(dict)
    groups = defaultdict(list)
    fixture = defaultdict(set)
    for r in rows:
        pid, rid, constructor, anchored = (r[k] for k in ("puzzle_id", "region_id", "constructor", "anchored"))
        key = (pid, rid, constructor)
        size = r["metrics"]["global_nodes"]
        pairs[key][anchored] = min(pairs[key].get(anchored, size), size)
        mode = f"{constructor}_{'anchored' if anchored else 'seed_only'}"
        groups[mode].append(r)
        fixture[mode].update((r["puzzle_id"], tuple(rule)) for rule in r["dag_recipes"])

    outcomes = Counter()
    paired_improvement = []
    for key in sorted(opportunities):
        result = pairs[key]
        if True in result and False in result:
            delta = result[False] - result[True]
            paired_improvement.append(delta)
            outcomes["anchored_shorter" if delta > 0 else "seed_only_shorter" if delta < 0 else "same_cost"] += 1
        elif True in result:
            outcomes["anchored_only"] += 1
        elif False in result:
            outcomes["seed_only"] += 1
        else:
            outcomes["neither"] += 1

    per_group = {}
    for mode, grouped in groups.items():
        shortest = [r["metrics"]["global_structural_savings"] for r in grouped]
        per_group[mode] = dict(
            candidates=len(grouped),
            projected=sum(r["variant"] == "projected" for r in grouped),
            frontier_used=sum(bool(r["used_frontier"]) for r in grouped),
            median_jaccard=median(r["metrics"]["jaccard_distance"] for r in grouped),
            mean_jaccard=mean(r["metrics"]["jaccard_distance"] for r in grouped),
            median_overshoot=-median(shortest),
            best_gain=max(shortest),
            same_cost=sum(delta == 0 for delta in shortest),
            sizes=dict(Counter(r["metrics"]["goals"] for r in grouped)),
            multioutput_hubs=sum(r["metrics"]["multioutput_hubs"] for r in grouped),
            unique_producers=len(fixture[mode]),
        )
    intersections = {}
    for a, b in combinations(sorted(fixture), 2):
        intersections[f"{a}--{b}"] = len(fixture[a] & fixture[b])
    coverage_labels = {frozenset(): "neither", frozenset({True}): "anchored_only",
                       frozenset({False}): "seed_only", frozenset({True, False}): "both"}
    coverage = Counter(coverage_labels[frozenset(witnessed[key])] for key in sorted(opportunities))
    return dict(potential_pairs=len(opportunities), outcomes=dict(outcomes),
                candidate_presence_before_bank_dedup=dict(coverage),
                attempted_block_sizes={size: dict(by_size[size]) for size in sorted(by_size)},
                median_paired_delta=median(paired_improvement) if paired_improvement else None,
                max_paired_delta=max(paired_improvement, default=None),
                groups=per_group, intersections=intersections)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=("practice", "scored"))
    args = parser.parse_args()
    directory = Path(__file__).resolve().parent
    print(json.dumps(measure(directory, args.dataset), indent=2))
