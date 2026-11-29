"""S4 Beam Compiler: Two-Stage Register-Pressure-Aware Beam Compiler for Santa 2026.

Stage 1 (Topological Register-Pressure Beam):
  Fast bitmask beam search over topological orderings minimizing excess register
  pressure (> 48) and spill area, branching over last-use exhaustion, 1-step
  unlocks, Sethi-Ullman heavy-cone-first, target-cone focus, and baseline locality.
  If a zero-spill order (peak_need <= 48) is found, compiles directly via allocate()
  with 0 recomputations (mathematically optimal for the fixed DAG).
  Otherwise, compiles top Stage-1 orders with exact-remat-cost Belady-weighted
  eviction and minimal sub-DAG rematerialization.

Stage 2 (Physical 48-Register Beam Search):
  When Stage 1 cannot achieve 0 recomputations, runs a full physical beam search
  tracking (executed_set, 48-register map, live-resident canonical dedup key,
  emitted count, admissible f = emitted + missing_live lower bound), smart
  remat-cost-weighted eviction, and minimal sub-DAG rematerialization.

Every returned program is independently verified via `validate()`.
"""
from __future__ import annotations

from dataclasses import dataclass
from time import process_time
from typing import Iterable

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import allocate, ordered
from scripts.experimental_recipe_transfer import checked


@dataclass(frozen=True)
class DAGContext:
    """Precomputed dense-indexed representation of a fixed value DAG."""

    puzzle: Puzzle
    graph: dict[int, tuple[str, int, int]]
    num_total: int
    num_seeds: int
    num_dag: int
    id_to_val: tuple[int, ...]
    val_to_id: dict[int, int]
    is_seed: tuple[bool, ...]
    op: tuple[str, ...]
    arg_a: tuple[int, ...]
    arg_b: tuple[int, ...]
    consumers_mask: tuple[int, ...]
    seed_descendants_mask: tuple[int, ...]
    depth: tuple[int, ...]
    cone_mask: tuple[int, ...]
    cone_size: tuple[int, ...]
    sethi_ullman: tuple[int, ...]
    deadline: tuple[float, ...]
    base_rank: tuple[float, ...]
    target_cones: tuple[int, ...]
    seed_mask: int
    all_dag_mask: int


@dataclass
class BeamState:
    executed_mask: int
    regs: tuple[int, ...]
    resident_mask: int
    code_tail: tuple | None  # linked list: (prev_tail, (op, i, j, dest))
    emitted_count: int
    peak_live: int


def build_base_ranks(puzzle: Puzzle, base_code: list | None) -> dict[int, int]:
    """Extract first-computation instruction index of each value in a baseline program."""
    if not base_code:
        return {}
    regs: list[int | None] = list(puzzle.starting_values) + [None] * (48 - len(puzzle.starting_values))
    rank: dict[int, int] = {v: -1 for v in puzzle.starting_values}
    for idx, (op, i, j, d) in enumerate(base_code):
        v = checked(op, regs[i], regs[j], puzzle.value_limit)
        regs[d] = v
        rank.setdefault(v, idx)
    return rank


