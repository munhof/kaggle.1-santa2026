"""Shared-Hub Arithmetic Synthesis (Agent A2) for Santa 2026 G6-B.

Provides exact arithmetic evaluation, fast meet-in-the-middle shortest builds,
novel shared-hub discovery, non-double-counting hub utility U(h) = S(h) - C(h),
and contract-based local synthesis with strict global grafting and validation.
"""
from __future__ import annotations

import math
import random
import time
from collections import Counter, defaultdict
from typing import Any

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_partial import ordered


# ---------------------------------------------------------------------------
# Canonicalization & Exact Arithmetic
# ---------------------------------------------------------------------------

def canonical_rule(op: str, a: int, b: int) -> tuple[str, int, int]:
    """Canonicalize commutative operations ('+', '*') by sorting operands."""
    if op in ("+", "*"):
        return (op, a, b) if a <= b else (op, b, a)
    return (op, a, b)


def canonical_graph_key(graph: dict[int, tuple[str, int, int]]) -> tuple[tuple[int, str, int, int], ...]:
    """Return a deterministic hashable canonical key for a recipe DAG."""
    return tuple(sorted((v, *canonical_rule(op, a, b)) for v, (op, a, b) in graph.items()))


def eval_op(op: str, a: int, b: int, limit: int) -> int | None:
    """Evaluate exact Santa 2026 arithmetic rule, returning result in [1, limit] or None."""
    if type(a) is not int or type(b) is not int:
        return None
    if not (1 <= a <= limit and 1 <= b <= limit):
        return None
    if op == "+":
        v = a + b
    elif op == "-":
        if a <= b:
            return None
        v = a - b
    elif op == "*":
        v = a * b
    elif op == "/":
        if b <= 0 or a % b != 0:
            return None
        v = a // b
    else:
        return None
    if 1 <= v <= limit:
        return v
    return None


def _normalize_graph(graph_or_rows: dict[int, tuple[str, int, int]] | list[list[Any]], limit: int) -> dict[int, tuple[str, int, int]]:
    """Normalize either a dict {v: (op, a, b)} or list [[v, op, a, b], ...] with exact checks."""
    out: dict[int, tuple[str, int, int]] = {}
    if isinstance(graph_or_rows, dict):
        items = ((v, r[0], r[1], r[2]) for v, r in graph_or_rows.items())
    else:
        items = ((row[0], row[1], row[2], row[3]) for row in graph_or_rows)
    for v, op, a, b in items:
        if type(v) is not int or type(a) is not int or type(b) is not int:
            raise ValueError("non_integer_operand")
        res = eval_op(op, a, b, limit)
        if res != v:
            raise ValueError(f"invalid_arithmetic: {v} != {a} {op} {b}")
        rule = canonical_rule(op, a, b)
        if v in out and out[v] != rule:
            raise ValueError(f"duplicate_conflicting_producer: {v}")
        out[v] = rule
    return out


def _closure(
    seeds: set[int],
    outputs: list[int] | set[int],
    graph: dict[int, tuple[str, int, int]],
) -> dict[int, tuple[str, int, int]]:
    """Return minimal live acyclic sub-DAG producing `outputs` from `seeds`."""
    try:
        order = ordered(seeds, sorted(outputs), graph)
    except KeyError as exc:
        raise ValueError(f"missing_operand: {exc}") from exc
    if order is None:
        raise ValueError("cycle")
    return {v: graph[v] for v in order}


def _leaves(graph: dict[int, tuple[str, int, int]]) -> set[int]:
    return {x for _, a, b in graph.values() for x in (a, b)} - graph.keys()


# ---------------------------------------------------------------------------
# Fast Exact Meet-in-the-Middle / BFS Builder
# ---------------------------------------------------------------------------

def _depth1_rule(target: int, ctx: set[int], limit: int) -> tuple[str, int, int] | None:
    """Find a 1-step exact rule producing `target` from `ctx`."""
    if not (1 <= target <= limit):
        return None
    for a in ctx:
        # a + b = target
        b = target - a
        if b >= 1 and b in ctx:
            return canonical_rule("+", a, b)
        # a - b = target  => b = a - target
        if a > target:
            b = a - target
            if b in ctx:
                return ("-", a, b)
        # b - a = target  => b = target + a
        b = target + a
        if b <= limit and b in ctx:
            return ("-", b, a)
        # a * b = target
        if target % a == 0:
            b = target // a
            if b in ctx:
                return canonical_rule("*", a, b)
        # a / b = target  => b = a // target
        if a >= target and a % target == 0:
            b = a // target
            if b in ctx:
                return ("/", a, b)
        # b / a = target  => b = target * a
        b = target * a
        if b <= limit and b in ctx:
            return ("/", b, a)
    return None


def _backward_1step(target: int, ctx: set[int], limit: int) -> dict[int, tuple[str, int, int]]:
    """Map intermediate x (not in ctx) -> rule producing `target` from x and ctx (or x alone)."""
    out: dict[int, tuple[str, int, int]] = {}
    if not (1 <= target <= limit):
        return out
    # Self-operations: x + x = target, x * x = target
    if target % 2 == 0:
        x = target // 2
        if 1 <= x <= limit and x not in ctx and x != target:
            out[x] = ("+", x, x)
    r = math.isqrt(target)
    if r * r == target and 1 <= r <= limit and r not in ctx and r != target:
        out[r] = ("*", r, r)

    for c in ctx:
        # x + c = target
        x = target - c
        if 1 <= x <= limit and x not in ctx and x != target and x not in out:
            out[x] = canonical_rule("+", x, c)
        # x - c = target
        x = target + c
        if 1 <= x <= limit and x not in ctx and x != target and x not in out:
            out[x] = ("-", x, c)
        # c - x = target
        if c > target:
            x = c - target
            if 1 <= x <= limit and x not in ctx and x != target and x not in out:
                out[x] = ("-", c, x)
        # x * c = target
        if target % c == 0:
            x = target // c
            if 1 <= x <= limit and x not in ctx and x != target and x not in out:
                out[x] = canonical_rule("*", x, c)
        # x / c = target
        x = target * c
        if 1 <= x <= limit and x not in ctx and x != target and x not in out:
            out[x] = ("/", x, c)
        # c / x = target
        if c > target and c % target == 0:
            x = c // target
            if 1 <= x <= limit and x not in ctx and x != target and x not in out:
                out[x] = ("/", c, x)
    return out


