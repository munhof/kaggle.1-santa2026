"""Transfer exact arithmetic subgraphs between different puzzle solutions."""
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import mkdtemp

from scripts.compare_shared_paths import DATA, ROOT, Puzzle, allocate, ordered, recipes, validate, verify


def recombine(p, base, donors, max_rounds=2, max_trials=5000):
    """Try replacing live recipes with donor-puzzle recipes and import their closure."""
    validate(p, base)
    initial = set(p.starting_values)
    best = base
    moves = []
    for _ in range(max_rounds):
        own = recipes(p, best)
        sequence = ordered(initial, p.targets, own)
        if sequence is None:
            return best, moves
        uses = Counter(x for value in sequence for x in set(own[value][1:]))
        live = sorted(set(sequence), key=lambda value: (-uses[value], value))
        alternatives = defaultdict(list)
        for donor_id, donor in donors:
            if donor_id == p.id:
                continue
            for value in live:
                recipe = donor.get(value)
                if recipe is not None and recipe != own.get(value):
                    alternatives[value].append((donor_id, recipe, donor))

        winner = best
        winning_move = None
        seen = set()
        trials = 0
        for value in live:
            for donor_id, recipe, donor in alternatives[value]:
                if trials >= max_trials:
                    break
                additions = {value: recipe}
                pending = list(recipe[1:])
                feasible = True
                while pending:
                    dependency = pending.pop()
                    if dependency in initial or dependency in own or dependency in additions:
                        continue
                    donor_recipe = donor.get(dependency)
                    if donor_recipe is None:
                        feasible = False
                        break
                    additions[dependency] = donor_recipe
                    pending.extend(donor_recipe[1:])
                if not feasible:
                    continue
                key = tuple(sorted(additions.items()))
                if key in seen:
                    continue
                seen.add(key)
                trials += 1
                graph = own | additions
                order = ordered(initial, p.targets, graph)
                if order is None or len(order) >= len(winner):
                    continue
                code = allocate(p, graph, order)
                if code is None:
                    continue
                validate(p, code)
                winner = code
                winning_move = {'donor': donor_id, 'value': value,
                                'imported_values': len(additions),
                                'saved': len(best) - len(code)}
            if trials >= max_trials:
                break
        if winning_move is None:
            break
        moves.append(winning_move)
        best = winner
    return best, moves


def _load_programs(path):
    with Path(path).open() as f:
        return {row['id']: json.loads(row['program']) for row in csv.DictReader(f)}


def _live_donors(path, puzzles):
    result = []
    for puzzle_id, program in _load_programs(path).items():
        puzzle = puzzles[puzzle_id]
        graph = recipes(puzzle, program)
        sequence = ordered(set(puzzle.starting_values), puzzle.targets, graph)
        if sequence is not None:
            result.append((puzzle_id, {value: graph[value] for value in sequence}))
    return result


def main():
    baseline_path = ROOT / 'reports/target_planner_practice/portfolio.csv'
    assert verify(DATA, baseline_path) == (200, 32892)
    with DATA.open() as f:
        practice = {p.id: p for p in map(Puzzle.from_dict, csv.DictReader(f))}
    with (ROOT / 'puzzles.csv').open() as f:
        scored = {p.id: p for p in map(Puzzle.from_dict, csv.DictReader(f))}

    donors = []
    public_paths = (
        ROOT / 'reports/public_frontier_128182/submission.csv',
        ROOT / 'artifacts/submission_goodpjw_128295.csv',
    )
    donors.extend(_live_donors(public_paths[0], scored))
    donors.extend(_live_donors(public_paths[1], scored))
    for name in ('E1', 'E2', 'E3', 'E4'):
        donors.extend(_live_donors(ROOT / f'reports/four_backward_practice/{name}.csv', practice))

    bases = _load_programs(baseline_path)
    out = Path(mkdtemp(prefix='cross_puzzle_practice_', dir=ROOT / 'reports'))
    with (out / 'portfolio.csv').open('w') as pf, (out / 'comparison.csv').open('w') as cf:
        pw, cw = csv.writer(pf), csv.writer(cf)
        pw.writerow(['id', 'program'])
        cw.writerow(['id', 'baseline', 'final', 'saved', 'moves'])
        for puzzle_id, puzzle in practice.items():
            code, moves = recombine(puzzle, bases[puzzle_id], donors)
            pw.writerow([puzzle_id, json.dumps(code, separators=(',', ':'))])
            cw.writerow([puzzle_id, len(bases[puzzle_id]), len(code),
                         len(bases[puzzle_id]) - len(code),
                         json.dumps(moves, separators=(',', ':'))])
    count, total = verify(DATA, out / 'portfolio.csv')
    rows = list(csv.DictReader((out / 'comparison.csv').open()))
    wins = sum(int(row['saved']) > 0 for row in rows)
    print(f'{count} valid programs, {total} instructions, {wins} improved puzzles; output={out}')


if __name__ == '__main__':
    main()