def build_dag_context(
    puzzle: Puzzle,
    graph: dict[int, tuple[str, int, int]],
    base_rank_map: dict[int, int] | None = None,
) -> DAGContext:
    """Precompute dense IDs, bitmasks, cones, Sethi-Ullman numbers, and locality ranks."""
    topo = ordered(puzzle.starting_values, puzzle.targets, graph)
    if topo is None:
        raise ValueError(f"DAG for {puzzle.id} is cyclic or incomplete")
    if len(topo) != len(graph):
        graph = {v: graph[v] for v in topo}

    seeds_unique: list[int] = []
    seen_seeds: set[int] = set()
    for s in puzzle.starting_values:
        if s not in seen_seeds:
            seen_seeds.add(s)
            seeds_unique.append(s)

    id_to_val = tuple(seeds_unique) + tuple(topo)
    val_to_id = {v: idx for idx, v in enumerate(id_to_val)}
    num_seeds = len(seeds_unique)
    num_dag = len(topo)
    num_total = len(id_to_val)

    is_seed = tuple(i < num_seeds for i in range(num_total))
    op_list = [""] * num_total
    arg_a = [-1] * num_total
    arg_b = [-1] * num_total
    consumers = [0] * num_total

    for idx in range(num_seeds, num_total):
        v = id_to_val[idx]
        o, a, b = graph[v]
        ia, ib = val_to_id[a], val_to_id[b]
        op_list[idx] = o
        arg_a[idx] = ia
        arg_b[idx] = ib
        bit = 1 << idx
        consumers[ia] |= bit
        consumers[ib] |= bit

    depth = [0] * num_total
    cone_mask = [0] * num_total
    cone_size = [0] * num_total
    su = [1] * num_total
    seed_ancestors = [0] * num_total
    for s_idx in range(num_seeds):
        seed_ancestors[s_idx] = 1 << s_idx
    seed_descendants = [0] * num_seeds

    for idx in range(num_seeds, num_total):
        ia, ib = arg_a[idx], arg_b[idx]
        depth[idx] = 1 + (depth[ia] if depth[ia] >= depth[ib] else depth[ib])
        cm = (1 << idx) | cone_mask[ia] | cone_mask[ib]
        cone_mask[idx] = cm
        cone_size[idx] = cm.bit_count()
        sa = seed_ancestors[ia] | seed_ancestors[ib]
        seed_ancestors[idx] = sa
        bit = 1 << idx
        sm = sa
        while sm:
            lsb = sm & -sm
            sid = lsb.bit_length() - 1
            seed_descendants[sid] |= bit
            sm ^= lsb
        if ia == ib:
            su[idx] = su[ia]
        elif su[ia] == su[ib]:
            su[idx] = su[ia] + 1
        else:
            su[idx] = su[ia] if su[ia] > su[ib] else su[ib]

    # Propagate base_rank bottom-up so new MILP nodes inherit the locality of their earliest consumer
    default_rank = float(num_dag * 2)
    b_rank = [default_rank] * num_total
    if base_rank_map:
        for idx in range(num_total):
            v = id_to_val[idx]
            if v in base_rank_map:
                b_rank[idx] = float(base_rank_map[v])
        for idx in range(num_total - 1, num_seeds - 1, -1):
            if b_rank[idx] == default_rank:
                cmask = consumers[idx]
                best_c = default_rank
                m = cmask
                while m:
                    lsb = m & -m
                    cid = lsb.bit_length() - 1
                    if b_rank[cid] < best_c:
                        best_c = b_rank[cid]
                    m ^= lsb
                if best_c < default_rank:
                    b_rank[idx] = best_c - 0.5
    else:
        for idx in range(num_seeds, num_total):
            b_rank[idx] = float(idx - num_seeds)

    # Earliest consumer deadline
    deadline = [float(num_dag * 3)] * num_total
    target_set = set(puzzle.targets)
    for idx in range(num_total - 1, -1, -1):
        cmask = consumers[idx]
        best_d = b_rank[idx] if id_to_val[idx] in target_set else float(num_dag * 3)
        m = cmask
        while m:
            lsb = m & -m
            cid = lsb.bit_length() - 1
            if b_rank[cid] < best_d:
                best_d = b_rank[cid]
            m ^= lsb
        deadline[idx] = best_d

    t_cones = tuple(
        cone_mask[val_to_id[t]]
        for t in puzzle.targets
        if t in val_to_id and not is_seed[val_to_id[t]]
    )

    seed_mask = (1 << num_seeds) - 1
    all_dag_mask = ((1 << num_dag) - 1) << num_seeds

    return DAGContext(
        puzzle=puzzle,
        graph=graph,
        num_total=num_total,
        num_seeds=num_seeds,
        num_dag=num_dag,
        id_to_val=id_to_val,
        val_to_id=val_to_id,
        is_seed=is_seed,
        op=tuple(op_list),
        arg_a=tuple(arg_a),
        arg_b=tuple(arg_b),
        consumers_mask=tuple(consumers),
        seed_descendants_mask=tuple(seed_descendants),
        depth=tuple(depth),
        cone_mask=tuple(cone_mask),
        cone_size=tuple(cone_size),
        sethi_ullman=tuple(su),
        deadline=tuple(deadline),
        base_rank=tuple(b_rank),
        target_cones=t_cones,
        seed_mask=seed_mask,
        all_dag_mask=all_dag_mask,
    )


def _exact_remat_cost(ctx: DAGContext, node: int, resident_mask: int) -> int:
    """Exact number of instructions required to rematerialize `node` from `resident_mask`."""
    if ctx.is_seed[node]:
        return 10**9
    a, b = ctx.arg_a[node], ctx.arg_b[node]
    res_wo = resident_mask & ~(1 << node)
    a_in = (res_wo >> a) & 1
    b_in = (res_wo >> b) & 1
    if a_in and b_in:
        return 1
    visited = 1 << node
    stack = []
    if not a_in:
        stack.append(a)
    if not b_in and b != a:
        stack.append(b)
    cost = 1
    while stack:
        u = stack.pop()
        bit = 1 << u
        if visited & bit:
            continue
        if ctx.is_seed[u]:
            return 10**9
        visited |= bit
        cost += 1
        ua, ub = ctx.arg_a[u], ctx.arg_b[u]
        if not ((res_wo >> ua) & 1):
            stack.append(ua)
        if not ((res_wo >> ub) & 1):
            stack.append(ub)
    return cost