def _select_active_ctx(ctx: set[int], target: int | None = None, cap: int = 36) -> list[int]:
    """Select up to `cap` most informative context values when ctx is large."""
    if len(ctx) <= cap:
        return sorted(ctx)
    ordered_ctx = sorted(ctx)
    half = cap // 2
    chosen = set(ordered_ctx[:half])
    if target is not None:
        by_dist = sorted(ordered_ctx, key=lambda v: (abs(v - target), v))
        for v in by_dist:
            if len(chosen) >= cap:
                break
            chosen.add(v)
    else:
        for v in ordered_ctx[-(cap - len(chosen)):]:
            chosen.add(v)
    return sorted(chosen)


def _forward_1step(ctx: set[int], limit: int, target: int | None = None, max_size: int = 2400) -> dict[int, tuple[str, int, int]]:
    """Compute 1-step forward values from ctx (excluding ctx itself)."""
    vals = _select_active_ctx(ctx, target=target, cap=36)
    f1: dict[int, tuple[str, int, int]] = {}
    n = len(vals)
    for i in range(n):
        a = vals[i]
        for j in range(i, n):
            b = vals[j]
            # Addition
            v = a + b
            if v <= limit and v not in ctx and v not in f1:
                f1[v] = ("+", a, b)
            # Subtraction (b > a)
            if b > a:
                v = b - a
                if v not in ctx and v not in f1:
                    f1[v] = ("-", b, a)
            # Multiplication
            v = a * b
            if v <= limit and v not in ctx and v not in f1:
                f1[v] = ("*", a, b)
            # Division (b % a == 0, and if a == b then 1)
            if b % a == 0:
                v = b // a
                if 1 <= v <= limit and v not in ctx and v not in f1:
                    f1[v] = ("/", b, a)
            if len(f1) >= max_size:
                return f1
    return f1


def _depth1_mixed(
    target: int,
    f1: dict[int, tuple[str, int, int]],
    ctx: set[int],
    limit: int,
) -> tuple[int, tuple[str, int, int]] | None:
    """Find (x1, rule_for_target) where x1 in f1 and target = op(x1, c) or self-op(x1)."""
    # Self-ops on f1
    if target % 2 == 0:
        x1 = target // 2
        if x1 in f1:
            return x1, ("+", x1, x1)
    r = math.isqrt(target)
    if r * r == target and r in f1:
        return r, ("*", r, r)

    for c in ctx:
        # x1 + c = target
        x1 = target - c
        if x1 in f1:
            return x1, canonical_rule("+", x1, c)
        # x1 - c = target
        x1 = target + c
        if x1 <= limit and x1 in f1:
            return x1, ("-", x1, c)
        # c - x1 = target
        if c > target:
            x1 = c - target
            if x1 in f1:
                return x1, ("-", c, x1)
        # x1 * c = target
        if target % c == 0:
            x1 = target // c
            if x1 in f1:
                return x1, canonical_rule("*", x1, c)
        # x1 / c = target
        x1 = target * c
        if x1 <= limit and x1 in f1:
            return x1, ("/", x1, c)
        # c / x1 = target
        if c > target and c % target == 0:
            x1 = c // target
            if x1 in f1:
                return x1, ("/", c, x1)
    return None


def shortest_build_from_context(
    target: int,
    context_set: set[int] | frozenset[int] | list[int],
    limit: int,
    max_depth: int = 3,
    _f1_cache: dict[int, tuple[str, int, int]] | None = None,
) -> dict[int, tuple[str, int, int]] | None:
    """Fast exact BFS / meet-in-the-middle builder for `target` from `context_set`.

    Returns a dict `{v: canonical_rule(op, a, b)}` of NEW producers (none in `context_set`)
    or `None` if no valid build is found within `max_depth`.
    """
    ctx = set(context_set)
    if target in ctx:
        return {}
    if type(target) is not int or not (1 <= target <= limit) or max_depth <= 0 or not ctx:
        return None

    # Depth 1
    r1 = _depth1_rule(target, ctx, limit)
    if r1 is not None:
        return {target: r1}
    if max_depth == 1:
        return None

    # Depth 2 (backward 1-step from target, then depth-1 from ctx)
    b1 = _backward_1step(target, ctx, limit)
    for x, rule_t in b1.items():
        rx = _depth1_rule(x, ctx, limit)
        if rx is not None:
            return {x: rx, target: rule_t}
    if max_depth == 2:
        return None

    # Depth 3 (meet-in-the-middle with F1)
    f1 = _f1_cache if _f1_cache is not None else _forward_1step(ctx, limit, target=target)

    # Case 3a: target = op(x1, x2) with x1, x2 in F1 (x1 != x2; x1 == x2 already checked in depth 2)
    for x1 in f1:
        # x1 + x2 = target
        x2 = target - x1
        if x2 in f1 and x2 != x1:
            return {x1: f1[x1], x2: f1[x2], target: canonical_rule("+", x1, x2)}
        # x1 - x2 = target
        if x1 > target:
            x2 = x1 - target
            if x2 in f1 and x2 != x1:
                return {x1: f1[x1], x2: f1[x2], target: ("-", x1, x2)}
        # x1 * x2 = target
        if target % x1 == 0:
            x2 = target // x1
            if x2 in f1 and x2 != x1:
                return {x1: f1[x1], x2: f1[x2], target: canonical_rule("*", x1, x2)}
        # x1 / x2 = target
        if x1 > target and x1 % target == 0:
            x2 = x1 // target
            if x2 in f1 and x2 != x1:
                return {x1: f1[x1], x2: f1[x2], target: ("/", x1, x2)}

    # Case 3b: x2 in B1(target, ctx) and x2 is 1 step from F1 x ctx (or self-op on F1)
    active_ctx = set(_select_active_ctx(ctx, target=target, cap=48))
    for x2, rule_t in b1.items():
        hit = _depth1_mixed(x2, f1, active_ctx, limit)
        if hit is not None:
            x1, rule_x2 = hit
            if x1 != x2 and x1 != target:
                return {x1: f1[x1], x2: rule_x2, target: rule_t}

    # Case 3c: Chain x1 in F1 -> x2 = self_op(x1) -> target = op(x1, x2)
    for x1 in f1:
        for x2, rx2 in ((x1 + x1, ("+", x1, x1)), (x1 * x1, ("*", x1, x1))):
            if not (1 <= x2 <= limit) or x2 in ctx or x2 == x1 or x2 == target:
                continue
            for op, a, b in (
                ("+", x1, x2),
                ("-", x2, x1),
                ("-", x1, x2),
                ("*", x1, x2),
                ("/", x2, x1),
            ):
                if eval_op(op, a, b, limit) == target:
                    return {x1: f1[x1], x2: rx2, target: canonical_rule(op, a, b)}

    return None


