"""Coupled multi-output arithmetic DAG synthesizer for Santa 2026 Competitive Solver v2.

Combines three complementary synthesis engines under strict Santa 2026 arithmetic rules:
1. Algebraic & Shared-Hub Meet-in-the-Middle (`_mitm_hub_search`)
2. Multi-Output Beam Search (`_beam_search`)
3. Exact G9 C++ Regional Solver (`solver.solve`) for small bounded subproblems
"""

from __future__ import annotations

from collections import Counter, defaultdict
from math import isfinite, isqrt, log
from random import Random
import resource
from time import process_time
from typing import Any, Iterable

from scripts.experimental_recipe_transfer import checked

VALID_MODES = ("hybrid", "beam", "mitm", "exact")
MAX_SOLUTIONS = 8


def _cpu_time() -> float:
    """Total CPU time (process + children) to accurately meter Python and C++ G9 work."""
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    return process_time() + children.ru_utime + children.ru_stime


def validate_path(
    inputs: Iterable[int],
    outputs: Iterable[int],
    value_limit: int,
    max_ops: int,
    path: list[list[Any]],
) -> bool:
    """Strictly validate a synthesized arithmetic step sequence under Santa 2026 rules."""
    if not isinstance(path, list) or len(path) > max_ops:
        return False
    available = set(inputs)
    if any(type(v) is not int or not 1 <= v <= value_limit for v in available):
        return False
    for step in path:
        if not isinstance(step, (list, tuple)) or len(step) != 4:
            return False
        v, op, a, b = step
        if type(v) is not int or type(a) is not int or type(b) is not int:
            return False
        if a not in available or b not in available or v in available:
            return False
        try:
            computed = checked(op, a, b, value_limit)
        except ValueError:
            return False
        if computed != v:
            return False
        available.add(v)
    return set(outputs).issubset(available)


def _prune_path(
    path: list[list[Any]],
    input_set: frozenset[int],
    output_set: frozenset[int],
) -> list[list[Any]]:
    """Remove any unused intermediate steps via backward reachability from outputs."""
    needed = set(output_set) - set(input_set)
    kept: list[list[Any]] = []
    for step in reversed(path):
        v, op, a, b = step
        if v in needed:
            kept.append([v, op, a, b])
            needed.discard(v)
            if a not in input_set:
                needed.add(a)
            if b not in input_set:
                needed.add(b)
    kept.reverse()
    return kept


def _extract_hubs(path: list[list[Any]] | None, output_set: frozenset[int]) -> list[int]:
    """Return sorted non-output intermediate values consumed by >= 2 distinct steps."""
    if not path:
        return []
    intermediates = {step[0] for step in path if step[0] not in output_set}
    uses: Counter[int] = Counter()
    for _, _, a, b in path:
        if a in intermediates:
            uses[a] += 1
        if b in intermediates and b != a:
            uses[b] += 1
    return sorted(v for v, count in uses.items() if count >= 2)


def _path_key(path: list[list[Any]]) -> tuple[tuple[int, str, int, int], ...]:
    return tuple((int(v), str(op), int(a), int(b)) for v, op, a, b in path)


def _legal_ops_pair(a: int, b: int, value_limit: int):
    """Yield all legal (v, op, x, y) results from operands (a, b) under Santa 2026 rules."""
    lo, hi = (a, b) if a <= b else (b, a)
    s = lo + hi
    if s <= value_limit:
        yield s, "+", lo, hi
    p = lo * hi
    if p <= value_limit:
        yield p, "*", lo, hi
    d = hi - lo
    if d >= 1:
        yield d, "-", hi, lo
    if hi % lo == 0:
        yield hi // lo, "/", hi, lo


def _fwd1(available: set[int] | frozenset[int], value_limit: int) -> dict[int, tuple[str, int, int]]:
    """All legal 1-step values not already in `available`."""
    vals = sorted(available)
    out: dict[int, tuple[str, int, int]] = {}
    n = len(vals)
    for i in range(n):
        a = vals[i]
        for j in range(i, n):
            b = vals[j]
            s = a + b
            if s <= value_limit and s not in available and s not in out:
                out[s] = ("+", a, b)
            p = a * b
            if p <= value_limit and p not in available and p not in out:
                out[p] = ("*", a, b)
            if b > a:
                d = b - a
                if d not in available and d not in out:
                    out[d] = ("-", b, a)
            if b % a == 0:
                q = b // a
                if q not in available and q not in out:
                    out[q] = ("/", b, a)
    return out


