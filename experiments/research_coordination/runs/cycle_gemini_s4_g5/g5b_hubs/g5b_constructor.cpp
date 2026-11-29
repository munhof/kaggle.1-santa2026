// G5-B: Independent Multi-Target Hub, Relational MST & Joint-Base Constructor
// Santa 2026 — The Elf Calculator
//
// CRITICAL INVARIANT:
//   Generates every DAG starting EXCLUSIVELY from (LIMIT, SEEDS, TARGETS).
//   Never reads incumbent recipes or incumbent values.
//   MAX_NODES is used strictly as an upper emission filter.
//
// Compile:
//   g++ -O3 -std=c++20 -Wall -Wextra -o g5b_constructor g5b_constructor.cpp

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <numeric>
#include <queue>
#include <random>
#include <set>
#include <sstream>
#include <string>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace {

using i64 = int64_t;
using u64 = uint64_t;
using i128 = __int128_t;

constexpr int SMALL_LIMIT = 4096;
constexpr int INF_DIST = 1000000;

struct Recipe {
    char op;
    i64 a;
    i64 b;
};

struct LiveNode {
    i64 val;
    char op;
    i64 a;
    i64 b;
};

inline i64 apply_op(char op, i64 a, i64 b, i64 limit) {
    if (a < 1 || b < 1 || a > limit || b > limit) return -1;
    switch (op) {
        case '+': {
            i128 v = static_cast<i128>(a) + static_cast<i128>(b);
            if (v < 1 || v > static_cast<i128>(limit)) return -1;
            return static_cast<i64>(v);
        }
        case '-': {
            if (a <= b) return -1;
            i64 v = a - b;
            if (v < 1 || v > limit) return -1;
            return v;
        }
        case '*': {
            i128 v = static_cast<i128>(a) * static_cast<i128>(b);
            if (v < 1 || v > static_cast<i128>(limit)) return -1;
            return static_cast<i64>(v);
        }
        case '/': {
            if (b == 0 || (a % b) != 0) return -1;
            i64 v = a / b;
            if (v < 1 || v > limit) return -1;
            return v;
        }
        default:
            return -1;
    }
}

inline i64 safe_mul_check(i64 a, i64 b, i64 limit) {
    return apply_op('*', a, b, limit);
}

inline i64 abs_diff(i64 a, i64 b) {
    return a >= b ? (a - b) : (b - a);
}

inline int bit_len(i64 v) {
    if (v <= 0) return 0;
    return 64 - __builtin_clzll(static_cast<u64>(v));
}

// Precomputed BFS table of cheap small values reachable from seeds.
struct SmallTable {
    i64 limit = 0;
    int max_val = 0;
    std::vector<int> dist;
    std::vector<Recipe> rec;
    std::unordered_set<i64> seed_set;
    i64 seed0 = 0;

    void build(const std::vector<i64>& seeds, i64 lim) {
        limit = lim;
        max_val = static_cast<int>(std::min<i64>(SMALL_LIMIT, lim));
        dist.assign(max_val + 1, INF_DIST);
        rec.assign(max_val + 1, Recipe{'?', 0, 0});
        seed_set.clear();
        seed0 = seeds.empty() ? 1 : seeds[0];

        std::vector<i64> frontier;
        for (i64 s : seeds) {
            seed_set.insert(s);
            if (s >= 1 && s <= max_val && dist[s] == INF_DIST) {
                dist[s] = 0;
                frontier.push_back(s);
            }
        }

        auto try_add = [&](i64 v, int d, char op, i64 a, i64 b) {
            if (v < 1 || v > max_val) return;
            if (d < dist[v]) {
                dist[v] = d;
                rec[v] = Recipe{op, a, b};
                frontier.push_back(v);
            }
        };

        // 1 = seed0 / seed0 if not in seeds
        if (1 <= max_val && dist[1] == INF_DIST && seed0 >= 1) {
            try_add(1, 1, '/', seed0, seed0);
        }

        // Pairwise operations among seeds themselves (even if seeds > max_val)
        for (size_t i = 0; i < seeds.size(); ++i) {
            for (size_t j = 0; j < seeds.size(); ++j) {
                i64 a = seeds[i], b = seeds[j];
                for (char op : {'+', '-', '*', '/'}) {
                    i64 v = apply_op(op, a, b, limit);
                    if (v >= 1 && v <= max_val) {
                        try_add(v, 1, op, a, b);
                    }
                }
            }
        }

        // Bounded BFS up to depth 3 over small values
        for (int depth = 0; depth < 3; ++depth) {
            std::vector<i64> cur;
            cur.reserve(frontier.size());
            for (int v = 1; v <= max_val; ++v) {
                if (dist[v] <= depth) cur.push_back(v);
            }
            if (cur.size() > 260) {
                // Keep smallest and powers/multiples to stay fast
                cur.resize(260);
            }
            for (size_t i = 0; i < cur.size(); ++i) {
                i64 a = cur[i];
                int da = dist[a];
                if (da + 1 > 3) continue;
                for (size_t j = i; j < cur.size(); ++j) {
                    i64 b = cur[j];
                    int nd = std::max(da, dist[b]) + 1;
                    if (nd > 3) continue;
                    if (a + b <= max_val) try_add(a + b, nd, '+', a, b);
                    if (b > a) try_add(b - a, nd, '-', b, a);
                    if (a > b) try_add(a - b, nd, '-', a, b);
                    i128 prod = static_cast<i128>(a) * static_cast<i128>(b);
                    if (prod <= max_val) try_add(static_cast<i64>(prod), nd, '*', a, b);
                    if (a > 0 && b % a == 0) try_add(b / a, nd, '/', b, a);
                    if (b > 0 && a % b == 0) try_add(a / b, nd, '/', a, b);
                }
            }
        }

        // Also seed powers of 2 via doubling up to max_val
        if (1 <= max_val && dist[1] < INF_DIST) {
            i64 p = 1;
            while (p * 2 <= max_val) {
                if (dist[p * 2] > dist[p] + 1) {
                    dist[p * 2] = dist[p] + 1;
                    rec[p * 2] = Recipe{'+', p, p};
                }
                p *= 2;
            }
        }
    }
};

// Exact global live closure with 3-color cycle detection and __int128 verification.
std::pair<bool, std::vector<LiveNode>> live_closure(
    const std::unordered_set<i64>& seeds,
    const std::vector<i64>& targets,
    const std::unordered_map<i64, Recipe>& recs,
    i64 limit) {
    std::unordered_map<i64, int> state;  // 0=unvisited, 1=visiting, 2=done
    std::vector<LiveNode> order;
    order.reserve(recs.size());

    struct Frame {
        i64 v;
        bool closing;
    };
    std::vector<Frame> st;
    for (auto it = targets.rbegin(); it != targets.rend(); ++it) {
        st.push_back({*it, false});
    }

    while (!st.empty()) {
        auto [v, closing] = st.back();
        st.pop_back();
        if (v < 1 || v > limit) return {false, {}};
        if (seeds.count(v)) continue;
        int s = state[v];
        if (s == 2) continue;
        if (closing) {
            state[v] = 2;
            auto it = recs.find(v);
            if (it == recs.end()) return {false, {}};
            const Recipe& r = it->second;
            i64 chk = apply_op(r.op, r.a, r.b, limit);
            if (chk != v) return {false, {}};
            order.push_back(LiveNode{v, r.op, r.a, r.b});
            continue;
        }
        if (s == 1) {
            // Cycle detected!
            return {false, {}};
        }
        auto it = recs.find(v);
        if (it == recs.end()) return {false, {}};
        state[v] = 1;
        st.push_back({v, true});
        st.push_back({it->second.b, false});
        st.push_back({it->second.a, false});
    }
    return {true, order};
}

// Fast topological 1-op shortcut compression pass (100% independent, preserves acyclicity).
std::vector<LiveNode> compress_dag(const std::unordered_set<i64>& seeds,
                                   const std::vector<i64>& targets,
                                   std::unordered_map<i64, Recipe> recs,
                                   i64 limit) {
    auto [ok, live] = live_closure(seeds, targets, recs, limit);
    if (!ok) return {};

    for (int pass = 0; pass < 3; ++pass) {
        // Compute use counts of each live node
        std::unordered_map<i64, int> uses;
        for (i64 t : targets) uses[t] += 100;
        for (const auto& n : live) {
            uses[n.a] += 1;
            uses[n.b] += 1;
        }

        // Build prefix set of available values in topological order
        std::unordered_set<i64> avail = seeds;
        std::vector<i64> avail_list(seeds.begin(), seeds.end());
        bool changed = false;

        for (const auto& n : live) {
            // Only try to rewire nodes whose inputs are single-use (so rewiring can actually prune dead nodes!)
            bool a_priv = (!seeds.count(n.a) && uses[n.a] == 1);
            bool b_priv = (!seeds.count(n.b) && uses[n.b] == 1);
            if (a_priv || b_priv) {
                // Search for a 1-op recipe using ONLY already-available values with uses >= 2 (or seeds)
                bool found = false;
                for (i64 x : avail_list) {
                    if (!seeds.count(x) && uses[x] <= 1) continue;
                    // x + y = n.val
                    if (x < n.val) {
                        i64 y = n.val - x;
                        if (avail.count(y) && (seeds.count(y) || uses[y] >= 2)) {
                            recs[n.val] = Recipe{'+', x, y};
                            found = true;
                            break;
                        }
                    }
                    // x - y = n.val
                    if (x > n.val) {
                        i64 y = x - n.val;
                        if (avail.count(y) && (seeds.count(y) || uses[y] >= 2)) {
                            recs[n.val] = Recipe{'-', x, y};
                            found = true;
                            break;
                        }
                    }
                    // x * y = n.val
                    if (x > 1 && n.val % x == 0) {
                        i64 y = n.val / x;
                        if (avail.count(y) && (seeds.count(y) || uses[y] >= 2)) {
                            recs[n.val] = Recipe{'*', x, y};
                            found = true;
                            break;
                        }
                    }
                    // y / x = n.val
                    if (x > 1) {
                        i64 prod = safe_mul_check(n.val, x, limit);
                        if (prod > 0 && avail.count(prod) && (seeds.count(prod) || uses[prod] >= 2)) {
                            recs[n.val] = Recipe{'/', prod, x};
                            found = true;
                            break;
                        }
                    }
                }
                if (found) changed = true;
            }
            if (avail.insert(n.val).second) {
                avail_list.push_back(n.val);
            }
        }
        if (!changed) break;
        auto [ok2, live2] = live_closure(seeds, targets, recs, limit);
        if (!ok2 || live2.size() >= live.size()) break;
        live = std::move(live2);
    }
    return live;
}