def _fallback_build_from_context(
    target: int,
    context_set: set[int],
    limit: int,
) -> dict[int, tuple[str, int, int]] | None:
    """Deterministic exact fallback builder for arbitrary targets (using 1 = c/c and binary/radix)."""
    ctx = set(context_set)
    if target in ctx:
        return {}
    if not (1 <= target <= limit) or not ctx:
        return None
    short = shortest_build_from_context(target, ctx, limit, max_depth=3)
    if short is not None:
        return short

    dag: dict[int, tuple[str, int, int]] = {}
    avail = set(ctx)

    def add_rule(v: int, op: str, a: int, b: int) -> None:
        if v not in avail:
            res = eval_op(op, a, b, limit)
            if res != v:
                raise ValueError("fallback_arithmetic_error")
            dag[v] = canonical_rule(op, a, b)
            avail.add(v)

    # Ensure 1 is available (c / c = 1)
    if 1 not in avail:
        c0 = min(avail)
        add_rule(1, "/", c0, c0)

    # Try radix decomposition using the best base <= target in avail
    bases = [b for b in avail if 2 <= b <= target]
    if bases:
        best_base = max(bases, key=lambda b: b if b * b <= target else 0)
        if best_base < 2:
            best_base = max(bases)
    else:
        best_base = 1

    # Build target via binary doubling from 1 (always exact, O(log target) steps)
    def build_binary(val: int) -> None:
        if val in avail:
            return
        bits = bin(val)[2:]
        cur = 1
        for bit in bits[1:]:
            nxt = cur + cur
            add_rule(nxt, "+", cur, cur)
            cur = nxt
            if bit == "1":
                nxt2 = cur + 1
                add_rule(nxt2, "+", cur, 1)
                cur = nxt2

    if best_base >= 2 and target >= best_base * 2:
        q, rem = divmod(target, best_base)
        build_binary(q)
        prod = q * best_base
        add_rule(prod, "*", q, best_base)
        if rem > 0:
            build_binary(rem)
            add_rule(target, "+", prod, rem)
    else:
        build_binary(target)

    return _closure(ctx, [target], dag)


# ---------------------------------------------------------------------------
# Candidate Shared-Hub Discovery
# ---------------------------------------------------------------------------

def _bounded_divisors(n: int, max_trial: int = 4000, max_divs: int = 32) -> list[int]:
    """Return exact proper divisors of n using bounded trial division."""
    if n <= 3:
        return []
    small: list[int] = []
    large: list[int] = []
    bound = min(math.isqrt(n), max_trial)
    for d in range(2, bound + 1):
        if n % d == 0:
            small.append(d)
            q = n // d
            if q != d:
                large.append(q)
            if len(small) + len(large) >= max_divs:
                break
    return small + list(reversed(large))