def _earliest_consumer_rank(ctx: DAGContext, node: int, pending_mask: int) -> float:
    uses = ctx.consumers_mask[node] & pending_mask
    if not uses:
        return float("inf")
    best = float("inf")
    m = uses
    while m:
        lsb = m & -m
        cid = lsb.bit_length() - 1
        r = ctx.base_rank[cid]
        if r < best:
            best = r
        m ^= lsb
    return best


def _choose_dest(
    ctx: DAGContext,
    regs: list[int],
    resident_mask: int,
    locked_slots: set[int],
    pending_after: int,
    extra_needed_mask: int,
    cur_rank: float,
    evict_mode: str = "belady_sq",
) -> int:
    """Choose destination register:
    1. Empty slot (-1)
    2. Dead non-seed slot (0 remaining consumers in pending_after and not in extra_needed_mask)
    3. Duplicate slot (value already present in another register)
    4. Permanently dead seed slot (no pending node has this seed in its ancestor cone)
    5. Smart eviction of live non-seed value using remat_cost & farthest next use.
    """
    dead_slot = -1
    dead_seed_slot = -1
    seen_vals = 0
    dup_slot = -1
    for k in range(48):
        x = regs[k]
        if x == -1:
            if k not in locked_slots:
                return k
            continue
        bit = 1 << x
        if k not in locked_slots:
            if seen_vals & bit:
                dup_slot = k
            if not (extra_needed_mask & bit) and (ctx.consumers_mask[x] & pending_after) == 0:
                if ctx.is_seed[x]:
                    if (ctx.seed_descendants_mask[x] & pending_after) == 0:
                        dead_seed_slot = k
                else:
                    dead_slot = k
                    break
        seen_vals |= bit

    if dead_slot != -1:
        return dead_slot
    if dup_slot != -1:
        return dup_slot
    if dead_seed_slot != -1:
        return dead_seed_slot

    # True spill: evict live non-seed value balancing remat cheapness & farthest next use
    best_slot = -1
    best_key: tuple | None = None
    for k in range(48):
        if k in locked_slots:
            continue
        x = regs[k]
        if x == -1:
            return k
        if ctx.is_seed[x]:
            continue
        rc = _exact_remat_cost(ctx, x, resident_mask)
        if rc >= 10**9:
            continue
        next_r = _earliest_consumer_rank(ctx, x, pending_after)
        dist = max(1.0, next_r - cur_rank) if next_r < float("inf") else 1e9
        rem_uses = (ctx.consumers_mask[x] & pending_after).bit_count()
        if evict_mode == "belady_sq":
            key = ((rc * rc) / dist, rc, -dist, rem_uses, k)
        elif evict_mode == "belady":
            key = (rc / dist, rc, -dist, rem_uses, k)
        else:  # remat_first
            key = (rc, -dist, rem_uses, k)
        if best_key is None or key < best_key:
            best_key = key
            best_slot = k

    if best_slot == -1:
        raise ValueError("No evictable register available (all 48 slots locked or live seeds)")
    return best_slot