u64 canonical_dag_hash(const std::vector<LiveNode>& nodes) {
    std::vector<LiveNode> sorted = nodes;
    std::sort(sorted.begin(), sorted.end(), [](const LiveNode& x, const LiveNode& y) {
        return x.val < y.val;
    });
    u64 h = 1469598103934665603ULL;
    auto mix = [&](u64 x) {
        h ^= x;
        h *= 1099511628211ULL;
    };
    for (const auto& n : sorted) {
        mix(static_cast<u64>(n.val));
        mix(static_cast<u64>(static_cast<unsigned char>(n.op)));
        mix(static_cast<u64>(n.a));
        mix(static_cast<u64>(n.b));
    }
    return h;
}

class DagBuilder {
public:
    i64 limit;
    std::vector<i64> seed_vec;
    std::unordered_set<i64> seeds;
    std::unordered_set<i64> known;
    std::vector<i64> known_list;
    std::vector<i64> known_sorted;
    bool sorted_dirty = true;
    std::unordered_map<i64, Recipe> recs;
    // Incremental 1-op reachability table: val -> (op, a, b) with a, b in known.
    // Gives O(1) exact 1-op lookup and O(|known|) exact 2-op lookup across all 4 ops!
    std::unordered_map<i64, Recipe> one_op_map;
    static constexpr size_t MAX_ONE_OP_KNOWN = 260;
    const SmallTable& small_tbl;
    std::mt19937_64& rng;
    double noise_scale = 0.0;
    i64 window_base = 1024;

    DagBuilder(i64 lim,
               const std::vector<i64>& s_vec,
               const SmallTable& st,
               std::mt19937_64& r,
               double noise = 0.0,
               i64 wbase = 1024)
        : limit(lim), seed_vec(s_vec), small_tbl(st), rng(r), noise_scale(noise), window_base(wbase) {
        one_op_map.reserve(32768);
        for (i64 s : s_vec) {
            seeds.insert(s);
            if (known.insert(s).second) {
                index_new_known(s);
                known_list.push_back(s);
                sorted_dirty = true;
            }
        }
    }

    void index_new_known(i64 v) {
        if (known_list.size() >= MAX_ONE_OP_KNOWN) return;
        auto reg = [&](i64 res, char op, i64 a, i64 b) {
            if (res >= 1 && res <= limit && !known.count(res)) {
                one_op_map.try_emplace(res, Recipe{op, a, b});
            }
        };
        // Self ops: v+v, v*v, v/v
        reg(apply_op('+', v, v, limit), '+', v, v);
        reg(apply_op('*', v, v, limit), '*', v, v);
        reg(1, '/', v, v);
        for (i64 u : known_list) {
            reg(apply_op('+', u, v, limit), '+', u, v);
            if (u > v) reg(u - v, '-', u, v);
            else if (v > u) reg(v - u, '-', v, u);
            reg(apply_op('*', u, v, limit), '*', u, v);
            if (v > 1 && u % v == 0) reg(u / v, '/', u, v);
            if (u > 1 && v % u == 0) reg(v / u, '/', v, u);
        }
    }

    const std::vector<i64>& get_sorted_known() {
        if (sorted_dirty) {
            known_sorted = known_list;
            std::sort(known_sorted.begin(), known_sorted.end());
            sorted_dirty = false;
        }
        return known_sorted;
    }

    i64 add_op(char op, i64 a, i64 b) {
        if (!known.count(a) || !known.count(b)) return -1;
        i64 v = apply_op(op, a, b, limit);
        if (v < 1) return -1;
        if (!known.count(v)) {
            known.insert(v);
            one_op_map.erase(v);
            index_new_known(v);
            known_list.push_back(v);
            sorted_dirty = true;
            recs[v] = Recipe{op, a, b};
        }
        return v;
    }

    bool ensure_one() {
        if (known.count(1)) return true;
        if (seed_vec.empty()) return false;
        return add_op('/', seed_vec[0], seed_vec[0]) == 1;
    }

    bool ensure_two() {
        if (known.count(2)) return true;
        if (!ensure_one()) return false;
        if (2 > limit) return false;
        return add_op('+', 1, 1) == 2;
    }

    bool materialize_small(i64 v, int depth = 0) {
        if (v < 1 || v > limit) return false;
        if (known.count(v)) return true;
        if (depth > 12) return false;
        if (v > small_tbl.max_val || small_tbl.dist[v] >= INF_DIST) return false;
        const Recipe& r = small_tbl.rec[v];
        if (r.op == '?') return false;
        if (!known.count(r.a) && !materialize_small(r.a, depth + 1)) return false;
        if (!known.count(r.b) && !materialize_small(r.b, depth + 1)) return false;
        return add_op(r.op, r.a, r.b) == v;
    }

    double est_cost(i64 v) const {
        if (v < 1) return 1e9;
        if (known.count(v)) return 0.0;
        if (one_op_map.count(v)) return 1.0;
        if (v <= small_tbl.max_val && small_tbl.dist[v] < INF_DIST) {
            return static_cast<double>(small_tbl.dist[v]);
        }
        int bl = bit_len(v);
        return 2.0 + static_cast<double>(bl) * 0.32;
    }

    // Try to synthesize `target` in exactly 1 op from `known`.
    bool try_one_op(i64 target) {
        if (known.count(target)) return true;
        auto it = one_op_map.find(target);
        if (it != one_op_map.end()) {
            const Recipe r = it->second;
            return add_op(r.op, r.a, r.b) == target;
        }
        if (known_list.size() < MAX_ONE_OP_KNOWN) return false;
        for (i64 a : known_list) {
            if (a < target && known.count(target - a)) return add_op('+', a, target - a) == target;
            if (a > target && known.count(a - target)) return add_op('-', a, a - target) == target;
            if (a > 1 && target % a == 0 && known.count(target / a)) return add_op('*', a, target / a) == target;
            if (a > 1) {
                i64 prod = safe_mul_check(target, a, limit);
                if (prod > 0 && known.count(prod)) return add_op('/', prod, a) == target;
            }
        }
        return false;
    }

    // Try to synthesize `target` in exactly 2 ops from `known` across all 4 operators!
    // Checks (a op1 b) op2 c = target using `one_op_map` in O(|known|) time.
    bool try_two_ops(i64 target) {
        if (try_one_op(target)) return true;
        auto check_mid = [&](i64 mid, char op2, i64 c, bool mid_first) -> bool {
            if (mid < 1 || mid > limit) return false;
            auto it = one_op_map.find(mid);
            if (it == one_op_map.end()) return false;
            const Recipe r = it->second;
            if (add_op(r.op, r.a, r.b) != mid) return false;
            return add_op(op2, mid_first ? mid : c, mid_first ? c : mid) == target;
        };

        for (i64 c : known_list) {
            // mid + c = target => mid = target - c
            if (c < target && check_mid(target - c, '+', c, true)) return true;
            // mid - c = target => mid = target + c
            if (static_cast<i128>(target) + static_cast<i128>(c) <= static_cast<i128>(limit)) {
                if (check_mid(target + c, '-', c, true)) return true;
            }
            // c - mid = target => mid = c - target
            if (c > target && check_mid(c - target, '-', c, false)) return true;
            // mid * c = target => mid = target / c
            if (c > 1 && target % c == 0 && check_mid(target / c, '*', c, true)) return true;
            // mid / c = target => mid = target * c
            if (c > 1) {
                i64 prod = safe_mul_check(target, c, limit);
                if (prod > 0 && check_mid(prod, '/', c, true)) return true;
            }
            // c / mid = target => mid = c / target
            if (c > target && c % target == 0 && check_mid(c / target, '/', c, false)) return true;
        }
        return false;
    }

    // Guaranteed overflow-safe binary fallback synthesis.
    bool synth_binary_fallback(i64 target) {
        if (target < 1 || target > limit) return false;
        if (known.count(target)) return true;
        if (target == 1) return ensure_one();
        if (target == 2) return ensure_two();
        if (!ensure_one()) return false;
        if (!ensure_two()) return false;

        // Build top-down binary recursion: every intermediate is <= target <= limit.
        std::vector<i64> chain;
        i64 cur = target;
        while (cur > 2 && !known.count(cur)) {
            chain.push_back(cur);
            if ((cur & 1LL) == 0) {
                cur >>= 1;
            } else {
                cur -= 1;
            }
        }
        for (auto it = chain.rbegin(); it != chain.rend(); ++it) {
            i64 v = *it;
            if (known.count(v)) continue;
            if ((v & 1LL) == 0) {
                i64 h = v >> 1;
                if (!known.count(h)) return false;
                if (add_op('+', h, h) != v) return false;
            } else {
                i64 p = v - 1;
                if (!known.count(p)) return false;
                if (add_op('+', p, 1) != v) return false;
            }
        }
        return known.count(target) > 0;
    }