def _discover_candidate_hubs_internal(
    outputs: list[int] | set[int],
    context_set: set[int] | frozenset[int] | list[int],
    limit: int,
    incumbent_values: frozenset[int] | set[int] = frozenset(),
    max_hubs: int = 32,
) -> list[tuple[int, dict[int, tuple[str, int, int]]]]:
    """Discover candidate intermediate hubs along with their shortest build recipes."""
    ctx = set(context_set)
    outs = sorted(set(outputs) - ctx)
    if not outs or not ctx:
        return []
    forbidden = ctx | set(outs)
    inc_set = set(incumbent_values)

    # Track per-hub support across distinct outputs & discovery channels
    output_support: dict[int, set[int]] = defaultdict(set)
    channel_hits: Counter[int] = Counter()
    direct_recipes: dict[int, dict[int, tuple[str, int, int]]] = {}

    def record(h: int, out_v: int | None = None, weight: int = 1) -> None:
        if type(h) is not int or not (1 <= h <= limit) or h in forbidden:
            return
        channel_hits[h] += weight
        if out_v is not None:
            output_support[h].add(out_v)

    active_ctx = _select_active_ctx(ctx, cap=36)
    f1 = _forward_1step(ctx, limit, max_size=2400)

    # ------------------------------------------------------------------
    # Channel 1: Shared bases & power/doubling chains from context_set
    # ------------------------------------------------------------------
    for b in active_ctx:
        # Powers b^2, b^3
        b2 = b * b
        if 1 <= b2 <= limit and b2 not in forbidden:
            record(b2, weight=2)
            direct_recipes.setdefault(b2, {b2: ("*", b, b)})
            b3 = b2 * b
            if 1 <= b3 <= limit and b3 not in forbidden:
                record(b3, weight=2)
                direct_recipes.setdefault(b3, {b2: ("*", b, b), b3: canonical_rule("*", b, b2)})
        # Doubling / small multiples 2b, 3b, 4b, 6b, 8b
        d2 = b + b
        if 1 <= d2 <= limit and d2 not in forbidden:
            record(d2, weight=1)
            direct_recipes.setdefault(d2, {d2: ("+", b, b)})
            d3 = d2 + b
            if 1 <= d3 <= limit and d3 not in forbidden:
                record(d3, weight=1)
                direct_recipes.setdefault(d3, {d2: ("+", b, b), d3: canonical_rule("+", b, d2)})
            d4 = d2 + d2
            if 1 <= d4 <= limit and d4 not in forbidden:
                record(d4, weight=1)
                direct_recipes.setdefault(d4, {d2: ("+", b, b), d4: ("+", d2, d2)})

    # 2-value combinations from context_set (F1) that are 1 exact step from >= 1 output
    for h, r_h in f1.items():
        if h in forbidden:
            continue
        served_cnt = 0
        for o in outs:
            # Check if o is 1 step from {h} | ctx (specifically using h)
            if (
                (o > h and (o - h) in ctx)
                or (h > o and (h - o) in ctx)
                or (o + h <= limit and (o + h) in ctx)
                or (o == h + h)
                or (o == h * h)
                or (o % h == 0 and (o // h) in ctx)
                or (h > o and h % o == 0 and (h // o) in ctx)
                or (o * h <= limit and (o * h) in ctx)
            ):
                record(h, out_v=o, weight=4)
                served_cnt += 1
        if served_cnt >= 2:
            direct_recipes.setdefault(h, {h: r_h})

    # ------------------------------------------------------------------
    # Channel 2: Signed residuals & GCD/difference hubs
    # ------------------------------------------------------------------
    n_outs = len(outs)
    diffs: list[tuple[int, int, int]] = []
    for i in range(n_outs):
        oi = outs[i]
        for j in range(i + 1, n_outs):
            oj = outs[j]
            g = math.gcd(oi, oj)
            if g > 1:
                record(g, out_v=oi, weight=3)
                record(g, out_v=oj, weight=3)
            diff = abs(oj - oi)
            if diff > 0:
                record(diff, out_v=oi, weight=2)
                record(diff, out_v=oj, weight=2)
                diffs.append((diff, oi, oj))
    # GCD of pairwise differences
    for i in range(min(len(diffs), 24)):
        d1, oi1, oj1 = diffs[i]
        for j in range(i + 1, min(len(diffs), 24)):
            d2, oi2, oj2 = diffs[j]
            gd = math.gcd(d1, d2)
            if gd > 1:
                for ov in (oi1, oj1, oi2, oj2):
                    record(gd, out_v=ov, weight=2)

    # Quotients o_i // k, ceil(o_i / k), and rounded multiples for small k in 2..16
    quotient_owners: dict[int, set[int]] = defaultdict(set)
    for o in outs:
        for k in range(2, 17):
            q_lo = o // k
            q_hi = (o + k - 1) // k
            for q in (q_lo, q_hi):
                if 1 <= q <= limit and q not in forbidden:
                    quotient_owners[q].add(o)
                    m = q * k
                    if 1 <= m <= limit and m not in forbidden:
                        quotient_owners[m].add(o)
        # Also quotients/multiples with small/active context values
        for c in active_ctx:
            if c >= 2:
                q_lo = o // c
                q_hi = (o + c - 1) // c
                for q in (q_lo, q_hi):
                    if 1 <= q <= limit and q not in forbidden:
                        quotient_owners[q].add(o)
                        m = q * c
                        if 1 <= m <= limit and m not in forbidden:
                            quotient_owners[m].add(o)

    for cand, owners in quotient_owners.items():
        if len(owners) >= 2:
            for ov in owners:
                record(cand, out_v=ov, weight=4)

    # ------------------------------------------------------------------
    # Channel 3: Exact factorization & division hubs
    # ------------------------------------------------------------------
    divisor_owners: dict[int, set[int]] = defaultdict(set)
    product_owners: dict[int, set[int]] = defaultdict(set)
    for o in outs:
        for d in _bounded_divisors(o):
            if d not in forbidden:
                divisor_owners[d].add(o)
        for k in range(2, 17):
            p = o * k
            if p <= limit and p not in forbidden:
                product_owners[p].add(o)
                # Also check if p is close (within a context value) to another output
                for o2 in outs:
                    if o2 != o and abs(p - o2) in ctx:
                        product_owners[p].add(o2)

    for d, owners in divisor_owners.items():
        if len(owners) >= 2:
            for ov in owners:
                record(d, out_v=ov, weight=4)
        elif d in f1:
            for ov in owners:
                record(d, out_v=ov, weight=2)

    for p, owners in product_owners.items():
        if len(owners) >= 2:
            for ov in owners:
                record(p, out_v=ov, weight=3)

    # ------------------------------------------------------------------
    # Channel 4: Meet-in-the-middle forward/backward 1-step & 2-step intersections
    # ------------------------------------------------------------------
    b1_owners: dict[int, set[int]] = defaultdict(set)
    for o in outs:
        b1_o = _backward_1step(o, ctx, limit)
        for x in b1_o:
            if x not in forbidden:
                b1_owners[x].add(o)

    for x, owners in b1_owners.items():
        if len(owners) >= 2:
            for ov in owners:
                record(x, out_v=ov, weight=6)
        elif x in f1:
            for ov in owners:
                record(x, out_v=ov, weight=3)

    # 2-step backward intersection: if x in B1(o1) and y in B1(o2) share a 1-step bridge
    # Also check if any B1 value is 1 step from F1 (cost <= 2)
    b1_multi = [x for x, owners in b1_owners.items() if len(owners) >= 2]
    if len(b1_multi) < max_hubs:
        # Check single-owner B1 values that are in F1 or 1 step from F1
        b1_single = sorted(
            (x for x, owners in b1_owners.items() if len(owners) == 1 and x not in forbidden),
            key=lambda x: (x in inc_set, x),
        )[:120]
        active_ctx_set = set(active_ctx)
        for x in b1_single:
            if x in f1:
                record(x, weight=2)
            else:
                hit = _depth1_mixed(x, f1, active_ctx_set, limit)
                if hit is not None:
                    x1, rx = hit
                    if x1 != x:
                        direct_recipes.setdefault(x, {x1: f1[x1], x: rx})
                        record(x, weight=2)

    # ------------------------------------------------------------------
    # Rank candidates, prioritizing NEW hubs (not in incumbent) & multi-output support
    # ------------------------------------------------------------------
    all_cands = list(channel_hits.keys())
    all_cands.sort(
        key=lambda h: (
            -(len(output_support[h]) >= 2),
            -len(output_support[h]),
            (h in inc_set),  # False (0) before True (1) -> prioritize novel hubs
            -channel_hits[h],
            h,
        )
    )

    verified: list[tuple[int, dict[int, tuple[str, int, int]]]] = []
    # Check buildability for top candidates
    probe_limit = max(max_hubs * 4, 96)
    for h in all_cands[:probe_limit]:
        if len(verified) >= max_hubs:
            break
        recipe = direct_recipes.get(h)
        if recipe is None:
            recipe = shortest_build_from_context(h, ctx, limit, max_depth=3, _f1_cache=f1)
        if recipe is not None:
            verified.append((h, recipe))

    return verified


def discover_candidate_hubs(
    outputs: list[int] | set[int],
    context_set: set[int] | frozenset[int] | list[int],
    limit: int,
    incumbent_values: frozenset[int] | set[int] = frozenset(),
    max_hubs: int = 32,
) -> list[int]:
    """Discover up to `max_hubs` buildable intermediate hub values, prioritizing novel multi-output hubs."""
    pairs = _discover_candidate_hubs_internal(
        outputs=outputs,
        context_set=context_set,
        limit=limit,
        incumbent_values=incumbent_values,
        max_hubs=max_hubs,
    )
    return [h for h, _ in pairs]


# ---------------------------------------------------------------------------
# Non-Double-Counting Hub Utility U(h) = S(h) - C(h)
# ---------------------------------------------------------------------------

def _safe_merge_dags(
    context_set: set[int],
    outputs: list[int] | set[int],
    parts: list[dict[int, tuple[str, int, int]]],
) -> dict[int, tuple[str, int, int]] | None:
    """Merge multiple partial local DAGs without conflicting producers or cycles."""
    merged: dict[int, tuple[str, int, int]] = {}
    for part in parts:
        for v, rule in part.items():
            if v in context_set:
                continue
            if v not in merged:
                merged[v] = canonical_rule(*rule)
    try:
        return _closure(context_set, outputs, merged)
    except ValueError:
        return None


def compute_hub_utility(
    hub: int,
    hub_recipe_dag: dict[int, tuple[str, int, int]],
    outputs: list[int] | set[int],
    context_set: set[int] | frozenset[int] | list[int],
    baseline_output_dags: dict[int, dict[int, tuple[str, int, int]]],
    limit: int,
) -> tuple[int, int, int, list[int], dict[int, tuple[str, int, int]]]:
    """Compute U(h) = S(h) - C(h) against common context_set WITHOUT double-counting shared producers.

    - C(h) = len(hub_nodes) where hub_nodes are new producers not in context_set.
    - S(h) = len(union_baseline) - len(union_with_hub_excluding_hub_dag) over all served outputs.

    Returns `(utility, savings, cost, served_outputs, combined_local_dag)`.
    """
    ctx = set(context_set)
    outs = sorted(set(outputs))
    hub_nodes: dict[int, tuple[str, int, int]] = {
        v: canonical_rule(*r) for v, r in hub_recipe_dag.items() if v not in ctx
    }
    cost = len(hub_nodes)
    hub_keys = set(hub_nodes.keys())
    extended_ctx = ctx | hub_keys

    served_outputs: list[int] = []
    new_dags: dict[int, dict[int, tuple[str, int, int]]] = {}

    for o in outs:
        if o in ctx:
            continue
        base_dag = baseline_output_dags.get(o)
        base_new_keys = (set(base_dag.keys()) - ctx) if base_dag is not None else None

        if o in hub_keys:
            # Output itself is materialized inside the hub recipe DAG
            if base_new_keys is None or len(base_new_keys) > 0:
                served_outputs.append(o)
                new_dags[o] = {}
            continue

        # Search for a shorter path from extended_ctx that actually uses hub (or hub_nodes)
        max_d = 2 if (base_new_keys is None or len(base_new_keys) <= 3) else 3
        cand_dag = shortest_build_from_context(o, extended_ctx, limit, max_depth=max_d)
        if cand_dag is None:
            continue
        cand_leaves = _leaves(cand_dag)
        uses_hub = (hub in cand_leaves) or bool(cand_leaves & hub_keys)
        if not uses_hub:
            continue
        if base_new_keys is None or len(cand_dag) < len(base_new_keys):
            served_outputs.append(o)
            new_dags[o] = cand_dag

    if not served_outputs:
        # No output benefits from this hub
        base_parts = [baseline_output_dags[o] for o in outs if o in baseline_output_dags and baseline_output_dags[o]]
        combined = _safe_merge_dags(ctx, outs, base_parts) or {}
        return -cost, 0, cost, [], combined

    union_baseline: set[int] = set()
    union_with_hub_excl: set[int] = set()
    for o in served_outputs:
        base_dag = baseline_output_dags.get(o)
        if base_dag:
            union_baseline.update(set(base_dag.keys()) - ctx)
        union_with_hub_excl.update(set(new_dags[o].keys()) - ctx - hub_keys)

    savings = len(union_baseline) - len(union_with_hub_excl)
    utility = savings - cost

    # Assemble combined local DAG for all outputs
    parts: list[dict[int, tuple[str, int, int]]] = [hub_nodes]
    served_set = set(served_outputs)
    for o in outs:
        if o in ctx:
            continue
        if o in served_set:
            parts.append(new_dags[o])
        elif baseline_output_dags.get(o):
            parts.append(baseline_output_dags[o])

    combined = _safe_merge_dags(ctx, outs, parts)
    if combined is None:
        # Fall back to served-only merge if unserved baseline creates a cycle with hub_nodes
        combined = _safe_merge_dags(ctx, served_outputs, [hub_nodes, *(new_dags[o] for o in served_outputs)]) or {}

    return utility, savings, cost, sorted(served_outputs), combined


# ---------------------------------------------------------------------------
# Projection & Regional Synthesis Helpers (for B0, B1, and B2/B4)
# ---------------------------------------------------------------------------

def _projection_plan(
    kind: str,
    available: set[int],
    outputs: list[int] | set[int],
    limit: int,
) -> tuple[set[int], dict[int, tuple[str, int, int]]]:
    """Anchored projection reducing outputs to helper targets (kind 'A' radix or 'B' signed/div)."""
    goals = set(outputs) - available
    variants: dict[int, list[tuple[tuple[tuple[int, str, int, int], ...], frozenset[int]]]] = {g: [] for g in goals}
    active_avail = _select_active_ctx(available, cap=40)

    for target in sorted(goals):
        for anchor in active_avail:
            if kind == "B":
                inverses = [
                    (target - anchor, "+", anchor, False),
                    (target + anchor, "-", anchor, True),
                    (anchor - target, "-", anchor, False),
                ]
                if target % anchor == 0:
                    inverses.append((target // anchor, "*", anchor, False))
                if anchor > target and anchor % target == 0:
                    inverses.append((anchor // target, "/", anchor, False))
                if target * anchor <= limit:
                    inverses.append((target * anchor, "/", anchor, True))
                for helper, op, known, reverse in inverses:
                    if helper in goals or not (1 <= helper <= limit):
                        continue
                    left, right = (helper, known) if reverse else (known, helper)
                    if eval_op(op, left, right, limit) != target:
                        continue
                    rule = (target, *canonical_rule(op, left, right))
                    helpers = frozenset({helper} - available)
                    variants[target].append(((rule,), helpers))
            elif kind == "A":
                if anchor <= 1:
                    continue
                q = target // anchor
                for quotient in (q, q + 1):
                    if quotient < 1:
                        continue
                    multiple = quotient * anchor
                    if not (1 <= multiple <= limit):
                        continue
                    offset = target - multiple
                    helper_vals = {quotient}
                    if offset != 0:
                        if multiple in goals or abs(offset) in goals or not (1 <= abs(offset) <= limit):
                            continue
                        helper_vals.add(abs(offset))
                    elif multiple != target:
                        continue
                    if helper_vals & goals:
                        continue
                    rules_list: list[tuple[int, str, int, int]] = []
                    if multiple not in available:
                        rules_list.append((multiple, *canonical_rule("*", anchor, quotient)))
                    else:
                        helper_vals.discard(quotient)
                    if offset != 0:
                        op_off = "+" if offset > 0 else "-"
                        rules_list.append((target, *canonical_rule(op_off, multiple, abs(offset))))
                    variants[target].append((tuple(rules_list), frozenset(helper_vals - available)))

    supports = Counter(
        h for choices in variants.values() for h in {v for _, helpers in choices for v in helpers}
    )
    selected: dict[int, tuple[str, int, int]] = {}
    introduced: set[int] = set()
    for target, choices in sorted(variants.items(), key=lambda it: (len(it[1]), it[0])):
        if not choices:
            continue

        def rank(item: tuple[tuple[tuple[int, str, int, int], ...], frozenset[int]]) -> tuple[float, int, tuple[int, ...]]:
            rules, helpers = item
            fresh = helpers - introduced
            weighted = sum(1.0 / max(1, supports[v]) for v in fresh)
            return (len(rules) + weighted, len(fresh), tuple(sorted(fresh)))

        for rules, helpers in sorted(choices, key=rank):
            if any(v in selected and selected[v] != (op, a, b) for v, op, a, b in rules):
                continue
            for v, op, a, b in rules:
                selected[v] = (op, a, b)
            introduced.update(helpers)
            break

    introduced.update(goals - selected.keys())
    return introduced, selected


def _build_chained_local(
    outputs_order: list[int],
    context_set: set[int],
    baseline_dags: dict[int, dict[int, tuple[str, int, int]]],
    limit: int,
    initial_dag: dict[int, tuple[str, int, int]] | None = None,
) -> dict[int, tuple[str, int, int]] | None:
    """Build outputs sequentially, allowing each built output & its intermediates to help later ones."""
    cur_dag: dict[int, tuple[str, int, int]] = dict(initial_dag) if initial_dag else {}
    cur_ctx = set(context_set) | set(cur_dag.keys())

    for o in outputs_order:
        if o in cur_ctx:
            continue
        step = shortest_build_from_context(o, cur_ctx, limit, max_depth=3)
        base = baseline_dags.get(o)
        chosen: dict[int, tuple[str, int, int]] | None = None
        if step is not None and base is not None:
            base_extra = {v: r for v, r in base.items() if v not in cur_ctx}
            chosen = step if len(step) <= len(base_extra) else base_extra
        elif step is not None:
            chosen = step
        elif base is not None:
            chosen = {v: r for v, r in base.items() if v not in cur_ctx}
        else:
            chosen = _fallback_build_from_context(o, cur_ctx, limit)
        if chosen is None:
            return None
        for v, r in chosen.items():
            if v not in cur_ctx:
                cur_dag[v] = canonical_rule(*r)
                cur_ctx.add(v)

    try:
        return _closure(set(context_set), outputs_order, cur_dag)
    except ValueError:
        return None


def _graft_and_validate(
    puzzle: Puzzle,
    survivor: dict[int, tuple[str, int, int]],
    frontier_kept: set[int],
    outputs: list[int],
    local_candidate: dict[int, tuple[str, int, int]],
) -> tuple[dict[int, tuple[str, int, int]], dict[int, tuple[str, int, int]]] | None:
    """Strictly validate and graft a local candidate onto survivor.

    Never treats frontier anchors as free: the returned global DAG includes every live
    paid producer from `survivor` and `local`.
    """
    seeds = set(puzzle.starting_values)
    limit = puzzle.value_limit
    available = seeds | frontier_kept
    try:
        norm_local = _normalize_graph(local_candidate, limit)
        local_live = _closure(available, outputs, norm_local)
        # Merge: survivor defines surviving anchors; local defines newly synthesized nodes
        merged = {**local_live, **survivor}
        global_live = _closure(seeds, puzzle.targets, merged)
        # Re-verify exact arithmetic & canonicalization on the entire global DAG
        global_live = _normalize_graph(global_live, limit)
        order = ordered(seeds, puzzle.targets, global_live)
        if order is None:
            return None
        # Confirm every puzzle target is covered
        covered = seeds | set(global_live.keys())
        if not set(puzzle.targets) <= covered:
            return None
        return global_live, local_live
    except ValueError:
        return None


def _identify_new_shared_hubs(
    local_dag: dict[int, tuple[str, int, int]],
    outputs: list[int],
    inc_values: set[int],
    context_set: set[int],
) -> list[int]:
    """Identify intermediate values in local_dag that are NOT in incumbent and serve >= 2 outputs."""
    output_uses: Counter[int] = Counter()
    for o in outputs:
        if o in local_dag:
            try:
                fp = _closure(context_set, [o], local_dag)
            except ValueError:
                continue
            for v in fp:
                if v != o:
                    output_uses[v] += 1
    out_set = set(outputs)
    return sorted(
        v for v, cnt in output_uses.items()
        if cnt >= 2 and v not in inc_values and v not in context_set and v not in out_set
    )


# ---------------------------------------------------------------------------
# Main Contract Synthesis Entry Point
# ---------------------------------------------------------------------------

def synthesize_for_contract(
    puzzle: Puzzle,
    inc_graph: dict[int, tuple[str, int, int]] | list[list[Any]],
    contract: dict[str, Any],
    *,
    mode: str = "hubs",
    cpu_budget: float = 0.4,
    seed: int = 42,
) -> dict[str, Any]:
    """Synthesize candidate local/global DAGs for a frontier contract.

    Modes:
      - "anchored_fixed": B0 control (anchored projection + direct regional build on frontier_kept)
      - "flexible_no_hubs": B1 (projection/residual/chained build on F1 frontier_kept, no hub discovery)
      - "hubs": B2/B4 (full shared-hub discovery + U(h)=S(h)-C(h) ranking + multi-hub composition)
    """
    if mode not in ("anchored_fixed", "flexible_no_hubs", "hubs"):
        raise ValueError(f"unknown_mode: {mode}")

    t_start = time.process_time()
    rng = random.Random(seed)
    seeds = set(puzzle.starting_values)
    limit = puzzle.value_limit

    inc_norm = _normalize_graph(inc_graph, limit)
    inc_values = set(inc_norm.keys())
    survivor = _normalize_graph(contract["survivor"], limit)
    # Verify survivor itself is closed from seeds
    _closure(seeds, list(survivor.keys()), survivor)

    frontier_raw = contract.get("frontier_kept", contract.get("frontier", []))
    frontier_kept = set(int(x) for x in frontier_raw)
    if not frontier_kept <= set(survivor.keys()) or (frontier_kept & seeds):
        raise ValueError("unsupported_frontier")

    outputs_raw = contract.get("outputs", contract.get("goals", []))
    outputs = sorted(set(int(x) for x in outputs_raw))
    context_set = seeds | frontier_kept
    active_outputs = [o for o in outputs if o not in context_set]

    # Build baseline per-output local DAGs from context_set (incumbent sub-DAG vs shortest_build)
    f1_cache = _forward_1step(context_set, limit, max_size=2400)
    baseline_dags: dict[int, dict[int, tuple[str, int, int]]] = {}
    for o in active_outputs:
        inc_sub: dict[int, tuple[str, int, int]] | None = None
        if o in inc_norm:
            try:
                inc_sub = _closure(context_set, [o], inc_norm)
            except ValueError:
                inc_sub = None
        short_sub = shortest_build_from_context(o, context_set, limit, max_depth=3, _f1_cache=f1_cache)
        if short_sub is not None and inc_sub is not None:
            baseline_dags[o] = short_sub if len(short_sub) <= len(inc_sub) else inc_sub
        elif short_sub is not None:
            baseline_dags[o] = short_sub
        elif inc_sub is not None:
            baseline_dags[o] = inc_sub
        else:
            fb = _fallback_build_from_context(o, context_set, limit)
            if fb is not None:
                baseline_dags[o] = fb

    # Candidate tracking
    candidates_tested = 0
    valid_dags = 0
    seen_global: dict[tuple[tuple[int, str, int, int], ...], dict[str, Any]] = {}
    new_producer_rules: set[tuple[int, str, int, int]] = set()
    all_new_shared_hubs: set[int] = set()

    def budget_exhausted() -> bool:
        return (time.process_time() - t_start) >= cpu_budget

    def register_candidate(
        local_cand: dict[int, tuple[str, int, int]] | None,
        hub_util_info: dict[int, dict[str, Any]] | None = None,
    ) -> None:
        nonlocal candidates_tested, valid_dags
        if local_cand is None:
            return
        candidates_tested += 1
        res = _graft_and_validate(puzzle, survivor, frontier_kept, outputs, local_cand)
        if res is None:
            return
        global_live, local_live = res
        valid_dags += 1

        # Extract all valid new producer rules relative to incumbent
        for v, (op, a, b) in global_live.items():
            if inc_norm.get(v) != (op, a, b):
                new_producer_rules.add((v, op, a, b))

        gkey = canonical_graph_key(global_live)
        if gkey in seen_global:
            return

        new_hubs = _identify_new_shared_hubs(local_live, outputs, inc_values, context_set)
        all_new_shared_hubs.update(new_hubs)
        new_prod_count = sum(1 for v, r in global_live.items() if inc_norm.get(v) != r)

        seen_global[gkey] = {
            "graph": global_live,
            "global_cost": len(global_live),
            "regional_cost": len(local_live),
            "new_shared_hubs": new_hubs,
            "hub_utilities": dict(hub_util_info) if hub_util_info else {},
            "new_producers": new_prod_count,
        }

    # ------------------------------------------------------------------
    # Step 1: Direct / Chained / Projected Candidates (all modes)
    # ------------------------------------------------------------------
    if not active_outputs:
        register_candidate({})
    else:
        # 1a. Union of baseline per-output DAGs
        base_merged = _safe_merge_dags(context_set, outputs, list(baseline_dags.values()))
        register_candidate(base_merged)

        # 1b. Anchored projections (kind A radix & kind B signed/div)
        for kind in ("B", "A"):
            if budget_exhausted():
                break
            helpers, terminal = _projection_plan(kind, context_set, active_outputs, limit)
            if terminal:
                helper_dag = _build_chained_local(sorted(helpers), context_set, {}, limit)
                if helper_dag is not None:
                    composed = {**helper_dag, **terminal}
                    register_candidate(composed)

        # 1c. Chained builds with multiple output orderings
        orderings = [
            sorted(active_outputs),
            sorted(active_outputs, reverse=True),
            sorted(active_outputs, key=lambda o: (len(baseline_dags.get(o, {})), o)),
        ]
        if mode in ("flexible_no_hubs", "hubs") and len(active_outputs) > 2:
            shuf = list(active_outputs)
            rng.shuffle(shuf)
            orderings.append(shuf)

        for ord_outs in orderings:
            if budget_exhausted():
                break
            chained = _build_chained_local(ord_outs, context_set, baseline_dags, limit)
            register_candidate(chained)

    # ------------------------------------------------------------------
    # Step 2: Shared-Hub Discovery, Utility Ranking & Multi-Hub Composition (mode == "hubs")
    # ------------------------------------------------------------------
    if mode == "hubs" and active_outputs and not budget_exhausted():
        cand_hub_pairs = _discover_candidate_hubs_internal(
            outputs=active_outputs,
            context_set=context_set,
            limit=limit,
            incumbent_values=inc_values,
            max_hubs=32,
        )

        scored_hubs: list[tuple[int, int, int, list[int], int, dict[int, tuple[str, int, int]], dict[int, tuple[str, int, int]]]] = []
        for hub, hub_dag in cand_hub_pairs:
            if budget_exhausted():
                break
            utility, savings, cost, served, combined = compute_hub_utility(
                hub=hub,
                hub_recipe_dag=hub_dag,
                outputs=active_outputs,
                context_set=context_set,
                baseline_output_dags=baseline_dags,
                limit=limit,
            )
            if served:
                scored_hubs.append((utility, savings, cost, served, hub, hub_dag, combined))
                h_info = {
                    hub: {
                        "utility": utility,
                        "savings": savings,
                        "cost": cost,
                        "served_outputs": served,
                    }
                }
                register_candidate(combined, hub_util_info=h_info)
                # Also chain remaining outputs after committing this hub
                chained_with_hub = _build_chained_local(
                    sorted(active_outputs),
                    context_set,
                    baseline_dags,
                    limit,
                    initial_dag=hub_dag,
                )
                register_candidate(chained_with_hub, hub_util_info=h_info)

        # Sort hubs by utility descending, then novel hubs first, then more served outputs
        scored_hubs.sort(
            key=lambda item: (
                -item[0],               # utility descending
                (item[4] in inc_values),  # novel hub preferred
                -len(item[3]),          # served outputs descending
                item[2],                # cost ascending
                item[4],                # hub value tie-break
            )
        )

        # Multi-hub greedy composition: sequentially add positive-utility hubs
        if scored_hubs and not budget_exhausted():
            cur_ctx = set(context_set)
            acc_hub_dag: dict[int, tuple[str, int, int]] = {}
            cur_base = dict(baseline_dags)
            used_hub_info: dict[int, dict[str, Any]] = {}
            remaining_hubs = [(h, hd) for _, _, _, _, h, hd, _ in scored_hubs[:12]]

            for _ in range(min(4, len(remaining_hubs))):
                if budget_exhausted():
                    break
                best_step = None
                for hub, hub_dag in remaining_hubs:
                    if hub in cur_ctx:
                        continue
                    # Re-check shortest build from expanded cur_ctx
                    new_hub_dag = {v: r for v, r in hub_dag.items() if v not in cur_ctx}
                    u, s, c, served, comb = compute_hub_utility(
                        hub=hub,
                        hub_recipe_dag=new_hub_dag,
                        outputs=active_outputs,
                        context_set=cur_ctx,
                        baseline_output_dags=cur_base,
                        limit=limit,
                    )
                    if u > 0 and served:
                        cand_tuple = (u, -(hub in inc_values), len(served), -c, hub, new_hub_dag, s, c, served)
                        if best_step is None or cand_tuple > best_step:
                            best_step = cand_tuple
                if best_step is None:
                    break
                u, _, _, _, hub, new_hub_dag, s, c, served = best_step
                for v, r in new_hub_dag.items():
                    if v not in cur_ctx:
                        acc_hub_dag[v] = r
                        cur_ctx.add(v)
                used_hub_info[hub] = {
                    "utility": u,
                    "savings": s,
                    "cost": c,
                    "served_outputs": served,
                }
                # Update baseline dags for next round
                for o in active_outputs:
                    if o in cur_ctx:
                        cur_base[o] = {}
                    else:
                        sh = shortest_build_from_context(o, cur_ctx, limit, max_depth=2)
                        if sh is not None and (o not in cur_base or len(sh) < len(cur_base[o])):
                            cur_base[o] = sh

                multi_cand = _build_chained_local(
                    sorted(active_outputs),
                    context_set,
                    baseline_dags,
                    limit,
                    initial_dag=acc_hub_dag,
                )
                register_candidate(multi_cand, hub_util_info=used_hub_info)

        # Pairwise composition of top 5 hubs
        top_k = scored_hubs[:5]
        for i in range(len(top_k)):
            if budget_exhausted():
                break
            u1, s1, c1, srv1, h1, hd1, _ = top_k[i]
            for j in range(i + 1, len(top_k)):
                if budget_exhausted():
                    break
                u2, s2, c2, srv2, h2, hd2, _ = top_k[j]
                pair_init = dict(hd1)
                for v, r in hd2.items():
                    pair_init.setdefault(v, r)
                pair_info = {
                    h1: {"utility": u1, "savings": s1, "cost": c1, "served_outputs": srv1},
                    h2: {"utility": u2, "savings": s2, "cost": c2, "served_outputs": srv2},
                }
                pair_cand = _build_chained_local(
                    sorted(active_outputs),
                    context_set,
                    baseline_dags,
                    limit,
                    initial_dag=pair_init,
                )
                register_candidate(pair_cand, hub_util_info=pair_info)

    dags_list = sorted(
        seen_global.values(),
        key=lambda d: (d["global_cost"], d["regional_cost"], -len(d["new_shared_hubs"])),
    )
    cpu_s = time.process_time() - t_start

    return {
        "dags": dags_list,
        "producer_rules": sorted(new_producer_rules),
        "metrics": {
            "candidates_tested": candidates_tested,
            "valid_dags": valid_dags,
            "unique_dags": len(dags_list),
            "new_shared_hubs_count": len(all_new_shared_hubs),
            "best_global_cost": dags_list[0]["global_cost"] if dags_list else None,
            "best_regional_cost": min((d["regional_cost"] for d in dags_list), default=None),
            "cpu_s": round(cpu_s, 6),
        },
    }