def compile_fixed_order(
    ctx: DAGContext,
    order_ids: list[int],
    evict_mode: str = "belady_sq",
) -> tuple[list[list], int]:
    """Compile a fixed topological order using exact-distance Belady-weighted remat eviction."""
    future_uses: list[list[int]] = [[] for _ in range(ctx.num_total)]
    for idx, uid in enumerate(order_ids):
        a, b = ctx.arg_a[uid], ctx.arg_b[uid]
        future_uses[a].append(idx)
        if b != a:
            future_uses[b].append(idx)
    ptr = [0] * ctx.num_total

    regs = [-1] * 48
    res_mask = 0
    for slot, s in enumerate(ctx.puzzle.starting_values):
        sid = ctx.val_to_id[s]
        regs[slot] = sid
        res_mask |= 1 << sid

    code: list[list] = []
    pending = ctx.all_dag_mask
    done = ctx.seed_mask
    peak_live = sum(1 for s in range(ctx.num_seeds) if ctx.consumers_mask[s] & pending)

    def next_dist(x: int, cur_idx: int) -> float:
        lst = future_uses[x]
        p = ptr[x]
        while p < len(lst) and lst[p] < cur_idx:
            p += 1
        ptr[x] = p
        if p >= len(lst):
            return 1e9
        return float(lst[p] - cur_idx + 1)

    def choose(locked: set[int], cur_idx: int, pend_after: int, extra: int) -> int:
        dead_seed = -1
        dup = -1
        seen = 0
        for k in range(48):
            x = regs[k]
            if x == -1:
                if k not in locked:
                    return k
                continue
            bit = 1 << x
            if k not in locked:
                if seen & bit:
                    dup = k
                if not (extra & bit) and (ctx.consumers_mask[x] & pend_after) == 0:
                    if ctx.is_seed[x]:
                        if (ctx.seed_descendants_mask[x] & pend_after) == 0:
                            dead_seed = k
                    else:
                        return k
            seen |= bit
        if dup != -1:
            return dup
        if dead_seed != -1:
            return dead_seed

        best_k = -1
        best_sc = None
        for k in range(48):
            if k in locked:
                continue
            x = regs[k]
            if ctx.is_seed[x]:
                continue
            rc = _exact_remat_cost(ctx, x, res_mask)
            if rc >= 10**9:
                continue
            d = next_dist(x, cur_idx)
            rem = (ctx.consumers_mask[x] & pend_after).bit_count()
            if evict_mode == "belady_sq":
                sc = ((rc * rc) / d, rc, -d, rem, k)
            elif evict_mode == "belady":
                sc = (rc / d, rc, -d, rem, k)
            else:
                sc = (rc, -d, rem, k)
            if best_sc is None or sc < best_sc:
                best_sc = sc
                best_k = k
        if best_k == -1:
            raise ValueError("No evictable register available")
        return best_k

    def mat(node: int, locked: set[int], cur_idx: int, pend_now: int, pend_after: int, extra: int, is_top: bool) -> int:
        nonlocal res_mask
        bit = 1 << node
        if res_mask & bit:
            return regs.index(node)
        a, b = ctx.arg_a[node], ctx.arg_b[node]
        ab, bb = 1 << a, 1 << b
        ain = bool(res_mask & ab)
        bin_ = bool(res_mask & bb)
        if a == b:
            ra = mat(a, locked, cur_idx, pend_now, pend_after, extra | ab, False)
            rb = ra
        elif ain and bin_:
            ra, rb = regs.index(a), regs.index(b)
        elif ain and not bin_:
            ra = regs.index(a)
            rb = mat(b, locked | {ra}, cur_idx, pend_now, pend_after, extra | ab | bb, False)
        elif bin_ and not ain:
            rb = regs.index(b)
            ra = mat(a, locked | {rb}, cur_idx, pend_now, pend_after, extra | ab | bb, False)
        else:
            if _exact_remat_cost(ctx, a, res_mask) >= _exact_remat_cost(ctx, b, res_mask):
                ra = mat(a, locked, cur_idx, pend_now, pend_after, extra | ab | bb, False)
                rb = mat(b, locked | {ra}, cur_idx, pend_now, pend_after, extra | ab | bb, False)
            else:
                rb = mat(b, locked, cur_idx, pend_now, pend_after, extra | ab | bb, False)
                ra = mat(a, locked | {rb}, cur_idx, pend_now, pend_after, extra | ab | bb, False)

        ep = pend_after if is_top else pend_now
        ee = 0 if is_top else extra
        dest = choose(locked, cur_idx + (1 if is_top else 0), ep, ee)
        old = regs[dest]
        regs[dest] = node
        if old != -1 and old != node and old not in regs:
            res_mask &= ~(1 << old)
        res_mask |= bit
        code.append([ctx.op[node], ra, rb, dest])
        return dest

    for idx, uid in enumerate(order_ids):
        pend_after = pending ^ (1 << uid)
        mat(uid, set(), idx, pending, pend_after, 0, True)
        pending = pend_after
        done |= 1 << uid
        live_cnt = 0
        m = done
        while m:
            lsb = m & -m
            xid = lsb.bit_length() - 1
            if ctx.consumers_mask[xid] & pending:
                live_cnt += 1
            m ^= lsb
        if live_cnt > peak_live:
            peak_live = live_cnt

    return code, peak_live