    // Windowed signed base-B expansion (B = window_base, e.g. 512..16384).
    bool synth_windowed(i64 target, int depth = 0) {
        if (target <= 256) return synth_binary_fallback(target);
        i64 B = window_base;
        while (B >= target && B > 64) B >>= 1;
        if (B < 64 || B >= target || B > limit) B = (target > 65536 && limit >= 256) ? 256 : 64;
        if (B >= target || B > limit) return synth_binary_fallback(target);
        // Ensure B is built cheaply
        if (!known.count(B)) {
            if (!materialize_small(B) && !synth_binary_fallback(B)) {
                return synth_binary_fallback(target);
            }
        }
        std::vector<i64> rev_digits;
        i64 cur = target;
        while (cur > B) {
            i64 q = (cur + B / 2) / B;
            i64 prod = safe_mul_check(q, B, limit);
            if (prod < 1) {
                q = cur / B;
                prod = safe_mul_check(q, B, limit);
            }
            if (prod < 1 || q == 0) return synth_binary_fallback(target);
            rev_digits.push_back(cur - prod);
            cur = q;
        }
        rev_digits.push_back(cur);

        auto ensure_digit = [&](i64 d) -> bool {
            if (known.count(d)) return true;
            if (try_one_op(d)) return true;
            if (d <= small_tbl.max_val && small_tbl.dist[d] <= 2 && materialize_small(d)) return true;
            if (try_two_ops(d)) return true;
            if (depth < 14 && d < target) return synth_value(d, depth + 2);
            return materialize_small(d) || synth_binary_fallback(d);
        };

        // Verify and execute forward Horner
        i64 acc = rev_digits.back();
        if (!ensure_digit(acc)) return synth_binary_fallback(target);
        for (int i = static_cast<int>(rev_digits.size()) - 2; i >= 0; --i) {
            i64 prod = add_op('*', acc, B);
            if (prod < 1) return synth_binary_fallback(target);
            i64 rem = rev_digits[i];
            if (rem > 0) {
                if (!ensure_digit(rem)) return synth_binary_fallback(target);
                acc = add_op('+', prod, rem);
            } else if (rem < 0) {
                i64 ar = -rem;
                if (!ensure_digit(ar)) return synth_binary_fallback(target);
                acc = add_op('-', prod, ar);
            } else {
                acc = prod;
            }
            if (acc < 1) return synth_binary_fallback(target);
        }
        return acc == target ? true : synth_binary_fallback(target);
    }

    // Recursive multi-method synthesizer using `known`, binary-search `a*b ± r`, and `SmallTable`.
    bool synth_value(i64 target, int depth = 0) {
        if (target < 1 || target > limit) return false;
        if (known.count(target)) return true;
        if (try_one_op(target)) return true;
        if (depth <= 6 && try_two_ops(target)) return true;

        if (target <= small_tbl.max_val && small_tbl.dist[target] <= 2) {
            if (materialize_small(target)) return true;
        }
        if (depth >= 18) {
            return synth_windowed(target, depth);
        }

        // Evaluate best strictly-decreasing reduction from `known_list`.
        enum class Kind { NONE, SMALL, DIFF, MULT_REM, DIV_REM, PROD_PAIR_REM, FACTOR, PERTURBED_FACTOR };
        Kind best_kind = Kind::NONE;
        double best_score = est_cost(target) + 0.5;
        i64 best_a = 0, best_b = 0, best_q = 0, best_r = 0;
        bool best_add = true;
        bool best_add1 = true;

        if (target <= small_tbl.max_val && small_tbl.dist[target] < INF_DIST) {
            best_kind = Kind::SMALL;
            best_score = static_cast<double>(small_tbl.dist[target]);
        }

        std::uniform_real_distribution<double> udist(1.0 - noise_scale, 1.0 + noise_scale);
        auto jitter = [&]() { return noise_scale > 0.0 ? udist(rng) : 1.0; };

        const auto& ks = get_sorted_known();
        const size_t n = ks.size();

        auto est_cost_with_known = [&](i64 val) -> double {
            double c = est_cost(val);
            if (c <= 1.0) return c;
            auto it = std::lower_bound(ks.begin(), ks.end(), val);
            if (it != ks.end()) {
                c = std::min(c, 1.0 + est_cost(*it - val));
            }
            if (it != ks.begin()) {
                c = std::min(c, 1.0 + est_cost(val - *(it - 1)));
            }
            return c;
        };

        // 0b) Perturbed-Hub Factor Search: target = (a ± d1) * q ± r
        if (target >= 4096 && depth <= 3 && n >= 2) {
            i64 sq = static_cast<i64>(std::sqrt(static_cast<long double>(target)));
            auto it_sq = std::lower_bound(ks.begin(), ks.end(), sq);
            std::vector<i64> anchors;
            // Collect up to 8 known values closest to sqrt(target)
            size_t pos = static_cast<size_t>(it_sq - ks.begin());
            for (int off = -4; off <= 4; ++off) {
                if (static_cast<int>(pos) + off >= 0 && pos + off < n) {
                    i64 v = ks[pos + off];
                    if (v >= 16 && v < target) anchors.push_back(v);
                }
            }
            // Small perturbations from known (plus 1..24)
            std::vector<i64> deltas;
            deltas.reserve(64);
            for (i64 v : ks) {
                if (v >= 1 && v <= 4096) {
                    deltas.push_back(v);
                    if (deltas.size() >= 48) break;
                }
            }
            for (i64 d = 1; d <= 16; ++d) {
                if (!known.count(d) && d <= small_tbl.max_val && small_tbl.dist[d] <= 2) {
                    deltas.push_back(d);
                }
            }
            for (i64 a : anchors) {
                for (i64 d1 : deltas) {
                    double cd1 = est_cost(d1);
                    for (int sgn : {1, -1}) {
                        i64 u = (sgn == 1) ? (a + d1) : (a - d1);
                        if (u < 16 || u >= target || u > limit) continue;
                        i64 q = (target + u / 2) / u;
                        if (q < 2 || q >= target) continue;
                        i64 prod = safe_mul_check(u, q, limit);
                        if (prod < 1) {
                            q = target / u;
                            if (q < 2 || q >= target) continue;
                            prod = safe_mul_check(u, q, limit);
                            if (prod < 1) continue;
                        }
                        i64 r = abs_diff(target, prod);
                        if (r >= target) continue;
                        double cq = est_cost_with_known(q);
                        double cr = (r == 0) ? 0.0 : est_cost_with_known(r);
                        double sc = (1.0 + cd1 + 1.0 + cq + (r > 0 ? 1.0 + cr : 0.0)) * jitter();
                        if (sc < best_score) {
                            best_score = sc;
                            best_kind = Kind::PERTURBED_FACTOR;
                            best_a = a;
                            best_b = d1;
                            best_add1 = (sgn == 1);
                            best_q = q;
                            best_r = r;
                            best_add = (prod < target);
                        }
                    }
                }
            }
        }

        // 0) Exact smooth factor extraction (if target has a large factor >= 8)
        if (target >= 64) {
            i64 f = 1;
            i64 tmp = target;
            for (i64 p : {2LL, 3LL, 5LL, 7LL, 11LL, 13LL}) {
                while (tmp % p == 0 && f <= 4096) {
                    if (f * p > 4096) break;
                    f *= p;
                    tmp /= p;
                }
            }
            if (f >= 8 && tmp >= 2 && tmp < target) {
                double sc = (1.0 + est_cost(f) + est_cost(tmp)) * jitter();
                if (sc < best_score) {
                    best_score = sc;
                    best_kind = Kind::FACTOR;
                    best_a = f;
                    best_b = tmp;
                }
            }
        }

        // 1) Binary-search nearest product pair: target = a * b ± r with a, b in known!
        const size_t pstep = (n > 280) ? (n / 280) : 1;
        for (size_t i = 0; i < n; i += pstep) {
            i64 a = ks[i];
            if (a < 2 || a > target) continue;
            i64 want = target / a;
            if (want < a) break;  // symmetry: a <= b
            auto it = std::lower_bound(ks.begin() + i, ks.end(), want);
            for (int off : {-1, 0, 1}) {
                if (off == -1 && it == ks.begin() + i) continue;
                auto jt = (off == -1) ? (it - 1) : (off == 0 ? it : (it != ks.end() ? it + 1 : ks.end()));
                if (jt == ks.end()) continue;
                i64 b = *jt;
                if (b < 2) continue;
                i64 prod = safe_mul_check(a, b, limit);
                if (prod < 1) continue;
                i64 r = abs_diff(target, prod);
                if (r >= target) continue;
                double sc = ((r == 0 ? 1.0 : 2.0) + (r == 0 ? 0.0 : est_cost(r))) * jitter();
                if (sc < best_score) {
                    best_score = sc;
                    best_kind = Kind::PROD_PAIR_REM;
                    best_a = a;
                    best_b = b;
                    best_r = r;
                    best_add = (prod < target);
                }
            }
        }

        const size_t step = (n > 350) ? (n / 350) : 1;
        for (size_t i = 0; i < n; i += step) {
            i64 a = ks[i];

            // 2) Difference: target = a ± r
            i64 r_diff = abs_diff(target, a);
            if (r_diff > 0 && r_diff < target) {
                double sc = (1.0 + est_cost(r_diff)) * jitter();
                if (sc < best_score) {
                    best_score = sc;
                    best_kind = Kind::DIFF;
                    best_a = a;
                    best_r = r_diff;
                    best_add = (a < target);
                }
            }

            // 3) Multiplication + remainder: target = a * q ± r
            if (a >= 2 && a < target) {
                i64 q0 = target / a;
                for (i64 q : {q0, q0 + 1}) {
                    if (q < 2) continue;
                    i64 prod = safe_mul_check(a, q, limit);
                    if (prod < 1) continue;
                    i64 r = abs_diff(target, prod);
                    if (q >= target || r >= target) continue;
                    double sc = ((r == 0 ? 1.0 : 2.0) + est_cost(q) + (r == 0 ? 0.0 : est_cost(r))) * jitter();
                    if (sc < best_score) {
                        best_score = sc;
                        best_kind = Kind::MULT_REM;
                        best_a = a;
                        best_q = q;
                        best_r = r;
                        best_add = (prod < target);
                    }
                }
            }

            // 4) Division + remainder: target = (a ± r) / d
            if (a > target && target >= 2) {
                i64 d0 = a / target;
                for (i64 d : {d0, d0 + 1}) {
                    if (d < 2 || d >= target) continue;
                    i64 prod = safe_mul_check(target, d, limit);
                    if (prod < 1) continue;
                    i64 r = abs_diff(prod, a);
                    if (r >= target) continue;
                    double sc = ((r == 0 ? 1.0 : 2.0) + est_cost(d) + (r == 0 ? 0.0 : est_cost(r))) * jitter();
                    if (sc < best_score) {
                        best_score = sc;
                        best_kind = Kind::DIV_REM;
                        best_a = a;
                        best_q = d;
                        best_r = r;
                        best_add = (a < prod);
                    }
                }
            }
        }

        if (best_kind == Kind::SMALL) {
            if (materialize_small(target)) return true;
        } else if (best_kind == Kind::PERTURBED_FACTOR) {
            if (synth_value(best_b, depth + 1)) {
                i64 u = add_op(best_add1 ? '+' : '-', best_a, best_b);
                if (u > 0 && synth_value(best_q, depth + 1)) {
                    i64 prod = add_op('*', u, best_q);
                    if (prod == target) return true;
                    if (prod > 0 && best_r > 0 && synth_value(best_r, depth + 1)) {
                        if (add_op(best_add ? '+' : '-', prod, best_r) == target) return true;
                    }
                }
            }
        } else if (best_kind == Kind::PROD_PAIR_REM) {
            i64 prod = add_op('*', best_a, best_b);
            if (prod == target) return true;
            if (prod > 0 && best_r > 0 && synth_value(best_r, depth + 1)) {
                if (add_op(best_add ? '+' : '-', prod, best_r) == target) return true;
            }
        } else if (best_kind == Kind::FACTOR) {
            if (synth_value(best_a, depth + 1) && synth_value(best_b, depth + 1)) {
                if (add_op('*', best_a, best_b) == target) return true;
            }
        } else if (best_kind == Kind::DIFF) {
            if (synth_value(best_r, depth + 1)) {
                if (add_op(best_add ? '+' : '-', best_a, best_r) == target) return true;
            }
        } else if (best_kind == Kind::MULT_REM) {
            if (synth_value(best_q, depth + 1)) {
                i64 prod = add_op('*', best_a, best_q);
                if (prod == target) return true;
                if (prod > 0 && best_r > 0 && synth_value(best_r, depth + 1)) {
                    if (add_op(best_add ? '+' : '-', prod, best_r) == target) return true;
                }
            }
        } else if (best_kind == Kind::DIV_REM) {
            if (synth_value(best_q, depth + 1)) {
                i64 num = best_a;
                if (best_r > 0) {
                    if (synth_value(best_r, depth + 1)) {
                        num = add_op(best_add ? '+' : '-', best_a, best_r);
                    } else {
                        num = -1;
                    }
                }
                if (num > 0 && add_op('/', num, best_q) == target) return true;
            }
        }

        return synth_windowed(target, depth);
    }

