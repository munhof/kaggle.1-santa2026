"""Try coordinated two-recipe transfers from the same donor puzzle."""
import csv
import json
from itertools import combinations
from pathlib import Path
from tempfile import mkdtemp

from scripts.compare_shared_paths import DATA, ROOT, Puzzle, allocate, ordered, recipes, validate, verify
from scripts.cross_puzzle_recombine import _live_donors, _load_programs


def _transfer(root, donor, own, initial):
    recipe = donor.get(root)
    if recipe is None:
        return None
    additions = {root: recipe}
    pending = list(recipe[1:])
    while pending:
        value = pending.pop()
        if value in initial or value in own or value in additions:
            continue
        dependency_recipe = donor.get(value)
        if dependency_recipe is None:
            return None
        additions[value] = dependency_recipe
        pending.extend(dependency_recipe[1:])
    return additions


def _allocate_candidate(p, graph, order):
    code = allocate(p, graph, order)
    if code is not None:
        return code
    # The fixed DAG order can exceed the register limit even when another
    # schedule can evict and rebuild values. Try the existing register-aware compiler.
    from scripts.tail_cross import compile_graph
    entry = list(p.starting_values) + [None] * (48 - len(p.starting_values))
    for reorder in (False, True):
        try:
            code, _ = compile_graph(entry, p.targets, graph, weighted=False, reorder=reorder)
            validate(p, code)
            return code
        except (ValueError, KeyError, IndexError, TypeError):
            continue
    return None


def recombine_segments(p, base, donors, max_trials=3000, max_roots=16, stats=None):
    """Jointly replace two live recipes when their donor closures share work."""
    counts = stats if stats is not None else {}
    counts.update(donor_graphs=0, matched_roots=0, shared_groups=0,
                  valid_graphs=0, shorter_candidates=0, register_fallbacks=0,
                  fallback_successes=0, trials=0)
    validate(p, base)
    initial = set(p.starting_values)
    best = base
    moves = []
    own = recipes(p, best)
    sequence = ordered(initial, p.targets, own)
    if sequence is None:
        return best, moves
    live = set(sequence)
    uses = {}
    for value in live:
        uses[value] = sum(operand == value for node in live for operand in set(own[node][1:]))

    winner = best
    winning_move = None
    seen = set()
    trials = 0
    for donor_id, donor in donors:
        if donor_id == p.id:
            continue
        counts['donor_graphs'] += 1
        patches = []
        for value in live & donor.keys():
            if donor[value] == own.get(value):
                continue
            patch = _transfer(value, donor, own, initial)
            if patch is not None:
                patches.append((value, patch))
        counts['matched_roots'] += len(patches)
        # Keep likely useful roots first; large donor graphs can share many values.
        patches.sort(key=lambda item: (-uses[item[0]], len(item[1]), item[0]))
        patches = patches[:max_roots]
        for (left, left_patch), (right, right_patch) in combinations(patches, 2):
            if trials >= max_trials:
                break
            shared = (set(left_patch) - {left}) & (set(right_patch) - {right})
            if not shared:
                continue
            counts['shared_groups'] += 1
            combined = dict(left_patch)
            if any(value in combined and combined[value] != recipe
                   for value, recipe in right_patch.items()):
                continue
            combined.update(right_patch)
            key = tuple(sorted(combined.items()))
            if key in seen:
                continue
            seen.add(key)
            trials += 1
            counts['trials'] = trials
            graph = own | combined
            order = ordered(initial, p.targets, graph)
            if order is None:
                continue
            counts['valid_graphs'] += 1
            if len(order) >= len(winner):
                continue
            counts['shorter_candidates'] += 1
            code = allocate(p, graph, order)
            if code is None:
                counts['register_fallbacks'] += 1
                code = _allocate_candidate(p, graph, order)
                if code is not None:
                    counts['fallback_successes'] += 1
            if code is None:
                continue
            if len(code) >= len(winner):
                continue
            validate(p, code)
            winner = code
            winning_move = {'donor': donor_id, 'values': sorted((left, right)),
                            'shared_imports': sorted(shared),
                            'imported_values': len(combined), 'saved': len(best) - len(code)}
        if trials >= max_trials:
            break
    if winning_move is not None:
        moves.append(winning_move)
        best = winner
    return best, moves


def main():
    baseline_path = ROOT / 'reports/cross_puzzle_practice_8j8f10qr/portfolio.csv'
    assert verify(DATA, baseline_path) == (200, 32819)
    with DATA.open() as f:
        practice = {p.id: p for p in map(Puzzle.from_dict, csv.DictReader(f))}
    with (ROOT / 'puzzles.csv').open() as f:
        scored = {p.id: p for p in map(Puzzle.from_dict, csv.DictReader(f))}
    donors = _live_donors(ROOT / 'reports/public_frontier_128182/submission.csv', scored)
    donors += _live_donors(ROOT / 'artifacts/submission_goodpjw_128295.csv', scored)
    for name in ('E1', 'E2', 'E3', 'E4'):
        donors += _live_donors(ROOT / f'reports/four_backward_practice/{name}.csv', practice)
    bases = _load_programs(baseline_path)
    out = Path(mkdtemp(prefix='cross_puzzle_segments_practice_', dir=ROOT / 'reports'))
    stats_total = {key: 0 for key in ('donor_graphs', 'matched_roots', 'shared_groups',
                                      'valid_graphs', 'shorter_candidates', 'register_fallbacks',
                                      'fallback_successes', 'trials')}
    with (out / 'portfolio.csv').open('w') as pf, (out / 'comparison.csv').open('w') as cf:
        pw, cw = csv.writer(pf), csv.writer(cf)
        pw.writerow(['id', 'program'])
        cw.writerow(['id', 'baseline', 'final', 'saved', 'moves', 'search_stats'])
        for puzzle_id, puzzle in practice.items():
            stats = {}
            code, moves = recombine_segments(puzzle, bases[puzzle_id], donors, stats=stats)
            pw.writerow([puzzle_id, json.dumps(code, separators=(',', ':'))])
            cw.writerow([puzzle_id, len(bases[puzzle_id]), len(code),
                         len(bases[puzzle_id]) - len(code),
                         json.dumps(moves, separators=(',', ':')),
                         json.dumps(stats, separators=(',', ':'))])
            for key in stats_total:
                stats_total[key] += stats[key]
    count, total = verify(DATA, out / 'portfolio.csv')
    rows = list(csv.DictReader((out / 'comparison.csv').open()))
    wins = sum(int(row['saved']) > 0 for row in rows)
    with (out / 'search_stats.json').open('w') as f:
        json.dump(stats_total, f, indent=2)
    print(f'{count} valid programs, {total} instructions, {wins} improved puzzles; '
          f'search={stats_total}; output={out}')


if __name__ == '__main__':
    main()