def _bwd1_for_target(
    target: int,
    available: set[int] | frozenset[int],
    value_limit: int,
) -> dict[int, tuple[str, int, int]]:
    """All values h in [1, value_limit] (h not in available, h != target) that yield target in 1 step."""
    res: dict[int, tuple[str, int, int]] = {}
    for x in available:
        # h + x = target
        h = target - x
        if h >= 1 and h != target and h not in available and h not in res:
            res[h] = ("+", h, x)
        # h - x = target
        h = target + x
        if h <= value_limit and h != target and h not in available and h not in res:
            res[h] = ("-", h, x)
        # x - h = target
        h = x - target
        if h >= 1 and h != target and h not in available and h not in res:
            res[h] = ("-", x, h)
        # h * x = target
        if target % x == 0:
            h = target // x
            if h >= 1 and h != target and h not in available and h not in res:
                res[h] = ("*", h, x)
        # h / x = target
        h = target * x
        if h <= value_limit and h != target and h not in available and h not in res:
            res[h] = ("/", h, x)
        # x / h = target
        if x % target == 0:
            h = x // target
            if h >= 1 and h != target and h not in available and h not in res:
                res[h] = ("/", x, h)

    # Self-operations (h, h) -> target
    if target % 2 == 0:
        h = target // 2
        if h >= 1 and h != target and h not in available and h not in res:
            res[h] = ("+", h, h)
    r = isqrt(target)
    if r * r == target and r >= 1 and r != target and r not in available and r not in res:
        res[r] = ("*", r, r)
    return res


def _find_one_step_recipe(
    target: int,
    available: set[int] | frozenset[int],
    value_limit: int,
) -> tuple[str, int, int] | None:
    """Check if `target` can be produced in 1 legal step from `available`."""
    if target == 1 and available:
        x = next(iter(available))
        return ("/", x, x)
    for x in available:
        # x + y = target
        y = target - x
        if y >= 1 and y in available:
            return ("+", min(x, y), max(x, y))
        # y - x = target
        y = target + x
        if y <= value_limit and y in available:
            return ("-", y, x)
        # x * y = target
        if target % x == 0:
            y = target // x
            if y in available:
                return ("*", min(x, y), max(x, y))
        # y / x = target
        y = target * x
        if y <= value_limit and y in available:
            return ("/", y, x)
    return None


def _forced_closure(
    available: set[int] | frozenset[int],
    remaining: set[int] | frozenset[int],
    ops: tuple[tuple[int, str, int, int], ...],
    value_limit: int,
) -> tuple[frozenset[int], frozenset[int], tuple[tuple[int, str, int, int], ...]]:
    """Repeatedly emit any remaining output reachable in 1 legal step (zero-regret closure)."""
    avail = set(available)
    rem = set(remaining)
    new_ops = list(ops)
    changed = True
    while changed and rem:
        changed = False
        for target in sorted(rem):
            recipe = _find_one_step_recipe(target, avail, value_limit)
            if recipe is not None:
                op, a, b = recipe
                new_ops.append((target, op, a, b))
                avail.add(target)
                rem.remove(target)
                changed = True
    return frozenset(avail), frozenset(rem), tuple(new_ops)


def _compute_o2o_unlocks(
    remaining: frozenset[int],
    available: frozenset[int],
    bwd1: dict[int, dict[int, tuple[str, int, int]]],
) -> dict[int, set[int]]:
    """For each o1 in remaining, find which other o2 in remaining become 1-step reachable once o1 is added."""
    direct: dict[int, set[int]] = {o: set() for o in remaining}
    for o2 in remaining:
        b2 = bwd1[o2]
        for o1 in remaining:
            if o1 != o2 and o1 in b2:
                direct[o1].add(o2)
    # Transitive closure
    transitive: dict[int, set[int]] = {}
    for o in remaining:
        seen: set[int] = set()
        stack = list(direct[o])
        while stack:
            cur = stack.pop()
            if cur != o and cur not in seen:
                seen.add(cur)
                stack.extend(direct[cur])
        transitive[o] = seen
    return transitive