    // Jointly synthesize a sorted set of positive integers using difference chaining + synth_value.
    void synth_sorted_pool(std::vector<i64> vals) {
        std::sort(vals.begin(), vals.end());
        vals.erase(std::unique(vals.begin(), vals.end()), vals.end());
        for (i64 v : vals) {
            if (v >= 1 && v <= limit && !known.count(v)) {
                synth_value(v);
            }
        }
    }
};

// ============================================================================
// STRATEGY A: Joint Shared-Base Digit-Sharing Scaffolds
// ============================================================================

struct BaseDecomp {
    std::vector<i64> digits;  // signed digits d_0, d_1, ..., d_k (least significant first)
    bool valid = false;
};

// Signed base-B Horner decomposition: t = (...((d_k * B + d_{k-1}) * B) ... ) + d_0
// Verifies every intermediate Horner accumulator stays in [1, limit].
BaseDecomp signed_base_decomp(i64 target, i64 B, i64 limit, int max_digits = 8) {
    BaseDecomp res;
    if (B < 2 || target < 1 || target > limit) return res;
    i64 cur = target;
    std::vector<i64> rev_digits;
    for (int step = 0; step < max_digits && cur > 0; ++step) {
        if (cur <= B) {
            rev_digits.push_back(cur);
            cur = 0;
            break;
        }
        i64 q = (cur + B / 2) / B;
        i64 prod = safe_mul_check(q, B, limit);
        if (prod < 1) {
            q = cur / B;
            prod = safe_mul_check(q, B, limit);
        }
        if (prod < 1 || q == 0) {
            return res;
        }
        i64 r = cur - prod;  // signed in [-B/2, B/2]
        rev_digits.push_back(r);
        cur = q;
    }
    if (cur != 0) return res;
    // Verify forward Horner reconstruction never overflows or goes <= 0
    i64 acc = rev_digits.back();
    if (acc < 1 || acc > limit) return res;
    for (int i = static_cast<int>(rev_digits.size()) - 2; i >= 0; --i) {
        i64 prod = safe_mul_check(acc, B, limit);
        if (prod < 1) return res;
        i128 nxt = static_cast<i128>(prod) + static_cast<i128>(rev_digits[i]);
        if (nxt < 1 || nxt > static_cast<i128>(limit)) return res;
        acc = static_cast<i64>(nxt);
    }
    if (acc != target) return res;
    res.digits = std::move(rev_digits);
    res.valid = true;
    return res;
}

std::vector<i64> generate_candidate_bases(const std::vector<i64>& seeds,
                                          const std::vector<i64>& targets,
                                          i64 limit,
                                          int variant,
                                          std::mt19937_64& rng) {
    std::vector<i64> cands;
    i64 max_t = *std::max_element(targets.begin(), targets.end());
    auto add_b = [&](i64 b) {
        if (b >= 4 && b < limit && b <= max_t) cands.push_back(b);
    };

    long double m = static_cast<long double>(std::max<i64>(max_t, 16));
    i64 rt2 = static_cast<i64>(std::sqrt(m));
    i64 rt3 = static_cast<i64>(std::cbrt(m));
    i64 rt4 = static_cast<i64>(std::pow(m, 0.25L));

    if (variant == 0 || variant == 6) {
        // Near sqrt(M): powers of 2, powers of 10, seed-multiples
        int b2 = std::max(3, bit_len(rt2) - 1);
        for (int k = std::max(3, b2 - 3); k <= std::min(30, b2 + 3); ++k) {
            add_b(1LL << k);
            for (i64 s : seeds) {
                i64 v = safe_mul_check(s, 1LL << std::max(1, k - bit_len(s)), limit);
                if (v > 0) add_b(v);
            }
        }
        i64 p10 = 100;
        while (p10 <= limit / 10 && p10 <= rt2 * 4) {
            add_b(p10);
            p10 *= 10;
        }
    } else if (variant == 1) {
        // Near cbrt(M)
        int b3 = std::max(3, bit_len(rt3) - 1);
        for (int k = std::max(3, b3 - 3); k <= std::min(22, b3 + 3); ++k) {
            add_b(1LL << k);
            add_b((1LL << k) * 3 / 2);
        }
        for (i64 s : seeds) {
            i64 p = s;
            for (int e = 1; e <= 6; ++e) {
                add_b(p);
                p = safe_mul_check(p, s, limit);
                if (p < 1) break;
            }
        }
    } else if (variant == 2) {
        // Near M^(1/4)
        int b4 = std::max(3, bit_len(rt4) - 1);
        for (int k = std::max(3, b4 - 2); k <= std::min(16, b4 + 3); ++k) {
            add_b(1LL << k);
            add_b((1LL << k) + (1LL << (k - 1)));
        }
    } else if (variant == 3) {
        // Seed-power and seed-product ladders
        for (i64 s : seeds) {
            if (s < 2) continue;
            i64 p = s;
            for (int e = 1; e <= 10; ++e) {
                add_b(p);
                p = safe_mul_check(p, s, limit);
                if (p < 1) break;
            }
        }
        for (size_t i = 0; i < seeds.size(); ++i) {
            for (size_t j = i; j < seeds.size(); ++j) {
                i64 prod = safe_mul_check(seeds[i], seeds[j], limit);
                if (prod > 0) {
                    add_b(prod);
                    i64 p2 = safe_mul_check(prod, prod, limit);
                    if (p2 > 0) add_b(p2);
                }
            }
        }
    } else if (variant == 4) {
        // Medium power-of-2 bases 2^6 .. 2^20
        for (int k = 6; k <= 20; ++k) add_b(1LL << k);
    } else {
        // Medium smooth bases in [100, 10^6]
        const std::vector<i64> smooth = {
            100, 128, 256, 500, 512, 1000, 1024, 2048, 4096, 5000,
            8192, 10000, 16384, 32768, 50000, 65536, 100000, 131072,
            262144, 524288, 1000000
        };
        for (i64 b : smooth) add_b(b);
    }

    // Always include a few fallback bases
    for (int k = 4; k <= 24; k += 4) add_b(1LL << k);
    std::sort(cands.begin(), cands.end());
    cands.erase(std::unique(cands.begin(), cands.end()), cands.end());
    if (cands.size() > 24) {
        std::shuffle(cands.begin(), cands.end(), rng);
        cands.resize(24);
    }
    return cands;
}

