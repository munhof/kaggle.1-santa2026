"""Global macro arithmetic decomposition synthesizer for Santa 2026 (G11).

Constructs complete, valid arithmetic DAGs from scratch (without requiring an
incumbent DAG template) using non-local algebraic constructions:
  1. base_decomp       : Alternative arithmetic bases, wNAF / balanced signed digits, power ladders
  2. mult_decomp       : Simultaneous factorization (trial div + Pollard rho + pairwise GCDs) & multiplicative hubs
  3. shared_hub_decomp : Inter-target chaining (MST diffs, multiplicative/divisive residuals, prefix hubs)
  4. mixed_decomp      : Hybrid clustering (coupled clusters + isolated targets in one shared DAG)
  5. tiny_decomp       : Exact layered BFS / meet-in-the-middle control for small puzzles
  6. synthesize_macro  : Family-aware & uncertainty-aware portfolio dispatcher
"""
from __future__ import annotations

import math
import time
from collections import Counter, defaultdict, deque
from typing import Any

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_partial import ordered
from scripts.experimental_recipe_transfer import checked
from scripts.global_regions import signature


# ---------------------------------------------------------------------------
# Precomputed small primes up to 10,000 for fast trial division
# ---------------------------------------------------------------------------

def _sieve_primes(limit: int) -> tuple[int, ...]:
    sieve = bytearray(b"\x01") * (limit + 1)
    sieve[0:2] = b"\x00\x00"
    for p in range(2, int(limit ** 0.5) + 1):
        if sieve[p]:
            sieve[p * p : limit + 1 : p] = b"\x00" * ((limit - p * p) // p + 1)
    return tuple(i for i, is_p in enumerate(sieve) if is_p)


SMALL_PRIMES: tuple[int, ...] = _sieve_primes(10_000)


# ---------------------------------------------------------------------------
# Fast deterministic primality & bounded Pollard's rho factorization
# ---------------------------------------------------------------------------

def _is_probable_prime(n: int) -> bool:
    if n < 2:
        return False
    for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if n == p:
            return True
        if n % p == 0:
            return False
    d = n - 1
    s = 0
    while d % 2 == 0:
        d //= 2
        s += 1
    # Deterministic bases for all n < 3.317e24
    for a in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if a >= n:
            continue
        x = pow(a, d, n)
        if x == 1 or x == n - 1:
            continue
        for _ in range(s - 1):
            x = (x * x) % n
            if x == n - 1:
                break
        else:
            return False
    return True


def _pollard_rho_once(n: int, max_steps: int = 1500) -> int | None:
    if n % 2 == 0:
        return 2
    for c in (1, 2, 3, 5, 7):
        y = 2
        m = 64
        g = 1
        r = 1
        q = 1
        steps = 0
        while g == 1 and steps < max_steps:
            x = y
            for _ in range(r):
                y = (y * y + c) % n
            k = 0
            while k < r and g == 1 and steps < max_steps:
                ys = y
                bound = min(m, r - k)
                for _ in range(bound):
                    y = (y * y + c) % n
                    q = (q * abs(x - y)) % n
                    steps += 1
                g = math.gcd(q, n)
                k += m
            r *= 2
        if g == n:
            while True:
                ys = (ys * ys + c) % n
                g = math.gcd(abs(x - ys), n)
                if g > 1:
                    break
        if 1 < g < n:
            return g
    return None


def factorize_bounded(
    n: int,
    extra_divisors: tuple[int, ...] = (),
    rho_steps: int = 1200,
) -> tuple[Counter[int], int]:
    """Return (prime_factors_counter, unfactored_cofactor) where product == n."""
    factors: Counter[int] = Counter()
    rem = n
    if rem <= 1:
        return factors, rem

    # First try extra discovered divisors (e.g. from pairwise GCDs / seeds)
    for d in extra_divisors:
        if d > 1 and rem >= d and rem % d == 0:
            while rem % d == 0:
                rem //= d
                factors[d] += 1
            if rem == 1:
                return factors, 1

    # Trial division up to 10^4
    for p in SMALL_PRIMES:
        if p * p > rem:
            break
        if rem % p == 0:
            c = 0
            while rem % p == 0:
                rem //= p
                c += 1
            factors[p] += c
    if rem == 1:
        return factors, 1
    if _is_probable_prime(rem):
        factors[rem] += 1
        return factors, 1

    # Bounded Pollard rho splitting
    stack = [rem]
    unfactored = 1
    while stack:
        cur = stack.pop()
        if cur == 1:
            continue
        if _is_probable_prime(cur):
            factors[cur] += 1
            continue
        d = _pollard_rho_once(cur, max_steps=rho_steps)
        if d is None or d == cur:
            unfactored *= cur
        else:
            stack.append(d)
            stack.append(cur // d)

    # Split any composite factors inserted via extra_divisors if small
    return factors, unfactored


# ---------------------------------------------------------------------------
# Core DAG Builder & Self-Verification
# ---------------------------------------------------------------------------

class DagBuilder:
    """Incremental acyclic arithmetic DAG builder with exact range checking."""

    def __init__(self, puzzle: Puzzle) -> None:
        self.puzzle = puzzle
        self.limit = puzzle.value_limit
        self.initial: set[int] = set(puzzle.starting_values)
        self.targets: set[int] = set(puzzle.targets)
        self.graph: dict[int, tuple[str, int, int]] = {}
        self.available: set[int] = set(puzzle.starting_values)

    def add(self, op: str, a: int, b: int) -> int:
        if a not in self.available or b not in self.available:
            raise ValueError(f"Operand not available: {a}, {b}")
        v = checked(op, a, b, self.limit)
        if v not in self.available:
            self.graph[v] = (op, a, b)
            self.available.add(v)
        return v

    def try_one_op(self, target: int, pool: list[int] | None = None) -> bool:
        """If target can be produced in 1 op from available (or pool), add it."""
        if target in self.available:
            return True
        avail = self.available
        cand = pool if pool is not None else (
            list(avail) if len(avail) <= 256 else sorted(avail)[:128] + sorted(avail)[-128:]
        )
        lim = self.limit
        for x in cand:
            # target = x + y
            y = target - x
            if y > 0 and y in avail:
                self.add("+", x, y)
                return True
            # target = y - x -> y = target + x
            y = target + x
            if y <= lim and y in avail:
                self.add("-", y, x)
                return True
            # target = x - y -> y = x - target
            y = x - target
            if y > 0 and y in avail:
                self.add("-", x, y)
                return True
            # target = x * y
            if target % x == 0:
                y = target // x
                if y in avail:
                    self.add("*", x, y)
                    return True
            # target = y / x -> y = target * x
            y = target * x
            if y <= lim and y in avail:
                self.add("/", y, x)
                return True
            # target = x / y -> y = x // target
            if x > target and x % target == 0:
                y = x // target
                if y in avail:
                    self.add("/", x, y)
                    return True
        return False

    def ensure_one(self) -> int:
        if 1 in self.available:
            return 1
        s = min(self.available)
        return self.add("/", s, s)

    def ensure_two(self) -> int:
        if 2 in self.available:
            return 2
        if self.try_one_op(2):
            return 2
        one = self.ensure_one()
        return self.add("+", one, one)

    def ensure_small(self, n: int) -> int:
        """Build a positive integer n compactly using already-available values."""
        if n in self.available:
            return n
        if n < 1 or n > self.limit:
            raise ValueError(f"Value {n} out of [1, {self.limit}]")
        if self.try_one_op(n):
            return n
        if n == 1:
            return self.ensure_one()
        if n == 2:
            return self.ensure_two()
        # Try 2-op via doubling/halving or closest neighbor
        if n % 2 == 0 and (n // 2) in self.available:
            half = n // 2
            return self.add("+", half, half)
        if n <= 64:
            # Try factoring small n
            for d in range(int(n ** 0.5), 1, -1):
                if n % d == 0:
                    a = self.ensure_small(d)
                    b = self.ensure_small(n // d)
                    return self.add("*", a, b)
            # NAF / binary step
            if n % 2 == 0:
                half = self.ensure_small(n // 2)
                return self.add("+", half, half)
            if (n & 3) == 3 and n + 1 <= self.limit:
                hi = self.ensure_small((n + 1) // 2)
                dbl = self.add("+", hi, hi)
                one = self.ensure_one()
                return self.add("-", dbl, one)
            lo = self.ensure_small(n - 1)
            one = self.ensure_one()
            return self.add("+", lo, one)
        return self.build_naf(n)

    def build_naf(self, n: int, width: int = 5) -> int:
        """Build positive integer n using shared width-w NAF (defaults to w=5)."""
        if n in self.available:
            return n
        if self.try_one_op(n):
            return n
        if n <= 64:
            return self.ensure_small(n)
        w = width if n >= 256 else 3
        digits = _wnaf_digits(n, w, self.limit)
        # Ensure small powers of 2 up to max gap (shared across all calls)
        self.ensure_two()
        max_gap = 1
        gap = 0
        for d in reversed(digits[:-1]):
            if d == 0:
                gap += 1
            else:
                if gap + 1 > max_gap:
                    max_gap = gap + 1
                gap = 0
        if gap > max_gap:
            max_gap = gap
        pow2: dict[int, int] = {1: 2}
        for e in range(2, min(max_gap, 16) + 1):
            if (1 << e) > self.limit:
                break
            if (1 << e) in self.available:
                pow2[e] = 1 << e
            elif e % 2 == 0 and (e // 2) in pow2:
                half = pow2[e // 2]
                pow2[e] = self.add("*", half, half)
            else:
                pow2[e] = self.add("+", pow2[e - 1], pow2[e - 1])
        max_pow_e = max(pow2.keys())

        acc = self.ensure_small(digits[-1])
        idx = len(digits) - 2
        while idx >= 0:
            gap = 1
            while idx >= 0 and digits[idx] == 0:
                gap += 1
                idx -= 1
            if idx < 0:
                shift = gap - 1
                while shift > 0:
                    if shift == 1:
                        acc = self.add("+", acc, acc)
                        shift -= 1
                    else:
                        step = min(shift, max_pow_e)
                        acc = self.add("*", acc, pow2[step])
                        shift -= step
                break
            rem_gap = gap
            while rem_gap > 0:
                if rem_gap == 1:
                    acc = self.add("+", acc, acc)
                    rem_gap -= 1
                else:
                    step = min(rem_gap, max_pow_e)
                    acc = self.add("*", acc, pow2[step])
                    rem_gap -= step
            d = digits[idx]
            if d > 0:
                dv = self.ensure_small(d)
                acc = self.add("+", acc, dv)
            elif d < 0:
                dv = self.ensure_small(-d)
                acc = self.add("-", acc, dv)
            idx -= 1
        return acc

    def ensure_power(self, base: int, exp: int) -> int:
        """Build base^exp using binary exponentiation (reusing cached powers)."""
        if exp == 0:
            return self.ensure_one()
        b = self.ensure_small(base) if base not in self.available else base
        if exp == 1:
            return b
        val = pow(base, exp)
        if val in self.available:
            return val
        if exp % 2 == 0:
            half = self.ensure_power(base, exp // 2)
            return self.add("*", half, half)
        prev = self.ensure_power(base, exp - 1)
        return self.add("*", prev, b)

    def safe_signed_sum(self, pos_terms: list[int], neg_terms: list[int], expected: int) -> int:
        """Sum positive terms and subtract negative terms while staying in [1, limit]."""
        if expected in self.available:
            return expected
        pos = sorted([x for x in pos_terms if x > 0], reverse=True)
        neg = sorted([x for x in neg_terms if x > 0], reverse=True)
        if not pos:
            raise ValueError("safe_signed_sum requires at least one positive term")

        # Cancel any identical terms
        if neg:
            pc = Counter(pos)
            nc = Counter(neg)
            common = pc & nc
            if common:
                pc -= common
                nc -= common
                pos = sorted(pc.elements(), reverse=True)
                neg = sorted(nc.elements(), reverse=True)

        acc = pos.pop(0)
        lim = self.limit
        while pos or neg:
            progressed = False
            # Prefer adding a positive term if it fits
            if pos:
                for idx, p in enumerate(pos):
                    if acc + p <= lim:
                        acc = self.add("+", acc, p)
                        pos.pop(idx)
                        progressed = True
                        break
            if progressed:
                continue
            # Otherwise subtract a negative term that keeps acc >= 1
            if neg:
                for idx, n in enumerate(neg):
                    if acc - n >= 1:
                        acc = self.add("-", acc, n)
                        neg.pop(idx)
                        progressed = True
                        break
            if progressed:
                continue
            # Rare deadlock: both remaining p and n are large; combine a pair (p, n) first
            if pos and neg:
                p = pos.pop(0)
                n = neg.pop(0)
                if p > n:
                    diff = self.add("-", p, n)
                    pos.append(diff)
                    pos.sort(reverse=True)
                elif n > p:
                    diff = self.add("-", n, p)
                    neg.append(diff)
                    neg.sort(reverse=True)
                continue
            raise ValueError(f"Could not assemble signed sum for {expected}")

        if acc != expected:
            raise ValueError(f"Signed sum mismatch: got {acc}, expected {expected}")
        return acc


def verify_producers(puzzle: Puzzle, producers: list[list[Any]]) -> None:
    """Strictly verify acyclicity, exact arithmetic, range bounds, and target coverage."""
    avail = set(puzzle.starting_values)
    for step in producers:
        if len(step) != 4:
            raise ValueError(f"Malformed producer: {step}")
        v, op, a, b = step
        if a not in avail or b not in avail:
            raise ValueError(f"Missing operand in {step}")
        if v in avail:
            raise ValueError(f"Redundant or cyclic producer for {v}")
        res = checked(op, a, b, puzzle.value_limit)
        if res != v:
            raise ValueError(f"Arithmetic mismatch in {step}: got {res}")
        avail.add(v)
    missing = set(puzzle.targets) - avail
    if missing:
        raise ValueError(f"Uncovered targets: {sorted(missing)[:5]}")


def finalize_candidate(
    puzzle: Puzzle,
    builder: DagBuilder,
    strategy: str,
    family: str,
    cpu_seconds: float,
    provenance: dict[str, Any],
) -> dict[str, Any] | None:
    """Prune dead producers, topologically sort, self-verify, and package candidate."""
    order = ordered(builder.initial, puzzle.targets, builder.graph)
    if order is None:
        return None
    producers: list[list[Any]] = []
    for v in order:
        op, a, b = builder.graph[v]
        producers.append([v, op, a, b])

    verify_producers(puzzle, producers)

    # Count shared hubs: non-target producers with out-degree >= 2 (distinct consumers)
    consumers: dict[int, set[int]] = defaultdict(set)
    for v, _op, a, b in producers:
        consumers[a].add(v)
        consumers[b].add(v)
    target_set = set(puzzle.targets)
    shared_hubs = sum(
        1 for v, _op, _a, _b in producers
        if v not in target_set and len(consumers[v]) >= 2
    )

    cand_hash = signature(producers)
    return {
        "puzzle_id": puzzle.id,
        "method": "macro_synthesis",
        "strategy": strategy,
        "family": family,
        "producers": producers,
        "target_count": len(puzzle.targets),
        "shared_hubs": shared_hubs,
        "global_dag_cost": len(producers),
        "candidate_hash": cand_hash,
        "cpu_seconds": round(max(0.0, cpu_seconds), 6),
        "provenance": provenance,
    }


# ---------------------------------------------------------------------------
# Digit Decomposition Helpers (NAF, wNAF, Balanced Base-B)
# ---------------------------------------------------------------------------

def _naf_digits(n: int, limit: int) -> list[int]:
    """Return little-endian NAF digits in {-1, 0, +1} for n >= 1, guarding limit."""
    digits: list[int] = []
    cur = n
    # Track if a carry could push top power above limit
    while cur > 0:
        if cur & 1:
            d = 2 - (cur & 3)  # +1 if cur%4==1 else -1 if cur%4==3
            if d == -1 and cur + 1 > limit:
                d = 1
            cur -= d
        else:
            d = 0
        digits.append(d)
        cur //= 2
    # Check if partial Horner evaluation would overflow limit; if so, fall back to standard binary
    acc = 1
    overflow = False
    for d in reversed(digits[:-1]):
        acc = acc * 2
        if acc > limit:
            overflow = True
            break
        acc += d
        if acc < 1 or acc > limit:
            overflow = True
            break
    if overflow:
        digits = []
        cur = n
        while cur > 0:
            digits.append(cur & 1)
            cur >>= 1
    return digits


def _balanced_base_digits(n: int, base: int, limit: int) -> list[int]:
    """Return little-endian balanced signed digits in [-(base//2), +(base//2)]."""
    if base == 2:
        return _naf_digits(n, limit)
    half = base // 2
    digits: list[int] = []
    cur = n
    power = 1
    while cur > 0:
        r = cur % base
        if r > half and (cur - r + base) * power <= limit:
            r -= base
        digits.append(r)
        cur = (cur - r) // base
        power *= base
    # Verify Horner safety; if any step overflows limit, fall back to unsigned base-B
    acc = digits[-1]
    overflow = acc < 1 or acc > limit
    if not overflow:
        for d in reversed(digits[:-1]):
            acc = acc * base
            if acc > limit:
                overflow = True
                break
            acc += d
            if acc < 1 or acc > limit:
                overflow = True
                break
    if overflow:
        digits = []
        cur = n
        while cur > 0:
            digits.append(cur % base)
            cur //= base
    return digits


def _wnaf_digits(n: int, width: int, limit: int) -> list[int]:
    """Return little-endian width-w NAF digits (odd in [-(2^(w-1)-1), +(2^(w-1)-1)])."""
    if width <= 2:
        return _naf_digits(n, limit)
    mod = 1 << width
    half = mod >> 1
    digits: list[int] = []
    cur = n
    while cur > 0:
        if cur & 1:
            r = cur & (mod - 1)
            if r >= half:
                d = r - mod
                if cur - d > limit:
                    d = r
            else:
                d = r
            cur -= d
            digits.append(d)
        else:
            digits.append(0)
        cur >>= 1
    # Check Horner safety
    acc = digits[-1]
    overflow = acc < 1 or acc > limit
    if not overflow:
        for d in reversed(digits[:-1]):
            acc *= 2
            if acc > limit:
                overflow = True
                break
            acc += d
            if acc < 1 or acc > limit:
                overflow = True
                break
    if overflow:
        return _naf_digits(n, limit)
    return digits


# ---------------------------------------------------------------------------
# Strategy 1: Alternative Arithmetic Bases & Power Chains (base_decomp)
# ---------------------------------------------------------------------------

def _build_base_horner(puzzle: Puzzle, base: int) -> DagBuilder | None:
    """Build all targets via skip-zero Horner in balanced base `base`."""
    if base < 2 or base > puzzle.value_limit:
        return None
    b = DagBuilder(puzzle)
    targets = sorted(set(puzzle.targets) - b.available)
    if not targets:
        return b

    decomps: dict[int, list[int]] = {}
    max_gap = 1
    needed_digits: set[int] = set()
    for t in targets:
        digs = _balanced_base_digits(t, base, puzzle.value_limit)
        decomps[t] = digs
        gap = 0
        for d in reversed(digs[:-1]):
            if d == 0:
                gap += 1
            else:
                if gap + 1 > max_gap:
                    max_gap = gap + 1
                gap = 0
                needed_digits.add(abs(d))
        if gap > max_gap:
            max_gap = gap
        needed_digits.add(abs(digs[-1]))

    # Materialize base and needed powers of base
    b.ensure_small(base)
    pow_cache: dict[int, int] = {1: base}
    cur_p = base
    for e in range(2, max_gap + 1):
        if cur_p * base > puzzle.value_limit:
            break
        cur_p = b.ensure_power(base, e)
        pow_cache[e] = cur_p

    # Materialize needed digits in ascending order
    for d in sorted(needed_digits):
        if d > 0:
            b.ensure_small(d)

    # Evaluate each target via skip-zero Horner (sharing prefixes automatically!)
    for t in targets:
        if t in b.available or b.try_one_op(t):
            continue
        digs = decomps[t]
        acc = b.ensure_small(digs[-1])
        idx = len(digs) - 2
        while idx >= 0:
            gap = 1
            while idx >= 0 and digs[idx] == 0:
                gap += 1
                idx -= 1
            if idx < 0:
                # Trailing zeros: multiply by base^(gap-1)
                shift = gap - 1
                while shift > 0:
                    step = min(shift, max(pow_cache.keys()))
                    acc = b.add("*", acc, pow_cache[step])
                    shift -= step
                break
            # Multiply acc by base^gap
            rem_gap = gap
            while rem_gap > 0:
                step = min(rem_gap, max(pow_cache.keys()))
                acc = b.add("*", acc, pow_cache[step])
                rem_gap -= step
            d = digs[idx]
            if d > 0:
                acc = b.add("+", acc, d)
            elif d < 0:
                acc = b.add("-", acc, -d)
            idx -= 1
        if acc != t:
            return None
    return b


def _build_base_power_ladder(puzzle: Puzzle, base: int) -> DagBuilder | None:
    """Build all targets via shared power ladder B^k and shared digit*B^k terms."""
    if base < 2 or base > puzzle.value_limit:
        return None
    b = DagBuilder(puzzle)
    targets = sorted(set(puzzle.targets) - b.available)
    if not targets:
        return b

    decomps: dict[int, list[int]] = {}
    max_exp = 0
    needed_digits: set[int] = set()
    for t in targets:
        digs = _balanced_base_digits(t, base, puzzle.value_limit)
        decomps[t] = digs
        if len(digs) - 1 > max_exp:
            max_exp = len(digs) - 1
        for d in digs:
            if d != 0:
                needed_digits.add(abs(d))

    # Build power ladder B^0, B^1, ..., B^max_exp (only powers <= limit)
    b.ensure_small(base)
    powers: dict[int, int] = {0: b.ensure_one(), 1: base}
    for k in range(2, max_exp + 1):
        val = pow(base, k)
        if val > puzzle.value_limit:
            return None
        powers[k] = b.ensure_power(base, k)

    # Materialize digits
    for d in sorted(needed_digits):
        b.ensure_small(d)

    # Assemble each target using shared (|d| * B^k) terms
    for t in targets:
        if t in b.available or b.try_one_op(t):
            continue
        digs = decomps[t]
        pos_terms: list[int] = []
        neg_terms: list[int] = []
        for k, d in enumerate(digs):
            if d == 0:
                continue
            ad = abs(d)
            if k == 0:
                term = ad
            elif ad == 1:
                term = powers[k]
            else:
                prod_val = ad * powers[k]
                if prod_val > puzzle.value_limit:
                    return None
                term = b.add("*", ad, powers[k])
            if d > 0:
                pos_terms.append(term)
            else:
                neg_terms.append(term)
        b.safe_signed_sum(pos_terms, neg_terms, t)
    return b


def _build_wnaf_horner(puzzle: Puzzle, width: int) -> DagBuilder | None:
    """Build all targets via width-w NAF with shared powers of 2 and odd digit table."""
    b = DagBuilder(puzzle)
    targets = sorted(set(puzzle.targets) - b.available)
    if not targets:
        return b

    decomps: dict[int, list[int]] = {}
    max_gap = 1
    needed_digits: set[int] = set()
    for t in targets:
        digs = _wnaf_digits(t, width, puzzle.value_limit)
        decomps[t] = digs
        gap = 0
        for d in reversed(digs[:-1]):
            if d == 0:
                gap += 1
            else:
                if gap + 1 > max_gap:
                    max_gap = gap + 1
                gap = 0
                needed_digits.add(abs(d))
        if gap > max_gap:
            max_gap = gap
        needed_digits.add(abs(digs[-1]))

    b.ensure_two()
    # Build powers of 2 up to max_gap (as long as <= limit)
    pow2: dict[int, int] = {1: 2}
    for e in range(2, max_gap + 1):
        val = 1 << e
        if val > puzzle.value_limit:
            break
        if e % 2 == 0 and (e // 2) in pow2:
            half = pow2[e // 2]
            pow2[e] = b.add("*", half, half)
        else:
            pow2[e] = b.add("+", pow2[e - 1], pow2[e - 1])

    # Build odd digits efficiently: 1, 3 = 2+1, 5 = 4+1, 7 = 8-1, ...
    for d in sorted(needed_digits):
        b.ensure_small(d)

    max_pow_e = max(pow2.keys())
    for t in targets:
        if t in b.available or b.try_one_op(t):
            continue
        digs = decomps[t]
        acc = b.ensure_small(digs[-1])
        idx = len(digs) - 2
        while idx >= 0:
            gap = 1
            while idx >= 0 and digs[idx] == 0:
                gap += 1
                idx -= 1
            if idx < 0:
                shift = gap - 1
                while shift > 0:
                    if shift == 1:
                        acc = b.add("+", acc, acc)
                        shift -= 1
                    else:
                        step = min(shift, max_pow_e)
                        acc = b.add("*", acc, pow2[step])
                        shift -= step
                break
            rem_gap = gap
            while rem_gap > 0:
                if rem_gap == 1:
                    acc = b.add("+", acc, acc)
                    rem_gap -= 1
                else:
                    step = min(rem_gap, max_pow_e)
                    acc = b.add("*", acc, pow2[step])
                    rem_gap -= step
            d = digs[idx]
            if d > 0:
                acc = b.add("+", acc, d)
            elif d < 0:
                acc = b.add("-", acc, -d)
            idx -= 1
        if acc != t:
            return None
    return b


def base_decomp(
    puzzle: Puzzle,
    family: str = "auto",
    budget_s: float = 0.25,
) -> list[dict[str, Any]]:
    """Explore alternative bases, wNAF, and power ladders; return best candidates."""
    t_wall = time.perf_counter()
    deadline = t_wall + max(0.02, budget_s)
    candidates: list[dict[str, Any]] = []

    # 1. Windowed NAF (w=2,3,4,5,6)
    for w in (4, 5, 3, 6, 2):
        if time.perf_counter() > deadline and candidates:
            break
        t0 = time.process_time()
        try:
            b = _build_wnaf_horner(puzzle, w)
            if b is not None:
                c = finalize_candidate(
                    puzzle, b, f"base_decomp:wnaf_{w}", family,
                    time.process_time() - t0,
                    {"generator": "base_decomp", "variant": "wnaf_horner", "width": w},
                )
                if c is not None:
                    candidates.append(c)
        except ValueError:
            continue

    # 2. Candidate radices: smooth bases + seed-native bases
    seed_bases = [s for s in sorted(set(puzzle.starting_values)) if 3 <= s <= 256]
    # Also include larger seeds if seed^2 <= value_limit and not too huge
    for s in sorted(set(puzzle.starting_values)):
        if 256 < s <= 4096 and s * s <= puzzle.value_limit:
            seed_bases.append(s)

    smooth_bases = [16, 32, 64, 10, 12, 6, 8, 5, 3, 256]
    all_bases: list[int] = []
    for base in seed_bases + smooth_bases:
        if base <= puzzle.value_limit and base not in all_bases:
            all_bases.append(base)

    for base in all_bases:
        if time.perf_counter() > deadline and candidates:
            break
        # Horner variant
        t0 = time.process_time()
        try:
            b = _build_base_horner(puzzle, base)
            if b is not None:
                c = finalize_candidate(
                    puzzle, b, f"base_decomp:horner_b{base}", family,
                    time.process_time() - t0,
                    {"generator": "base_decomp", "variant": "horner", "base": base},
                )
                if c is not None:
                    candidates.append(c)
        except ValueError:
            pass

        if time.perf_counter() > deadline and candidates:
            break
        # Power-ladder variant (best for moderate bases <= 64)
        if base <= 64:
            t0 = time.process_time()
            try:
                b = _build_base_power_ladder(puzzle, base)
                if b is not None:
                    c = finalize_candidate(
                        puzzle, b, f"base_decomp:ladder_b{base}", family,
                        time.process_time() - t0,
                        {"generator": "base_decomp", "variant": "power_ladder", "base": base},
                    )
                    if c is not None:
                        candidates.append(c)
            except ValueError:
                pass

    return candidates


# ---------------------------------------------------------------------------
# Strategy 2: Simultaneous Factorization & Multiplicative Hubs (mult_decomp)
# ---------------------------------------------------------------------------

def _discover_shared_gcds(targets: list[int], seeds: list[int]) -> tuple[int, ...]:
    """Find non-trivial pairwise GCDs among targets and seeds."""
    gcds: set[int] = set()
    vals = sorted(set(targets))
    # Cap pairwise check to keep O(n^2) tiny (targets <= ~60 typically)
    n = len(vals)
    for i in range(n):
        ti = vals[i]
        for s in seeds:
            if s > 1:
                g = math.gcd(ti, s)
                if g > 1:
                    gcds.add(g)
        for j in range(i + 1, n):
            g = math.gcd(ti, vals[j])
            if g > 1:
                gcds.add(g)
    # Sort descending so larger shared factors are tried first
    return tuple(sorted(gcds, reverse=True))


def _build_mult_dag(
    puzzle: Puzzle,
    use_nearby_smooth: bool = True,
    rho_steps: int = 1200,
) -> DagBuilder | None:
    """Simultaneous factorization + frequent-pair multiplicative hub CSE."""
    b = DagBuilder(puzzle)
    targets = sorted(set(puzzle.targets) - b.available)
    if not targets:
        return b

    extra_divs = _discover_shared_gcds(targets, puzzle.starting_values)

    # Factor each target; optionally check t +/- r for small r if cofactor is large
    # Representation: target -> (factor_list, offset) where target = prod(factor_list) + offset
    target_reps: dict[int, tuple[list[int], int]] = {}
    small_offsets = [0, 1, -1, 2, -2, 3, -3, 4, -4]
    for s in puzzle.starting_values:
        if s <= 64 and s not in small_offsets:
            small_offsets.extend([s, -s])

    for t in targets:
        best_facs, best_cof = factorize_bounded(t, extra_divs, rho_steps=rho_steps)
        best_off = 0
        best_score = (best_cof.bit_length() if best_cof > 1 else 0) + sum(
            (p.bit_length() if p > 16 else 2) + e for p, e in best_facs.items()
        )
        if use_nearby_smooth and (best_cof > 1 or any(p > 1000 for p in best_facs)):
            for off in small_offsets[1:]:
                cand = t - off
                if cand < 2 or cand > puzzle.value_limit:
                    continue
                facs, cof = factorize_bounded(cand, extra_divs, rho_steps=rho_steps // 3)
                score = (cof.bit_length() if cof > 1 else 0) + sum(
                    (p.bit_length() if p > 16 else 2) + e for p, e in facs.items()
                ) + (1 if abs(off) in b.available else 3)
                if score + 2 < best_score:
                    best_score = score
                    best_facs, best_cof, best_off = facs, cof, off

        # Convert prime^e into atomic factors: materialize shared prime powers
        atoms: list[int] = []
        for p, e in sorted(best_facs.items()):
            # Keep individual primes in multiset so CSE can share p^2, p^3, p*q, etc.
            atoms.extend([p] * e)
        if best_cof > 1:
            atoms.append(best_cof)
        if not atoms:
            atoms = [t - best_off]
        target_reps[t] = (atoms, best_off)

    # Materialize all distinct atomic factors first (using wNAF/small builders)
    all_atoms = sorted({a for atoms, _ in target_reps.values() for a in atoms})
    # Pre-seed powers of 2 if we have large cofactors
    if any(a > 64 for a in all_atoms):
        b.ensure_two()
    for a in all_atoms:
        if a not in b.available:
            b.ensure_small(a)

    # Iterative frequent-pair multiplicative CSE (build shared composite hubs!)
    # Work on mutable multisets per target
    multisets: dict[int, list[int]] = {t: sorted(atoms) for t, (atoms, _) in target_reps.items()}
    for _ in range(128):
        pair_counts: Counter[tuple[int, int]] = Counter()
        for ms in multisets.values():
            if len(ms) < 2:
                continue
            seen_in_t: set[tuple[int, int]] = set()
            # Only consider pairs whose product <= limit
            m = len(ms)
            for i in range(m):
                ai = ms[i]
                for j in range(i + 1, m):
                    pair = (ai, ms[j])
                    if pair not in seen_in_t and ai * ms[j] <= puzzle.value_limit:
                        seen_in_t.add(pair)
                        pair_counts[pair] += 1
        if not pair_counts:
            break
        (x, y), freq = pair_counts.most_common(1)[0]
        if freq < 2:
            break
        hub = b.add("*", x, y)
        # Replace one occurrence of (x, y) with hub in each target that has both
        for t, ms in multisets.items():
            if x == y:
                if ms.count(x) >= 2:
                    ms.remove(x)
                    ms.remove(x)
                    ms.append(hub)
                    ms.sort()
            else:
                if x in ms and y in ms:
                    ms.remove(x)
                    ms.remove(y)
                    ms.append(hub)
                    ms.sort()

    # Now multiply remaining factors for each target and apply offset
    for t in targets:
        if t in b.available or b.try_one_op(t):
            continue
        ms = multisets[t]
        _, off = target_reps[t]
        acc = ms[0]
        for f in ms[1:]:
            acc = b.add("*", acc, f)
        if off > 0:
            off_v = b.ensure_small(off)
            acc = b.add("+", acc, off_v)
        elif off < 0:
            off_v = b.ensure_small(-off)
            acc = b.add("-", acc, off_v)
        if acc != t:
            return None
    return b


def mult_decomp(
    puzzle: Puzzle,
    family: str = "auto",
    budget_s: float = 0.25,
) -> list[dict[str, Any]]:
    """Simultaneous factorization and multiplicative hub synthesis."""
    deadline = time.perf_counter() + max(0.02, budget_s)
    candidates: list[dict[str, Any]] = []

    for variant_name, nearby in (("exact_factors", False), ("smooth_offset", True)):
        if time.perf_counter() > deadline and candidates:
            break
        t0 = time.process_time()
        try:
            b = _build_mult_dag(puzzle, use_nearby_smooth=nearby)
            if b is not None:
                c = finalize_candidate(
                    puzzle, b, f"mult_decomp:{variant_name}", family,
                    time.process_time() - t0,
                    {"generator": "mult_decomp", "variant": variant_name, "nearby_smooth": nearby},
                )
                if c is not None:
                    candidates.append(c)
        except ValueError:
            continue
    return candidates


# ---------------------------------------------------------------------------
# Strategy 3: Inter-Target Chaining, Shared Quotients & Residuals (shared_hub_decomp)
# ---------------------------------------------------------------------------

def _approx_naf_cost(n: int) -> int:
    if n <= 1:
        return 1
    # Roughly bit_length + popcount/3
    bl = n.bit_length()
    return max(1, bl + bl // 3)


def _build_mst_chaining(puzzle: Puzzle, allow_mult_res: bool = True) -> DagBuilder | None:
    """Directed Prim-like spanning tree over targets with +/- diff and q*u +/- r edges."""
    b = DagBuilder(puzzle)
    targets = sorted(set(puzzle.targets) - b.available)
    if not targets:
        return b

    # Build a small shared power-of-2 / digit foundation when targets are non-trivial
    if max(targets) > 32:
        b.ensure_two()

    unbuilt: set[int] = set(targets)
    built_targets: list[int] = sorted(b.available)

    # Track best edge to each unbuilt target:
    # edge = (est_cost, kind, src, param1, param2)
    # kind in {"base", "add", "sub", "mul_add", "mul_sub", "div_add", "div_sub"}
    def best_edge_from(u: int, t: int) -> tuple[int, str, int, int, int]:
        lim = puzzle.value_limit
        best = (_approx_naf_cost(t), "base", 0, 0, 0)
        # 1. Additive / subtractive diff
        diff = abs(t - u)
        if diff == 0:
            return (0, "exact", u, 0, 0)
        d_cost = 1 + (0 if diff in b.available else _approx_naf_cost(diff))
        if d_cost < best[0]:
            best = (d_cost, "add" if t > u else "sub", u, diff, 0)

        if not allow_mult_res or u <= 1:
            return best

        # 2. Multiplicative residual: t = q * u +/- r
        if t > u:
            q_lo = t // u
            for q in (q_lo, q_lo + 1):
                if q < 2 or q * u > lim:
                    continue
                r = t - q * u
                ar = abs(r)
                q_cost = 0 if q in b.available else _approx_naf_cost(q)
                if ar == 0:
                    c = 1 + q_cost
                    if c < best[0]:
                        best = (c, "mul_add", u, q, 0)
                else:
                    r_cost = 0 if ar in b.available else _approx_naf_cost(ar)
                    c = 2 + q_cost + r_cost
                    if c < best[0]:
                        best = (c, "mul_add" if r > 0 else "mul_sub", u, q, ar)

        # 3. Exact division residual: t = u / q +/- r (only small exact divisors of u)
        if u > t:
            q = u // t
            for cand_q in (q, q + 1):
                if cand_q >= 2 and u % cand_q == 0:
                    base_val = u // cand_q
                    r = t - base_val
                    ar = abs(r)
                    q_cost = 0 if cand_q in b.available else _approx_naf_cost(cand_q)
                    if ar == 0:
                        c = 1 + q_cost
                        if c < best[0]:
                            best = (c, "div_add", u, cand_q, 0)
                    else:
                        r_cost = 0 if ar in b.available else _approx_naf_cost(ar)
                        c = 2 + q_cost + r_cost
                        if c < best[0]:
                            best = (c, "div_add" if r > 0 else "div_sub", u, cand_q, ar)
        return best

    # Precompute initial best edge for every unbuilt target from starting_values
    best_edges: dict[int, tuple[int, str, int, int, int]] = {}
    for t in unbuilt:
        e = (_approx_naf_cost(t), "base", 0, 0, 0)
        for u in built_targets:
            cand = best_edge_from(u, t)
            if cand[0] < e[0]:
                e = cand
        best_edges[t] = e

    # Repeatedly pick minimum-cost unbuilt target and materialize it
    while unbuilt:
        t = min(unbuilt, key=lambda x: (best_edges[x][0], x))
        _cost, kind, src, p1, p2 = best_edges.pop(t)
        unbuilt.remove(t)

        if t not in b.available and not b.try_one_op(t):
            if kind == "base":
                b.build_naf(t)
            elif kind == "add":
                dv = b.ensure_small(p1)
                b.add("+", src, dv)
            elif kind == "sub":
                dv = b.ensure_small(p1)
                b.add("-", src, dv)
            elif kind == "mul_add":
                qv = b.ensure_small(p1)
                prod = b.add("*", src, qv)
                if p2 > 0:
                    rv = b.ensure_small(p2)
                    b.add("+", prod, rv)
            elif kind == "mul_sub":
                qv = b.ensure_small(p1)
                prod = b.add("*", src, qv)
                if p2 > 0:
                    rv = b.ensure_small(p2)
                    b.add("-", prod, rv)
            elif kind == "div_add":
                qv = b.ensure_small(p1)
                quot = b.add("/", src, qv)
                if p2 > 0:
                    rv = b.ensure_small(p2)
                    b.add("+", quot, rv)
            elif kind == "div_sub":
                qv = b.ensure_small(p1)
                quot = b.add("/", src, qv)
                if p2 > 0:
                    rv = b.ensure_small(p2)
                    b.add("-", quot, rv)

        # Update edges to remaining unbuilt targets using newly built t
        for nxt in unbuilt:
            cand = best_edge_from(t, nxt)
            if cand[0] < best_edges[nxt][0]:
                best_edges[nxt] = cand

    return b


def _build_prefix_hubs(puzzle: Puzzle, hub_M: int) -> DagBuilder | None:
    """Decompose targets as t = q * M +/- r, sharing M and common quotients q."""
    if hub_M < 2 or hub_M > puzzle.value_limit:
        return None
    b = DagBuilder(puzzle)
    targets = sorted(set(puzzle.targets) - b.available)
    if not targets:
        return b

    # Compute (q, r) for each target with |r| <= hub_M // 2 (guarding q*M <= limit)
    reps: dict[int, tuple[int, int]] = {}
    unique_qs: set[int] = set()
    for t in targets:
        q = t // hub_M
        r = t - q * hub_M
        if r > hub_M // 2 and (q + 1) * hub_M <= puzzle.value_limit:
            q += 1
            r -= hub_M
        reps[t] = (q, r)
        if q > 0:
            unique_qs.add(q)

    # Materialize hub M
    b.ensure_small(hub_M)

    # Synthesize unique quotients q using MST chaining on the quotients themselves!
    sorted_qs = sorted(unique_qs)
    prev_q = None
    for q in sorted_qs:
        if q in b.available or b.try_one_op(q):
            prev_q = q
            continue
        if prev_q is not None and (q - prev_q) < q // 4:
            dv = b.ensure_small(q - prev_q)
            b.add("+", prev_q, dv)
        else:
            b.ensure_small(q)
        prev_q = q

    # Compute q * M once per unique q, then apply +/- r
    qm_cache: dict[int, int] = {}
    for t in targets:
        if t in b.available or b.try_one_op(t):
            continue
        q, r = reps[t]
        if q == 0:
            b.ensure_small(t)
            continue
        if q not in qm_cache:
            qm_cache[q] = hub_M if q == 1 else b.add("*", q, hub_M)
        base_val = qm_cache[q]
        if r == 0:
            continue
        elif r > 0:
            rv = b.ensure_small(r)
            b.add("+", base_val, rv)
        else:
            rv = b.ensure_small(-r)
            b.add("-", base_val, rv)
    return b


def shared_hub_decomp(
    puzzle: Puzzle,
    family: str = "auto",
    budget_s: float = 0.25,
) -> list[dict[str, Any]]:
    """Inter-target MST chaining, multiplicative residuals, and shared prefix hubs."""
    deadline = time.perf_counter() + max(0.02, budget_s)
    candidates: list[dict[str, Any]] = []

    # 1. MST with additive + multiplicative/divisive residuals
    for name, allow_mr in (("mst_mult_res", True), ("mst_diff", False)):
        if time.perf_counter() > deadline and candidates:
            break
        t0 = time.process_time()
        try:
            b = _build_mst_chaining(puzzle, allow_mult_res=allow_mr)
            if b is not None:
                c = finalize_candidate(
                    puzzle, b, f"shared_hub_decomp:{name}", family,
                    time.process_time() - t0,
                    {"generator": "shared_hub_decomp", "variant": name},
                )
                if c is not None:
                    candidates.append(c)
        except ValueError:
            continue

    # 2. Shared prefix / bit-shift hubs M = 2^k (pick best k by quotient collisions)
    max_t = max(puzzle.targets)
    max_bits = max_t.bit_length()
    if max_bits >= 8:
        cand_Ms: list[tuple[int, int]] = []
        for k in range(4, max_bits - 2, max(1, (max_bits - 6) // 8)):
            M = 1 << k
            if M >= puzzle.value_limit:
                continue
            qs = {t // M for t in puzzle.targets}
            # Score: fewer unique quotients and smaller residual bits
            score = len(qs) * (max_bits - k) + len(puzzle.targets) * k
            cand_Ms.append((score, M))
        cand_Ms.sort()
        for _score, M in cand_Ms[:3]:
            if time.perf_counter() > deadline and candidates:
                break
            t0 = time.process_time()
            try:
                b = _build_prefix_hubs(puzzle, M)
                if b is not None:
                    c = finalize_candidate(
                        puzzle, b, f"shared_hub_decomp:prefix_2p{M.bit_length()-1}", family,
                        time.process_time() - t0,
                        {"generator": "shared_hub_decomp", "variant": "prefix_hub", "M": M},
                    )
                    if c is not None:
                        candidates.append(c)
            except ValueError:
                continue

    return candidates


# ---------------------------------------------------------------------------
# Strategy 4: Mixed Hybrid Decomposition (mixed_decomp)
# ---------------------------------------------------------------------------

def _build_mixed_dag(puzzle: Puzzle, wnaf_width: int = 4) -> DagBuilder | None:
    """Partition targets into coupled clusters vs isolated targets in one shared DAG."""
    b = DagBuilder(puzzle)
    targets = sorted(set(puzzle.targets) - b.available)
    if not targets:
        return b

    # Step 1: Identify coupled pairs (additive/multiplicative-residual or large GCD)
    coupled: set[int] = set()
    n = len(targets)
    for i in range(n):
        ti = targets[i]
        bi = ti.bit_length()
        for j in range(i + 1, n):
            tj = targets[j]
            bj = tj.bit_length()
            # Close additive difference
            diff = tj - ti
            if diff.bit_length() <= int(0.65 * bj):
                coupled.add(ti)
                coupled.add(tj)
                continue
            # Multiplicative residual with moderate q
            q = round(tj / ti)
            if 2 <= q <= 10_000 and q * ti <= puzzle.value_limit:
                r = abs(tj - q * ti)
                if r == 0 or r.bit_length() <= int(0.60 * bj):
                    coupled.add(ti)
                    coupled.add(tj)
                    continue
            # Significant shared GCD
            g = math.gcd(ti, tj)
            if g > 16 and g.bit_length() >= max(5, min(bi, bj) // 3):
                coupled.add(ti)
                coupled.add(tj)

    isolated = [t for t in targets if t not in coupled]
    coupled_list = sorted(coupled)

    # Step 2: Build shared wNAF foundation (powers of 2 + odd digits) for isolated & roots
    if max(targets) > 32:
        b.ensure_two()

    # Build isolated targets via wNAF Horner first (or share digits/powers)
    if isolated:
        max_gap = 1
        iso_decomps: dict[int, list[int]] = {}
        needed_digits: set[int] = set()
        for t in isolated:
            digs = _wnaf_digits(t, wnaf_width, puzzle.value_limit)
            iso_decomps[t] = digs
            gap = 0
            for d in reversed(digs[:-1]):
                if d == 0:
                    gap += 1
                else:
                    max_gap = max(max_gap, gap + 1)
                    gap = 0
                    needed_digits.add(abs(d))
            max_gap = max(max_gap, gap)
            needed_digits.add(abs(digs[-1]))

        pow2: dict[int, int] = {1: b.ensure_two()}
        for e in range(2, min(max_gap, 32) + 1):
            if (1 << e) > puzzle.value_limit:
                break
            if e % 2 == 0 and (e // 2) in pow2:
                pow2[e] = b.add("*", pow2[e // 2], pow2[e // 2])
            else:
                pow2[e] = b.add("+", pow2[e - 1], pow2[e - 1])
        for d in sorted(needed_digits):
            b.ensure_small(d)
        max_pow_e = max(pow2.keys())

        for t in isolated:
            if t in b.available or b.try_one_op(t):
                continue
            digs = iso_decomps[t]
            acc = b.ensure_small(digs[-1])
            idx = len(digs) - 2
            while idx >= 0:
                gap = 1
                while idx >= 0 and digs[idx] == 0:
                    gap += 1
                    idx -= 1
                if idx < 0:
                    shift = gap - 1
                    while shift > 0:
                        if shift == 1:
                            acc = b.add("+", acc, acc)
                            shift -= 1
                        else:
                            step = min(shift, max_pow_e)
                            acc = b.add("*", acc, pow2[step])
                            shift -= step
                    break
                rem_gap = gap
                while rem_gap > 0:
                    if rem_gap == 1:
                        acc = b.add("+", acc, acc)
                        rem_gap -= 1
                    else:
                        step = min(rem_gap, max_pow_e)
                        acc = b.add("*", acc, pow2[step])
                        rem_gap -= step
                d = digs[idx]
                if d > 0:
                    acc = b.add("+", acc, d)
                elif d < 0:
                    acc = b.add("-", acc, -d)
                idx -= 1

    # Step 3: Build coupled targets via MST chaining + GCD hubs inside the SAME DagBuilder
    if coupled_list:
        # Materialize top shared GCDs among coupled targets
        gcd_counts: Counter[int] = Counter()
        for i, ti in enumerate(coupled_list):
            for tj in coupled_list[i + 1 :]:
                g = math.gcd(ti, tj)
                if g > 16:
                    gcd_counts[g] += 1
        for g, cnt in gcd_counts.most_common(8):
            if cnt >= 2 and g not in b.available:
                b.ensure_small(g)

        unbuilt = set(coupled_list) - b.available
        pool = sorted(b.available)
        lim = puzzle.value_limit

        def best_link(t: int, srcs: list[int]) -> tuple[int, str, int, int, int]:
            best = (_approx_naf_cost(t), "base", 0, 0, 0)
            for u in srcs:
                if u == t:
                    return (0, "exact", u, 0, 0)
                diff = abs(t - u)
                dc = 1 + (0 if diff in b.available else _approx_naf_cost(diff))
                if dc < best[0]:
                    best = (dc, "add" if t > u else "sub", u, diff, 0)
                if u > 1 and t > u:
                    q = round(t / u)
                    if q >= 2 and q * u <= lim:
                        r = t - q * u
                        ar = abs(r)
                        qc = 0 if q in b.available else _approx_naf_cost(q)
                        rc = 0 if ar == 0 else (1 + (0 if ar in b.available else _approx_naf_cost(ar)))
                        if 1 + qc + rc < best[0]:
                            best = (1 + qc + rc, "mul_add" if r >= 0 else "mul_sub", u, q, ar)
            return best

        edges = {t: best_link(t, pool) for t in unbuilt}
        while unbuilt:
            t = min(unbuilt, key=lambda x: (edges[x][0], x))
            _c, kind, src, p1, p2 = edges.pop(t)
            unbuilt.remove(t)
            if t not in b.available and not b.try_one_op(t):
                if kind == "base":
                    b.build_naf(t)
                elif kind == "add":
                    b.add("+", src, b.ensure_small(p1))
                elif kind == "sub":
                    b.add("-", src, b.ensure_small(p1))
                elif kind == "mul_add":
                    prod = b.add("*", src, b.ensure_small(p1))
                    if p2 > 0:
                        b.add("+", prod, b.ensure_small(p2))
                elif kind == "mul_sub":
                    prod = b.add("*", src, b.ensure_small(p1))
                    if p2 > 0:
                        b.add("-", prod, b.ensure_small(p2))
            for nxt in unbuilt:
                cand = best_link(nxt, [t])
                if cand[0] < edges[nxt][0]:
                    edges[nxt] = cand

    return b


def mixed_decomp(
    puzzle: Puzzle,
    family: str = "auto",
    budget_s: float = 0.25,
) -> list[dict[str, Any]]:
    """Hybrid decomposition combining coupled clustering and isolated wNAF."""
    deadline = time.perf_counter() + max(0.02, budget_s)
    candidates: list[dict[str, Any]] = []
    for w in (4, 5, 3):
        if time.perf_counter() > deadline and candidates:
            break
        t0 = time.process_time()
        try:
            b = _build_mixed_dag(puzzle, wnaf_width=w)
            if b is not None:
                c = finalize_candidate(
                    puzzle, b, f"mixed_decomp:hybrid_w{w}", family,
                    time.process_time() - t0,
                    {"generator": "mixed_decomp", "wnaf_width": w},
                )
                if c is not None:
                    candidates.append(c)
        except ValueError:
            continue
    return candidates


# ---------------------------------------------------------------------------
# Strategy 5: Exact Small / Tiny Synthesis Control (tiny_decomp)
# ---------------------------------------------------------------------------

def _tiny_exact_bfs(puzzle: Puzzle, deadline: float, max_states: int = 25_000) -> DagBuilder | None:
    """Exact shortest-DAG BFS for tiny puzzles (value_limit <= 1024, few targets)."""
    initial = frozenset(puzzle.starting_values)
    targets = frozenset(puzzle.targets)
    lim = puzzle.value_limit
    if targets <= initial:
        return DagBuilder(puzzle)

    # BFS over value sets: state -> (parent_state, (v, op, a, b))
    visited: dict[frozenset[int], tuple[frozenset[int] | None, tuple[int, str, int, int] | None]] = {
        initial: (None, None)
    }
    queue: deque[tuple[frozenset[int], int]] = deque([(initial, 0)])
    # Cap depth conservatively
    max_depth = min(14, len(targets) + 6)
    found_state: frozenset[int] | None = None

    while queue and len(visited) < max_states:
        if time.perf_counter() > deadline:
            break
        state, depth = queue.popleft()
        rem = len(targets - state)
        if rem == 0:
            found_state = state
            break
        if depth + rem > max_depth:
            continue

        vals = sorted(state)
        n = len(vals)
        # Generate all 1-op extensions
        for i in range(n):
            a = vals[i]
            for j in range(i, n):
                b_val = vals[j]
                # Commutative: +, *
                s = a + b_val
                if s <= lim and s not in state:
                    ns = state | {s}
                    if ns not in visited:
                        visited[ns] = (state, (s, "+", a, b_val))
                        if targets <= ns:
                            found_state = ns
                            break
                        queue.append((ns, depth + 1))
                p = a * b_val
                if p <= lim and p not in state:
                    ns = state | {p}
                    if ns not in visited:
                        visited[ns] = (state, (p, "*", a, b_val))
                        if targets <= ns:
                            found_state = ns
                            break
                        queue.append((ns, depth + 1))
                # Non-commutative: -, / (b_val >= a)
                if b_val > a:
                    d = b_val - a
                    if d not in state:
                        ns = state | {d}
                        if ns not in visited:
                            visited[ns] = (state, (d, "-", b_val, a))
                            if targets <= ns:
                                found_state = ns
                                break
                            queue.append((ns, depth + 1))
                if b_val % a == 0:
                    q = b_val // a
                    if q not in state:
                        ns = state | {q}
                        if ns not in visited:
                            visited[ns] = (state, (q, "/", b_val, a))
                            if targets <= ns:
                                found_state = ns
                                break
                            queue.append((ns, depth + 1))
            if found_state is not None:
                break
        if found_state is not None:
            break

    if found_state is None:
        return None

    # Reconstruct chain into DagBuilder
    chain: list[tuple[int, str, int, int]] = []
    cur: frozenset[int] | None = found_state
    while cur is not None:
        parent, step = visited[cur]
        if step is not None:
            chain.append(step)
        cur = parent
    chain.reverse()

    builder = DagBuilder(puzzle)
    for _v, op, a, b_val in chain:
        builder.add(op, a, b_val)
    return builder


def _tiny_mitm_greedy(puzzle: Puzzle, deadline: float) -> DagBuilder | None:
    """Meet-in-the-middle 1-op/2-op greedy search for small puzzles (max <= 10^5)."""
    b = DagBuilder(puzzle)
    lim = puzzle.value_limit
    unbuilt = sorted(set(puzzle.targets) - b.available)
    if not unbuilt:
        return b

    while unbuilt:
        if time.perf_counter() > deadline:
            break
        # 1. Try 1-op exact hit for any unbuilt target
        hit = None
        for t in unbuilt:
            if b.try_one_op(t):
                hit = t
                break
        if hit is not None:
            unbuilt.remove(hit)
            continue

        # 2. Try 2-op meet-in-the-middle: expand 1 step from available (capped), check if any hits t in 1 op
        vals = sorted(b.available)
        if len(vals) > 80:
            vals = vals[:40] + vals[-40:]
        # Map candidate intermediate -> (op, a, b)
        step1: dict[int, tuple[str, int, int]] = {}
        for i, x in enumerate(vals):
            for j in range(i, len(vals)):
                y = vals[j]
                s = x + y
                if s <= lim and s not in b.available and s not in step1:
                    step1[s] = ("+", x, y)
                p = x * y
                if p <= lim and p not in b.available and p not in step1:
                    step1[p] = ("*", x, y)
                if y > x:
                    d = y - x
                    if d not in b.available and d not in step1:
                        step1[d] = ("-", y, x)
                if y % x == 0:
                    q = y // x
                    if q not in b.available and q not in step1:
                        step1[q] = ("/", y, x)
                if len(step1) >= 2000:
                    break
            if len(step1) >= 2000:
                break

        found_2op = None
        avail = b.available
        for t in unbuilt:
            for z, recipe_z in step1.items():
                # Check (z op x == t) or (x op z == t) for x in avail or x == z
                for op_check in ("+", "-", "*", "/"):
                    if op_check == "+":
                        need = t - z
                        if need > 0 and (need in avail or need == z):
                            found_2op = (t, recipe_z, ("+", z, need))
                            break
                    elif op_check == "-":
                        need1 = z - t
                        if need1 > 0 and (need1 in avail or need1 == z):
                            found_2op = (t, recipe_z, ("-", z, need1))
                            break
                        need2 = t + z
                        if need2 <= lim and (need2 in avail or need2 == z):
                            found_2op = (t, recipe_z, ("-", need2, z))
                            break
                    elif op_check == "*":
                        if t % z == 0:
                            need = t // z
                            if need in avail or need == z:
                                found_2op = (t, recipe_z, ("*", z, need))
                                break
                    elif op_check == "/":
                        if z % t == 0:
                            need = z // t
                            if need in avail or need == z:
                                found_2op = (t, recipe_z, ("/", z, need))
                                break
                        need2 = t * z
                        if need2 <= lim and (need2 in avail or need2 == z):
                            found_2op = (t, recipe_z, ("/", need2, z))
                            break
                if found_2op is not None:
                    break
            if found_2op is not None:
                break

        if found_2op is not None:
            t, (op1, a1, b1), (op2, a2, b2) = found_2op
            b.add(op1, a1, b1)
            b.add(op2, a2, b2)
            unbuilt.remove(t)
            continue

        # 3. Fallback: build smallest remaining target via NAF
        t = unbuilt.pop(0)
        b.build_naf(t)

    # Finish any remaining targets if deadline passed
    for t in unbuilt:
        b.build_naf(t)
    return b


def tiny_decomp(
    puzzle: Puzzle,
    family: str = "auto",
    budget_s: float = 0.25,
) -> list[dict[str, Any]]:
    """Exact BFS / meet-in-the-middle control for tiny/small puzzles."""
    max_t = max(puzzle.targets)
    if puzzle.value_limit > 1_000_000 and max_t > 100_000:
        return []

    deadline = time.perf_counter() + max(0.02, budget_s)
    candidates: list[dict[str, Any]] = []

    # 1. Exact BFS for genuinely tiny instances
    if puzzle.value_limit <= 1024 and len(puzzle.targets) <= 8:
        t0 = time.process_time()
        try:
            b = _tiny_exact_bfs(puzzle, deadline=deadline)
            if b is not None:
                c = finalize_candidate(
                    puzzle, b, "tiny_decomp:exact_bfs", family,
                    time.process_time() - t0,
                    {"generator": "tiny_decomp", "variant": "exact_bfs"},
                )
                if c is not None:
                    candidates.append(c)
        except ValueError:
            pass

    # 2. Meet-in-the-middle greedy control
    if time.perf_counter() < deadline or not candidates:
        t0 = time.process_time()
        try:
            b = _tiny_mitm_greedy(puzzle, deadline=deadline)
            if b is not None:
                c = finalize_candidate(
                    puzzle, b, "tiny_decomp:mitm_greedy", family,
                    time.process_time() - t0,
                    {"generator": "tiny_decomp", "variant": "mitm_greedy"},
                )
                if c is not None:
                    candidates.append(c)
        except ValueError:
            pass

    return candidates


# ---------------------------------------------------------------------------
# Strategy 6: Family-Aware Dispatcher (synthesize_macro)
# ---------------------------------------------------------------------------

STRATEGY_FUNCS = {
    "base_decomp": base_decomp,
    "mult_decomp": mult_decomp,
    "shared_hub_decomp": shared_hub_decomp,
    "mixed_decomp": mixed_decomp,
    "tiny_decomp": tiny_decomp,
}

# Family -> ordered list of (strategy_name, budget_weight)
FAMILY_ALLOCATION: dict[str, list[tuple[str, float]]] = {
    "independent": [
        ("base_decomp", 0.55),
        ("mixed_decomp", 0.25),
        ("shared_hub_decomp", 0.20),
    ],
    "shared": [
        ("shared_hub_decomp", 0.50),
        ("mixed_decomp", 0.30),
        ("base_decomp", 0.20),
    ],
    "multiplicative": [
        ("mult_decomp", 0.45),
        ("mixed_decomp", 0.25),
        ("shared_hub_decomp", 0.15),
        ("base_decomp", 0.15),
    ],
    "mixed": [
        ("mixed_decomp", 0.35),
        ("shared_hub_decomp", 0.25),
        ("mult_decomp", 0.20),
        ("base_decomp", 0.20),
    ],
    "tiny": [
        ("tiny_decomp", 0.60),
        ("shared_hub_decomp", 0.20),
        ("base_decomp", 0.20),
    ],
}

ALL_STRATEGIES = [
    "base_decomp",
    "mult_decomp",
    "shared_hub_decomp",
    "mixed_decomp",
    "tiny_decomp",
]


def _resolve_plan(
    puzzle: Puzzle,
    family: str,
    family_probs: dict[str, float] | None,
    confidence: float,
    strategies: list[str] | None,
) -> tuple[str, list[tuple[str, float]]]:
    """Determine (dispatch_mode, [(strategy_name, weight), ...])."""
    if strategies is not None:
        if "all" in strategies:
            return "family_blind_all", [(s, 1.0 / len(ALL_STRATEGIES)) for s in ALL_STRATEGIES]
        valid = [s for s in strategies if s in STRATEGY_FUNCS]
        if not valid:
            raise ValueError(f"No valid strategies in {strategies}")
        return "explicit_strategies", [(s, 1.0 / len(valid)) for s in valid]

    # Family-aware when confident and known
    if family in FAMILY_ALLOCATION and confidence >= 0.70:
        return "family_aware", list(FAMILY_ALLOCATION[family])

    # Uncertain or auto -> multi-strategy portfolio
    dispatch_mode = "auto_portfolio" if family == "auto" else "uncertain_portfolio"
    weights: dict[str, float] = {s: 0.05 for s in ALL_STRATEGIES}
    if puzzle.value_limit > 1_000_000 and max(puzzle.targets) > 100_000:
        weights.pop("tiny_decomp", None)

    if family_probs:
        for fam, prob in family_probs.items():
            if fam in FAMILY_ALLOCATION and prob > 0:
                for strat, w in FAMILY_ALLOCATION[fam]:
                    if strat in weights:
                        weights[strat] += prob * w
    else:
        for strat in weights:
            weights[strat] = 1.0

    total = sum(weights.values()) or 1.0
    plan = sorted(
        [(s, w / total) for s, w in weights.items()],
        key=lambda x: -x[1],
    )
    return dispatch_mode, plan


def synthesize_macro(
    puzzle: Puzzle,
    family: str = "auto",
    family_probs: dict[str, float] | None = None,
    confidence: float = 1.0,
    budget_s: float = 1.0,
    strategies: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Family-aware macro arithmetic DAG synthesizer.

    Returns a list of self-verified, deduplicated candidate dicts sorted by
    (global_dag_cost, -shared_hubs, candidate_hash).
    """
    dispatch_mode, plan = _resolve_plan(puzzle, family, family_probs, confidence, strategies)
    budget_s = max(0.05, float(budget_s))

    raw_candidates: list[dict[str, Any]] = []
    for strat_name, weight in plan:
        fn = STRATEGY_FUNCS[strat_name]
        strat_budget = max(0.02, budget_s * weight)
        cands = fn(puzzle, family=family, budget_s=strat_budget)
        for c in cands:
            c["provenance"] = {
                **c.get("provenance", {}),
                "dispatch_mode": dispatch_mode,
                "requested_family": family,
                "confidence": confidence,
                "strategy_weight": round(weight, 4),
            }
            raw_candidates.append(c)

    # Deduplicate by canonical candidate_hash
    by_hash: dict[str, dict[str, Any]] = {}
    for c in raw_candidates:
        h = c["candidate_hash"]
        if h not in by_hash or c["cpu_seconds"] < by_hash[h]["cpu_seconds"]:
            by_hash[h] = c

    results = sorted(
        by_hash.values(),
        key=lambda c: (c["global_dag_cost"], -c["shared_hubs"], c["candidate_hash"]),
    )
    return results
