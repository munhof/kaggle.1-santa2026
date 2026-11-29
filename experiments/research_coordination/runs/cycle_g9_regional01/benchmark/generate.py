"""Freeze a public known-improvement corpus and evaluator-only witnesses."""
import argparse
import csv
from collections import Counter
from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_a4 import _state
from elf_calculator.optimizers.elf_partial import allocate, ordered, recipes
from scripts.global_regions import solve

HERE = Path(__file__).resolve().parent
CYCLE = HERE.parent
ROOT = CYCLE.parents[3]
OLD = ROOT / "reports/dag_lns_f6862a7f/portfolio.csv"
SPLITS = ("development", "calibration", "holdout")
SEED = 42


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def by_hash(item, seed):
    return sha256(f"g9-a1-{seed}/{item}".encode()).digest()


def partition(ids, seed):
    return {key: SPLITS[i % len(SPLITS)] for i, key in enumerate(sorted(ids, key=lambda k: by_hash(k, seed)))}


def intact_live(p, code):
    """Trace definitions rather than values, so overwrites and repeats remain distinct."""
    states = _state(p, code)
    registers = [None] * 48
    predecessors = []
    targets = set(p.targets) - set(p.starting_values)
    front = set()
    for index, (_, left, right, dest) in enumerate(code):
        predecessors.append((registers[left], registers[right]))
        registers[dest] = index
        value = states[index + 1][dest]
        if value in targets:
            targets.remove(value)
            front.add(index)
    live = set()
    while front:
        node = front.pop()
        if node not in live:
            live.add(node)
            front.update(dep for dep in predecessors[node] if dep is not None)
    return live


def compile_graph(p, graph):
    order = ordered(p.starting_values, p.targets, graph)
    if order is None:
        raise ValueError("cycle")
    code = allocate(p, graph, order)
    if code is None:
        raise ValueError("register capacity")
    validate(p, code)
    return code


def additive_chain(p, graph, root, base, factor, replace_roots=()):
    if root != base * factor or not 2 <= factor <= 13 or root > p.value_limit:
        raise ValueError("incorrect expansion")
    roots = {root, *replace_roots}
    available = set(p.starting_values) | (graph.keys() - roots)
    return {base * k: ("+", base * (k - 1), base) for k in range(2, factor + 1)
            if base * k not in available}


def certify(p, incumbent_length):
    result = solve(p.starting_values, p.targets, p.value_limit, incumbent_length, "bfs", 50000, 0.3)
    if not result["proven"] or result["path"] is None:
        raise ValueError(f"reference BFS incomplete: {p.id}")
    graph = {v: (op, a, b) for v, op, a, b in result.pop("path")}
    code = compile_graph(p, graph)
    if result["lower_bound"] != len(code):
        raise ValueError("Lower bound/witness mismatch")
    return code, dict(result, scope="full_positive_integer_arithmetic_without_register_bound",
                      witness_fits_48=True)


def difficulty(p, code, removed):
    graph = recipes(p, code)
    nodes = set(removed)
    roots = nodes.intersection(p.targets)
    for v, (_, a, b) in graph.items():
        if v not in nodes:
            roots.update({a, b} & nodes)
    consumers = Counter(d for v in nodes for d in set(graph[v][1:]))
    inputs = set(consumers) - nodes
    return dict(region_size=len(nodes), input_count=len(inputs), output_count=len(roots),
                operation_counts=dict(Counter(graph[v][0] for v in nodes)),
                shared_producers=sum(consumers[v] > 1 for v in nodes),
                destination_registers=len({r[3] for r in code}))


def create_row(key, category, p, code, shorter, proof, provenance, hint=()):
    validate(p, code)
    validate(p, shorter)
    if len(shorter) >= len(code):
        raise ValueError("missing known improvement")
    public = dict(id=key, split=None, **{"class": category}, puzzle=asdict(replace(p, id=key)), incumbent=code,
                  difficulty=difficulty(p, code, hint))
    if hint:
        public["region_hints"] = [sorted(hint)]
    witness = dict(id=key, program=shorter, proof=proof, provenance=provenance,
                   known_savings=len(code) - len(shorter))
    return public, witness


def synthetic():
    configs = ((2, (6,)), (3, (6, 7)), (2, (5, 8)), (4, (8,)), (2, (8, 9)), (3, (10,)))
    for i, (seed, units) in enumerate(configs):
        key = f"known_A{i+1:02d}"
        p = Puzzle(key, [seed], [n * seed for n in units], max(units) * seed + 5)
        graph = additive_chain(p, {}, max(p.targets), seed, max(units))
        code = compile_graph(p, graph)
        shorter, proof = certify(p, len(code))
        assert len(intact_live(p, code)) == len(code)
        yield create_row(key, "A", p, code, shorter, proof, {"kind": "local_synthetic"}, graph.keys())


def load_portfolio(path):
    with path.open() as stream:
        return {r["id"]: json.loads(r["program"]) for r in csv.DictReader(stream)}