double score_shared_base(i64 B, const std::vector<i64>& targets, i64 limit, const SmallTable& st) {
    std::vector<i64> abs_digits;
    int horner_ops = 0;
    for (i64 t : targets) {
        if (t <= B) {
            abs_digits.push_back(t);
            continue;
        }
        BaseDecomp d = signed_base_decomp(t, B, limit, 8);
        if (!d.valid) return 1e18;
        horner_ops += static_cast<int>(d.digits.size()) - 1;
        for (size_t i = 0; i < d.digits.size(); ++i) {
            i64 dv = std::llabs(d.digits[i]);
            if (dv > 0) {
                abs_digits.push_back(dv);
                if (i + 1 < d.digits.size()) horner_ops += 1;
            }
        }
    }
    std::sort(abs_digits.begin(), abs_digits.end());
    abs_digits.erase(std::unique(abs_digits.begin(), abs_digits.end()), abs_digits.end());

    // Estimate shared digit pool cost via sorted gaps
    double digit_cost = 0.0;
    i64 prev = 0;
    for (i64 d : abs_digits) {
        i64 gap = (prev > 0) ? (d - prev) : d;
        double c_direct = (d <= st.max_val && st.dist[d] < INF_DIST) ? st.dist[d] : (bit_len(d) * 1.1);
        double c_gap = (prev > 0) ? (1.0 + ((gap <= st.max_val && st.dist[gap] < INF_DIST) ? st.dist[gap] : bit_len(gap) * 1.1)) : 1e9;
        digit_cost += std::min(c_direct, c_gap);
        prev = d;
    }
    double base_cost = (B <= st.max_val && st.dist[B] < INF_DIST) ? st.dist[B] : (bit_len(B) * 1.1);
    return base_cost + digit_cost + static_cast<double>(horner_ops);
}

void run_joint_base(DagBuilder& dag,
                    const std::vector<i64>& targets,
                    int variant,
                    std::mt19937_64& rng) {
    // Split into 2 scale buckets for variant 6
    if (variant == 6 && targets.size() >= 6) {
        std::vector<i64> sorted_t = targets;
        std::sort(sorted_t.begin(), sorted_t.end());
        size_t mid = sorted_t.size() / 2;
        std::vector<i64> small_bucket(sorted_t.begin(), sorted_t.begin() + mid);
        std::vector<i64> large_bucket(sorted_t.begin() + mid, sorted_t.end());
        run_joint_base(dag, small_bucket, 4, rng);
        run_joint_base(dag, large_bucket, 0, rng);
        return;
    }

    auto cands = generate_candidate_bases(dag.seed_vec, targets, dag.limit, variant, rng);
    if (cands.empty()) {
        for (i64 t : targets) dag.synth_value(t);
        return;
    }

    std::vector<std::pair<double, i64>> scored;
    for (i64 B : cands) {
        double sc = score_shared_base(B, targets, dag.limit, dag.small_tbl);
        if (sc < 1e17) scored.push_back({sc, B});
    }
    if (scored.empty()) {
        for (i64 t : targets) dag.synth_value(t);
        return;
    }
    std::sort(scored.begin(), scored.end());
    size_t pick_idx = 0;
    if (scored.size() > 1 && (variant >= 4)) {
        std::uniform_int_distribution<size_t> ud(0, std::min<size_t>(2, scored.size() - 1));
        pick_idx = ud(rng);
    }
    i64 B = scored[pick_idx].second;

    // 1. Build shared base B once
    dag.synth_value(B);

    // 2. Decompose all targets in base B and collect shared digits
    std::vector<std::pair<i64, BaseDecomp>> decomps;
    std::vector<i64> digit_pool;
    for (i64 t : targets) {
        if (dag.known.count(t)) continue;
        if (t <= B) {
            digit_pool.push_back(t);
            continue;
        }
        BaseDecomp d = signed_base_decomp(t, B, dag.limit, 8);
        if (d.valid) {
            for (i64 dv : d.digits) {
                i64 av = std::llabs(dv);
                if (av > 0) digit_pool.push_back(av);
            }
            decomps.push_back({t, std::move(d)});
        } else {
            digit_pool.push_back(t);
        }
    }

    // 3. If digits themselves are large (> 65536), recursively apply a secondary shared base B2
    i64 max_digit = 0;
    for (i64 d : digit_pool) max_digit = std::max(max_digit, d);
    if (max_digit > 65536 && digit_pool.size() >= 4) {
        i64 B2 = 1LL << std::max(4, (bit_len(max_digit) / 2));
        if (B2 >= 16 && B2 < max_digit) {
            dag.synth_value(B2);
            std::vector<i64> sub_digits;
            std::vector<std::pair<i64, BaseDecomp>> sub_decomps;
            for (i64 dv : digit_pool) {
                if (dag.known.count(dv)) continue;
                if (dv <= B2) {
                    sub_digits.push_back(dv);
                } else {
                    BaseDecomp sd = signed_base_decomp(dv, B2, dag.limit, 6);
                    if (sd.valid) {
                        for (i64 sdv : sd.digits) {
                            if (std::llabs(sdv) > 0) sub_digits.push_back(std::llabs(sdv));
                        }
                        sub_decomps.push_back({dv, std::move(sd)});
                    } else {
                        sub_digits.push_back(dv);
                    }
                }
            }
            dag.synth_sorted_pool(sub_digits);
            for (const auto& [dv, sd] : sub_decomps) {
                if (dag.known.count(dv)) continue;
                i64 acc = sd.digits.back();
                if (!dag.known.count(acc)) dag.synth_value(acc);
                for (int i = static_cast<int>(sd.digits.size()) - 2; i >= 0; --i) {
                    acc = dag.add_op('*', acc, B2);
                    if (acc < 1) break;
                    i64 rem = sd.digits[i];
                    if (rem > 0) acc = dag.add_op('+', acc, rem);
                    else if (rem < 0) acc = dag.add_op('-', acc, -rem);
                    if (acc < 1) break;
                }
                if (!dag.known.count(dv)) dag.synth_value(dv);
            }
        }
    }

    // Build all remaining digits jointly (sorted difference-friendly)
    dag.synth_sorted_pool(digit_pool);

    // 4. Derive every target via Horner evaluation from shared B + shared digits
    for (const auto& [t, d] : decomps) {
        if (dag.known.count(t)) continue;
        // Opportunistic check: maybe t is now 1-2 ops from known!
        if (dag.try_two_ops(t)) continue;
        i64 acc = d.digits.back();
        if (!dag.known.count(acc)) dag.synth_value(acc);
        for (int i = static_cast<int>(d.digits.size()) - 2; i >= 0; --i) {
            acc = dag.add_op('*', acc, B);
            if (acc < 1) break;
            i64 rem = d.digits[i];
            if (rem > 0) {
                if (!dag.known.count(rem)) dag.synth_value(rem);
                acc = dag.add_op('+', acc, rem);
            } else if (rem < 0) {
                if (!dag.known.count(-rem)) dag.synth_value(-rem);
                acc = dag.add_op('-', acc, -rem);
            }
            if (acc < 1) break;
        }
        if (!dag.known.count(t)) dag.synth_value(t);
    }

    // Safety sweep for any uncovered targets
    for (i64 t : targets) {
        if (!dag.known.count(t)) dag.synth_value(t);
    }
}

// ============================================================================
// STRATEGY B: Target-Relational MST / Chaining
// ============================================================================

enum class RelType { DIRECT, DIFF, MULT, DIV, MIDPOINT, GCD_HUB };

struct RelEdge {
    int from_idx;  // index in targets, or -1 for from seeds
    int to_idx;
    RelType type;
    double cost;
    i64 param1;  // k for MULT, d for DIV, hub for MIDPOINT/GCD
    i64 param2;  // r for MULT/DIV/DIFF, half_gap for MIDPOINT
    bool add_rem;
};