def advance_state(ctx: DAGContext, state: BeamState, v: int, evict_mode: str = "belady_sq") -> BeamState:
    """Issue ready DAG node `v`, rematerializing any evicted operands with minimal sub-DAG."""
    regs = list(state.regs)
    res_mask = state.resident_mask
    tail = state.code_tail
    emitted = state.emitted_count

    pending_before = ctx.all_dag_mask ^ state.executed_mask
    pending_after = pending_before ^ (1 << v)
    cur_rank = ctx.base_rank[v]

    def materialize(node: int, locked: set[int], pending_now: int, extra_needed: int, is_top: bool) -> int:
        nonlocal res_mask, tail, emitted
        bit = 1 << node
        if res_mask & bit:
            return regs.index(node)

        a, b = ctx.arg_a[node], ctx.arg_b[node]
        a_bit, b_bit = 1 << a, 1 << b
        a_in = bool(res_mask & a_bit)
        b_in = bool(res_mask & b_bit)

        if a == b:
            ra = materialize(a, locked, pending_now, extra_needed | a_bit, False)
            rb = ra
        elif a_in and b_in:
            ra = regs.index(a)
            rb = regs.index(b)
        elif a_in and not b_in:
            ra = regs.index(a)
            rb = materialize(b, locked | {ra}, pending_now, extra_needed | a_bit | b_bit, False)
        elif b_in and not a_in:
            rb = regs.index(b)
            ra = materialize(a, locked | {rb}, pending_now, extra_needed | a_bit | b_bit, False)
        else:
            cost_a = _exact_remat_cost(ctx, a, res_mask)
            cost_b = _exact_remat_cost(ctx, b, res_mask)
            if cost_a >= cost_b:
                ra = materialize(a, locked, pending_now, extra_needed | a_bit | b_bit, False)
                rb = materialize(b, locked | {ra}, pending_now, extra_needed | a_bit | b_bit, False)
            else:
                rb = materialize(b, locked, pending_now, extra_needed | a_bit | b_bit, False)
                ra = materialize(a, locked | {rb}, pending_now, extra_needed | a_bit | b_bit, False)

        eff_pending = pending_after if is_top else pending_now
        eff_extra = 0 if is_top else extra_needed
        dest = _choose_dest(ctx, regs, res_mask, locked, eff_pending, eff_extra, cur_rank, evict_mode)

        old = regs[dest]
        regs[dest] = node
        if old != -1 and old != node and old not in regs:
            res_mask &= ~(1 << old)
        res_mask |= bit
        tail = (tail, (ctx.op[node], ra, rb, dest))
        emitted += 1
        return dest

    materialize(v, set(), pending_before, 0, True)

    new_exec = state.executed_mask | (1 << v)
    done_mask = ctx.seed_mask | new_exec
    live_count = 0
    m = done_mask
    while m:
        lsb = m & -m
        uid = lsb.bit_length() - 1
        if ctx.consumers_mask[uid] & pending_after:
            live_count += 1
        m ^= lsb

    return BeamState(
        executed_mask=new_exec,
        regs=tuple(regs),
        resident_mask=res_mask,
        code_tail=tail,
        emitted_count=emitted,
        peak_live=live_count if live_count > state.peak_live else state.peak_live,
    )


def _unpack_code(tail: tuple | None) -> list[list]:
    out = []
    cur = tail
    while cur is not None:
        cur, instr = cur
        out.append([instr[0], instr[1], instr[2], instr[3]])
    out.reverse()
    return out


def _unpack_order_ids(tail: tuple | None) -> list[int]:
    out = []
    cur = tail
    while cur is not None:
        cur, uid = cur
        out.append(uid)
    out.reverse()
    return out


def _live_mask(ctx: DAGContext, executed_mask: int) -> int:
    pending = ctx.all_dag_mask ^ executed_mask
    done = ctx.seed_mask | executed_mask
    live = 0
    m = done
    while m:
        lsb = m & -m
        uid = lsb.bit_length() - 1
        if ctx.consumers_mask[uid] & pending:
            live |= lsb
        m ^= lsb
    return live


