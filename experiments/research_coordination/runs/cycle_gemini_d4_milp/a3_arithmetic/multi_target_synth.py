"""Advanced multi-target arithmetic synthesis engine for Santa 2026.

Discovers complete, acyclic candidate DAG recipes using:
- 1-op and 2-op shared checkpoints/hubs (backward inverse + meet-in-the-middle)
- Exact division multi-target hubs (t = h / d and t = u / d)
- GCD, scaled-factor, midpoint, and signed-residue hubs (t = q*h +- r, t = h*k, t = h +- r)
- Target-to-target relations (|t_i - t_j|, t_j = q*t_i +- r)
- Doubling (power-of-2) and small-base multiplicative ladders

Emits both strictly improving DAGs and equal-cost / +1 / +2 acyclic DAGs
with genuinely new shared hubs/producers for downstream Guided MILP recombination.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from itertools import combinations, combinations_with_replacement
from time import process_time

from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_recipe_synthesis import _operations
from elf_calculator.optimizers.elf_schedule_select import select_schedule


def apply_exact(op: str, a: int, b: int, value_limit: int) -> int | None:
    """Apply an Elf Calculator operation with exact integer & bound checks."""
    if a < 1 or b < 1 or a > value_limit or b > value_limit:
        return None
    if op == '+':
        val = a + b
    elif op == '-':
        if a <= b:
            return None
        val = a - b
    elif op == '*':
        val = a * b
    elif op == '/':
        if b == 0 or a % b != 0:
            return None
        val = a // b
    else:
        return None
    if 1 <= val <= value_limit:
        return val
    return None


def canon_recipe(rule: tuple[str, int, int]) -> tuple[str, int, int]:
    """Canonicalize commutative operations (+, *) for deduplication."""
    op, a, b = rule
    if op in ('+', '*') and a > b:
        return (op, b, a)
    return (op, a, b)


def canonical_signature(graph: dict[int, tuple[str, int, int]]) -> frozenset:
    """Hashable canonical signature of a live DAG."""
    return frozenset((v, canon_recipe(rule)) for v, rule in graph.items())


def inverse_rules(target: int, anchor: int, limit: int):
    """Yield (needed_value, (op, lhs, rhs)) such that op(lhs, rhs) == target."""
    if anchor == target or anchor < 1 or anchor > limit:
        return
    candidates = [
        (target - anchor, ('+', target - anchor, anchor)),
        (target + anchor, ('-', target + anchor, anchor)),
        (anchor - target, ('-', anchor, anchor - target)),
        (target * anchor, ('/', target * anchor, anchor)),
    ]
    if target % anchor == 0:
        q = target // anchor
        candidates.append((q, ('*', q, anchor)))
    if anchor % target == 0:
        q = anchor // target
        candidates.append((q, ('/', anchor, q)))
    for needed, rule in candidates:
        if 1 <= needed <= limit and needed != target:
            yield needed, rule


def descendants(graph: dict[int, tuple[str, int, int]], roots) -> dict[int, set[int]]:
    """Compute downstream consumer sets for each root in graph."""
    users = defaultdict(set)
    for value, rule in graph.items():
        for operand in rule[1:]:
            users[operand].add(value)
    deps = {}
    for root in roots:
        seen = set()
        pending = list(users[root])
        while pending:
            value = pending.pop()
            if value not in seen:
                seen.add(value)
                pending.extend(users[value] - seen)
        deps[root] = seen
    return deps


def verify_dag(p, graph: dict[int, tuple[str, int, int]], order=None) -> list[list] | None:
    """Strictly verify global acyclicity, exact arithmetic, value_limit, and target coverage.

    Returns topological recipe list [[v, op, a, b], ...] if valid, else None.
    """
    seeds = set(p.starting_values)
    if order is None:
        try:
            order = ordered(seeds, p.targets, graph)
        except KeyError:
            return None
    if order is None:
        return None
    available = set(seeds)
    dag_recipes: list[list] = []
    for v in order:
        if v in seeds or v not in graph:
            return None
        op, a, b = graph[v]
        if a not in available or b not in available:
            return None
        computed = apply_exact(op, a, b, p.value_limit)
        if computed != v:
            return None
        available.add(v)
        dag_recipes.append([v, op, a, b])
    if not set(p.targets).issubset(available):
        return None
    return dag_recipes


class MultiTargetSynthesizer:
    """Multi-target arithmetic DAG synthesizer with bank emission."""

    def __init__(
        self,
        p,
        incumbent,
        *,
        seconds: float = 2.0,
        delta: int = 2,
        max_anchors: int = 140,
        max_bank: int = 64,
        max_compile: int = 24,
    ):
        self.p = p
        self.incumbent = incumbent
        self.seconds = max(0.05, float(seconds))
        self.delta = max(0, int(delta))
        self.max_anchors = max_anchors
        self.max_bank = max_bank
        self.max_compile = max_compile
        self.started = process_time()

        self.seeds = set(p.starting_values)
        self.targets = set(p.targets) - self.seeds
        old = recipes(p, incumbent)
        base_order = ordered(self.seeds, p.targets, old)
        if base_order is None:
            raise ValueError('Incumbent program produced a cyclic DAG')
        self.base_graph = {v: old[v] for v in base_order}
        self.base_dag_nodes = len(base_order)
        self.base_sig = canonical_signature(self.base_graph)
        self.values = self.seeds | self.base_graph.keys()
        self.downstream = descendants(self.base_graph, self.targets)

        self.consumers = Counter(a for rule in self.base_graph.values() for a in rule[1:])
        self.anchor_pool = self._build_anchor_pool()
        self.one_step = self._build_one_step()

        self.seen_sigs = {self.base_sig}
        self.bank: list[dict] = []
        self.best_code = incumbent
        self.best_meta: dict | None = None
        self.stats = Counter(
            proposals=0,
            cyclic=0,
            invalid=0,
            too_large=0,
            duplicate=0,
            emitted=0,
            strictly_improving_dags=0,
            compiled=0,
            expired=0,
        )

    def _expired(self) -> bool:
        if process_time() - self.started >= self.seconds:
            self.stats['expired'] = 1
            return True
        return False

    def _priority(self, value: int) -> tuple[int, int, int]:
        return (int(value in self.seeds), int(value in self.targets), self.consumers[value])

    def _build_anchor_pool(self) -> list[int]:
        must_keep = set(self.seeds | self.targets)
        # Also keep direct parents of targets (crucial for large-target puzzles)
        for t in self.targets:
            rule = self.base_graph.get(t)
            if rule is not None:
                must_keep.add(rule[1])
                must_keep.add(rule[2])
        others = list(self.values - must_keep)
        budget = max(0, self.max_anchors - len(must_keep))
        if budget > 0 and others:
            half = budget // 2
            by_consumers = sorted(others, key=lambda v: (-self.consumers[v], v))[:half]
            by_magnitude = sorted(others, key=lambda v: (-v, -self.consumers[v]))[: budget - half]
            chosen = must_keep | set(by_consumers) | set(by_magnitude)
        else:
            chosen = must_keep
        return sorted(chosen)

    def _build_one_step(self) -> dict[int, tuple[str, int, int]]:
        """Build 1-op table, storing up to 2 producers per value (preferring target-free)."""
        self.one_step_alts: dict[int, list[tuple[str, int, int]]] = {}
        best_non_target: dict[int, tuple[tuple, tuple[str, int, int]]] = {}
        best_any: dict[int, tuple[tuple, tuple[str, int, int]]] = {}
        limit = self.p.value_limit
        targets = self.targets
        for a, b in combinations_with_replacement(self.anchor_pool, 2):
            has_target = (a in targets) or (b in targets)
            score = tuple(sorted((self._priority(a), self._priority(b)), reverse=True))
            for val, rule in _operations(a, b, limit):
                if val in self.values:
                    continue
                if not has_target:
                    prev = best_non_target.get(val)
                    if prev is None or score > prev[0]:
                        best_non_target[val] = (score, rule)
                prev_any = best_any.get(val)
                if prev_any is None or score > prev_any[0]:
                    best_any[val] = (score, rule)
        primary: dict[int, tuple[str, int, int]] = {}
        for val, (_, rule_any) in best_any.items():
            nt = best_non_target.get(val)
            if nt is not None:
                rule_nt = nt[1]
                primary[val] = rule_nt
                if canon_recipe(rule_any) != canon_recipe(rule_nt):
                    self.one_step_alts[val] = [rule_nt, rule_any]
                else:
                    self.one_step_alts[val] = [rule_nt]
            else:
                primary[val] = rule_any
                self.one_step_alts[val] = [rule_any]
        return primary

    def resolve_producer(
        self,
        val: int,
        forbidden: set[int] | frozenset[int] = frozenset(),
        *,
        allow_2op: bool = True,
    ) -> dict[int, tuple[str, int, int]] | None:
        """Find a 0-op, 1-op, or (meet-in-the-middle) 2-op recipe dict for val."""
        limit = self.p.value_limit
        if val < 1 or val > limit or val in forbidden:
            return None
        if val in self.values:
            return {}
        for rule1 in self.one_step_alts.get(val, ()):
            _, a, b = rule1
            if a not in forbidden and b not in forbidden:
                return {val: rule1}
        if not allow_2op:
            return None
        # Meet-in-the-middle 2-op lookup: val = op2(u, c) where u in values | one_step.
        for c in self.anchor_pool:
            if c in forbidden:
                continue
            for u, rule_val in inverse_rules(val, c, limit):
                if u in forbidden:
                    continue
                if u in self.values:
                    return {val: rule_val}
                for u_rule in self.one_step_alts.get(u, ()):
                    _, a, b = u_rule
                    if a not in forbidden and b not in forbidden:
                        return {u: u_rule, val: rule_val}
        return None

    def _try_emit_patch(self, tag: str, patch: dict[int, tuple[str, int, int]]) -> bool:
        """Validate, deduplicate, record to bank, and compile if strictly improving."""
        if not patch:
            return False
        self.stats['proposals'] += 1
        limit = self.p.value_limit
        for v, rule in patch.items():
            if v in self.seeds:
                self.stats['invalid'] += 1
                return False
            op, a, b = rule
            if apply_exact(op, a, b, limit) != v:
                self.stats['invalid'] += 1
                return False

        trial = self.base_graph | patch
        try:
            order = ordered(self.seeds, self.p.targets, trial)
        except KeyError:
            self.stats['invalid'] += 1
            return False
        if order is None:
            self.stats['cyclic'] += 1
            return False

        dag_nodes = len(order)
        if dag_nodes > self.base_dag_nodes + self.delta:
            self.stats['too_large'] += 1
            return False

        live_graph = {v: trial[v] for v in order}
        sig = canonical_signature(live_graph)
        if sig in self.seen_sigs:
            self.stats['duplicate'] += 1
            return False

        dag_recipes = verify_dag(self.p, live_graph, order)
        if dag_recipes is None:
            self.stats['invalid'] += 1
            return False

        self.seen_sigs.add(sig)
        new_nodes = len(set(live_graph) - set(self.base_graph))
        changed_nodes = sum(
            1
            for v, r in live_graph.items()
            if v not in self.base_graph or canon_recipe(r) != canon_recipe(self.base_graph[v])
        )
        if changed_nodes == 0:
            self.stats['duplicate'] += 1
            return False

        entry = {
            'dag_nodes': dag_nodes,
            'dag_recipes': dag_recipes,
            'tag': tag,
            'new_nodes': new_nodes,
            'changed_nodes': changed_nodes,
        }
        self.bank.append(entry)
        self.stats['emitted'] += 1
        self.stats[f'emitted_{tag}'] += 1
        if dag_nodes < self.base_dag_nodes:
            self.stats['strictly_improving_dags'] += 1

        if dag_nodes < len(self.best_code) and self.stats['compiled'] < self.max_compile:
            if not self._expired():
                code, schedule = select_schedule(self.p, self.incumbent, live_graph)
                self.stats['compiled'] += 1
                if len(code) < len(self.best_code):
                    self.best_code = code
                    self.best_meta = {
                        'tag': tag,
                        'scheduler': schedule['winner'],
                        'original_dag': self.base_dag_nodes,
                        'new_dag': dag_nodes,
                        'original_len': len(self.incumbent),
                        'new_len': len(code),
                    }
        return True

    def _assemble_incremental(
        self,
        base_patch: dict[int, tuple[str, int, int]],
        target_patches: list[tuple[int, dict[int, tuple[str, int, int]]]],
        min_targets: int = 2,
    ) -> dict[int, tuple[str, int, int]] | None:
        """Incrementally add target rewrites while maintaining acyclicity."""
        patch = dict(base_patch)
        accepted = 0
        for t, t_patch in target_patches:
            if t in patch:
                continue
            # Avoid conflicting recipe overwrites for already-added helpers
            conflict = False
            for k, v in t_patch.items():
                if k in patch and canon_recipe(patch[k]) != canon_recipe(v):
                    conflict = True
                    break
            if conflict:
                continue
            cand = patch | t_patch
            trial = self.base_graph | cand
            try:
                if ordered(self.seeds, self.p.targets, trial) is None:
                    self.stats['cyclic'] += 1
                    continue
            except KeyError:
                continue
            patch = cand
            accepted += 1
        if accepted < min_targets:
            return None
        return patch

    # ------------------------------------------------------------------
    # Generator 1: 1-op and 2-op inverse shared checkpoints/hubs
    # ------------------------------------------------------------------
    def _gen_inverse_shared_hubs(self):
        limit = self.p.value_limit
        alt: dict[int, dict[int, tuple[tuple, tuple[str, int, int]]]] = defaultdict(dict)
        for target in sorted(self.targets):
            if self._expired():
                return
            ds_t = self.downstream[target]
            inc_canon = canon_recipe(self.base_graph[target])
            for anchor in sorted(self.values):
                if anchor in ds_t or anchor == target:
                    continue
                prio = self._priority(anchor)
                for hub, rule in inverse_rules(target, anchor, limit):
                    if hub in ds_t:
                        continue
                    if canon_recipe(rule) == inc_canon:
                        continue
                    prev = alt[hub].get(target)
                    if prev is None or prio > prev[0]:
                        alt[hub][target] = (prio, rule)

        pools = {h: mapping for h, mapping in alt.items() if len(mapping) >= 2 and h not in mapping}
        ranked = sorted(
            pools.keys(),
            key=lambda h: (
                -len(pools[h]),
                h not in self.values,
                h not in self.one_step,
                h,
            ),
        )
        # Prioritize existing, 1-op, and top novel 2-op hubs
        checked_2op = 0
        for hub in ranked:
            if self._expired():
                return
            is_existing = hub in self.values
            is_1op = hub in self.one_step
            if not is_existing and not is_1op:
                if checked_2op >= 96:
                    continue
                checked_2op += 1
            t_items = sorted(pools[hub].items())
            t_set = {t for t, _ in t_items}
            forbidden = set(t_set)
            for t in t_set:
                forbidden |= self.downstream[t]
            prod = self.resolve_producer(hub, forbidden, allow_2op=True)
            if prod is None:
                # Try with empty forbidden set; _assemble_incremental filters cyclic targets
                prod = self.resolve_producer(hub, frozenset(), allow_2op=True)
            if prod is None:
                continue
            tag = 'hub_0op' if not prod else ('hub_1op' if len(prod) == 1 else 'hub_2op')
            target_patches = [(t, {t: rule}) for t, (_, rule) in t_items]
            patch = self._assemble_incremental(prod, target_patches, min_targets=2)
            if patch is not None:
                self._try_emit_patch(tag, patch)

    # ------------------------------------------------------------------
    # Generator 2: Exact division multi-target synthesis (t = h/d, t = u/d)
    # ------------------------------------------------------------------
    def _gen_exact_division_hubs(self):
        limit = self.p.value_limit
        sorted_targets = sorted(self.targets)
        if len(sorted_targets) < 2:
            return

        # Case A: Shared dividend h (t_i = h / d_i) from LCMs of target pairs
        candidate_dividends: Counter[int] = Counter()
        for t1, t2 in combinations(sorted_targets, 2):
            if self._expired():
                return
            g = math.gcd(t1, t2)
            lcm_val = (t1 // g) * t2
            if lcm_val <= limit:
                if lcm_val != t1 and lcm_val != t2:
                    candidate_dividends[lcm_val] += 1
                elif lcm_val * 2 <= limit:
                    candidate_dividends[lcm_val * 2] += 1

        # Also check existing/1-op values that divide by >= 2 targets
        min_t = sorted_targets[0]
        div_hits: dict[int, list[int]] = defaultdict(list)
        for h in list(self.values) + list(self.one_step.keys())[:2500]:
            if h <= min_t:
                continue
            for t in sorted_targets:
                if t >= h:
                    break
                if h % t == 0:
                    div_hits[h].append(t)
        for h, ts in div_hits.items():
            if len(ts) >= 2:
                candidate_dividends[h] += len(ts)

        for h, _ in candidate_dividends.most_common(48):
            if self._expired():
                return
            divisible = [t for t in sorted_targets if t < h and h % t == 0]
            if len(divisible) < 2:
                continue
            forbidden = set(divisible)
            for t in divisible:
                forbidden |= self.downstream[t]
            prod_h = self.resolve_producer(h, forbidden, allow_2op=True)
            if prod_h is None:
                prod_h = self.resolve_producer(h, frozenset(), allow_2op=True)
            if prod_h is None:
                continue
            target_patches = []
            for t in divisible:
                d = h // t
                prod_d = self.resolve_producer(d, {t} | self.downstream[t], allow_2op=False)
                if prod_d is None:
                    continue
                tp = dict(prod_d)
                tp[t] = ('/', h, d)
                target_patches.append((t, tp))
            if len(target_patches) >= 2:
                patch = self._assemble_incremental(prod_h, target_patches, min_targets=2)
                if patch is not None:
                    self._try_emit_patch('exact_div_hub', patch)

        # Case B: Shared divisor d (t_i = u_i / d) where d in values | small one_step
        small_divisors = [v for v in self.anchor_pool if 2 <= v <= 1024]
        small_divisors.extend(v for v in self.one_step if 2 <= v <= 64)
        for d in sorted(set(small_divisors))[:48]:
            if self._expired():
                return
            prod_d = self.resolve_producer(d, frozenset(), allow_2op=False)
            if prod_d is None:
                continue
            target_patches = []
            for t in sorted_targets:
                u = t * d
                if u > limit:
                    continue
                prod_u = self.resolve_producer(u, {t} | self.downstream[t], allow_2op=False)
                if prod_u is None:
                    continue
                tp = dict(prod_u)
                tp[t] = ('/', u, d)
                target_patches.append((t, tp))
            if len(target_patches) >= 2:
                patch = self._assemble_incremental(prod_d, target_patches, min_targets=2)
                if patch is not None:
                    self._try_emit_patch('exact_div_shared_d', patch)

    # ------------------------------------------------------------------
    # Generator 3: GCD, scaled-factor, midpoint, and signed-residue hubs
    # ------------------------------------------------------------------
    def _gen_gcd_and_scaled_hubs(self):
        limit = self.p.value_limit
        sorted_targets = sorted(self.targets)
        if len(sorted_targets) < 2:
            return

        # 3a. GCD & scaled-factor hubs (t = h*k or t = q*h +- r)
        gcd_counts: Counter[int] = Counter()
        for t1, t2 in combinations(sorted_targets, 2):
            g = math.gcd(t1, t2)
            if g >= 2:
                gcd_counts[g] += 1
                if g >= 4 and g % 2 == 0:
                    gcd_counts[g // 2] += 1

        for h, _ in gcd_counts.most_common(36):
            if self._expired():
                return
            prod_h = self.resolve_producer(h, frozenset(), allow_2op=True)
            if prod_h is None:
                continue
            target_patches = []
            for t in sorted_targets:
                if t == h:
                    continue
                ds_t = {t} | self.downstream[t]
                if t % h == 0:
                    k = t // h
                    prod_k = self.resolve_producer(k, ds_t, allow_2op=False)
                    if prod_k is not None:
                        tp = dict(prod_k)
                        tp[t] = ('*', h, k)
                        target_patches.append((t, tp))
                        continue
                # Try signed residue: t = q*h + r or t = (q+1)*h - r
                q_base = t // h
                best_tp = None
                for q in (q_base, q_base + 1):
                    if q < 1:
                        continue
                    m = q * h
                    if m > limit or m == t:
                        continue
                    r = abs(t - m)
                    if r < 1 or r > limit:
                        continue
                    prod_r = self.resolve_producer(r, ds_t, allow_2op=False)
                    if prod_r is None:
                        continue
                    if q == 1:
                        tp = dict(prod_r)
                        tp[t] = ('+', h, r) if t > h else ('-', h, r)
                    else:
                        prod_q = self.resolve_producer(q, ds_t, allow_2op=False)
                        if prod_q is None:
                            continue
                        tp = dict(prod_q)
                        tp.update(prod_r)
                        if m not in self.values:
                            tp[m] = ('*', h, q)
                        tp[t] = ('+', m, r) if t > m else ('-', m, r)
                    if best_tp is None or len(tp) < len(best_tp):
                        best_tp = tp
                if best_tp is not None:
                    target_patches.append((t, best_tp))
            if len(target_patches) >= 2:
                patch = self._assemble_incremental(prod_h, target_patches, min_targets=2)
                if patch is not None:
                    self._try_emit_patch('gcd_scaled_hub', patch)

        # 3b. Midpoint hubs: h = (t1 + t2)//2, r = (t2 - t1)//2 -> t1 = h - r, t2 = h + r
        midpoint_checks = 0
        for t1, t2 in combinations(sorted_targets, 2):
            if self._expired() or midpoint_checks >= 64:
                break
            if (t1 + t2) % 2 != 0:
                continue
            h = (t1 + t2) // 2
            r = (t2 - t1) // 2
            if h == t1 or h == t2 or r < 1:
                continue
            # Quick check: r must be 0-op or 1-op
            if r not in self.values and r not in self.one_step:
                continue
            midpoint_checks += 1
            forb = {t1, t2} | self.downstream[t1] | self.downstream[t2]
            prod_h = self.resolve_producer(h, forb, allow_2op=True)
            if prod_h is None:
                continue
            prod_r = self.resolve_producer(r, forb, allow_2op=False)
            if prod_r is None:
                continue
            base_patch = dict(prod_h)
            base_patch.update(prod_r)
            target_patches = [
                (t1, {t1: ('-', h, r)}),
                (t2, {t2: ('+', h, r)}),
            ]
            # Check if additional targets also attach to h +- r2
            for t3 in sorted_targets:
                if t3 in (t1, t2) or t3 == h:
                    continue
                r3 = abs(t3 - h)
                prod_r3 = self.resolve_producer(r3, {t3} | self.downstream[t3], allow_2op=False)
                if prod_r3 is not None:
                    tp = dict(prod_r3)
                    tp[t3] = ('+', h, r3) if t3 > h else ('-', h, r3)
                    target_patches.append((t3, tp))
            patch = self._assemble_incremental(base_patch, target_patches, min_targets=2)
            if patch is not None:
                self._try_emit_patch('midpoint_hub', patch)

        # 3c. Scaled differences from a pivot target: t_i = pivot +- k_i * scale
        if len(sorted_targets) >= 3:
            seen_groups = set()
            for pivot in sorted_targets[:24]:
                if self._expired():
                    return
                diffs = [abs(t - pivot) for t in sorted_targets if t != pivot]
                scales = {math.gcd(a, b) for a, b in combinations(diffs, 2)}
                for scale in sorted(s for s in scales if s >= 2)[:8]:
                    if (pivot, scale) in seen_groups:
                        continue
                    seen_groups.add((pivot, scale))
                    prod_s = self.resolve_producer(scale, frozenset(), allow_2op=True)
                    if prod_s is None:
                        continue
                    target_patches = []
                    for t in sorted_targets:
                        if t == pivot or (t - pivot) % scale != 0:
                            continue
                        k = abs(t - pivot) // scale
                        ds_t = {t} | self.downstream[t]
                        if pivot in ds_t:
                            continue
                        if k == 1:
                            rule = ('+', pivot, scale) if t > pivot else ('-', pivot, scale)
                            target_patches.append((t, {t: rule}))
                        else:
                            prod_k = self.resolve_producer(k, ds_t, allow_2op=False)
                            if prod_k is None:
                                continue
                            step = k * scale
                            if step > limit:
                                continue
                            tp = dict(prod_k)
                            if step not in self.values:
                                tp[step] = ('*', scale, k)
                            tp[t] = ('+', pivot, step) if t > pivot else ('-', pivot, step)
                            target_patches.append((t, tp))
                    if len(target_patches) >= 2:
                        patch = self._assemble_incremental(prod_s, target_patches, min_targets=2)
                        if patch is not None:
                            self._try_emit_patch('scaled_diff', patch)

    # ------------------------------------------------------------------
    # Generator 4: Target-to-target relations (|t_i - t_j|, t_j = q*t_i +- r)
    # ------------------------------------------------------------------
    def _gen_target_relations(self):
        limit = self.p.value_limit
        sorted_targets = sorted(self.targets)
        if len(sorted_targets) < 2:
            return

        # 4a. Shared differences d = t_j - t_i
        diff_pairs: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for t1, t2 in combinations(sorted_targets, 2):
            diff_pairs[t2 - t1].append((t1, t2))

        ranked_diffs = sorted(
            diff_pairs.keys(),
            key=lambda d: (-len(diff_pairs[d]), d not in self.values, d not in self.one_step, d),
        )
        for d in ranked_diffs[:48]:
            if self._expired():
                return
            pairs = diff_pairs[d]
            allow_2op = len(pairs) >= 2
            prod_d = self.resolve_producer(d, frozenset(), allow_2op=allow_2op)
            if prod_d is None:
                continue
            target_patches = []
            for t1, t2 in pairs:
                if t1 not in self.downstream[t2]:
                    target_patches.append((t2, {t2: ('+', t1, d)}))
            if target_patches:
                min_t = 2 if len(pairs) >= 2 else 1
                patch = self._assemble_incremental(prod_d, target_patches, min_targets=min_t)
                if patch is not None:
                    self._try_emit_patch('target_diff', patch)

        # 4b. Quotient + signed residue: t_j = q * t_i +- r
        for idx, t1 in enumerate(sorted_targets):
            if self._expired():
                return
            attached: list[tuple[int, dict[int, tuple[str, int, int]]]] = []
            for t2 in sorted_targets[idx + 1:]:
                if t1 in self.downstream[t2]:
                    continue
                ds_t2 = {t2} | self.downstream[t2]
                q_lo = t2 // t1
                r_lo = t2 - q_lo * t1
                if r_lo == 0:
                    prod_q = self.resolve_producer(q_lo, ds_t2, allow_2op=True)
                    if prod_q is not None:
                        tp = dict(prod_q)
                        tp[t2] = ('*', t1, q_lo)
                        attached.append((t2, tp))
                    continue

                best_tp = None
                for q in (q_lo, q_lo + 1):
                    if q < 1:
                        continue
                    m = q * t1
                    if m > limit or m == t2:
                        continue
                    r = abs(t2 - m)
                    if r < 1 or r > limit:
                        continue
                    # Only consider small/cheap residues (0-op or 1-op)
                    prod_r = self.resolve_producer(r, ds_t2, allow_2op=False)
                    if prod_r is None:
                        continue
                    if q == 1:
                        tp = dict(prod_r)
                        tp[t2] = ('+', t1, r) if t2 > t1 else ('-', t1, r)
                    else:
                        prod_q = self.resolve_producer(q, ds_t2, allow_2op=False)
                        if prod_q is None:
                            continue
                        tp = dict(prod_q)
                        tp.update(prod_r)
                        if m not in self.values:
                            tp[m] = ('*', t1, q)
                        tp[t2] = ('+', m, r) if t2 > m else ('-', m, r)
                    if best_tp is None or len(tp) < len(best_tp):
                        best_tp = tp
                if best_tp is not None:
                    attached.append((t2, best_tp))
            if len(attached) >= 2:
                patch = self._assemble_incremental({}, attached, min_targets=2)
                if patch is not None:
                    self._try_emit_patch('target_quotient_multi', patch)
            elif len(attached) == 1 and len(attached[0][1]) <= 2:
                self._try_emit_patch('target_quotient_pair', attached[0][1])

    # ------------------------------------------------------------------
    # Generator 5: Power-of-2 & small-base multiplicative ladders
    # ------------------------------------------------------------------
    def _try_ladder(self, tag: str, base: int, chain: list[tuple[int, tuple[str, int, int]]]):
        """Attach >= 2 targets to a multiplicative/doubling ladder."""
        if not chain:
            return
        limit = self.p.value_limit
        chain_rules = dict(chain)
        chain_vals = [v for v, _ in chain]
        chain_set = set(chain_vals)
        sorted_targets = sorted(self.targets)

        # For each target, find cheapest attachment to a ladder node
        attachments: list[tuple[int, int, dict[int, tuple[str, int, int]]]] = []
        for t in sorted_targets:
            if t == base:
                continue
            ds_t = {t} | self.downstream[t]
            if base in ds_t:
                continue
            best = None  # (cost, ladder_node, target_patch)
            if t in chain_set:
                best = (0, t, {t: chain_rules[t]})
            else:
                for node in chain_vals:
                    if node == t or node in ds_t:
                        continue
                    # Signed residue t = node +- r
                    r = abs(t - node)
                    if 1 <= r <= limit:
                        if r in self.values or r in chain_set:
                            rule = ('+', node, r) if t > node else ('-', node, r)
                            cand = (1, node, {t: rule})
                            if best is None or cand[0] < best[0]:
                                best = cand
                        elif r in self.one_step:
                            _, a, b = self.one_step[r]
                            if a not in ds_t and b not in ds_t:
                                rule = ('+', node, r) if t > node else ('-', node, r)
                                cand = (2, node, {r: self.one_step[r], t: rule})
                                if best is None or cand[0] < best[0]:
                                    best = cand
                    # Exact multiple or divisor
                    if t > node and t % node == 0:
                        k = t // node
                        prod_k = self.resolve_producer(k, ds_t, allow_2op=False)
                        if prod_k is not None:
                            tp = dict(prod_k)
                            tp[t] = ('*', node, k)
                            cand = (1 + len(prod_k), node, tp)
                            if best is None or cand[0] < best[0]:
                                best = cand
                    elif node > t and node % t == 0:
                        d = node // t
                        prod_d = self.resolve_producer(d, ds_t, allow_2op=False)
                        if prod_d is not None:
                            tp = dict(prod_d)
                            tp[t] = ('/', node, d)
                            cand = (1 + len(prod_d), node, tp)
                            if best is None or cand[0] < best[0]:
                                best = cand
            if best is not None:
                attachments.append((best[0], t, best[1], best[2]))

        if len(attachments) < 2:
            return

        # Sort by cheapest attachments first and build minimal needed ladder subset
        attachments.sort(key=lambda x: (x[0], x[1]))
        needed_nodes = set()
        target_patches = []
        for _, t, node, tp in attachments:
            needed_nodes.add(node)
            # Also add any chain node referenced as operand in tp
            for _, a, b in tp.values():
                if a in chain_set:
                    needed_nodes.add(a)
                if b in chain_set:
                    needed_nodes.add(b)
            target_patches.append((t, tp))

        # Backtrack dependencies along chain_rules
        ladder_patch: dict[int, tuple[str, int, int]] = {}
        stack = list(needed_nodes)
        while stack:
            v = stack.pop()
            if v in self.values or v in ladder_patch or v not in chain_rules:
                continue
            rule = chain_rules[v]
            ladder_patch[v] = rule
            stack.extend(rule[1:])

        patch = self._assemble_incremental(ladder_patch, target_patches, min_targets=2)
        if patch is not None:
            self._try_emit_patch(tag, patch)

    def _gen_multiplicative_ladders(self):
        limit = self.p.value_limit
        # 5a. Doubling ladders (x -> 2x -> 4x -> ...)
        bases = list(sorted(self.seeds))
        bases.extend(sorted(self.targets)[:10])
        bases.extend(v for v in self.anchor_pool[:12] if v not in bases)
        seen_bases = set()
        for base in bases:
            if self._expired():
                return
            if base in seen_bases or base < 1:
                continue
            seen_bases.add(base)
            chain = []
            cur = base
            for _ in range(60):
                nxt = cur + cur
                if nxt > limit:
                    break
                chain.append((nxt, ('+', cur, cur)))
                cur = nxt
            self._try_ladder('doubling_ladder', base, chain)

        # 5b. Small-base power ladders (b -> b^2 -> b^3 -> ...) & squaring ladders
        power_bases = sorted(
            {v for v in self.seeds if v >= 2}
            | {v for v in self.anchor_pool if 2 <= v <= 64}
        )
        for base in power_bases[:20]:
            if self._expired():
                return
            # Sequential powers: b^2, b^3, ...
            chain = []
            cur = base
            for _ in range(20):
                nxt = cur * base
                if nxt > limit:
                    break
                chain.append((nxt, ('*', cur, base)))
                cur = nxt
            self._try_ladder('power_ladder', base, chain)

            # Repeated squaring: b^2, b^4, b^8, ...
            sq_chain = []
            cur = base
            for _ in range(12):
                nxt = cur * cur
                if nxt > limit:
                    break
                sq_chain.append((nxt, ('*', cur, cur)))
                cur = nxt
            if len(sq_chain) >= 2:
                self._try_ladder('squaring_ladder', base, sq_chain)

    # ------------------------------------------------------------------
    # Generator 6: Shared hubs on target-parent internal nodes & alt producers
    # ------------------------------------------------------------------
    def _gen_internal_and_alt_producers(self):
        """Find shared checkpoints on direct parents of targets and 1/2-op alt producers."""
        limit = self.p.value_limit
        # 6a. Shared hubs over direct parents of targets (high value on large-target DAGs)
        parent_nodes = set()
        for t in self.targets:
            rule = self.base_graph.get(t)
            if rule is not None:
                for opnd in rule[1:]:
                    if opnd in self.base_graph and opnd not in self.targets:
                        parent_nodes.add(opnd)
        if len(parent_nodes) >= 2:
            ds_parents = descendants(self.base_graph, parent_nodes)
            alt_p: dict[int, dict[int, tuple[tuple, tuple[str, int, int]]]] = defaultdict(dict)
            for node in sorted(parent_nodes)[:48]:
                if self._expired():
                    return
                ds_n = ds_parents[node]
                inc_canon = canon_recipe(self.base_graph[node])
                for anchor in self.anchor_pool:
                    if anchor == node or anchor in ds_n:
                        continue
                    prio = self._priority(anchor)
                    for hub, rule in inverse_rules(node, anchor, limit):
                        if hub in ds_n or canon_recipe(rule) == inc_canon:
                            continue
                        prev = alt_p[hub].get(node)
                        if prev is None or prio > prev[0]:
                            alt_p[hub][node] = (prio, rule)
            pools_p = {h: m for h, m in alt_p.items() if len(m) >= 2 and h not in m}
            ranked_p = sorted(
                pools_p.keys(),
                key=lambda h: (-len(pools_p[h]), h not in self.values, h not in self.one_step, h),
            )
            for hub in ranked_p[:48]:
                if self._expired():
                    return
                n_items = sorted(pools_p[hub].items())
                forb = set()
                for n, _ in n_items:
                    forb.add(n)
                    forb |= ds_parents[n]
                prod = self.resolve_producer(hub, forb, allow_2op=True)
                if prod is None:
                    continue
                target_patches = [(n, {n: rule}) for n, (_, rule) in n_items]
                patch = self._assemble_incremental(prod, target_patches, min_targets=2)
                if patch is not None:
                    self._try_emit_patch('internal_shared_hub', patch)

        # 6b. Alternative 1-op & 2-op producers for targets / high-fanout nodes
        # Gives Guided MILP genuinely novel acyclic producer variants even on huge-target DAGs.
        emitted_alt = 0
        focus_nodes = sorted(self.targets) + sorted(
            parent_nodes, key=lambda v: (-self.consumers[v], -v)
        )[:24]
        all_ds = descendants(self.base_graph, focus_nodes)
        for node in focus_nodes:
            if self._expired() or emitted_alt >= 32:
                return
            ds_n = {node} | all_ds[node]
            inc_canon = canon_recipe(self.base_graph[node])
            # 1-op alternative from existing live values
            for anchor in self.anchor_pool:
                if anchor in ds_n:
                    continue
                for needed, rule in inverse_rules(node, anchor, limit):
                    if needed in ds_n or canon_recipe(rule) == inc_canon:
                        continue
                    if needed in self.values:
                        if self._try_emit_patch('alt_producer_1op', {node: rule}):
                            emitted_alt += 1
                            break
                    elif needed in self.one_step_alts:
                        for u_rule in self.one_step_alts[needed]:
                            _, a, b = u_rule
                            if a not in ds_n and b not in ds_n:
                                if self._try_emit_patch(
                                    'alt_producer_2op', {needed: u_rule, node: rule}
                                ):
                                    emitted_alt += 1
                                break
                        if emitted_alt >= 32:
                            return

    def _select_diverse_bank(self) -> list[dict]:
        """Keep all strictly improving DAGs + diverse equal-cost/+1/+2 bank recipes."""
        if len(self.bank) <= self.max_bank:
            return sorted(self.bank, key=lambda e: (e['dag_nodes'], -e['changed_nodes'], e['tag']))

        improving = [e for e in self.bank if e['dag_nodes'] < self.base_dag_nodes]
        improving.sort(key=lambda e: (e['dag_nodes'], -e['changed_nodes'], e['tag']))
        selected = improving[:self.max_bank]
        if len(selected) >= self.max_bank:
            return selected

        rest = [e for e in self.bank if e['dag_nodes'] >= self.base_dag_nodes]
        by_tag: dict[str, list[dict]] = defaultdict(list)
        for e in rest:
            by_tag[e['tag']].append(e)
        for tag in by_tag:
            by_tag[tag].sort(key=lambda e: (e['dag_nodes'], -e['new_nodes'], -e['changed_nodes']))

        # Round-robin across generator tags for structural diversity
        tags = sorted(by_tag.keys())
        idx = {t: 0 for t in tags}
        while len(selected) < self.max_bank:
            progressed = False
            for t in tags:
                if idx[t] < len(by_tag[t]):
                    selected.append(by_tag[t][idx[t]])
                    idx[t] += 1
                    progressed = True
                    if len(selected) >= self.max_bank:
                        break
            if not progressed:
                break
        return selected

    def run(self) -> tuple[list, list[dict], dict]:
        """Execute all synthesis generators and return (best_code, bank_entries, diagnostics)."""
        if len(self.targets) >= 1:
            self._gen_inverse_shared_hubs()
        if not self._expired():
            self._gen_exact_division_hubs()
        if not self._expired():
            self._gen_gcd_and_scaled_hubs()
        if not self._expired():
            self._gen_target_relations()
        if not self._expired():
            self._gen_multiplicative_ladders()
        if not self._expired():
            self._gen_internal_and_alt_producers()

        selected_bank = self._select_diverse_bank()
        diagnostics = dict(
            self.stats,
            base_dag_nodes=self.base_dag_nodes,
            bank_emitted=len(selected_bank),
            winning_patch=self.best_meta,
            cpu_seconds=process_time() - self.started,
        )
        return self.best_code, selected_bank, diagnostics


def synthesize_multi_target(
    p,
    incumbent,
    *,
    seconds: float = 2.0,
    delta: int = 2,
    max_anchors: int = 96,
    max_bank: int = 64,
    max_compile: int = 24,
) -> tuple[list, list[dict], dict]:
    """Run multi-target arithmetic synthesis on a single puzzle."""
    engine = MultiTargetSynthesizer(
        p,
        incumbent,
        seconds=seconds,
        delta=delta,
        max_anchors=max_anchors,
        max_bank=max_bank,
        max_compile=max_compile,
    )
    return engine.run()