RelEdge best_relation(i64 u, i64 v, int ui, int vi, i64 limit, const DagBuilder& dag,
                      double w_diff, double w_mult, double w_div, double w_mid, double w_gcd) {
    RelEdge best{ui, vi, RelType::DIRECT, 1e18, 0, 0, true};

    // 1. Difference: v = u ± |v - u|
    i64 diff = abs_diff(v, u);
    if (diff > 0) {
        double c = (1.0 + dag.est_cost(diff)) * w_diff;
        if (c < best.cost) {
            best = {ui, vi, RelType::DIFF, c, 0, diff, v > u};
        }
    }

    // 2. Exact / near multiple: v = k * u ± r (for v > u)
    if (v > u && u >= 2) {
        i64 k0 = v / u;
        for (i64 k : {k0, k0 + 1}) {
            if (k < 2) continue;
            i64 prod = safe_mul_check(k, u, limit);
            if (prod < 1) continue;
            i64 r = abs_diff(v, prod);
            double c = ((r == 0 ? 1.0 : 2.0) + dag.est_cost(k) + (r == 0 ? 0.0 : dag.est_cost(r))) * w_mult;
            if (c < best.cost) {
                best = {ui, vi, RelType::MULT, c, k, r, prod < v};
            }
        }
    }

    // 3. Exact / near quotient: v = (u ± r) / d (for u > v)
    if (u > v && v >= 2) {
        i64 d0 = u / v;
        for (i64 d : {d0, d0 + 1}) {
            if (d < 2) continue;
            i64 prod = safe_mul_check(v, d, limit);
            if (prod < 1) continue;
            i64 r = abs_diff(prod, u);
            double c = ((r == 0 ? 1.0 : 2.0) + dag.est_cost(d) + (r == 0 ? 0.0 : dag.est_cost(r))) * w_div;
            if (c < best.cost) {
                best = {ui, vi, RelType::DIV, c, d, r, u < prod};
            }
        }
    }

    // 4. Shared midpoint: (u + v) / 2
    if (((u ^ v) & 1LL) == 0 && u != v) {
        i128 sum = static_cast<i128>(u) + static_cast<i128>(v);
        if (sum <= static_cast<i128>(limit)) {
            i64 mid = static_cast<i64>(sum / 2);
            i64 gap = abs_diff(u, v) / 2;
            if (mid >= 1 && gap >= 1) {
                // If u is already built, v = 2*mid - u or mid ± gap
                double c = (2.0 + dag.est_cost(gap) + 0.5 * dag.est_cost(mid)) * w_mid;
                if (c < best.cost) {
                    best = {ui, vi, RelType::MIDPOINT, c, mid, gap, v > mid};
                }
            }
        }
    }

    // 5. Common factor / GCD hub: g = gcd(u, v)
    i64 g = std::gcd(u, v);
    if (g >= 8 && g < u && g < v) {
        i64 qu = u / g;
        i64 qv = v / g;
        // Since u is built, g = u / qu, then v = g * qv!
        double c = (2.0 + dag.est_cost(qu) + dag.est_cost(qv)) * w_gcd;
        if (c < best.cost) {
            best = {ui, vi, RelType::GCD_HUB, c, qu, qv, true};
        }
    }

    return best;
}

void execute_rel_edge(DagBuilder& dag, const RelEdge& e, i64 u, i64 v) {
    if (dag.known.count(v)) return;
    if (dag.try_two_ops(v)) return;

    if (e.type == RelType::DIFF) {
        if (dag.synth_value(e.param2)) {
            dag.add_op(e.add_rem ? '+' : '-', u, e.param2);
        }
    } else if (e.type == RelType::MULT) {
        if (dag.synth_value(e.param1)) {
            i64 prod = dag.add_op('*', u, e.param1);
            if (prod > 0 && e.param2 > 0 && dag.synth_value(e.param2)) {
                dag.add_op(e.add_rem ? '+' : '-', prod, e.param2);
            }
        }
    } else if (e.type == RelType::DIV) {
        if (dag.synth_value(e.param1)) {
            i64 num = u;
            if (e.param2 > 0 && dag.synth_value(e.param2)) {
                num = dag.add_op(e.add_rem ? '+' : '-', u, e.param2);
            }
            if (num > 0) dag.add_op('/', num, e.param1);
        }
    } else if (e.type == RelType::MIDPOINT) {
        if (dag.synth_value(e.param1) && dag.synth_value(e.param2)) {
            dag.add_op(e.add_rem ? '+' : '-', e.param1, e.param2);
        }
    } else if (e.type == RelType::GCD_HUB) {
        // g = u / param1, v = g * param2
        if (dag.synth_value(e.param1)) {
            i64 g = dag.add_op('/', u, e.param1);
            if (g > 0 && dag.synth_value(e.param2)) {
                dag.add_op('*', g, e.param2);
            }
        }
    }

    if (!dag.known.count(v)) {
        dag.synth_value(v);
    }
}

void run_relational_mst(DagBuilder& dag,
                        const std::vector<i64>& targets,
                        int variant,
                        std::mt19937_64& rng) {
    const int n = static_cast<int>(targets.size());
    if (n == 0) return;

    double w_diff = 1.0, w_mult = 1.0, w_div = 1.0, w_mid = 1.15, w_gcd = 1.0;
    if (variant == 1) { w_mult = 0.80; w_diff = 0.90; }
    else if (variant == 2) { w_div = 0.80; w_diff = 0.90; }
    else if (variant == 3) { w_gcd = 0.75; w_mid = 0.80; }

    std::vector<bool> built(n, false);
    int built_count = 0;

    // Mark any targets already in seeds
    for (int i = 0; i < n; ++i) {
        if (dag.known.count(targets[i])) {
            built[i] = true;
            ++built_count;
        }
    }

    // For variant 3, proactively synthesize strong GCD pairs first!
    if (variant == 3 && built_count < n) {
        struct GcdPair { double gain; int i; int j; i64 g; };
        std::vector<GcdPair> gpairs;
        for (int i = 0; i < n; ++i) {
            if (built[i]) continue;
            for (int j = i + 1; j < n; ++j) {
                if (built[j]) continue;
                i64 g = std::gcd(targets[i], targets[j]);
                if (g >= 64) {
                    double solo = dag.est_cost(targets[i]) + dag.est_cost(targets[j]);
                    double shared = dag.est_cost(g) + dag.est_cost(targets[i] / g) + dag.est_cost(targets[j] / g) + 2.0;
                    if (shared + 1.0 < solo) {
                        gpairs.push_back({solo - shared, i, j, g});
                    }
                }
            }
        }
        std::sort(gpairs.begin(), gpairs.end(), [](const auto& x, const auto& y) { return x.gain > y.gain; });
        int done_pairs = 0;
        for (const auto& gp : gpairs) {
            if (built[gp.i] || built[gp.j]) continue;
            dag.synth_value(gp.g);
            i64 qi = targets[gp.i] / gp.g;
            i64 qj = targets[gp.j] / gp.g;
            if (qi == 1 || dag.synth_value(qi)) {
                if (qi > 1) dag.add_op('*', gp.g, qi);
            }
            if (qj == 1 || dag.synth_value(qj)) {
                if (qj > 1) dag.add_op('*', gp.g, qj);
            }
            if (!dag.known.count(targets[gp.i])) dag.synth_value(targets[gp.i]);
            if (!dag.known.count(targets[gp.j])) dag.synth_value(targets[gp.j]);
            built[gp.i] = true;
            built[gp.j] = true;
            built_count += 2;
            if (++done_pairs >= 4) break;
        }
    }

    // Choose anchor target if none built yet
    if (built_count == 0) {
        int anchor = 0;
        if (variant == 1) {
            anchor = static_cast<int>(std::min_element(targets.begin(), targets.end()) - targets.begin());
        } else if (variant == 2) {
            anchor = static_cast<int>(std::max_element(targets.begin(), targets.end()) - targets.begin());
        } else if (variant >= 4) {
            std::vector<std::pair<double, int>> cands;
            for (int i = 0; i < n; ++i) cands.push_back({dag.est_cost(targets[i]), i});
            std::sort(cands.begin(), cands.end());
            size_t k = std::min<size_t>(std::max<size_t>(3, n / 4), cands.size());
            std::uniform_int_distribution<size_t> ud(0, k - 1);
            anchor = cands[ud(rng)].second;
        } else {
            double best_c = 1e18;
            for (int i = 0; i < n; ++i) {
                double c = dag.est_cost(targets[i]);
                if (c < best_c) { best_c = c; anchor = i; }
            }
        }
        dag.synth_value(targets[anchor]);
        built[anchor] = true;
        ++built_count;
    }

    std::uniform_real_distribution<double> edge_noise(0.88, 1.12);

    // Prim-style MST expansion
    while (built_count < n) {
        RelEdge best_edge{-1, -1, RelType::DIRECT, 1e18, 0, 0, true};
        double best_noisy = 1e18;

        for (int v = 0; v < n; ++v) {
            if (built[v]) continue;
            // Direct cost from current known set
            double direct_c = dag.est_cost(targets[v]);
            double noisy_d = direct_c * (variant >= 4 ? edge_noise(rng) : 1.0);
            if (noisy_d < best_noisy) {
                best_noisy = noisy_d;
                best_edge = {-1, v, RelType::DIRECT, direct_c, 0, 0, true};
            }
            // Relational edges from already-built targets
            for (int u = 0; u < n; ++u) {
                if (!built[u]) continue;
                RelEdge e = best_relation(targets[u], targets[v], u, v, dag.limit, dag,
                                          w_diff, w_mult, w_div, w_mid, w_gcd);
                double noisy_e = e.cost * (variant >= 4 ? edge_noise(rng) : 1.0);
                if (noisy_e < best_noisy) {
                    best_noisy = noisy_e;
                    best_edge = e;
                }
            }
        }

        int v = best_edge.to_idx;
        if (v < 0) break;
        if (best_edge.from_idx >= 0) {
            execute_rel_edge(dag, best_edge, targets[best_edge.from_idx], targets[v]);
        } else {
            dag.synth_value(targets[v]);
        }
        built[v] = true;
        ++built_count;
    }
}

// ============================================================================
// STRATEGY C: Multi-Target Hub Extraction
// ============================================================================

i64 smooth_hub_near(i64 val, i64 spread, i64 limit, bool pow10_mode) {
    if (val < 4 || spread < 4) return std::clamp<i64>(val, 1, limit);
    i64 step = 1;
    if (pow10_mode) {
        while (step * 10 <= spread && step <= limit / 10) step *= 10;
    } else {
        int b = std::max(1, bit_len(spread) - 1);
        step = 1LL << std::min(b, 55);
    }
    if (step <= 1) return std::clamp<i64>(val, 1, limit);
    i64 q = (val + step / 2) / step;
    if (q < 1) q = 1;
    i64 h = safe_mul_check(q, step, limit);
    if (h < 1) h = safe_mul_check(val / step, step, limit);
    return (h >= 1 && h <= limit) ? h : std::clamp<i64>(val, 1, limit);
}