class _SolutionCollector:
    """Tracks up to MAX_SOLUTIONS distinct validated paths, ordered by length."""

    def __init__(
        self,
        input_set: frozenset[int],
        output_set: frozenset[int],
        value_limit: int,
        max_ops: int,
    ):
        self.input_set = input_set
        self.output_set = output_set
        self.value_limit = value_limit
        self.max_ops = max_ops
        self._by_key: dict[tuple[tuple[int, str, int, int], ...], list[list[Any]]] = {}
        self.best_len: int | None = None

    def add(self, raw_path: list[list[Any]] | tuple[tuple[int, str, int, int], ...]) -> bool:
        path = [[int(v), str(op), int(a), int(b)] for v, op, a, b in raw_path]
        path = _prune_path(path, self.input_set, self.output_set)
        if not validate_path(self.input_set, self.output_set, self.value_limit, self.max_ops, path):
            return False
        key = _path_key(path)
        if key in self._by_key:
            return False
        self._by_key[key] = path
        if self.best_len is None or len(path) < self.best_len:
            self.best_len = len(path)
        if len(self._by_key) > MAX_SOLUTIONS:
            ordered = sorted(self._by_key.items(), key=lambda kv: (len(kv[1]), kv[0]))
            self._by_key = dict(ordered[:MAX_SOLUTIONS])
        return True

    def all_paths(self) -> list[list[list[Any]]]:
        ordered = sorted(self._by_key.items(), key=lambda kv: (len(kv[1]), kv[0]))
        return [path for _, path in ordered]

    @property
    def best_path(self) -> list[list[Any]] | None:
        paths = self.all_paths()
        return paths[0] if paths else None