def historical_pairs(puzzles, before, after, counts=6):
    choices = []
    for pid in sorted(before.keys() & after.keys(), key=lambda k: by_hash(k, SEED)):
        a, b = before[pid], after[pid]
        if len(a) <= len(b):
            continue
        p = puzzles[pid]
        old, new = recipes(p, a), recipes(p, b)
        old_live = ordered(p.starting_values, p.targets, old)
        new_live = ordered(p.starting_values, p.targets, new)
        if len(old_live) > len(new_live):
            choices.append((pid, a, b, len(old_live) - len(new_live)))
    if len(choices) < counts:
        raise ValueError("insufficient historical pairs")
    # Span source size and known gap with deterministic round-robin positions.
    choices.sort(key=lambda x: (len(x[1]), x[3], by_hash(x[0], SEED)))
    return [choices[i * (len(choices) - 1) // (counts - 1)] for i in range(counts)]


def degradations(puzzles, portfolio, excluded):
    bands = [(5, 6), (7, 8), (9, 10), (11, 12)]
    chosen = [[], [], [], []]
    used = set(excluded)
    order = sorted(portfolio.keys() - used, key=lambda k: by_hash(k, SEED))
    for pid in order:
        p, witness = puzzles[pid], portfolio[pid]
        raw = recipes(p, witness)
        live = ordered(p.starting_values, p.targets, raw)
        original = {value: raw[value] for value in live}
        candidates = []
        for v, (op, left, right) in original.items():
            if op != "*":
                continue
            for base, factor in ((left, right), (right, left)):
                if not 6 <= factor <= 13:
                    continue
                extra = [w for w in range(2, factor) if original.get(w * base) in (("*", base, w), ("*", w, base))]
                options = [(), *((w * base,) for w in extra)]
                for replacement in options:
                    add = additive_chain(p, original, v, base, factor, replacement)
                    if not 5 <= len(add) <= 12:
                        continue
                    for i, (lo, hi) in enumerate(bands):
                        if len(chosen[i]) < 3 and lo <= len(add) <= hi:
                            candidates.append((i, v, add, bool(replacement)))
        # Favor at least one shared-consumer example when a band still lacks one.
        candidates.sort(key=lambda x: (len(chosen[x[0]]), not x[3], len(x[2]), x[1]))
        for i, root, add, paired in candidates:
            try:
                code = compile_graph(p, original | add)
            except (ValueError, KeyError):
                continue
            if len(code) <= len(witness) or len(intact_live(p, code)) != len(code):
                continue
            projected = recipes(p, code)
            if any(projected.get(v) != r for v, r in add.items()):
                continue
            public, private = create_row(f"known_B{i*3+len(chosen[i])+1:02d}", "B", p, code, witness,
                                         dict(kind="known_valid_shorter", removed_producers=sorted(add),
                                              degradation="paired_multiplicative_to_additive" if paired else "multiplicative_to_additive",
                                              no_dead_emissions=True, replaced_root=root,
                                              original_reachable_graph=[[v, *r] for v, r in original.items()]),
                                         {"kind": "own_practice", "source_id": pid}, add.keys())
            chosen[i].append((public, private))
            used.add(pid)
            break
        if all(len(bucket) == 3 for bucket in chosen):
            break
    if any(len(bucket) != 3 for bucket in chosen):
        raise ValueError(f"insufficient connected degradations: {[len(x) for x in chosen]}")
    for bucket in chosen:
        split = partition([p["id"] for p, _ in bucket], SEED)
        for row, witness in bucket:
            row["split"] = split[row["id"]]
            yield row, witness


def main(out):
    started = process_time()
    parent_manifest = CYCLE / "manifest.json"
    manifest = json.loads(parent_manifest.read_text())
    practice = manifest["datasets"]["practice"]
    puzzles_path, after_path = (ROOT / practice[k] for k in ("puzzles", "baseline"))
    with puzzles_path.open() as stream:
        puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(stream)}
    before, after = load_portfolio(OLD), load_portfolio(after_path)
    pairs = historical_pairs(puzzles, before, after)
    old_source, new_source = [
        dict(path=str(path.relative_to(ROOT)), sha256=digest(path)) for path in (OLD, after_path)
    ]
    groups = list(synthetic()) + list(degradations(puzzles, after, {p[0] for p in pairs}))
    c_rows = []
    for i, (pid, old, new, delta) in enumerate(pairs, 1):
        p = puzzles[pid]
        provenance = dict(kind="own_historical_pair", source_id=pid, incumbent=old_source, witness=new_source)
        c_rows.append(create_row(f"known_C{i:02d}", "C", p, old, new,
                                 dict(kind="known_valid_shorter", logical_gain=delta), provenance))
    groups.extend(c_rows)
    for cls in ("A", "C"):
        split = partition([p["id"] for p, _ in groups if p["class"] == cls], SEED)
        for row, _ in groups:
            if row["class"] == cls:
                row["split"] = split[row["id"]]
    for row, witness in groups:
        if row["class"] == "B":
            witness["provenance"]["witness"] = new_source
    for name, j in (("public.jsonl", 0), ("witnesses.jsonl", 1)):
        with (out / name).open("x") as stream:
            for pair in groups:
                print(json.dumps(pair[j], separators=(",", ":")), file=stream)
    sources = (parent_manifest, puzzles_path, after_path, OLD, Path(__file__),
               Path(__file__).with_name("test_generate.py"), ROOT / "scripts/global_regions.py")
    output_hashes = {name: digest(out / name) for name in ("public.jsonl", "witnesses.jsonl")}
    definitions = dict(seed=SEED, inputs={str(p.relative_to(ROOT)):digest(p) for p in sources},
                       artifacts=output_hashes, cases=[{k: r[k] for k in ("id", "class", "split", "difficulty")}
                                                       for r, _ in groups], cpu=process_time() - started,
                       access={"engine": "public.jsonl only", "evaluation": "witnesses.jsonl"},
                       holdout_grouping="unique source puzzle; stratify B by four region-size bands")
    with (out / "manifest.json").open("x") as stream:
        json.dump(definitions, stream, indent=2)
    print(json.dumps(dict(cases=len(groups), cpu=definitions["cpu"], artifacts=output_hashes)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    main(args.output.resolve())