void run_multi_hub(DagBuilder& dag,
                   const std::vector<i64>& targets,
                   int variant,
                   std::mt19937_64& rng) {
    std::vector<i64> sorted_t = targets;
    std::sort(sorted_t.begin(), sorted_t.end());
    sorted_t.erase(std::unique(sorted_t.begin(), sorted_t.end()), sorted_t.end());
    const int n = static_cast<int>(sorted_t.size());
    if (n == 0) return;

    if (variant == 8 || variant == 9) {
        // Sqrt-Factor Hub Grid: build a compact ladder of hubs near sqrt(targets) + shared small deltas,
        // then search u = H_i ± d1 to make q = round(t/u) near a hub H_j AND remainder r tiny!
        i64 min_t = sorted_t.front();
        i64 max_t = sorted_t.back();
        i64 sq_min = static_cast<i64>(std::sqrt(static_cast<long double>(std::max<i64>(min_t, 16))));
        i64 sq_max = static_cast<i64>(std::sqrt(static_cast<long double>(std::max<i64>(max_t, 16))));
        int n_hubs = (variant == 8) ? 12 : 18;
        i64 span = std::max<i64>(32, sq_max - sq_min);
        i64 step = std::max<i64>(16, span / std::max(4, n_hubs - 2));
        step = smooth_hub_near(step, step / 2 + 1, dag.limit, variant == 9);
        i64 h_start = smooth_hub_near(std::max<i64>(16, sq_min), step, dag.limit, variant == 9);

        std::vector<i64> hub_grid;
        if (h_start >= 16 && h_start <= dag.limit) {
            dag.synth_value(h_start);
            hub_grid.push_back(h_start);
            if (step >= 4 && step <= dag.limit) {
                dag.synth_value(step);
                i64 cur = h_start;
                for (int k = 0; k < n_hubs; ++k) {
                    if (cur + step <= dag.limit) {
                        cur = dag.add_op('+', cur, step);
                        if (cur > 0) hub_grid.push_back(cur);
                    }
                }
                if (h_start > step) {
                    i64 dn = dag.add_op('-', h_start, step);
                    if (dn > 0) hub_grid.push_back(dn);
                }
            }
        }
        std::sort(hub_grid.begin(), hub_grid.end());
        hub_grid.erase(std::unique(hub_grid.begin(), hub_grid.end()), hub_grid.end());

        // Build a tiny shared small-delta pool (powers of 2 and cheap small values)
        std::vector<i64> small_deltas = {0};
        for (i64 d = 1; d <= 128; ++d) {
            if (d <= dag.small_tbl.max_val && dag.small_tbl.dist[d] <= 2) {
                small_deltas.push_back(d);
            }
        }
        for (i64 p = 1; p <= 256 && p <= dag.limit; p <<= 1) {
            small_deltas.push_back(p);
            if (p + 1 <= 256) small_deltas.push_back(p + 1);
            if (p > 2 && p - 1 <= 256) small_deltas.push_back(p - 1);
        }
        std::sort(small_deltas.begin(), small_deltas.end());
        small_deltas.erase(std::unique(small_deltas.begin(), small_deltas.end()), small_deltas.end());

        for (i64 t : sorted_t) {
            if (dag.known.count(t)) continue;
            if (dag.try_two_ops(t)) continue;

            // Search over all (H_i, d1, sgn) for minimal cost t = (H_i ± d1) * q ± r
            double best_sc = 1e18;
            i64 best_H = 0, best_d1 = 0, best_q = 0, best_r = 0;
            bool best_s1 = true, best_sr = true;

            const auto& ks = dag.get_sorted_known();
            auto near_cost = [&](i64 val) -> double {
                double c = dag.est_cost(val);
                if (c <= 1.0) return c;
                auto it = std::lower_bound(ks.begin(), ks.end(), val);
                if (it != ks.end()) c = std::min(c, 1.0 + dag.est_cost(*it - val));
                if (it != ks.begin()) c = std::min(c, 1.0 + dag.est_cost(val - *(it - 1)));
                return c;
            };

            for (i64 H : hub_grid) {
                if (H < 16 || H >= t) continue;
                for (i64 d1 : small_deltas) {
                    double cd1 = (d1 == 0) ? 0.0 : (1.0 + dag.est_cost(d1));
                    for (int sgn : {1, -1}) {
                        if (d1 == 0 && sgn == -1) continue;
                        i64 u = (sgn == 1) ? (H + d1) : (H - d1);
                        if (u < 16 || u >= t || u > dag.limit) continue;
                        i64 q = (t + u / 2) / u;
                        if (q < 2 || q >= t) continue;
                        i64 prod = safe_mul_check(u, q, dag.limit);
                        if (prod < 1) {
                            q = t / u;
                            if (q < 2 || q >= t) continue;
                            prod = safe_mul_check(u, q, dag.limit);
                            if (prod < 1) continue;
                        }
                        i64 r = abs_diff(t, prod);
                        if (r >= t) continue;
                        double sc = cd1 + 1.0 + near_cost(q) + (r > 0 ? 1.0 + near_cost(r) : 0.0);
                        if (sc < best_sc) {
                            best_sc = sc;
                            best_H = H;
                            best_d1 = d1;
                            best_s1 = (sgn == 1);
                            best_q = q;
                            best_r = r;
                            best_sr = (prod < t);
                        }
                    }
                }
            }

            if (best_H > 0 && best_sc < dag.est_cost(t) + 2.0) {
                i64 u = best_H;
                if (best_d1 > 0 && dag.synth_value(best_d1)) {
                    u = dag.add_op(best_s1 ? '+' : '-', best_H, best_d1);
                }
                if (u > 0 && dag.synth_value(best_q)) {
                    i64 prod = dag.add_op('*', u, best_q);
                    if (prod > 0 && prod != t && best_r > 0 && dag.synth_value(best_r)) {
                        dag.add_op(best_sr ? '+' : '-', prod, best_r);
                    }
                }
            }
            if (!dag.known.count(t)) dag.synth_value(t);
        }
        return;
    }

    if (variant == 2) {
        // Multiplicative ratio hubs: find H such that multiple targets satisfy t_i ≈ p_i * H (1 <= p_i <= 12)
        std::vector<bool> used(n, false);
        std::vector<i64> hubs;
        std::vector<std::vector<std::tuple<i64, i64, i64>>> groups;  // (target, p, rem)

        for (int i = 0; i < n; ++i) {
            if (used[i] || sorted_t[i] < 16) continue;
            // Try base H = sorted_t[i] / p0 for p0 in 1..4
            int best_cnt = 1;
            i64 best_H = sorted_t[i];
            std::vector<std::tuple<int, i64, i64>> best_members;

            for (int p0 = 1; p0 <= 4; ++p0) {
                i64 H = sorted_t[i] / p0;
                if (H < 8) continue;
                std::vector<std::tuple<int, i64, i64>> members;
                for (int j = 0; j < n; ++j) {
                    if (used[j]) continue;
                    i64 p = (sorted_t[j] + H / 2) / H;
                    if (p < 1 || p > 12) continue;
                    i64 prod = safe_mul_check(p, H, dag.limit);
                    if (prod < 1) continue;
                    i64 r = abs_diff(sorted_t[j], prod);
                    if (r <= H / 8) {
                        members.push_back({j, p, r});
                    }
                }
                if (static_cast<int>(members.size()) > best_cnt) {
                    best_cnt = static_cast<int>(members.size());
                    best_H = H;
                    best_members = std::move(members);
                }
            }
            if (best_cnt >= 2) {
                hubs.push_back(best_H);
                std::vector<std::tuple<i64, i64, i64>> grp;
                for (auto [j, p, r] : best_members) {
                    used[j] = true;
                    grp.push_back({sorted_t[j], p, r});
                }
                groups.push_back(std::move(grp));
            }
        }

        // Synthesize all hubs jointly via Relational MST
        if (!hubs.empty()) {
            run_relational_mst(dag, hubs, 0, rng);
        }
        // Derive each group from its hub
        for (size_t gi = 0; gi < hubs.size(); ++gi) {
            i64 H = hubs[gi];
            std::vector<i64> rems;
            for (auto [t, p, r] : groups[gi]) {
                if (p > 1) dag.synth_value(p);
                if (r > 0) rems.push_back(r);
            }
            dag.synth_sorted_pool(rems);
            for (auto [t, p, r] : groups[gi]) {
                if (dag.known.count(t)) continue;
                i64 prod = (p == 1) ? H : dag.add_op('*', H, p);
                if (prod == t) continue;
                if (prod > 0 && r > 0) {
                    dag.add_op(prod < t ? '+' : '-', prod, r);
                }
                if (!dag.known.count(t)) dag.synth_value(t);
            }
        }
        // Remaining ungrouped targets via MST
        std::vector<i64> rem_targets;
        for (int i = 0; i < n; ++i) {
            if (!used[i] && !dag.known.count(sorted_t[i])) rem_targets.push_back(sorted_t[i]);
        }
        if (!rem_targets.empty()) run_relational_mst(dag, rem_targets, 0, rng);
        return;
    }

    if (variant == 3) {
        // Exact GCD / common-factor hub extraction
        std::vector<bool> used(n, false);
        std::vector<i64> hubs;
        std::vector<std::vector<i64>> groups;

        for (int i = 0; i < n; ++i) {
            if (used[i]) continue;
            i64 best_g = 1;
            std::vector<int> best_grp;
            for (int j = i + 1; j < n; ++j) {
                if (used[j]) continue;
                i64 g = std::gcd(sorted_t[i], sorted_t[j]);
                if (g > best_g && g >= 32) {
                    best_g = g;
                    best_grp = {i, j};
                }
            }
            if (best_g >= 32) {
                // Pull in any other target divisible by best_g
                for (int k = 0; k < n; ++k) {
                    if (!used[k] && k != best_grp[0] && k != best_grp[1] && sorted_t[k] % best_g == 0) {
                        best_grp.push_back(k);
                    }
                }
                hubs.push_back(best_g);
                std::vector<i64> members;
                for (int idx : best_grp) {
                    used[idx] = true;
                    members.push_back(sorted_t[idx]);
                }
                groups.push_back(std::move(members));
            }
        }
        if (!hubs.empty()) run_relational_mst(dag, hubs, 0, rng);
        for (size_t gi = 0; gi < hubs.size(); ++gi) {
            i64 H = hubs[gi];
            std::vector<i64> qs;
            for (i64 t : groups[gi]) {
                if (t / H > 1) qs.push_back(t / H);
            }
            dag.synth_sorted_pool(qs);
            for (i64 t : groups[gi]) {
                if (dag.known.count(t)) continue;
                i64 q = t / H;
                if (q == 1) continue;
                if (dag.known.count(q)) dag.add_op('*', H, q);
                if (!dag.known.count(t)) dag.synth_value(t);
            }
        }
        std::vector<i64> rem_targets;
        for (int i = 0; i < n; ++i) {
            if (!used[i] && !dag.known.count(sorted_t[i])) rem_targets.push_back(sorted_t[i]);
        }
        if (!rem_targets.empty()) run_relational_mst(dag, rem_targets, 1, rng);
        return;
    }

    // Proximity / Prefix Clustering (variants 0, 1, 4, 5)
    // Cluster sorted targets where gap <= frac * target
    double frac = 0.08;
    if (variant == 1) frac = 0.20;
    else if (variant == 4) frac = 0.03;
    else if (variant >= 5) {
        std::uniform_real_distribution<double> fd(0.02, 0.25);
        frac = fd(rng);
    }

    std::vector<std::vector<i64>> clusters;
    for (i64 t : sorted_t) {
        if (clusters.empty()) {
            clusters.push_back({t});
        } else {
            i64 prev = clusters.back().back();
            double gap_ratio = static_cast<double>(t - prev) / static_cast<double>(std::max<i64>(t, 1));
            if (gap_ratio <= frac && clusters.back().size() < 8) {
                clusters.back().push_back(t);
            } else {
                clusters.push_back({t});
            }
        }
    }

    std::vector<i64> hubs;
    std::vector<std::pair<i64, std::vector<i64>>> hub_clusters;
    std::vector<i64> singletons;

    for (auto& c : clusters) {
        if (c.size() == 1) {
            singletons.push_back(c[0]);
            continue;
        }
        i64 lo = c.front(), hi = c.back();
        i64 spread = hi - lo;
        i64 mid = lo + spread / 2;
        i64 H = mid;
        if (variant == 0) {
            H = smooth_hub_near(mid, spread, dag.limit, false);
        } else if (variant == 1) {
            H = smooth_hub_near(mid, spread, dag.limit, true);
        } else if (variant == 4) {
            H = c[c.size() / 2];  // exact median member
        } else {
            H = smooth_hub_near(mid, spread / 2 + 1, dag.limit, (variant % 2) == 1);
        }
        hubs.push_back(H);
        hub_clusters.push_back({H, std::move(c)});
    }

    // Build all hubs jointly (hierarchically via MST or Joint Base)
    std::vector<i64> all_roots = hubs;
    all_roots.insert(all_roots.end(), singletons.begin(), singletons.end());
    if (!all_roots.empty()) {
        if (variant == 1) {
            run_joint_base(dag, all_roots, 0, rng);
        } else {
            run_relational_mst(dag, all_roots, variant % 3, rng);
        }
    }

    // Fan out from each hub H to its cluster members, chaining residues!
    for (const auto& [H, members] : hub_clusters) {
        if (!dag.known.count(H)) dag.synth_value(H);
        std::vector<i64> residues;
        for (i64 t : members) {
            if (!dag.known.count(t)) {
                i64 r = abs_diff(t, H);
                if (r > 0) residues.push_back(r);
            }
        }
        dag.synth_sorted_pool(residues);
        for (i64 t : members) {
            if (dag.known.count(t)) continue;
            i64 r = abs_diff(t, H);
            if (r > 0 && dag.known.count(r)) {
                dag.add_op(H < t ? '+' : '-', H, r);
            }
            if (!dag.known.count(t)) dag.synth_value(t);
        }
    }
}