def _mitm_hub_search(
    input_set: frozenset[int],
    output_set: frozenset[int],
    value_limit: int,
    max_ops: int,
    deadline: float,
    collector: _SolutionCollector,
    seed: int = 0,
) -> dict[str, Any]:
    """Algebraic & Shared-Hub Meet-in-the-Middle search for coupled multi-output synthesis."""
    rng = Random(seed)
    states_explored = 0
    timed_out = False
    proven_unsat = False

    init_avail, init_rem, init_ops = _forced_closure(input_set, output_set - input_set, (), value_limit)
    states_explored += 1

    if not init_rem:
        collector.add(init_ops)
        return {
            "states_explored": states_explored,
            "timed_out": False,
            "proven_unsat": False,
        }

    # Exact theorem: if slack == 0 and forced 1-step closure leaves remaining outputs,
    # at least 1 auxiliary step is required, so no solution of length <= max_ops exists.
    if len(init_ops) + len(init_rem) >= max_ops:
        return {
            "states_explored": states_explored,
            "timed_out": False,
            "proven_unsat": len(init_ops) + len(init_rem) >= max_ops,
        }

    visited: dict[frozenset[int], int] = {}

    def dfs(
        avail: frozenset[int],
        rem: frozenset[int],
        ops: tuple[tuple[int, str, int, int], ...],
    ) -> None:
        nonlocal states_explored, timed_out
        if _cpu_time() >= deadline:
            timed_out = True
            return

        effective_cap = max_ops if collector.best_len is None else min(max_ops, collector.best_len)
        if len(ops) + len(rem) > effective_cap:
            return

        avail, rem, ops = _forced_closure(avail, rem, ops, value_limit)
        states_explored += 1

        if not rem:
            if len(ops) <= max_ops:
                collector.add(ops)
            return

        effective_cap = max_ops if collector.best_len is None else min(max_ops, collector.best_len)
        slack = effective_cap - len(ops) - len(rem)
        # Since forced closure ran and rem is non-empty, we need at least 1 auxiliary op.
        if slack <= 0:
            return

        prev_len = visited.get(avail)
        if prev_len is not None and prev_len <= len(ops):
            return
        visited[avail] = len(ops)

        fwd1 = _fwd1(avail, value_limit)
        if _cpu_time() >= deadline:
            timed_out = True
            return

        bwd1: dict[int, dict[int, tuple[str, int, int]]] = {}
        hub_to_outs: dict[int, set[int]] = defaultdict(set)
        for o in rem:
            b = _bwd1_for_target(o, avail, value_limit)
            bwd1[o] = b
            for h in b:
                hub_to_outs[h].add(o)

        o2o = _compute_o2o_unlocks(rem, avail, bwd1)

        # Candidate moves: (priority_score, step_sequence)
        candidates: list[tuple[tuple[int, int, int, float], tuple[tuple[int, str, int, int], ...]]] = []

        # 1) 1-step hubs in fwd1 hitting >= 1 remaining output (prioritize shared hubs >= 2)
        for h, recipe in fwd1.items():
            direct = hub_to_outs.get(h)
            if not direct:
                continue
            unlocked = set(direct)
            for o in direct:
                unlocked.update(o2o[o])
            n_direct = len(direct)
            n_total = len(unlocked)
            # Also check if h pairs with an unlocked output o1 to produce another output o2
            for o1 in direct:
                for v_o2, _, _, _ in _legal_ops_pair(h, o1, value_limit):
                    if v_o2 in rem and v_o2 not in unlocked:
                        unlocked.add(v_o2)
                        unlocked.update(o2o[v_o2])
            n_total = len(unlocked)
            score = (n_total, n_direct, -1, rng.random() * 1e-6)
            candidates.append((score, ((h, recipe[0], recipe[1], recipe[2]),)))

        # 2) 2-step shared hubs: h1 in fwd1 -> h2 = op(h1, x) where h2 hits >= 2 outputs (or 1 output if slack >= 2)
        if slack >= 2:
            # First prioritize h2 that hit >= 2 outputs
            shared_h2 = [
                (len(outs), h2, outs)
                for h2, outs in hub_to_outs.items()
                if h2 not in fwd1 and len(outs) >= 2
            ]
            shared_h2.sort(key=lambda item: (-item[0], item[1]))
            seen_pairs: set[tuple[int, int]] = set()
            for _, h2, outs in shared_h2[:96]:
                if _cpu_time() >= deadline:
                    timed_out = True
                    return
                b_h2 = _bwd1_for_target(h2, avail, value_limit)
                for h1, recipe2 in b_h2.items():
                    if h1 in fwd1:
                        pair_key = (h1, h2)
                        if pair_key in seen_pairs:
                            continue
                        seen_pairs.add(pair_key)
                        r1 = fwd1[h1]
                        unlocked = set(outs)
                        for o in outs:
                            unlocked.update(o2o[o])
                        # Check if h1 also hits outputs directly
                        h1_direct = hub_to_outs.get(h1)
                        if h1_direct:
                            unlocked.update(h1_direct)
                            for o in h1_direct:
                                unlocked.update(o2o[o])
                        score = (len(unlocked), len(outs), -2, rng.random() * 1e-6)
                        candidates.append(
                            (
                                score,
                                (
                                    (h1, r1[0], r1[1], r1[2]),
                                    (h2, recipe2[0], recipe2[1], recipe2[2]),
                                ),
                            )
                        )
                        if len(seen_pairs) >= 64:
                            break
                if len(seen_pairs) >= 64:
                    break

            # If no 1-step or 2-step shared hub found, try 2-step single-output hubs for top targets
            if not candidates:
                single_h2 = [
                    (h2, outs)
                    for h2, outs in hub_to_outs.items()
                    if h2 not in fwd1 and len(outs) == 1
                ]
                rng.shuffle(single_h2)
                found_single = 0
                for h2, outs in single_h2[:128]:
                    if _cpu_time() >= deadline:
                        timed_out = True
                        return
                    b_h2 = _bwd1_for_target(h2, avail, value_limit)
                    for h1, recipe2 in b_h2.items():
                        if h1 in fwd1:
                            r1 = fwd1[h1]
                            unlocked = set(outs)
                            for o in outs:
                                unlocked.update(o2o[o])
                            score = (len(unlocked), 1, -2, rng.random() * 1e-6)
                            candidates.append(
                                (
                                    score,
                                    (
                                        (h1, r1[0], r1[1], r1[2]),
                                        (h2, recipe2[0], recipe2[1], recipe2[2]),
                                    ),
                                )
                            )
                            found_single += 1
                            break
                    if found_single >= 32:
                        break

        candidates.sort(key=lambda item: item[0], reverse=True)
        branch_limit = 24 if len(ops) == len(init_ops) else 12
        for _, step_seq in candidates[:branch_limit]:
            if _cpu_time() >= deadline:
                timed_out = True
                return
            # Re-check effective cap in case a shorter solution was found
            eff = max_ops if collector.best_len is None else min(max_ops, collector.best_len)
            if len(ops) + len(step_seq) + len(rem) > eff:
                continue
            next_avail = avail | frozenset(st[0] for st in step_seq)
            next_ops = ops + step_seq
            dfs(next_avail, rem, next_ops)
            if timed_out:
                return
            # Stop early if we found a globally optimal solution and enough alternatives
            if (
                collector.best_len is not None
                and collector.best_len == len(output_set - input_set)
                and len(collector.all_paths()) >= 4
            ):
                return

    dfs(init_avail, init_rem, init_ops)
    return {
        "states_explored": states_explored,
        "timed_out": timed_out,
        "proven_unsat": proven_unsat,
    }


