"""Practice-only search for groups of targets sharing scaled differences."""
import csv
import json
import math
from pathlib import Path
from tempfile import mkdtemp

from scripts.compare_shared_paths import DATA, ROOT, Puzzle, allocate, ordered, recipes, validate, verify


def scaled_target_groups(targets, max_coefficient=8, min_targets=3):
    """Find target groups of the form pivot + scale * coefficient."""
    values = sorted(set(targets))
    found = set()
    for pivot in values:
        diffs = [value - pivot for value in values if value != pivot]
        if len(diffs) < min_targets - 1:
            continue
        scales = {math.gcd(abs(a), abs(b)) for i, a in enumerate(diffs)
                  for b in diffs[:i]}
        for scale in scales:
            if scale < 2:
                continue
            members = tuple((value, (value - pivot) // scale) for value in values
                            if value != pivot and (value - pivot) % scale == 0
                            and abs((value - pivot) // scale) <= max_coefficient)
            if len(members) + 1 >= min_targets:
                found.add((pivot, scale, members))
    return sorted(found, key=lambda row: (-len(row[2]), row[1], row[0]))


def _one_step(values, limit):
    result = {}
    ordered_values = sorted(values)
    for i, a in enumerate(ordered_values):
        for b in ordered_values[:i + 1]:
            for value, recipe in ((a + b, ('+', a, b)), (a - b, ('-', a, b)),
                                  (a * b, ('*', a, b)),
                                  (a // b if a % b == 0 else 0, ('/', a, b))):
                if 0 < value <= limit and value not in values:
                    result.setdefault(value, recipe)
    return result


def optimize(p, base, max_coefficient=8, max_groups=128):
    best = base
    initial = set(p.starting_values)
    targets = set(p.targets) - initial
    if len(targets) < 3:
        return best, []
    moves = []
    for _ in range(3):
        graph = recipes(p, best)
        groups = scaled_target_groups(targets, max_coefficient)
        if not groups:
            break
        groups = groups[:max_groups]
        # A donor must be independent of every target whose recipe is replaced.
        cones = {t: set(ordered(initial, [t], graph)) for t in targets}
        for pivot, scale, members in groups:
            changed_targets = {t for t, _ in members}
            if cones[pivot] & changed_targets:
                continue
            blocked = set().union(*(cones[t] for t in changed_targets))
            safe = initial | (graph.keys() - blocked)
            safe.add(pivot)
            one = _one_step(safe, p.value_limit)

            def helper(value, patch):
                if value in safe or value in patch:
                    return True
                recipe = one.get(value)
                if recipe is None:
                    return False
                patch[value] = recipe
                return True

            patch = {}
            if not helper(scale, patch) or scale in changed_targets:
                continue
            feasible = True
            for target, coefficient in members:
                amount = abs(coefficient)
                if amount == 0 or target == pivot:
                    feasible = False
                    break
                if amount == 1:
                    product = scale
                else:
                    if not helper(amount, patch) or amount in changed_targets:
                        feasible = False
                        break
                    product = scale * amount
                    if product > p.value_limit or product in changed_targets:
                        feasible = False
                        break
                    if product not in safe:
                        patch.setdefault(product, ('*', scale, amount))
                if coefficient > 0:
                    recipe = ('+', pivot, product)
                else:
                    recipe = ('-', pivot, product)
                if recipe[0] == '-' and pivot <= product:
                    feasible = False
                    break
                patch[target] = recipe
            if not feasible:
                continue
            updated = graph | patch
            order = ordered(initial, p.targets, updated)
            if order is None or len(order) >= len(best):
                continue
            code = allocate(p, updated, order)
            if code is None:
                continue
            validate(p, code)
            moves.append({'pivot': pivot, 'scale': scale, 'targets': [t for t, _ in members],
                          'saved': len(best) - len(code)})
            best = code
            break
        if best is base or len(best) == len(base):
            break
    return best, moves


def main():
    baseline = ROOT / 'reports/four_backward_practice/portfolio.csv'
    assert verify(DATA, baseline) == (200, 36049)
    with baseline.open() as f:
        bases = {r['id']: json.loads(r['program']) for r in csv.DictReader(f)}
    with DATA.open() as f:
        puzzles = list(map(Puzzle.from_dict, csv.DictReader(f)))
    out = Path(mkdtemp(prefix='shared_residual_practice_', dir=ROOT / 'reports'))
    print(out, flush=True)
    with (out / 'comparison.csv').open('w') as cf, (out / 'portfolio.csv').open('w') as pf:
        cw, pw = csv.writer(cf), csv.writer(pf)
        cw.writerow(['id', 'baseline', 'final', 'saved', 'moves'])
        pw.writerow(['id', 'program'])
        for p in puzzles:
            code, moves = optimize(p, bases[p.id])
            pw.writerow([p.id, json.dumps(code, separators=(',', ':'))])
            cw.writerow([p.id, len(bases[p.id]), len(code), len(bases[p.id]) - len(code),
                         json.dumps(moves, separators=(',', ':'))])
            pf.flush()
            cf.flush()
    count, total = verify(DATA, out / 'portfolio.csv')
    with (out / 'comparison.csv').open() as f:
        results = list(csv.DictReader(f))
    wins = sum(int(r['saved']) > 0 for r in results)
    print(f'{count} valid programs, {total} instructions, {wins} improved puzzles; output={out}', flush=True)


if __name__ == '__main__':
    main()