def _run_topo_pressure_beam(
    ctx: DAGContext,
    width: int,
    branch_factor: int,
    budget: float,
    mode: str,
) -> tuple[list[tuple[int, int, list[int]]], dict]:
    """Stage 1: Fast bitmask beam search over topological orderings minimizing register pressure."""
    t0 = process_time()
    init_live = 0
    for s in range(ctx.num_seeds):
        if ctx.consumers_mask[s] & ctx.all_dag_mask:
            init_live |= 1 << s

    # tuple: (exec_mask, live_mask, peak_need, spill_area, order_tail)
    beam = [(0, init_live, init_live.bit_count(), 0, None)]
    expansions = 0
    timed_out = False

    for _ in range(ctx.num_dag):
        cands: dict[int, tuple[tuple, tuple]] = {}
        if not timed_out and (process_time() - t0) >= budget:
            timed_out = True

        for exec_mask, live_mask, peak_need, spill_area, tail in beam:
            pending = ctx.all_dag_mask ^ exec_mask
            done = ctx.seed_mask | exec_mask

            ready: list[int] = []
            m = pending
            while m:
                lsb = m & -m
                uid = lsb.bit_length() - 1
                if ((done >> ctx.arg_a[uid]) & 1) and ((done >> ctx.arg_b[uid]) & 1):
                    ready.append(uid)
                m ^= lsb

            min_cone = 0
            if mode == "target_cone" and ctx.target_cones:
                best_rem = 10**9
                for tc in ctx.target_cones:
                    rem = (tc & pending).bit_count()
                    if 0 < rem < best_rem:
                        best_rem = rem
                        min_cone = tc

            best_free = -1
            feats: list[tuple] = []
            for u in ready:
                a, b = ctx.arg_a[u], ctx.arg_b[u]
                ubit = 1 << u
                pend_after = pending ^ ubit
                rel_a = 1 if (ctx.consumers_mask[a] & pend_after) == 0 else 0
                rel_b = 1 if (b != a and (ctx.consumers_mask[b] & pend_after) == 0) else 0
                released = rel_a + rel_b
                has_fut = 1 if (ctx.consumers_mask[u] & pend_after) else 0
                delta = has_fut - released
                if mode not in ("spill_area", "base_pressure") and delta <= -1 and not has_fut:
                    best_free = u
                    break
                done_after = done | ubit
                unlocks = 0
                cm = ctx.consumers_mask[u] & pend_after
                while cm:
                    clsb = cm & -cm
                    cid = clsb.bit_length() - 1
                    if ((done_after >> ctx.arg_a[cid]) & 1) and ((done_after >> ctx.arg_b[cid]) & 1):
                        unlocks += 1
                    cm ^= clsb
                in_min = 0 if (min_cone & ubit) else 1
                feats.append((in_min, delta, -released, -unlocks, ctx.base_rank[u], -ctx.sethi_ullman[u], u))

            if best_free != -1:
                chosen = [best_free]
            elif timed_out:
                chosen = [min(feats)[-1]]
            else:
                chosen = []
                seen_u: set[int] = set()
                if mode == "pressure_excess":
                    views = [
                        (lambda f: (f[1], f[2], f[3], f[5], f[6]), branch_factor),
                    ]
                elif mode == "base_pressure":
                    views = [
                        (lambda f: (f[1], f[2], f[4], f[6]), branch_factor),
                    ]
                elif mode == "target_cone":
                    views = [
                        (lambda f: (f[0], f[1], f[2], f[3], f[5], f[6]), branch_factor),
                    ]
                else:  # spill_area (multi-view)
                    views = [
                        (lambda f: (f[1], f[2], f[4], f[6]), max(2, branch_factor // 2)),
                        (lambda f: (f[4], f[1], f[2], f[6]), max(2, branch_factor // 3)),
                        (lambda f: (f[1], f[5], f[3], f[6]), branch_factor),
                    ]
                for key_fn, k in views:
                    for f in sorted(feats, key=key_fn):
                        u = f[6]
                        if u not in seen_u:
                            seen_u.add(u)
                            chosen.append(u)
                            k -= 1
                            if k <= 0 or len(chosen) >= branch_factor:
                                break
                    if len(chosen) >= branch_factor:
                        break

            for u in chosen:
                a, b = ctx.arg_a[u], ctx.arg_b[u]
                ubit = 1 << u
                pend_after = pending ^ ubit
                new_live = live_mask
                if (ctx.consumers_mask[a] & pend_after) == 0:
                    new_live &= ~(1 << a)
                if b != a and (ctx.consumers_mask[b] & pend_after) == 0:
                    new_live &= ~(1 << b)
                need_now = new_live.bit_count() + 1
                if ctx.consumers_mask[u] & pend_after:
                    new_live |= ubit
                new_peak = peak_need if peak_need >= need_now else need_now
                new_area = spill_area + (need_now - 48 if need_now > 48 else 0)
                new_exec = exec_mask | ubit
                expansions += 1

                excess = new_peak - 48 if new_peak > 48 else 0
                if mode == "spill_area":
                    sc = (new_area, new_peak, new_live.bit_count(), u)
                else:
                    sc = (excess, new_live.bit_count(), new_peak, new_area, u)

                prev = cands.get(new_exec)
                if prev is None or sc < prev[0]:
                    cands[new_exec] = (sc, (new_exec, new_live, new_peak, new_area, (tail, u)))

        beam = [st for _, st in sorted(cands.values(), key=lambda x: x[0])[: 1 if timed_out else width]]

    results = [
        (st[2], st[3], _unpack_order_ids(st[4]))
        for st in sorted(beam, key=lambda x: (x[2], x[3]))[:8]
    ]
    info = {
        "stage": "topo",
        "mode": mode,
        "width": width,
        "expansions": expansions,
        "best_peak_need": results[0][0],
        "best_spill_area": results[0][1],
        "cpu_s": round(process_time() - t0, 4),
    }
    return results, info


def _run_physical_beam(
    ctx: DAGContext,
    width: int,
    branch_factor: int,
    budget: float,
    mode: str,
    evict_mode: str = "belady_sq",
) -> tuple[BeamState, dict]:
    """Stage 2: Full physical 48-register beam search with admissible g+h scoring."""
    t0 = process_time()
    init_regs = [-1] * 48
    init_res = 0
    for slot, s in enumerate(ctx.puzzle.starting_values):
        sid = ctx.val_to_id[s]
        init_regs[slot] = sid
        init_res |= 1 << sid

    init_live = _live_mask(ctx, 0).bit_count()
    beam = [BeamState(0, tuple(init_regs), init_res, None, 0, init_live)]

    expansions = 0
    timed_out = False

    for _ in range(ctx.num_dag):
        candidates: dict[tuple[int, int], tuple[tuple, BeamState]] = {}

        for state in beam:
            pending = ctx.all_dag_mask ^ state.executed_mask
            done = ctx.seed_mask | state.executed_mask

            ready: list[int] = []
            m = pending
            while m:
                lsb = m & -m
                uid = lsb.bit_length() - 1
                if ((done >> ctx.arg_a[uid]) & 1) and ((done >> ctx.arg_b[uid]) & 1):
                    ready.append(uid)
                m ^= lsb

            feats: dict[int, tuple[int, int, int, float, int, float]] = {}
            res_mask = state.resident_mask
            for u in ready:
                a, b = ctx.arg_a[u], ctx.arg_b[u]
                missing = (0 if (res_mask >> a) & 1 else 1) + (0 if (b == a or ((res_mask >> b) & 1)) else 1)
                pend_after = pending ^ (1 << u)
                rel_a = 1 if (ctx.consumers_mask[a] & pend_after) == 0 else 0
                rel_b = 1 if (b != a and (ctx.consumers_mask[b] & pend_after) == 0) else 0
                released = rel_a + rel_b
                has_future = 1 if (ctx.consumers_mask[u] & pend_after) else 0
                net_delta = has_future - released
                feats[u] = (
                    missing,
                    net_delta,
                    -released,
                    ctx.base_rank[u],
                    -ctx.sethi_ullman[u],
                    ctx.deadline[u],
                )

            if timed_out:
                chosen = [min(ready, key=lambda u: (feats[u][0], feats[u][1], feats[u][3], u))]
            else:
                chosen_set: list[int] = []
                seen_u: set[int] = set()

                def add_top(ordered_nodes: Iterable[int], k: int) -> None:
                    added = 0
                    for u in ordered_nodes:
                        if u not in seen_u:
                            seen_u.add(u)
                            chosen_set.append(u)
                            added += 1
                            if added >= k or len(chosen_set) >= branch_factor:
                                break

                if mode == "locality":
                    add_top(sorted(ready, key=lambda u: (feats[u][0], feats[u][3], feats[u][1], u)), 3)
                    add_top(sorted(ready, key=lambda u: (feats[u][0], feats[u][1], feats[u][3], u)), 2)
                else:  # hybrid
                    add_top(sorted(ready, key=lambda u: (feats[u][0], feats[u][1], feats[u][3], u)), 2)
                    add_top(sorted(ready, key=lambda u: (feats[u][0], feats[u][3], feats[u][1], u)), 2)
                    add_top(sorted(ready, key=lambda u: (feats[u][0], feats[u][4], feats[u][5], feats[u][1], u)), 2)
                chosen = chosen_set

            for u in chosen:
                trial = advance_state(ctx, state, u, evict_mode=evict_mode)
                expansions += 1
                lmask = _live_mask(ctx, trial.executed_mask)
                live_cnt = lmask.bit_count()
                missing_live = (lmask & ~trial.resident_mask).bit_count()
                excess = live_cnt - 48 if live_cnt > 48 else 0
                f_lb = trial.emitted_count + missing_live

                score = (f_lb, trial.emitted_count, excess, live_cnt, ctx.base_rank[u], u)
                key = (trial.executed_mask, trial.resident_mask & lmask)
                prev = candidates.get(key)
                if prev is None or score < prev[0]:
                    candidates[key] = (score, trial)

            if not timed_out and (process_time() - t0) >= budget:
                timed_out = True
                break

        beam = [s for _, s in sorted(candidates.values(), key=lambda item: item[0])[: 1 if timed_out else width]]

    best = min(beam, key=lambda s: (s.emitted_count, s.peak_live))
    info = {
        "stage": "physical",
        "mode": mode,
        "evict_mode": evict_mode,
        "width": width,
        "expansions": expansions,
        "greedy_finish": timed_out,
        "emitted": best.emitted_count,
        "reemissions": best.emitted_count - ctx.num_dag,
        "peak_live": best.peak_live,
        "cpu_s": round(process_time() - t0, 4),
    }
    return best, info


def s4_compile(
    puzzle: Puzzle,
    graph: dict[int, tuple[str, int, int]],
    base_code: list | None = None,
    *,
    beam_width: int = 24,
    branch_factor: int = 5,
    cpu_budget: float = 15.0,
) -> tuple[list[list], dict]:
    """Compile a fixed acyclic value DAG into a validated 48-register program using S4 Beam Search.

    Every returned program is independently verified via `validate()`.
    """
    if beam_width < 1 or branch_factor < 1 or cpu_budget <= 0:
        raise ValueError("Invalid beam parameters")

    t0 = process_time()
    base_rank_map = build_base_ranks(puzzle, base_code)
    ctx = build_dag_context(puzzle, graph, base_rank_map)

    if ctx.num_dag == 0:
        code: list[list] = []
        validate(puzzle, code)
        return code, {
            "steps": 0,
            "dag_nodes": 0,
            "reemissions": 0,
            "peak_live": 0,
            "cpu_s": round(process_time() - t0, 4),
            "passes": [],
            "winning_mode": "trivial",
            "validated": True,
        }

    pass_logs: list[dict] = []
    best_code: list[list] | None = None
    best_peak_live = 0
    best_mode = ""

    # --- Stage 1: Fast Topological Register-Pressure Beam ---
    topo_width = max(64, beam_width * 4)
    topo_branch = max(6, branch_factor + 1)
    stage1_orders: list[tuple[int, int, list[int], str]] = []

    for mode, frac in [
        ("pressure_excess", 0.12),
        ("base_pressure", 0.12),
        ("spill_area", 0.14),
        ("target_cone", 0.10),
    ]:
        remaining = cpu_budget - (process_time() - t0)
        if remaining <= 0.1:
            break
        results, tinfo = _run_topo_pressure_beam(ctx, topo_width, topo_branch, min(remaining, cpu_budget * frac), mode)
        pass_logs.append(tinfo)

        # Check immediately if any order achieves peak_need <= 48 (zero-spill!)
        for peak_need, spill_area, order_ids in results:
            if peak_need <= 48:
                val_order = [ctx.id_to_val[uid] for uid in order_ids]
                code = allocate(puzzle, ctx.graph, val_order)
                if code is not None:
                    validate(puzzle, code)
                    return code, {
                        "steps": len(code),
                        "dag_nodes": ctx.num_dag,
                        "reemissions": 0,
                        "peak_live": peak_need,
                        "cpu_s": round(process_time() - t0, 4),
                        "beam_width": beam_width,
                        "branch_factor": branch_factor,
                        "cpu_budget": cpu_budget,
                        "winning_mode": f"stage1_zero_spill:{mode}",
                        "passes": pass_logs,
                        "validated": True,
                    }
            stage1_orders.append((peak_need, spill_area, order_ids, mode))

    # Compile best Stage-1 orders with exact-distance Belady-weighted remat eviction
    stage1_orders.sort(key=lambda x: (x[0], x[1]))
    seen_orders: set[tuple[int, ...]] = set()
    best_stage1_order_ids: list[int] | None = None
    for peak_need, spill_area, order_ids, mode in stage1_orders:
        key = tuple(order_ids)
        if key in seen_orders:
            continue
        seen_orders.add(key)
        if best_stage1_order_ids is None:
            best_stage1_order_ids = order_ids
        for evict_mode in ("belady_sq", "belady", "remat_first"):
            code, pl = compile_fixed_order(ctx, order_ids, evict_mode=evict_mode)
            if best_code is None or len(code) < len(best_code):
                best_code = code
                best_peak_live = pl
                best_mode = f"stage1_belady:{mode}:{evict_mode}"
        if len(seen_orders) >= 6:
            break

    # --- Stage 2: Full Physical 48-Register Beam Search ---
    if best_code is None or len(best_code) > ctx.num_dag:
        # Try both original base_rank context and Stage-1-seeded rank context
        contexts = [("base", ctx)]
        if best_stage1_order_ids is not None:
            seeded_rank = {ctx.id_to_val[uid]: idx for idx, uid in enumerate(best_stage1_order_ids)}
            contexts.append(("stage1_seeded", build_dag_context(puzzle, ctx.graph, seeded_rank)))

        for tag, run_ctx in contexts:
            for mode, evict_mode, frac in [
                ("locality", "belady_sq", 0.25),
                ("hybrid", "belady_sq", 0.25),
            ]:
                remaining = cpu_budget - (process_time() - t0)
                if remaining <= 0.15 and best_code is not None:
                    break
                st, pinfo = _run_physical_beam(
                    run_ctx,
                    beam_width,
                    branch_factor,
                    min(remaining, max(0.5, cpu_budget * frac)),
                    mode,
                    evict_mode=evict_mode,
                )
                pinfo["context"] = tag
                pass_logs.append(pinfo)
                if best_code is None or st.emitted_count < len(best_code):
                    best_code = _unpack_code(st.code_tail)
                    best_peak_live = st.peak_live
                    best_mode = f"stage2_phys:{tag}:{mode}"
                if len(best_code) == ctx.num_dag:
                    break
            if best_code is not None and len(best_code) == ctx.num_dag:
                break

    assert best_code is not None
    validate(puzzle, best_code)

    return best_code, {
        "steps": len(best_code),
        "dag_nodes": ctx.num_dag,
        "reemissions": len(best_code) - ctx.num_dag,
        "peak_live": best_peak_live,
        "cpu_s": round(process_time() - t0, 4),
        "beam_width": beam_width,
        "branch_factor": branch_factor,
        "cpu_budget": cpu_budget,
        "winning_mode": best_mode,
        "passes": pass_logs,
        "validated": True,
    }