def _beam_search(
    input_set: frozenset[int],
    output_set: frozenset[int],
    value_limit: int,
    max_ops: int,
    deadline: float,
    collector: _SolutionCollector,
    seed: int = 0,
    beam_width: int = 48,
) -> dict[str, Any]:
    """Multi-output beam search with exact lower-bound pruning, forced closure, and hub scoring."""
    rng = Random(seed + 1337)
    states_explored = 0
    timed_out = False

    init_avail, init_rem, init_ops = _forced_closure(input_set, output_set - input_set, (), value_limit)
    states_explored += 1

    if not init_rem:
        collector.add(init_ops)
        return {"states_explored": states_explored, "timed_out": False}

    if len(init_ops) + len(init_rem) >= max_ops:
        return {"states_explored": states_explored, "timed_out": False}

    # Adaptive beam width based on problem size
    if len(input_set) >= 12:
        beam_width = min(beam_width, 32)
    elif len(input_set) <= 6:
        beam_width = max(beam_width, 64)

    # Beam elements: (avail, ops, rem)
    beam: list[tuple[frozenset[int], tuple[tuple[int, str, int, int], ...], frozenset[int]]] = [
        (init_avail, init_ops, init_rem)
    ]
    seen_avail: dict[frozenset[int], int] = {init_avail: len(init_ops)}

    # Maximum auxiliary depth rounds
    max_rounds = max_ops - len(init_ops) - len(init_rem)
    for _ in range(max(1, max_rounds)):
        if not beam:
            break
        if _cpu_time() >= deadline:
            timed_out = True
            break

        next_candidates: list[
            tuple[float, frozenset[int], tuple[tuple[int, str, int, int], ...], frozenset[int]]
        ] = []

        for avail, ops, rem in beam:
            if _cpu_time() >= deadline:
                timed_out = True
                break

            eff_cap = max_ops if collector.best_len is None else min(max_ops, collector.best_len)
            slack = eff_cap - len(ops) - len(rem)
            if slack <= 0:
                continue

            fwd1 = _fwd1(avail, value_limit)
            if not fwd1:
                continue

            bwd1: dict[int, dict[int, tuple[str, int, int]]] = {}
            hub_hits: Counter[int] = Counter()
            all_bwd_vals: set[int] = set()
            for o in rem:
                b = _bwd1_for_target(o, avail, value_limit)
                bwd1[o] = b
                for h in b:
                    hub_hits[h] += 1
                    all_bwd_vals.add(h)

            # Collect 2-step shared hub targets (values in bwd1 hitting >=2 outputs)
            shared_h2_bwd: set[int] = set()
            if slack >= 2:
                top_h2 = [h for h, cnt in hub_hits.items() if cnt >= 2 and h not in fwd1][:24]
                for h2 in top_h2:
                    shared_h2_bwd.update(_bwd1_for_target(h2, avail, value_limit).keys())

            rem_logs = [log(o) for o in rem]
            scored_vals: list[tuple[float, int]] = []
            for v in fwd1:
                score = 0.0
                hits = hub_hits.get(v, 0)
                if hits >= 2:
                    score += 100.0 * hits + 50.0
                elif hits == 1:
                    score += 45.0
                if v in shared_h2_bwd:
                    score += 35.0
                # Factorization / division / subtraction proximity to remaining outputs
                div_bonus = 0.0
                best_prox = 0.0
                lv = log(v)
                for o, lo in zip(rem, rem_logs):
                    if v > 1 and o % v == 0:
                        div_bonus = max(div_bonus, 12.0)
                    elif v > o and v % o == 0:
                        div_bonus = max(div_bonus, 8.0)
                    dist = abs(lv - lo)
                    prox = 6.0 / (1.0 + dist)
                    if prox > best_prox:
                        best_prox = prox
                score += div_bonus + best_prox + rng.random() * 0.25
                scored_vals.append((score, v))

            scored_vals.sort(key=lambda item: item[0], reverse=True)
            # Keep top scored values + a few diverse picks
            per_state_expand = min(14, len(scored_vals))
            chosen = [v for _, v in scored_vals[:per_state_expand]]
            if len(scored_vals) > per_state_expand:
                pool = [v for _, v in scored_vals[per_state_expand : per_state_expand + 40]]
                rng.shuffle(pool)
                chosen.extend(pool[:3])

            for v in chosen:
                if _cpu_time() >= deadline:
                    timed_out = True
                    break
                op, a, b = fwd1[v]
                n_ops = ops + ((v, op, a, b),)
                n_avail, n_rem, n_ops = _forced_closure(avail | {v}, rem, n_ops, value_limit)
                states_explored += 1

                if not n_rem:
                    if len(n_ops) <= max_ops:
                        collector.add(n_ops)
                    continue

                eff_cap = max_ops if collector.best_len is None else min(max_ops, collector.best_len)
                # After forced closure, if n_rem is non-empty we need at least 1 more aux op
                if len(n_ops) + len(n_rem) >= eff_cap:
                    continue

                prev_len = seen_avail.get(n_avail)
                if prev_len is not None and prev_len <= len(n_ops):
                    continue
                seen_avail[n_avail] = len(n_ops)

                # Rank states: fewer remaining outputs and fewer ops used are better
                rem_progress = len(rem) - len(n_rem)
                state_score = (
                    -10.0 * (len(n_ops) + len(n_rem))
                    + 25.0 * rem_progress
                    - 2.0 * len(n_rem)
                    + rng.random() * 0.1
                )
                next_candidates.append((state_score, n_avail, n_ops, n_rem))

        if timed_out:
            break

        next_candidates.sort(key=lambda item: item[0], reverse=True)
        beam = [(av, op_t, rm) for _, av, op_t, rm in next_candidates[:beam_width]]

    return {"states_explored": states_explored, "timed_out": timed_out}