void emit_json_line(const std::string& strategy, int restart_id, const std::vector<LiveNode>& nodes) {
    std::cout << "{\"strategy\":\"" << strategy
              << "\",\"restart\":" << restart_id
              << ",\"dag_nodes\":" << nodes.size()
              << ",\"dag_recipes\":[";
    for (size_t i = 0; i < nodes.size(); ++i) {
        if (i > 0) std::cout << ',';
        std::cout << '[' << nodes[i].val << ",\"" << nodes[i].op << "\","
                  << nodes[i].a << ',' << nodes[i].b << ']';
    }
    std::cout << "]}\n";
}

}  // namespace

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);

    i64 limit = 0;
    int max_nodes = 4096;
    double seconds = 1.0;
    u64 seed = 42;

    if (!(std::cin >> limit >> max_nodes >> seconds >> seed)) {
        std::cerr << "Error: expected header: LIMIT MAX_NODES SECONDS SEED\n";
        return 1;
    }

    int n_seeds = 0;
    if (!(std::cin >> n_seeds) || n_seeds < 1) {
        std::cerr << "Error: invalid N_SEEDS\n";
        return 1;
    }
    std::vector<i64> seeds(n_seeds);
    for (int i = 0; i < n_seeds; ++i) std::cin >> seeds[i];

    int n_targets = 0;
    if (!(std::cin >> n_targets) || n_targets < 1) {
        std::cerr << "Error: invalid N_TARGETS\n";
        return 1;
    }
    std::vector<i64> targets(n_targets);
    for (int i = 0; i < n_targets; ++i) std::cin >> targets[i];

    const auto t_start = std::chrono::steady_clock::now();
    auto elapsed = [&]() -> double {
        auto now = std::chrono::steady_clock::now();
        return std::chrono::duration<double>(now - t_start).count();
    };

    SmallTable small_tbl;
    small_tbl.build(seeds, limit);

    std::unordered_set<i64> seed_set(seeds.begin(), seeds.end());
    std::unordered_set<u64> seen_hashes;
    std::mt19937_64 rng(seed);

    struct PlanItem {
        std::string name;
        int family;   // 0=joint_base, 1=relational_mst, 2=multi_hub
        int variant;
        double noise;
    };

    // 26 algebraically diverse restarts cycling across all three orthogonal families
    const std::vector<PlanItem> schedule = {
        {"multi_hub_sqrt_grid",   2, 8, 0.00},
        {"multi_hub_sqrt_dense",  2, 9, 0.00},
        {"joint_base_sqrt",       0, 0, 0.00},
        {"relational_mst_bal",    1, 0, 0.00},
        {"multi_hub_smooth2",     2, 0, 0.00},
        {"joint_base_cbrt",       0, 1, 0.00},
        {"relational_mst_up",     1, 1, 0.00},
        {"multi_hub_smooth10",    2, 1, 0.00},
        {"joint_base_seedpow",    0, 3, 0.00},
        {"relational_mst_gcd",    1, 3, 0.00},
        {"multi_hub_ratio",       2, 2, 0.00},
        {"joint_base_pow2",       0, 4, 0.00},
        {"relational_mst_down",   1, 2, 0.00},
        {"multi_hub_gcd",         2, 3, 0.00},
        {"joint_base_rt4",        0, 2, 0.00},
        {"multi_hub_median",      2, 4, 0.00},
        {"joint_base_smooth",     0, 5, 0.00},
        {"joint_base_2bucket",    0, 6, 0.00},
        {"relational_mst_rand1",  1, 4, 0.08},
        {"multi_hub_rand1",       2, 5, 0.08},
        {"joint_base_rand1",      0, 4, 0.10},
        {"relational_mst_rand2",  1, 5, 0.12},
        {"multi_hub_rand2",       2, 6, 0.12},
        {"joint_base_rand2",      0, 5, 0.12},
        {"relational_mst_rand3",  1, 6, 0.15},
        {"multi_hub_rand3",       2, 7, 0.15},
    };

    for (size_t idx = 0; idx < schedule.size(); ++idx) {
        if (idx >= 3 && elapsed() >= seconds) break;
        const auto& item = schedule[idx];

        const std::array<i64, 5> wbases = {1024, 2048, 4096, 512, 8192};
        i64 wb = wbases[idx % wbases.size()];
        DagBuilder dag(limit, seeds, small_tbl, rng, item.noise, wb);
        if (item.family == 0) {
            run_joint_base(dag, targets, item.variant, rng);
        } else if (item.family == 1) {
            run_relational_mst(dag, targets, item.variant, rng);
        } else {
            run_multi_hub(dag, targets, item.variant, rng);
        }

        std::vector<LiveNode> live = compress_dag(seed_set, targets, dag.recs, limit);
        if (live.empty()) {
            // Check if all targets were already in seeds
            bool all_seed = true;
            for (i64 t : targets) {
                if (!seed_set.count(t)) { all_seed = false; break; }
            }
            if (!all_seed) continue;
        }
        if (static_cast<int>(live.size()) > max_nodes) continue;

        u64 h = canonical_dag_hash(live);
        if (seen_hashes.insert(h).second) {
            emit_json_line(item.name, static_cast<int>(idx), live);
        }
    }

    return 0;
}
