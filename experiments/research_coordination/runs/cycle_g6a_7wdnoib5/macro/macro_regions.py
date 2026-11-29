"""Extract complete, closed replacement contracts from incumbent value DAGs."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from math import gcd
from pathlib import Path
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered, recipes


BLOCK_SIZES = (2, 4, 8, 12)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def signature(value):
    return hashlib.sha256(json.dumps(value, separators=(',', ':')).encode()).hexdigest()


def dag_order(initial, targets, graph):
    try:
        result = ordered(initial, sorted(targets), graph)
    except KeyError as error:
        raise ValueError(f'Dependencia sin productor: {error.args[0]}') from error
    if result is None:
        raise ValueError('Ciclo en el DAG original')
    return result


def choose_frontier(initial, survivor, incoming_edges, outputs, limit):
    available = initial | survivor
    hits = Counter(operand for operand, _ in incoming_edges if operand in survivor)

    def rank(value):
        # Availability here is abstract and accompanied by a paid producer DAG.
        support = 0
        for target in outputs:
            support += (
                abs(target - value) in available
                or target + value in available
                or (target % value == 0 and target // value in available)
                or (value % target == 0 and value // target in available)
                or (value * target <= limit and value * target in available)
            )
        distance = min(abs(value - target).bit_length() for target in outputs)
        return -support, -hits[value], distance, value

    count = min(8, 48 - len(initial))
    connected = sorted(hits, key=rank)[:count // 2]
    others = sorted(survivor - set(connected), key=rank)
    return sorted(connected + others[:count - len(connected)])


def _region(puzzle, graph, selected, initial, incumbent, surviving, style, graph_hash):
    survivor = set(surviving)
    removed = set(incumbent) - survivor
    outputs = sorted(selected - survivor - initial)
    if not outputs:
        return None
    incoming_edges = sorted({
        (operand, consumer)
        for consumer in removed
        for operand in graph[consumer][1:]
        if operand not in removed
    })
    outgoing_edges = sorted({
        (operand, consumer)
        for consumer in survivor
        for operand in graph[consumer][1:]
        if operand in removed
    })
    if outgoing_edges:
        raise ValueError('Partición inválida del incumbente')
    frontier = choose_frontier(initial, survivor, incoming_edges, outputs, puzzle.value_limit)
    producer_uses = Counter(
        operand for consumer in removed for operand in set(graph[consumer][1:])
    )
    block_goals = sorted(selected)
    return dict(
        puzzle_id=puzzle.id,
        region_id=signature([puzzle.id, graph_hash, block_goals]),
        goals=block_goals,
        outputs=outputs,
        survivor=[[value, *graph[value]] for value in incumbent if value in survivor],
        removed=[[value, *graph[value]] for value in incumbent if value in removed],
        frontier=frontier,
        incoming=sorted({operand for operand, _ in incoming_edges}),
        incoming_edges=[list(edge) for edge in incoming_edges],
        outgoing_edges=[list(edge) for edge in outgoing_edges],
        incumbent_dag_sha256=graph_hash,
        metrics=dict(
            strategy=style,
            block_size=len(selected),
            output_count=len(outputs),
            removed_producers=len(removed),
            survivor_producers=len(survivor),
            frontier_values=len(frontier),
            shared_removed_producers=sum(producer_uses[value] > 1 for value in removed),
            multiplicative_removed_producers=sum(graph[value][0] in ('*', '/') for value in removed),
        ),
    )


def extract_region(puzzle, graph, block, style='explicit'):
    """Preserve the exact ancestry of every goal outside the block."""
    initial = set(puzzle.starting_values)
    goals = set(puzzle.targets) - initial
    selected = set(block)
    if not (2 <= len(selected) <= 12 and len(selected) == len(block) and selected <= goals):
        raise ValueError('Bloque inválido de metas construidas')
    incumbent = dag_order(initial, goals, graph)
    surviving = dag_order(initial, goals - selected, graph)
    graph_hash = signature([[value, *graph[value]] for value in incumbent])
    return _region(puzzle, graph, selected, initial, incumbent, surviving, style, graph_hash)


def regions_for_puzzle(puzzle, graph, block_sizes=BLOCK_SIZES):
    initial = set(puzzle.starting_values)
    goals = sorted(set(puzzle.targets) - initial)
    if len(goals) < 2:
        return []
    incumbent = dag_order(initial, goals, graph)
    graph_hash = signature([[value, *graph[value]] for value in incumbent])
    closure = {goal: set(dag_order(initial, [goal], graph)) for goal in goals}
    owner_count = Counter(value for cone in closure.values() for value in cone)
    private = {goal: sum(owner_count[v] == 1 for v in cone) for goal, cone in closure.items()}
    multiplicative = {v for v in incumbent if graph[v][0] in ('*', '/')}
    depth = {}
    for value in incumbent:
        _, a, b = graph[value]
        depth[value] = 1 + max(depth.get(a, 0), depth.get(b, 0))
    by_depth = sorted(goals, key=lambda goal: (depth[goal], goal))
    by_private = sorted(goals, key=lambda goal: (-private[goal], -len(closure[goal]), goal))
    by_overlap, by_products = {}, {}
    for center in goals:
        def overlap(goal):
            shared = closure[center] & closure[goal]
            return -len(shared), -private[goal], goal

        def products(goal):
            shared = closure[center] & closure[goal] & multiplicative
            return -len(shared), -gcd(center, goal).bit_length(), -private[goal], goal

        neighbors = [goal for goal in goals if goal != center]
        by_overlap[center] = [center, *sorted(neighbors, key=overlap)]
        by_products[center] = [center, *sorted(neighbors, key=products)]

    selected_by_size = []
    for size in sorted({min(s, len(goals)) for s in block_sizes}):
        proposals = {'private': [by_private[:size]],
                     'connections': [by_overlap[g][:size] for g in goals],
                     'multiplicative': [by_products[g][:size] for g in goals],
                     'scaffold': [by_depth[i:i + size] for i in range(len(goals) - size + 1)]}
        ranks = {}
        for kind, blocks in proposals.items():
            for block in blocks:
                key = tuple(sorted(block))
                if key in ranks:
                    continue
                choices = set(key)
                outside = set().union(*(closure[g] for g in goals if g not in choices))
                deleted = set(incumbent) - outside
                outputs = choices - outside
                shared = sum(owner_count[v] > 1 for v in deleted)
                # Include useful global savings potential and favour simultaneously
                # missing outputs over a long rebuild of just one goal.
                rank = (-min(2, len(outputs)), -len(deleted), -shared, key)
                ranks[key] = (rank, kind, outside)
        ordered_blocks = sorted(ranks, key=lambda k: ranks[k][0])
        best = ordered_blocks[0]
        secondary = next((key for key in ordered_blocks[1:] if ranks[key][1] != ranks[best][1]),
                         ordered_blocks[1] if len(ordered_blocks) > 1 else None)
        selected_by_size.append([key for key in (best, secondary) if key is not None])
        selected_by_size[-1] = [
            _region(puzzle, graph, set(key), initial, incumbent,
                    ranks[key][2], ranks[key][1], graph_hash)
            for key in selected_by_size[-1]
        ]
    # First representatives across all requested sizes, then the alternates.
    return [variants[i] for i in range(2) for variants in selected_by_size
            if i < len(variants) and variants[i] is not None]


def extract_dataset(root, shared, dataset, out):
    spec = shared['datasets'][dataset]
    paths = {key: root / spec[key] for key in ('puzzles', 'baseline', 'ids_file')}
    for name, expected in spec['sha256'].items():
        if digest(root / name) != expected:
            raise ValueError(f'Hash distinto en {name}')
    ids = json.loads(paths['ids_file'].read_text())['selected_ids']
    if ids != spec['ids'] or len(set(ids)) != len(ids):
        raise ValueError('La cohorte no coincide con el manifiesto')
    if set(ids) & set(shared['input_policy']['excluded_ids']):
        raise ValueError('La cohorte contiene un ID excluido')
    allowed = set(ids)
    puzzles, programs = {}, {}
    with paths['puzzles'].open(newline='') as handle:
        for row in csv.DictReader(handle):
            if row['id'] in allowed:
                puzzles[row['id']] = Puzzle.from_dict(row)
    with paths['baseline'].open(newline='') as handle:
        for row in csv.DictReader(handle):
            if row['id'] in allowed:
                programs[row['id']] = json.loads(row['program'])
    if set(puzzles) != allowed or set(programs) != allowed:
        raise ValueError('Faltan puzzles o programas')
    total, sizes, styles, empty = Counter(), Counter(), Counter(), []
    cpu_start = process_time()
    bank_path = out / f'{dataset}_regions.jsonl'
    with bank_path.open('x') as handle:
        for puzzle_id in ids:
            puzzle, program = puzzles[puzzle_id], programs[puzzle_id]
            validate(puzzle, program)
            graph = recipes(puzzle, program)
            regions = regions_for_puzzle(puzzle, graph, shared['protocol']['block_sizes'])
            if not regions:
                empty.append(puzzle_id)
            for region in regions:
                handle.write(json.dumps(region, separators=(',', ':')) + '\n')
                total.update({key: value for key, value in region['metrics'].items() if key != 'strategy'})
                sizes[len(region['goals'])] += 1
                styles[region['metrics']['strategy']] += 1
    return dict(puzzles=len(ids), regions=sum(sizes.values()), by_size=dict(sizes), by_strategy=dict(styles),
                sums={key: total[key] for key in ('block_size', 'output_count', 'removed_producers',
                                                  'survivor_producers', 'frontier_values',
                                                  'shared_removed_producers', 'multiplicative_removed_producers')},
                without_regions=empty, cpu_seconds=process_time() - cpu_start,
                bank_sha256=digest(bank_path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parent)
    options = parser.parse_args()
    shared_path = Path(__file__).resolve().parents[1] / 'manifest.json'
    shared = json.loads(shared_path.read_text())
    root = Path.cwd()
    options.output.mkdir(parents=True, exist_ok=True)
    results = {dataset: extract_dataset(root, shared, dataset, options.output)
               for dataset in shared['phase_order']}
    with (options.output / 'summary.json').open('x') as handle:
        json.dump(results, handle, indent=2)
    inputs = [shared_path, Path(__file__).resolve(), Path(__file__).with_name('test_macro_regions.py').resolve(),
              root / 'elf_calculator/optimizers/elf_partial.py',
              root / 'elf_calculator/constructors/elf_baselines.py']
    with (options.output / 'manifest.json').open('x') as handle:
        json.dump(dict(inputs={str(path.relative_to(root)): digest(path) for path in inputs},
                       outputs=results, block_sizes=shared['protocol']['block_sizes'],
                       max_frontier=8, max_blocks_per_size=2), handle, indent=2)
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