def _run_g9_exact(
    inputs: list[int],
    outputs: list[int],
    value_limit: int,
    max_ops: int,
    budget_s: float,
    checkpoint: dict[str, Any] | None,
) -> dict[str, Any]:
    """Invoke G9's exact C++ regional synthesis solver."""
    from experiments.research_coordination.runs.cycle_g9_regional01.regional_synthesis import (
        solver as g9_solver,
    )

    return g9_solver.solve(
        inputs,
        outputs,
        value_limit,
        max_ops,
        budget_s,
        checkpoint=checkpoint,
    )


def synthesize_coupled(
    inputs: Iterable[int],
    outputs: Iterable[int],
    value_limit: int,
    max_ops: int,
    budget_s: float = 1.0,
    *,
    mode: str = "hybrid",
    seed: int = 0,
    checkpoint: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Synthesize a coupled multi-output arithmetic DAG under strict Santa 2026 rules.

    Parameters
    ----------
    inputs:
        Iterable of positive integers in [1, value_limit]. No free constants are allowed.
    outputs:
        Iterable of positive integers in [1, value_limit] to cover.
    value_limit:
        Maximum legal intermediate/output value.
    max_ops:
        Maximum allowed operations in the synthesized path.
    budget_s:
        CPU budget in seconds (strictly enforced via process_time / children CPU).
    mode:
        One of "hybrid" (default), "beam", "mitm", "exact".
    seed:
        Deterministic RNG seed for tie-breaking and diversity.
    checkpoint:
        Optional G9 exact solver checkpoint for resumable search.
    """
    start_cpu = _cpu_time()
    if mode not in VALID_MODES:
        raise ValueError(f"Unknown mode: {mode!r}. Expected one of {VALID_MODES}")
    if (
        type(value_limit) is not int
        or value_limit < 1
        or type(max_ops) is not int
        or max_ops < 0
        or not isfinite(budget_s)
        or budget_s < 0
    ):
        raise ValueError("Invalid value_limit, max_ops, or budget_s")

    input_list = list(inputs)
    output_list = list(outputs)
    if any(type(v) is not int or not 1 <= v <= value_limit for v in input_list + output_list):
        raise ValueError("Input or output value outside [1, value_limit]")

    sorted_inputs = sorted(set(input_list))
    sorted_outputs = sorted(set(output_list))
    input_set = frozenset(sorted_inputs)
    output_set = frozenset(sorted_outputs)
    missing = output_set - input_set
    min_lb = len(missing)

    def _make_result(
        status: str,
        best_path: list[list[Any]] | None,
        lower_bound: int,
        states_explored: int,
        method_used: str,
        out_checkpoint: dict[str, Any] | None = None,
        all_paths: list[list[list[Any]]] | None = None,
    ) -> dict[str, Any]:
        paths = all_paths if all_paths is not None else ([best_path] if best_path is not None else [])
        return {
            "status": status,
            "path": best_path,
            "candidate_cost": len(best_path) if best_path is not None else None,
            "lower_bound": lower_bound,
            "cpu_seconds": max(0.0, _cpu_time() - start_cpu),
            "states_explored": states_explored,
            "new_hubs": _extract_hubs(best_path, output_set),
            "method_used": method_used,
            "checkpoint": out_checkpoint,
            "all_paths": paths,
        }

    # Trivial & mathematical lower-bound checks
    if min_lb == 0:
        return _make_result("SAT", [], 0, 0, "trivial", all_paths=[[]])
    if not input_set:
        return _make_result("UNSAT", None, max_ops + 1, 0, "bound")
    if min_lb > max_ops:
        return _make_result("UNSAT", None, min_lb, 0, "bound")
    if budget_s == 0:
        return _make_result("TIME_LIMIT", None, min_lb, 0, "budget", out_checkpoint=checkpoint)

    deadline = start_cpu + budget_s
    collector = _SolutionCollector(input_set, output_set, value_limit, max_ops)
    total_states = 0
    lower_bound = min_lb
    out_checkpoint = checkpoint
    methods_used: list[str] = []
    any_timed_out = False
    proven_unsat = False

    def _can_use_g9(target_max_ops: int, rem_budget: float) -> bool:
        return (
            len(sorted_inputs) <= 10
            and target_max_ops <= 10
            and (target_max_ops - min_lb) <= 3
            and rem_budget > 0.05
        )

    # Mode: exact only
    if mode == "exact":
        rem_budget = deadline - _cpu_time()
        if rem_budget <= 0.05:
            return _make_result("TIME_LIMIT", None, lower_bound, 0, "exact", out_checkpoint=checkpoint)
        if not (len(sorted_inputs) <= 10 and max_ops <= 10 and (max_ops - min_lb) <= 3):
            return _make_result("UNKNOWN", None, lower_bound, 0, "exact_guardrail")
        g9_res = _run_g9_exact(sorted_inputs, sorted_outputs, value_limit, max_ops, rem_budget, checkpoint)
        total_states += int(g9_res.get("states_explored", 0))
        lower_bound = max(lower_bound, int(g9_res.get("lower_bound", lower_bound)))
        out_checkpoint = g9_res.get("checkpoint")
        g9_status = g9_res["status"]
        if g9_status == "SAT" and g9_res.get("path") is not None:
            collector.add(g9_res["path"])
            best = collector.best_path
            if best is not None:
                return _make_result(
                    "SAT",
                    best,
                    len(best),
                    total_states,
                    "exact",
                    out_checkpoint=None,
                    all_paths=collector.all_paths(),
                )
        return _make_result(g9_status, None, lower_bound, total_states, "exact", out_checkpoint=out_checkpoint)

    # Mode: mitm or hybrid (Stage 1: Shared-Hub MITM)
    if mode in ("mitm", "hybrid"):
        mitm_budget = budget_s if mode == "mitm" else max(0.02, 0.35 * budget_s)
        mitm_deadline = min(deadline, _cpu_time() + mitm_budget)
        mitm_res = _mitm_hub_search(
            input_set,
            output_set,
            value_limit,
            max_ops,
            mitm_deadline,
            collector,
            seed=seed,
        )
        total_states += mitm_res["states_explored"]
        methods_used.append("mitm")
        if mitm_res["timed_out"]:
            any_timed_out = True
        if mitm_res["proven_unsat"]:
            proven_unsat = True
            lower_bound = max(lower_bound, max_ops + 1)

        if mode == "mitm":
            best = collector.best_path
            if best is not None:
                return _make_result(
                    "SAT",
                    best,
                    lower_bound,
                    total_states,
                    "mitm",
                    all_paths=collector.all_paths(),
                )
            if proven_unsat:
                return _make_result("UNSAT", None, lower_bound, total_states, "mitm")
            status = "TIME_LIMIT" if any_timed_out or _cpu_time() >= deadline else "UNKNOWN"
            return _make_result(status, None, lower_bound, total_states, "mitm")

        # If MITM proved UNSAT (slack==0 theorem), no need to continue
        if proven_unsat:
            return _make_result("UNSAT", None, lower_bound, total_states, "mitm")

        # If MITM already hit the mathematical lower bound, we are globally optimal!
        if collector.best_len is not None and collector.best_len == min_lb:
            best = collector.best_path
            return _make_result(
                "SAT",
                best,
                min_lb,
                total_states,
                "mitm",
                all_paths=collector.all_paths(),
            )

    # Mode: hybrid (Stage 2: G9 Exact C++ Engine when eligible)
    if mode == "hybrid":
        target_cap = max_ops if collector.best_len is None else min(max_ops, collector.best_len - 1)
        rem_budget = deadline - _cpu_time()
        if target_cap >= min_lb and _can_use_g9(target_cap, rem_budget):
            g9_slice = min(rem_budget, max(0.05, 0.35 * budget_s))
            g9_ckpt = checkpoint if target_cap == max_ops else None
            g9_res = _run_g9_exact(
                sorted_inputs,
                sorted_outputs,
                value_limit,
                target_cap,
                g9_slice,
                g9_ckpt,
            )
            total_states += int(g9_res.get("states_explored", 0))
            methods_used.append("exact")
            g9_status = g9_res["status"]
            g9_lb = int(g9_res.get("lower_bound", lower_bound))
            if g9_status == "SAT" and g9_res.get("path") is not None:
                collector.add(g9_res["path"])
                lower_bound = max(lower_bound, len(g9_res["path"]))
                best = collector.best_path
                if best is not None:
                    return _make_result(
                        "SAT",
                        best,
                        lower_bound,
                        total_states,
                        "+".join(methods_used),
                        all_paths=collector.all_paths(),
                    )
            elif g9_status == "UNSAT":
                if collector.best_path is not None:
                    # Proven that no path of length <= best_len - 1 exists => best_path is optimal!
                    lower_bound = max(lower_bound, collector.best_len)
                    return _make_result(
                        "SAT",
                        collector.best_path,
                        lower_bound,
                        total_states,
                        "+".join(methods_used),
                        all_paths=collector.all_paths(),
                    )
                lower_bound = max(lower_bound, g9_lb, target_cap + 1)
                return _make_result(
                    "UNSAT",
                    None,
                    lower_bound,
                    total_states,
                    "+".join(methods_used),
                )
            elif g9_status == "TIME_LIMIT":
                any_timed_out = True
                lower_bound = max(lower_bound, g9_lb)
                if target_cap == max_ops:
                    out_checkpoint = g9_res.get("checkpoint")

    # Mode: beam or hybrid (Stage 3: Multi-Output Beam Search)
    if mode in ("beam", "hybrid") and _cpu_time() < deadline:
        beam_res = _beam_search(
            input_set,
            output_set,
            value_limit,
            max_ops,
            deadline,
            collector,
            seed=seed,
        )
        total_states += beam_res["states_explored"]
        methods_used.append("beam")
        if beam_res["timed_out"]:
            any_timed_out = True

    best = collector.best_path
    method_label = "+".join(methods_used) if methods_used else mode
    if best is not None:
        return _make_result(
            "SAT",
            best,
            lower_bound,
            total_states,
            method_label,
            out_checkpoint=None,
            all_paths=collector.all_paths(),
        )
    if proven_unsat:
        return _make_result("UNSAT", None, lower_bound, total_states, method_label)
    status = "TIME_LIMIT" if any_timed_out or _cpu_time() >= deadline else "UNKNOWN"
    return _make_result(
        status,
        None,
        lower_bound,
        total_states,
        method_label,
        out_checkpoint=out_checkpoint,
    )
