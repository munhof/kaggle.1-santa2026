// Bidirectional Arithmetic Synthesis Engine (C++20)
// Santa 2026 — G11 Family-Aware Macro Arithmetic Synthesis (Subagent A3)
//
// Mathematical Safety Guarantee:
// Every backward obligation is strictly an obligation, NEVER a free value.
// Every emitted candidate DAG is reconstructed strictly forward from
// starting_values and verified by an internal __int128 forward replay
// checker before serialization.

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <functional>
#include <iomanip>
#include <iostream>
#include <limits>
#include <numeric>
#include <queue>
#include <set>
#include <sstream>
#include <string>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace {

using Clock = std::chrono::steady_clock;

struct Producer {
    int64_t v;
    char op;
    int64_t a;
    int64_t b;
};

struct InputSpec {
    std::vector<int64_t> starting_values;
    std::vector<int64_t> targets;
    int64_t value_limit = 0;
    int64_t budget_ms = 500;
    std::string mode = "auto";
    int max_candidates = 5;
};

struct CandidateResult {
    std::vector<Producer> producers;
    std::vector<int64_t> shared_hubs;
    std::string schedule_name;
    int dag_cost = 0;
    uint64_t hash = 0;
};

struct SearchStats {
    int64_t forward_states = 0;
    int64_t backward_obligations = 0;
    int64_t mitm_hits = 0;
};

inline bool apply_op(int64_t a, char op, int64_t b, int64_t limit, int64_t &out) {
    if (a < 1 || b < 1 || a > limit || b > limit) return false;
    switch (op) {
        case '+': {
            __int128 res = static_cast<__int128>(a) + static_cast<__int128>(b);
            if (res < 1 || res > static_cast<__int128>(limit)) return false;
            out = static_cast<int64_t>(res);
            return true;
        }
        case '-': {
            if (a <= b) return false;
            out = a - b;
            return out >= 1 && out <= limit;
        }
        case '*': {
            __int128 res = static_cast<__int128>(a) * static_cast<__int128>(b);
            if (res < 1 || res > static_cast<__int128>(limit)) return false;
            out = static_cast<int64_t>(res);
            return true;
        }
        case '/': {
            if (b <= 0 || a % b != 0) return false;
            int64_t res = a / b;
            if (res < 1 || res > limit) return false;
            out = res;
            return true;
        }
        default:
            return false;
    }
}

inline int64_t gcd64(int64_t a, int64_t b) {
    while (b != 0) {
        int64_t t = a % b;
        a = b;
        b = t;
    }
    return a < 0 ? -a : a;
}

inline uint64_t splitmix64(uint64_t x) {
    x += 0x9e3779b97f4a7c15ULL;
    x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
    x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
    return x ^ (x >> 31);
}

uint64_t hash_producers(const std::vector<Producer> &prods) {
    uint64_t h = 0x123456789abcdef0ULL;
    for (const auto &p : prods) {
        h = splitmix64(h ^ static_cast<uint64_t>(p.v));
        h = splitmix64(h ^ static_cast<uint64_t>(p.op));
        h = splitmix64(h ^ static_cast<uint64_t>(p.a));
        h = splitmix64(h ^ static_cast<uint64_t>(p.b));
    }
    return h;
}

// Strict internal forward verifier: checks acyclicity, __int128 exactness,
// bounds 1..value_limit, no duplicate productions, and 100% target coverage.
bool verify_dag(const std::vector<int64_t> &starting_values,
                const std::vector<int64_t> &targets,
                int64_t value_limit,
                const std::vector<Producer> &producers) {
    std::unordered_set<int64_t> known;
    known.reserve(starting_values.size() + producers.size() * 2 + 16);
    for (int64_t s : starting_values) {
        if (s < 1 || s > value_limit) return false;
        known.insert(s);
    }
    for (const auto &p : producers) {
        if (p.v < 1 || p.v > value_limit) return false;
        if (known.count(p.v)) return false;
        if (!known.count(p.a) || !known.count(p.b)) return false;
        int64_t computed = 0;
        if (!apply_op(p.a, p.op, p.b, value_limit, computed)) return false;
        if (computed != p.v) return false;
        known.insert(p.v);
    }
    for (int64_t t : targets) {
        if (!known.count(t)) return false;
    }
    return true;
}

// Deduplicate and prune producers to only ancestors of targets, preserving
// valid topological order.
std::vector<Producer> prune_dag(const std::vector<int64_t> &starting_values,
                                const std::vector<int64_t> &targets,
                                const std::vector<Producer> &raw_producers) {
    std::unordered_set<int64_t> start_set(starting_values.begin(), starting_values.end());
    std::unordered_map<int64_t, size_t> prod_idx;
    std::vector<Producer> dedup;
    dedup.reserve(raw_producers.size());

    for (const auto &p : raw_producers) {
        if (start_set.count(p.v) || prod_idx.count(p.v)) continue;
        // Ensure parents already exist
        if (!start_set.count(p.a) && !prod_idx.count(p.a)) continue;
        if (!start_set.count(p.b) && !prod_idx.count(p.b)) continue;
        prod_idx[p.v] = dedup.size();
        dedup.push_back(p);
    }

    std::unordered_set<int64_t> needed;
    std::vector<int64_t> stack;
    for (int64_t t : targets) {
        if (!start_set.count(t) && prod_idx.count(t) && needed.insert(t).second) {
            stack.push_back(t);
        }
    }
    while (!stack.empty()) {
        int64_t cur = stack.back();
        stack.pop_back();
        auto it = prod_idx.find(cur);
        if (it == prod_idx.end()) continue;
        const auto &p = dedup[it->second];
        if (!start_set.count(p.a) && needed.insert(p.a).second) stack.push_back(p.a);
        if (!start_set.count(p.b) && needed.insert(p.b).second) stack.push_back(p.b);
    }

    std::vector<Producer> pruned;
    pruned.reserve(needed.size());
    for (const auto &p : dedup) {
        if (needed.count(p.v)) {
            pruned.push_back(p);
        }
    }
    return pruned;
}

// Identify shared hubs: produced values (excluding starting_values) with out-degree >= 2
std::vector<int64_t> extract_shared_hubs(const std::vector<int64_t> &starting_values,
                                         const std::vector<Producer> &producers) {
    std::unordered_set<int64_t> start_set(starting_values.begin(), starting_values.end());
    std::unordered_map<int64_t, int> use_count;
    for (const auto &p : producers) {
        use_count[p.a]++;
        if (p.b != p.a) {
            use_count[p.b]++;
        } else {
            // self-op like x+x or x*x counts as 1 consumer instruction
        }
    }
    std::vector<std::pair<int, int64_t>> hubs;
    for (const auto &p : producers) {
        if (!start_set.count(p.v)) {
            int c = use_count[p.v];
            if (c >= 2) {
                hubs.push_back({-c, p.v});
            }
        }
    }
    std::sort(hubs.begin(), hubs.end());
    std::vector<int64_t> res;
    res.reserve(std::min<size_t>(hubs.size(), 32));
    for (size_t i = 0; i < hubs.size() && i < 32; ++i) {
        res.push_back(hubs[i].second);
    }
    return res;
}

// ============================================================================
// Forward Reachability Pool
// ============================================================================

struct ForwardNode {
    int64_t v = 0;
    char op = 0;       // 0 if already in committed known set
    int64_t a = 0;
    int64_t b = 0;
    int depth = 0;     // 0 if committed
    int est_cost = 0;  // estimated incremental cost from committed set
};

class ForwardPool {
public:
    int64_t limit = 0;
    std::unordered_map<int64_t, ForwardNode> nodes;
    std::vector<int64_t> values;
    std::vector<int64_t> small_values;   // v <= 2048
    std::vector<int64_t> fast_values;    // prioritized subset for O(|fast|) MITM
    std::vector<int64_t> sorted_values;  // sorted for binary search
    std::vector<int64_t> pow2_values;    // powers of 2 in pool
    std::vector<int64_t> base_values;    // good bases for quotient-remainder

    void clear(int64_t value_limit) {
        limit = value_limit;
        nodes.clear();
        values.clear();
        small_values.clear();
        fast_values.clear();
        sorted_values.clear();
        pow2_values.clear();
        base_values.clear();
    }

    bool contains(int64_t v) const {
        return nodes.find(v) != nodes.end();
    }

    int cost_of(int64_t v) const {
        auto it = nodes.find(v);
        return it == nodes.end() ? 1000000 : it->second.est_cost;
    }

    bool add_committed(int64_t v) {
        if (v < 1 || v > limit) return false;
        auto it = nodes.find(v);
        if (it != nodes.end()) {
            it->second.op = 0;
            it->second.a = 0;
            it->second.b = 0;
            it->second.depth = 0;
            it->second.est_cost = 0;
            return false;
        }
        nodes.emplace(v, ForwardNode{v, 0, 0, 0, 0, 0});
        values.push_back(v);
        if (v <= 2048) small_values.push_back(v);
        return true;
    }

    bool try_add(int64_t v, char op, int64_t a, int64_t b, int depth, int est_cost) {
        if (v < 1 || v > limit) return false;
        auto it = nodes.find(v);
        if (it == nodes.end()) {
            nodes.emplace(v, ForwardNode{v, op, a, b, depth, est_cost});
            values.push_back(v);
            if (v <= 2048) small_values.push_back(v);
            return true;
        }
        // Only improve if strictly lower cost AND strictly lower depth (preserves acyclicity)
        if (est_cost < it->second.est_cost && depth <= it->second.depth) {
            if (depth < it->second.depth) {
                it->second.op = op;
                it->second.a = a;
                it->second.b = b;
                it->second.depth = depth;
                it->second.est_cost = est_cost;
            }
        }
        return false;
    }

    // Reconstruct forward producers needed to materialize v from committed nodes (depth == 0).
    // Returns false if v is not in pool or cycle detected (defensive).
    bool materialize(int64_t v,
                     std::unordered_set<int64_t> &already_built,
                     std::vector<Producer> &out) const {
        if (already_built.count(v)) return true;
        auto it = nodes.find(v);
        if (it == nodes.end()) return false;

        std::unordered_set<int64_t> visiting;
        std::function<bool(int64_t)> dfs = [&](int64_t cur) -> bool {
            if (already_built.count(cur)) return true;
            auto nit = nodes.find(cur);
            if (nit == nodes.end()) return false;
            const auto &nd = nit->second;
            if (nd.op == 0) {
                // Committed node should already be in already_built
                return already_built.count(cur) > 0;
            }
            if (!visiting.insert(cur).second) return false;  // cycle guard
            if (!dfs(nd.a)) return false;
            if (!dfs(nd.b)) return false;
            visiting.erase(cur);
            if (!already_built.count(cur)) {
                out.push_back(Producer{cur, nd.op, nd.a, nd.b});
                already_built.insert(cur);
            }
            return true;
        };
        return dfs(v);
    }

    // Compute exact incremental cost of materializing v (counting unique non-committed ancestors)
    int exact_incremental_cost(int64_t v, const std::unordered_set<int64_t> &committed) const {
        if (committed.count(v)) return 0;
        if (!contains(v)) return 1000000;
        std::unordered_set<int64_t> seen;
        std::vector<int64_t> st = {v};
        while (!st.empty()) {
            int64_t cur = st.back();
            st.pop_back();
            if (committed.count(cur) || !seen.insert(cur).second) continue;
            auto it = nodes.find(cur);
            if (it == nodes.end()) return 1000000;
            if (it->second.op != 0) {
                st.push_back(it->second.a);
                st.push_back(it->second.b);
            }
        }
        return static_cast<int>(seen.size());
    }

    void rebuild_indices() {
        sorted_values = values;
        std::sort(sorted_values.begin(), sorted_values.end());
        sorted_values.erase(std::unique(sorted_values.begin(), sorted_values.end()), sorted_values.end());

        small_values.clear();
        pow2_values.clear();
        fast_values.clear();
        base_values.clear();

        // Collect small values and powers of 2
        for (int64_t v : sorted_values) {
            if (v <= 2048) small_values.push_back(v);
            if (v >= 2 && (v & (v - 1)) == 0) pow2_values.push_back(v);
        }

        // Build fast_values: prioritize committed nodes, small values, low-cost nodes
        std::vector<std::pair<int, int64_t>> ranked;
        ranked.reserve(sorted_values.size());
        for (int64_t v : sorted_values) {
            const auto &nd = nodes.at(v);
            int score = nd.est_cost * 100 + nd.depth * 10;
            if (v <= 64) score -= 50;
            else if (v <= 512) score -= 20;
            if (v >= 2 && (v & (v - 1)) == 0) score -= 30;
            ranked.push_back({score, v});
        }
        std::sort(ranked.begin(), ranked.end());
        size_t fast_cap = std::min<size_t>(ranked.size(), 1500);
        fast_values.reserve(fast_cap);
        for (size_t i = 0; i < fast_cap; ++i) {
            fast_values.push_back(ranked[i].second);
        }

        // Build base_values: good divisors/multipliers for quotient-remainder decomposition
        std::unordered_set<int64_t> bset;
        auto add_base = [&](int64_t b) {
            if (b >= 2 && b <= limit && bset.insert(b).second) {
                base_values.push_back(b);
            }
        };
        // All committed values >= 2
        for (int64_t v : sorted_values) {
            if (nodes.at(v).depth == 0) add_base(v);
        }
        // Powers of 2
        for (int64_t p : pow2_values) add_base(p);
        // Log-spaced values from sorted_values (covers all magnitudes up to limit)
        if (!sorted_values.empty()) {
            double log_max = std::log2(static_cast<double>(sorted_values.back()) + 1.0);
            for (int b = 1; b <= static_cast<int>(log_max) + 1; ++b) {
                int64_t target_mag = (b < 62) ? (1LL << b) : limit;
                auto it = std::lower_bound(sorted_values.begin(), sorted_values.end(), target_mag);
                if (it != sorted_values.end()) add_base(*it);
                if (it != sorted_values.begin()) add_base(*(it - 1));
            }
        }
        // Small values <= 64
        for (int64_t v : small_values) {
            if (v <= 64) add_base(v);
        }
        std::sort(base_values.begin(), base_values.end());
    }

    // Find up to k nearest values in sorted_values to target u
    void nearest_values(int64_t u, int k, std::vector<int64_t> &out) const {
        out.clear();
        if (sorted_values.empty()) return;
        auto it = std::lower_bound(sorted_values.begin(), sorted_values.end(), u);
        int idx = static_cast<int>(it - sorted_values.begin());
        int n = static_cast<int>(sorted_values.size());
        int l = idx - 1;
        int r = idx;
        while (static_cast<int>(out.size()) < k && (l >= 0 || r < n)) {
            if (l < 0) {
                out.push_back(sorted_values[r++]);
            } else if (r >= n) {
                out.push_back(sorted_values[l--]);
            } else {
                int64_t dl = u - sorted_values[l];
                int64_t dr = sorted_values[r] - u;
                if (dl <= dr) out.push_back(sorted_values[l--]);
                else out.push_back(sorted_values[r++]);
            }
        }
    }
};

// Expand forward pool from committed values with family-aware guidance
void expand_forward_pool(ForwardPool &pool,
                         const std::vector<int64_t> &committed_vals,
                         const std::vector<int64_t> &uncovered_targets,
                         int64_t limit,
                         int max_nodes,
                         Clock::time_point deadline,
                         SearchStats &stats) {
    pool.clear(limit);
    for (int64_t v : committed_vals) {
        pool.add_committed(v);
    }

    // Ensure 1 is generated early if not present (via s / s = 1)
    if (!pool.contains(1) && !committed_vals.empty()) {
        int64_t s = committed_vals[0];
        pool.try_add(1, '/', s, s, 1, 1);
    }

    // Ensure powers of 2 chain up to limit (cost-efficient universal backbone!)
    {
        int64_t cur = 1;
        int d = pool.contains(1) ? pool.nodes.at(1).depth : 1;
        int c = pool.contains(1) ? pool.nodes.at(1).est_cost : 1;
        while (cur <= limit / 2) {
            int64_t nxt = cur + cur;
            pool.try_add(nxt, '+', cur, cur, d + 1, c + 1);
            const auto &nd = pool.nodes.at(nxt);
            cur = nxt;
            d = nd.depth;
            c = nd.est_cost;
        }
    }

    // Ensure squaring / power chains for small seeds (crucial for multiplicative/shared)
    for (int64_t s : committed_vals) {
        if (s < 2 || s > 1000000) continue;
        int64_t cur = s;
        int d = 0, c = 0;
        for (int step = 0; step < 8; ++step) {
            int64_t sq = 0;
            if (!apply_op(cur, '*', cur, limit, sq)) break;
            pool.try_add(sq, '*', cur, cur, d + 1, c + 1);
            const auto &nd = pool.nodes.at(sq);
            cur = sq;
            d = nd.depth;
            c = nd.est_cost;
        }
        // Also s^3, s^4, ... up to 12 steps
        cur = s;
        d = 0;
        c = 0;
        for (int step = 0; step < 12; ++step) {
            int64_t nxt = 0;
            if (!apply_op(cur, '*', s, limit, nxt)) break;
            pool.try_add(nxt, '*', cur, s, d + 1, c + 1);
            const auto &nd = pool.nodes.at(nxt);
            cur = nxt;
            d = nd.depth;
            c = nd.est_cost;
        }
    }

    // Collect target-aligned divisors/remainders for scoring
    std::unordered_set<int64_t> target_set(uncovered_targets.begin(), uncovered_targets.end());

    // Priority-guided layered expansion
    std::vector<int64_t> frontier = pool.values;
    int max_layers = (limit <= 4096) ? 5 : 3;

    for (int layer = 0; layer < max_layers; ++layer) {
        if (static_cast<int>(pool.values.size()) >= max_nodes) break;
        if (Clock::now() >= deadline) break;

        // Select top active values to pair
        std::vector<int64_t> active = frontier;
        if (active.size() > 140) {
            std::vector<std::pair<int64_t, int64_t>> scored;
            scored.reserve(active.size());
            for (int64_t v : active) {
                const auto &nd = pool.nodes.at(v);
                int64_t sc = nd.est_cost * 1000 + nd.depth * 100;
                if (v <= 64) sc -= 800;
                else if (v <= 512) sc -= 400;
                if (v >= 2 && (v & (v - 1)) == 0) sc -= 500;
                if (target_set.count(v)) sc -= 2000;
                // Bonus if v divides any uncovered target
                for (size_t ti = 0; ti < uncovered_targets.size() && ti < 16; ++ti) {
                    if (v > 1 && uncovered_targets[ti] % v == 0) {
                        sc -= 600;
                        break;
                    }
                }
                scored.push_back({sc, v});
            }
            std::sort(scored.begin(), scored.end());
            active.clear();
            for (size_t i = 0; i < 140 && i < scored.size(); ++i) {
                active.push_back(scored[i].second);
            }
        }

        // Pair active with a bounded anchor set (committed + small + active)
        std::vector<int64_t> anchors = committed_vals;
        for (int64_t v : pool.small_values) {
            if (v <= 64) anchors.push_back(v);
        }
        for (int64_t v : active) anchors.push_back(v);
        std::sort(anchors.begin(), anchors.end());
        anchors.erase(std::unique(anchors.begin(), anchors.end()), anchors.end());
        if (anchors.size() > 160) anchors.resize(160);

        std::vector<int64_t> next_frontier;
        static constexpr char kOps[4] = {'+', '-', '*', '/'};

        for (size_t i = 0; i < active.size(); ++i) {
            if (static_cast<int>(pool.values.size()) >= max_nodes) break;
            if ((i & 15) == 0 && Clock::now() >= deadline) break;
            int64_t a = active[i];
            const auto nd_a = pool.nodes.at(a);
            for (size_t j = 0; j < anchors.size(); ++j) {
                int64_t b = anchors[j];
                const auto nd_b = pool.nodes.at(b);
                int new_depth = std::max(nd_a.depth, nd_b.depth) + 1;
                int new_cost = nd_a.est_cost + nd_b.est_cost + 1;
                if (a == b) new_cost = nd_a.est_cost + 1;

                for (char op : kOps) {
                    if ((op == '+' || op == '*') && a < b && j < active.size()) continue;
                    int64_t out = 0;
                    if (apply_op(a, op, b, limit, out)) {
                        if (pool.try_add(out, op, a, b, new_depth, new_cost)) {
                            next_frontier.push_back(out);
                            if (static_cast<int>(pool.values.size()) >= max_nodes) break;
                        }
                    }
                    if ((op == '-' || op == '/') && a != b) {
                        if (apply_op(b, op, a, limit, out)) {
                            if (pool.try_add(out, op, b, a, new_depth, new_cost)) {
                                next_frontier.push_back(out);
                                if (static_cast<int>(pool.values.size()) >= max_nodes) break;
                            }
                        }
                    }
                }
                if (static_cast<int>(pool.values.size()) >= max_nodes) break;
            }
        }
        frontier = std::move(next_frontier);
        if (frontier.empty()) break;
    }

    pool.rebuild_indices();
    stats.forward_states += static_cast<int64_t>(pool.values.size());
}

// ============================================================================
// Backward Obligation Resolver (Strict MITM + Multi-Step Decomposition)
// ============================================================================

struct SynthesisPlan {
    bool ok = false;
    int cost = 1000000;
    std::vector<Producer> producers;  // strictly topological from committed set
};

class BidirectionalResolver {
public:
    const ForwardPool &pool;
    const std::unordered_set<int64_t> &committed;
    int64_t limit;
    Clock::time_point deadline;
    SearchStats &stats;

    // Memoization for recursive resolution of obligations (cleared when pool changes)
    std::unordered_map<int64_t, SynthesisPlan> memo;

    BidirectionalResolver(const ForwardPool &p,
                          const std::unordered_set<int64_t> &comm,
                          int64_t lim,
                          Clock::time_point dl,
                          SearchStats &st)
        : pool(p), committed(comm), limit(lim), deadline(dl), stats(st) {}

    // Direct 1-step MITM check: u = f1 op f2 with f1, f2 in pool.
    // Returns true if found, picking the lowest estimated cost match.
    bool find_1step_mitm(int64_t u, Producer &best_prod, int &best_cost) {
        best_cost = 1000000;
        bool found = false;

        auto consider = [&](char op, int64_t a, int64_t b) {
            int64_t chk = 0;
            if (!apply_op(a, op, b, limit, chk) || chk != u) return;
            int ca = pool.cost_of(a);
            int cb = (a == b) ? 0 : pool.cost_of(b);
            int est = ca + cb + 1;
            if (est < best_cost) {
                best_cost = est;
                best_prod = Producer{u, op, a, b};
                found = true;
            }
        };

        // 1. Scan fast_values for +, -, *, /
        for (int64_t f : pool.fast_values) {
            // u = f + (u - f)
            if (u > f) {
                int64_t other = u - f;
                if (pool.contains(other)) {
                    consider('+', f, other);
                }
            }
            // u = (u + f) - f
            if (u <= limit - f) {
                int64_t other = u + f;
                if (pool.contains(other)) {
                    consider('-', other, f);
                }
            }
            // u = f - (f - u)
            if (f > u) {
                int64_t other = f - u;
                if (pool.contains(other)) {
                    consider('-', f, other);
                }
            }
            // u = f * (u / f)
            if (f > 1 && u % f == 0) {
                int64_t other = u / f;
                if (pool.contains(other)) {
                    consider('*', f, other);
                }
            }
            // u = (u * f) / f
            if (f > 1 && static_cast<__int128>(u) * f <= static_cast<__int128>(limit)) {
                int64_t other = u * f;
                if (pool.contains(other)) {
                    consider('/', other, f);
                }
            }
        }

        // 2. Nearest values in sorted_values to u (handles large committed targets!)
        std::vector<int64_t> near;
        pool.nearest_values(u, 12, near);
        for (int64_t f : near) {
            if (f == u) continue;
            if (u > f && pool.contains(u - f)) consider('+', f, u - f);
            if (f > u && pool.contains(f - u)) consider('-', f, f - u);
        }

        if (found) stats.mitm_hits++;
        return found;
    }

    // Materialize a SynthesisPlan for a value already in pool
    SynthesisPlan plan_from_pool(int64_t u) {
        SynthesisPlan plan;
        std::unordered_set<int64_t> built = committed;
        if (!pool.materialize(u, built, plan.producers)) {
            return plan;
        }
        plan.ok = true;
        plan.cost = static_cast<int>(plan.producers.size());
        return plan;
    }

    // Combine two subplans + final producer (u = a op b) safely
    SynthesisPlan combine_plans(const SynthesisPlan &pa,
                                const SynthesisPlan &pb,
                                int64_t u,
                                char op,
                                int64_t a,
                                int64_t b) {
        SynthesisPlan res;
        if (!pa.ok || !pb.ok) return res;
        int64_t chk = 0;
        if (!apply_op(a, op, b, limit, chk) || chk != u) return res;

        std::unordered_set<int64_t> built = committed;
        res.producers.reserve(pa.producers.size() + pb.producers.size() + 1);
        for (const auto &p : pa.producers) {
            if (built.insert(p.v).second) res.producers.push_back(p);
        }
        for (const auto &p : pb.producers) {
            if (built.insert(p.v).second) res.producers.push_back(p);
        }
        if (!built.count(a) || !built.count(b)) return SynthesisPlan{};
        if (built.insert(u).second) {
            res.producers.push_back(Producer{u, op, a, b});
        }
        res.ok = true;
        res.cost = static_cast<int>(res.producers.size());
        return res;
    }

    // Guaranteed binary/base-2 fallback synthesis for any u in [1, limit]
    // Assumes 1 and powers of 2 are in pool (always true after expand_forward_pool).
    SynthesisPlan binary_fallback(int64_t u) {
        if (committed.count(u)) {
            return SynthesisPlan{true, 0, {}};
        }
        if (pool.contains(u)) {
            return plan_from_pool(u);
        }

        // Signed-binary (NAF-like) representation using powers of 2 in pool
        // Find highest power of 2 <= u (or 2*p if closer and <= limit)
        SynthesisPlan best;
        // Collect bits from LSB or use recursive NAF
        int64_t cur = u;
        std::vector<std::pair<int64_t, int>> terms;  // (power_of_2, +1 or -1)
        int shift = 0;
        while (cur > 0 && shift < 62) {
            if (cur & 1LL) {
                int64_t p2 = 1LL << shift;
                if ((cur & 3LL) == 3LL && cur > 3 && p2 <= limit / 2) {
                    // Use -p2 if the running sum won't exceed limit
                    terms.push_back({p2, -1});
                    cur = (cur + 1) >> 1;
                } else {
                    terms.push_back({p2, +1});
                    cur = (cur - 1) >> 1;
                }
            } else {
                cur >>= 1;
            }
            shift++;
        }

        // Verify largest positive term is <= limit; if NAF overflowed limit, fall back to standard binary
        bool naf_ok = !terms.empty() && terms.back().second == 1 && terms.back().first <= limit;
        if (naf_ok) {
            int64_t acc = terms.back().first;
            for (int i = static_cast<int>(terms.size()) - 2; i >= 0; --i) {
                if (terms[i].second == 1) {
                    if (acc > limit - terms[i].first) {
                        naf_ok = false;
                        break;
                    }
                    acc += terms[i].first;
                } else {
                    if (acc <= terms[i].first) {
                        naf_ok = false;
                        break;
                    }
                    acc -= terms[i].first;
                }
            }
            if (acc != u) naf_ok = false;
        }

        if (!naf_ok) {
            terms.clear();
            for (int b = 0; b < 62; ++b) {
                if ((u >> b) & 1LL) {
                    terms.push_back({1LL << b, +1});
                }
            }
        }

        // Build strictly from highest term downward (so every intermediate value stays in [1, limit])
        std::unordered_set<int64_t> built = committed;
        std::vector<Producer> prods;
        int64_t acc = terms.back().first;
        if (!pool.materialize(acc, built, prods)) return best;

        for (int i = static_cast<int>(terms.size()) - 2; i >= 0; --i) {
            int64_t p2 = terms[i].first;
            if (!pool.materialize(p2, built, prods)) return best;
            char op = (terms[i].second == 1) ? '+' : '-';
            int64_t nxt = 0;
            if (!apply_op(acc, op, p2, limit, nxt)) return best;
            if (built.insert(nxt).second) {
                prods.push_back(Producer{nxt, op, acc, p2});
            }
            acc = nxt;
        }
        if (acc == u) {
            best.ok = true;
            best.cost = static_cast<int>(prods.size());
            best.producers = std::move(prods);
        }
        return best;
    }

    // Main recursive backward obligation solver with depth limit & memoization
    SynthesisPlan resolve(int64_t u, int max_depth) {
        if (u < 1 || u > limit) return SynthesisPlan{};
        if (committed.count(u)) {
            return SynthesisPlan{true, 0, {}};
        }
        if (pool.contains(u)) {
            return plan_from_pool(u);
        }

        auto mit = memo.find(u);
        if (mit != memo.end()) {
            return mit->second;
        }

        stats.backward_obligations++;

        // 1. Try 1-step MITM against pool
        Producer p1;
        int c1 = 1000000;
        if (find_1step_mitm(u, p1, c1)) {
            auto pa = plan_from_pool(p1.a);
            auto pb = plan_from_pool(p1.b);
            auto plan = combine_plans(pa, pb, u, p1.op, p1.a, p1.b);
            if (plan.ok) {
                memo[u] = plan;
                return plan;
            }
        }

        // Start with binary fallback as guaranteed upper bound
        SynthesisPlan best = binary_fallback(u);
        if (max_depth <= 0 || Clock::now() >= deadline) {
            memo[u] = best;
            return best;
        }

        auto consider_plan = [&](const SynthesisPlan &cand) {
            if (cand.ok && (!best.ok || cand.cost < best.cost)) {
                best = cand;
            }
        };

        // 2. Nearest-value offset obligations: u = f ± d where f in pool is close to u
        {
            std::vector<int64_t> near;
            pool.nearest_values(u, 8, near);
            for (int64_t f : near) {
                if (f == u) continue;
                int64_t diff = (u > f) ? (u - f) : (f - u);
                if (diff < u) {
                    // Only recurse if diff is meaningfully smaller than u
                    auto pf = plan_from_pool(f);
                    if (pf.ok && pf.cost + 1 < best.cost) {
                        auto pd = resolve(diff, max_depth - 1);
                        if (pd.ok) {
                            char op = (u > f) ? '+' : '-';
                            int64_t a = (u > f) ? f : f;
                            int64_t b = diff;
                            consider_plan(combine_plans(pf, pd, u, op, a, b));
                        }
                    }
                }
            }
        }

        // 3. Exact divisor & quotient-remainder obligations using candidate bases b in pool
        // Pick the most promising bases for this u:
        // - bases dividing u (r == 0)
        // - bases where r in pool or (b - r) in pool
        // - bases near sqrt(u), cbrt(u), and powers of 2
        std::vector<std::pair<int, int64_t>> cand_bases;
        int64_t sq_u = static_cast<int64_t>(std::sqrt(static_cast<double>(u)));
        for (int64_t b : pool.base_values) {
            if (b < 2 || b >= u) continue;
            int64_t q = u / b;
            int64_t r = u % b;
            int score = 100;
            if (r == 0) {
                score = 0;  // exact divisor!
            } else if (pool.contains(r) || (pool.contains(b - r) && static_cast<__int128>(q + 1) * b <= static_cast<__int128>(limit))) {
                score = 10 + pool.cost_of(b);
            } else {
                // Favor bases close to sqrt(u) or large powers of 2
                double ratio = (b > sq_u) ? (static_cast<double>(b) / (sq_u + 1.0))
                                          : (static_cast<double>(sq_u) / (b + 1.0));
                if (ratio < 4.0) score = 25 + pool.cost_of(b);
                else if ((b & (b - 1)) == 0 && b >= 16) score = 35 + pool.cost_of(b);
                else continue;
            }
            cand_bases.push_back({score, b});
        }
        std::sort(cand_bases.begin(), cand_bases.end());

        int max_bases = (max_depth >= 3) ? 10 : 5;
        for (int i = 0; i < static_cast<int>(cand_bases.size()) && i < max_bases; ++i) {
            if (Clock::now() >= deadline) break;
            int64_t b = cand_bases[i].second;
            int64_t q = u / b;
            int64_t r = u % b;

            auto pb = plan_from_pool(b);
            if (!pb.ok) continue;

            if (r == 0) {
                // u = q * b
                auto pq = resolve(q, max_depth - 1);
                if (pq.ok) {
                    consider_plan(combine_plans(pq, pb, u, '*', q, b));
                }
            } else {
                // Option A: u = (q * b) + r
                int64_t qb = q * b;
                if (q >= 1 && qb >= 1 && qb < u) {
                    auto pq = resolve(q, max_depth - 1);
                    if (pq.ok && pq.cost + pb.cost + 2 < best.cost) {
                        auto pqb = combine_plans(pq, pb, qb, '*', q, b);
                        if (pqb.ok && pqb.cost + 1 < best.cost) {
                            auto pr = resolve(r, std::min(max_depth - 1, 1));
                            if (pr.ok) {
                                consider_plan(combine_plans(pqb, pr, u, '+', qb, r));
                            }
                        }
                    }
                }
                // Option B: u = ((q + 1) * b) - (b - r)
                int64_t q2 = q + 1;
                int64_t r2 = b - r;
                if (static_cast<__int128>(q2) * b <= static_cast<__int128>(limit) && q2 < u) {
                    int64_t q2b = q2 * b;
                    auto pq2 = resolve(q2, max_depth - 1);
                    if (pq2.ok && pq2.cost + pb.cost + 2 < best.cost) {
                        auto pq2b = combine_plans(pq2, pb, q2b, '*', q2, b);
                        if (pq2b.ok && pq2b.cost + 1 < best.cost) {
                            auto pr2 = resolve(r2, std::min(max_depth - 1, 1));
                            if (pr2.ok) {
                                consider_plan(combine_plans(pq2b, pr2, u, '-', q2b, r2));
                            }
                        }
                    }
                }
            }
        }

        // 4. Small-factor division obligation: if u * d <= limit and u * d is in pool or near pool
        for (int64_t d : pool.small_values) {
            if (d < 2 || d > 32) continue;
            if (static_cast<__int128>(u) * d > static_cast<__int128>(limit)) break;
            int64_t prod = u * d;
            // Check if prod is 1 step from pool (e.g. prod = f1 + f2)
            Producer pp;
            int cp = 0;
            if (pool.contains(prod)) {
                auto pprod = plan_from_pool(prod);
                auto pd = plan_from_pool(d);
                consider_plan(combine_plans(pprod, pd, u, '/', prod, d));
            } else if (max_depth >= 2 && find_1step_mitm(prod, pp, cp) && cp + 2 < best.cost) {
                auto pa = plan_from_pool(pp.a);
                auto pb = plan_from_pool(pp.b);
                auto pprod = combine_plans(pa, pb, prod, pp.op, pp.a, pp.b);
                auto pd = plan_from_pool(d);
                consider_plan(combine_plans(pprod, pd, u, '/', prod, d));
            }
        }

        memo[u] = best;
        return best;
    }
};

// ============================================================================
// Tiny Exact / Beam Multi-Target Search (for tiny puzzles, e.g. limit <= 256)
// ============================================================================

std::vector<CandidateResult> solve_tiny_beam(const InputSpec &spec,
                                             Clock::time_point deadline,
                                             SearchStats &stats) {
    std::vector<CandidateResult> results;
    if (spec.value_limit > 512 || spec.targets.size() > 10) return results;

    std::unordered_set<int64_t> target_set(spec.targets.begin(), spec.targets.end());
    int total_targets = static_cast<int>(target_set.size());

    struct State {
        std::vector<int64_t> vals;
        std::vector<Producer> prods;
        int covered = 0;
        uint64_t set_hash = 0;
    };

    auto make_hash = [](const std::vector<int64_t> &v) {
        uint64_t h = 0xabcdef0123456789ULL;
        for (int64_t x : v) h = splitmix64(h ^ static_cast<uint64_t>(x));
        return h;
    };

    State init;
    init.vals = spec.starting_values;
    std::sort(init.vals.begin(), init.vals.end());
    init.vals.erase(std::unique(init.vals.begin(), init.vals.end()), init.vals.end());
    for (int64_t v : init.vals) {
        if (target_set.count(v)) init.covered++;
    }
    init.set_hash = make_hash(init.vals);

    if (init.covered == total_targets) {
        CandidateResult cr;
        cr.schedule_name = "tiny_beam_exact";
        cr.dag_cost = 0;
        cr.hash = hash_producers(cr.producers);
        results.push_back(cr);
        return results;
    }

    std::vector<State> beam = {init};
    std::unordered_set<uint64_t> visited;
    visited.insert(init.set_hash);

    int max_steps = std::min(16, total_targets * 3 + 4);
    int beam_width = 180;
    static constexpr char kOps[4] = {'+', '-', '*', '/'};

    for (int step = 1; step <= max_steps; ++step) {
        if (Clock::now() >= deadline) break;
        std::vector<State> next_beam;
        bool found_at_step = false;

        for (const auto &st : beam) {
            if (Clock::now() >= deadline) break;
            int n = static_cast<int>(st.vals.size());
            std::unordered_set<int64_t> present(st.vals.begin(), st.vals.end());

            for (int i = 0; i < n; ++i) {
                int64_t a = st.vals[i];
                for (int j = i; j < n; ++j) {
                    int64_t b = st.vals[j];
                    for (char op : kOps) {
                        int64_t out = 0;
                        if (apply_op(a, op, b, spec.value_limit, out) && !present.count(out)) {
                            State ns;
                            ns.vals = st.vals;
                            ns.vals.insert(std::lower_bound(ns.vals.begin(), ns.vals.end(), out), out);
                            ns.set_hash = make_hash(ns.vals);
                            if (visited.insert(ns.set_hash).second) {
                                stats.forward_states++;
                                ns.prods = st.prods;
                                ns.prods.push_back(Producer{out, op, a, b});
                                ns.covered = st.covered + (target_set.count(out) ? 1 : 0);
                                if (ns.covered == total_targets) {
                                    auto pruned = prune_dag(spec.starting_values, spec.targets, ns.prods);
                                    if (verify_dag(spec.starting_values, spec.targets, spec.value_limit, pruned)) {
                                        CandidateResult cr;
                                        cr.producers = std::move(pruned);
                                        cr.shared_hubs = extract_shared_hubs(spec.starting_values, cr.producers);
                                        cr.schedule_name = "tiny_beam_exact";
                                        cr.dag_cost = static_cast<int>(cr.producers.size());
                                        cr.hash = hash_producers(cr.producers);
                                        results.push_back(std::move(cr));
                                        found_at_step = true;
                                        if (static_cast<int>(results.size()) >= spec.max_candidates) {
                                            return results;
                                        }
                                    }
                                } else if (!found_at_step) {
                                    next_beam.push_back(std::move(ns));
                                }
                            }
                        }
                        if ((op == '-' || op == '/') && a != b) {
                            if (apply_op(b, op, a, spec.value_limit, out) && !present.count(out)) {
                                State ns;
                                ns.vals = st.vals;
                                ns.vals.insert(std::lower_bound(ns.vals.begin(), ns.vals.end(), out), out);
                                ns.set_hash = make_hash(ns.vals);
                                if (visited.insert(ns.set_hash).second) {
                                    stats.forward_states++;
                                    ns.prods = st.prods;
                                    ns.prods.push_back(Producer{out, op, b, a});
                                    ns.covered = st.covered + (target_set.count(out) ? 1 : 0);
                                    if (ns.covered == total_targets) {
                                        auto pruned = prune_dag(spec.starting_values, spec.targets, ns.prods);
                                        if (verify_dag(spec.starting_values, spec.targets, spec.value_limit, pruned)) {
                                            CandidateResult cr;
                                            cr.producers = std::move(pruned);
                                            cr.shared_hubs = extract_shared_hubs(spec.starting_values, cr.producers);
                                            cr.schedule_name = "tiny_beam_exact";
                                            cr.dag_cost = static_cast<int>(cr.producers.size());
                                            cr.hash = hash_producers(cr.producers);
                                            results.push_back(std::move(cr));
                                            found_at_step = true;
                                            if (static_cast<int>(results.size()) >= spec.max_candidates) {
                                                return results;
                                            }
                                        }
                                    } else if (!found_at_step) {
                                        next_beam.push_back(std::move(ns));
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        if (found_at_step) break;
        if (next_beam.empty()) break;

        // Score beam states: maximize covered targets, then proximity to uncovered targets
        auto score_state = [&](const State &st) -> int64_t {
            int64_t sc = -static_cast<int64_t>(st.covered) * 100000;
            for (int64_t t : spec.targets) {
                if (std::binary_search(st.vals.begin(), st.vals.end(), t)) continue;
                int64_t best_d = spec.value_limit;
                for (int64_t v : st.vals) {
                    int64_t d = std::abs(t - v);
                    if (d < best_d) best_d = d;
                }
                sc += best_d;
            }
            return sc;
        };
        std::sort(next_beam.begin(), next_beam.end(),
                  [&](const State &a, const State &b) { return score_state(a) < score_state(b); });
        if (static_cast<int>(next_beam.size()) > beam_width) {
            next_beam.resize(beam_width);
        }
        beam = std::move(next_beam);
    }
    return results;
}

// ============================================================================
// Multi-Target Hub Discovery & Global Assembly Schedules
// ============================================================================

// Discover candidate shared hubs from pairwise target relationships & backward obligations
std::vector<int64_t> discover_shared_hubs(const InputSpec &spec,
                                          const ForwardPool &pool) {
    std::unordered_map<int64_t, int> hub_votes;
    std::unordered_set<int64_t> start_set(spec.starting_values.begin(), spec.starting_values.end());

    std::vector<int64_t> ts = spec.targets;
    std::sort(ts.begin(), ts.end());
    ts.erase(std::unique(ts.begin(), ts.end()), ts.end());

    // 1. Pairwise GCDs among targets (classic multiplicative / shared hubs)
    for (size_t i = 0; i < ts.size(); ++i) {
        for (size_t j = i + 1; j < ts.size(); ++j) {
            int64_t g = gcd64(ts[i], ts[j]);
            if (g > 1 && g <= spec.value_limit && !start_set.count(g)) {
                hub_votes[g] += 2;
            }
        }
    }

    // 2. Common quotients q = t / b across targets for bases b in pool
    for (int64_t b : pool.base_values) {
        if (b < 4) continue;
        std::unordered_map<int64_t, int> q_counts;
        for (int64_t t : ts) {
            if (t >= b) {
                int64_t q = t / b;
                if (q > 1) q_counts[q]++;
                int64_t qb = q * b;
                if (qb > 1 && qb <= spec.value_limit && !start_set.count(qb)) {
                    q_counts[qb]++;
                }
            }
        }
        for (const auto &kv : q_counts) {
            if (kv.second >= 2) {
                hub_votes[kv.first] += kv.second * 3;
            }
        }
    }

    // 3. Common adjacent differences
    for (size_t i = 1; i < ts.size(); ++i) {
        int64_t d = ts[i] - ts[i - 1];
        if (d > 1 && d <= spec.value_limit && !start_set.count(d)) {
            hub_votes[d] += 1;
        }
    }

    std::vector<std::pair<int, int64_t>> ranked;
    ranked.reserve(hub_votes.size());
    for (const auto &kv : hub_votes) {
        if (kv.second >= 3) {
            ranked.push_back({-kv.second, kv.first});
        }
    }
    std::sort(ranked.begin(), ranked.end());

    std::vector<int64_t> hubs;
    for (size_t i = 0; i < ranked.size() && i < 12; ++i) {
        hubs.push_back(ranked[i].second);
    }
    return hubs;
}

// Run one complete multi-target assembly schedule
CandidateResult run_assembly_schedule(const InputSpec &spec,
                                      const std::string &schedule_name,
                                      const std::vector<int64_t> &target_order,
                                      const std::vector<int64_t> &pre_hubs,
                                      int max_forward_nodes,
                                      int resolve_depth,
                                      Clock::time_point deadline,
                                      SearchStats &stats) {
    CandidateResult result;
    result.schedule_name = schedule_name;

    std::unordered_set<int64_t> committed(spec.starting_values.begin(), spec.starting_values.end());
    std::vector<int64_t> committed_vec(spec.starting_values.begin(), spec.starting_values.end());
    std::vector<Producer> all_prods;

    ForwardPool pool;
    expand_forward_pool(pool, committed_vec, target_order, spec.value_limit,
                        max_forward_nodes, deadline, stats);

    auto commit_plan = [&](const SynthesisPlan &plan) {
        bool added_any = false;
        for (const auto &p : plan.producers) {
            if (committed.insert(p.v).second) {
                committed_vec.push_back(p.v);
                all_prods.push_back(p);
                pool.add_committed(p.v);
                added_any = true;
            }
        }
        if (added_any) {
            // Incrementally add cheap 1-step neighbors of newly committed values
            // (e.g., new_val ± small, new_val * small)
            size_t start_idx = committed_vec.size() > 8 ? committed_vec.size() - 8 : 0;
            for (size_t i = start_idx; i < committed_vec.size(); ++i) {
                int64_t v = committed_vec[i];
                for (int64_t s : pool.small_values) {
                    if (s > 32) break;
                    int64_t out = 0;
                    if (apply_op(v, '+', s, spec.value_limit, out))
                        pool.try_add(out, '+', v, s, 1, pool.cost_of(s) + 1);
                    if (apply_op(v, '-', s, spec.value_limit, out))
                        pool.try_add(out, '-', v, s, 1, pool.cost_of(s) + 1);
                    if (s >= 2 && apply_op(v, '*', s, spec.value_limit, out))
                        pool.try_add(out, '*', v, s, 1, pool.cost_of(s) + 1);
                    if (s >= 2 && apply_op(v, '/', s, spec.value_limit, out))
                        pool.try_add(out, '/', v, s, 1, pool.cost_of(s) + 1);
                }
            }
            pool.rebuild_indices();
        }
    };

    // Optional Round 2 hub pre-materialization (prune_dag will drop any unused hub!)
    for (int64_t h : pre_hubs) {
        if (Clock::now() >= deadline) break;
        if (committed.count(h)) continue;
        BidirectionalResolver resolver(pool, committed, spec.value_limit, deadline, stats);
        auto plan = resolver.resolve(h, std::min(resolve_depth, 2));
        if (plan.ok) {
            commit_plan(plan);
        }
    }

    // Solve targets in schedule order
    for (int64_t t : target_order) {
        if (committed.count(t)) continue;
        // Even if past deadline, resolve with depth=0 (guaranteed fast binary/MITM)
        int d = (Clock::now() >= deadline) ? 0 : resolve_depth;
        BidirectionalResolver resolver(pool, committed, spec.value_limit, deadline, stats);
        auto plan = resolver.resolve(t, d);
        if (!plan.ok) {
            plan = resolver.binary_fallback(t);
        }
        if (plan.ok) {
            commit_plan(plan);
        }
    }

    auto pruned = prune_dag(spec.starting_values, spec.targets, all_prods);
    if (verify_dag(spec.starting_values, spec.targets, spec.value_limit, pruned)) {
        result.producers = std::move(pruned);
        result.shared_hubs = extract_shared_hubs(spec.starting_values, result.producers);
        result.dag_cost = static_cast<int>(result.producers.size());
        result.hash = hash_producers(result.producers);
    }
    return result;
}

// Greedy MST / Nearest-Neighbor dynamic schedule: always pick next uncovered target
// with lowest incremental cost from current committed pool!
CandidateResult run_greedy_mst_schedule(const InputSpec &spec,
                                        const std::vector<int64_t> &pre_hubs,
                                        int max_forward_nodes,
                                        int resolve_depth,
                                        Clock::time_point deadline,
                                        SearchStats &stats) {
    CandidateResult result;
    result.schedule_name = "greedy_mst_mitm";

    std::unordered_set<int64_t> committed(spec.starting_values.begin(), spec.starting_values.end());
    std::vector<int64_t> committed_vec(spec.starting_values.begin(), spec.starting_values.end());
    std::vector<Producer> all_prods;

    std::vector<int64_t> remaining;
    for (int64_t t : spec.targets) {
        if (!committed.count(t)) remaining.push_back(t);
    }
    std::sort(remaining.begin(), remaining.end());
    remaining.erase(std::unique(remaining.begin(), remaining.end()), remaining.end());

    ForwardPool pool;
    expand_forward_pool(pool, committed_vec, remaining, spec.value_limit,
                        max_forward_nodes, deadline, stats);

    auto commit_plan = [&](const SynthesisPlan &plan) {
        bool added_any = false;
        for (const auto &p : plan.producers) {
            if (committed.insert(p.v).second) {
                committed_vec.push_back(p.v);
                all_prods.push_back(p);
                pool.add_committed(p.v);
                added_any = true;
            }
        }
        if (added_any) {
            size_t start_idx = committed_vec.size() > 6 ? committed_vec.size() - 6 : 0;
            for (size_t i = start_idx; i < committed_vec.size(); ++i) {
                int64_t v = committed_vec[i];
                for (int64_t s : pool.small_values) {
                    if (s > 16) break;
                    int64_t out = 0;
                    if (apply_op(v, '+', s, spec.value_limit, out))
                        pool.try_add(out, '+', v, s, 1, pool.cost_of(s) + 1);
                    if (apply_op(v, '-', s, spec.value_limit, out))
                        pool.try_add(out, '-', v, s, 1, pool.cost_of(s) + 1);
                    if (s >= 2 && apply_op(v, '*', s, spec.value_limit, out))
                        pool.try_add(out, '*', v, s, 1, pool.cost_of(s) + 1);
                    if (s >= 2 && apply_op(v, '/', s, spec.value_limit, out))
                        pool.try_add(out, '/', v, s, 1, pool.cost_of(s) + 1);
                }
            }
            pool.rebuild_indices();
        }
    };

    for (int64_t h : pre_hubs) {
        if (Clock::now() >= deadline) break;
        if (committed.count(h)) continue;
        BidirectionalResolver resolver(pool, committed, spec.value_limit, deadline, stats);
        auto plan = resolver.resolve(h, 2);
        if (plan.ok) commit_plan(plan);
    }

    while (!remaining.empty()) {
        if (Clock::now() >= deadline) {
            // Fast finish remaining targets
            BidirectionalResolver resolver(pool, committed, spec.value_limit, deadline, stats);
            for (int64_t t : remaining) {
                if (committed.count(t)) continue;
                auto plan = resolver.resolve(t, 0);
                if (!plan.ok) plan = resolver.binary_fallback(t);
                if (plan.ok) commit_plan(plan);
            }
            break;
        }

        // Evaluate incremental cost of up to 16 candidate remaining targets
        BidirectionalResolver resolver(pool, committed, spec.value_limit, deadline, stats);
        int best_idx = 0;
        SynthesisPlan best_plan;

        // First check if any remaining target is already in pool or 1-step MITM
        int limit_scan = std::min<int>(static_cast<int>(remaining.size()), 32);
        for (int i = 0; i < limit_scan; ++i) {
            int64_t t = remaining[i];
            if (committed.count(t)) {
                best_idx = i;
                best_plan = SynthesisPlan{true, 0, {}};
                break;
            }
            auto plan = resolver.resolve(t, std::min(resolve_depth, 2));
            if (plan.ok && (!best_plan.ok || plan.cost < best_plan.cost)) {
                best_plan = std::move(plan);
                best_idx = i;
                if (best_plan.cost <= 1) break;
            }
        }

        if (!best_plan.ok) {
            best_plan = resolver.binary_fallback(remaining[best_idx]);
        }
        commit_plan(best_plan);
        remaining.erase(remaining.begin() + best_idx);
    }

    auto pruned = prune_dag(spec.starting_values, spec.targets, all_prods);
    if (verify_dag(spec.starting_values, spec.targets, spec.value_limit, pruned)) {
        result.producers = std::move(pruned);
        result.shared_hubs = extract_shared_hubs(spec.starting_values, result.producers);
        result.dag_cost = static_cast<int>(result.producers.size());
        result.hash = hash_producers(result.producers);
    }
    return result;
}

// Shared-Base Radix Schedule (especially effective for independent / mixed puzzles
// with many large targets: builds a compact shared table of powers of B = 2^k or
// small digits, then decomposes all targets using signed radix-B digits!)
CandidateResult run_shared_radix_schedule(const InputSpec &spec,
                                          int radix_bits,
                                          Clock::time_point deadline,
                                          SearchStats &stats) {
    CandidateResult result;
    result.schedule_name = "shared_radix_" + std::to_string(1 << radix_bits);

    int64_t B = 1LL << radix_bits;
    if (B > spec.value_limit) return result;

    std::unordered_set<int64_t> committed(spec.starting_values.begin(), spec.starting_values.end());
    std::vector<int64_t> committed_vec(spec.starting_values.begin(), spec.starting_values.end());
    std::vector<Producer> all_prods;

    ForwardPool pool;
    expand_forward_pool(pool, committed_vec, spec.targets, spec.value_limit,
                        3000, deadline, stats);

    // Pre-materialize 1..B/2 (signed digits) and powers of B up to limit
    std::vector<int64_t> radix_hubs;
    for (int64_t d = 1; d <= B / 2 && d <= spec.value_limit; ++d) {
        radix_hubs.push_back(d);
    }
    for (int64_t p = B; p <= spec.value_limit; ) {
        radix_hubs.push_back(p);
        if (p > spec.value_limit / B) break;
        p *= B;
    }

    for (int64_t h : radix_hubs) {
        if (committed.count(h)) continue;
        BidirectionalResolver resolver(pool, committed, spec.value_limit, deadline, stats);
        auto plan = resolver.resolve(h, 1);
        if (!plan.ok) plan = resolver.binary_fallback(h);
        if (plan.ok) {
            for (const auto &pr : plan.producers) {
                if (committed.insert(pr.v).second) {
                    committed_vec.push_back(pr.v);
                    all_prods.push_back(pr);
                    pool.add_committed(pr.v);
                }
            }
        }
    }
    pool.rebuild_indices();

    // Synthesize each target in ascending order using Horner's method in signed radix B
    std::vector<int64_t> sorted_t = spec.targets;
    std::sort(sorted_t.begin(), sorted_t.end());
    sorted_t.erase(std::unique(sorted_t.begin(), sorted_t.end()), sorted_t.end());

    for (int64_t t : sorted_t) {
        if (committed.count(t)) continue;

        // First try standard bidirectional resolver (might beat Horner if targets are close)
        BidirectionalResolver resolver(pool, committed, spec.value_limit, deadline, stats);
        auto best_plan = resolver.resolve(t, 1);

        // Now try signed radix-B Horner plan: t = (...((d_k * B + d_{k-1}) * B + ... ) + d_0)
        {
            std::vector<int64_t> digits;
            int64_t cur = t;
            bool ok_digits = true;
            while (cur > 0) {
                int64_t r = cur % B;
                if (r > B / 2 && cur + (B - r) <= spec.value_limit) {
                    digits.push_back(r - B);  // negative digit in [-B/2+1, -1]
                    cur = (cur / B) + 1;
                } else {
                    digits.push_back(r);
                    cur = cur / B;
                }
                if (digits.size() > 64) {
                    ok_digits = false;
                    break;
                }
            }
            if (ok_digits && !digits.empty() && digits.back() > 0) {
                std::unordered_set<int64_t> built = committed;
                std::vector<Producer> hprods;
                int64_t acc = digits.back();
                bool ok_h = built.count(acc) > 0;
                for (int i = static_cast<int>(digits.size()) - 2; i >= 0 && ok_h; --i) {
                    // Multiply acc by B
                    int64_t nxt = 0;
                    if (!apply_op(acc, '*', B, spec.value_limit, nxt)) {
                        ok_h = false;
                        break;
                    }
                    if (built.insert(nxt).second) {
                        hprods.push_back(Producer{nxt, '*', acc, B});
                    }
                    acc = nxt;
                    int64_t d = digits[i];
                    if (d != 0) {
                        char op = (d > 0) ? '+' : '-';
                        int64_t abs_d = std::abs(d);
                        if (!built.count(abs_d)) {
                            ok_h = false;
                            break;
                        }
                        if (!apply_op(acc, op, abs_d, spec.value_limit, nxt)) {
                            ok_h = false;
                            break;
                        }
                        if (built.insert(nxt).second) {
                            hprods.push_back(Producer{nxt, op, acc, abs_d});
                        }
                        acc = nxt;
                    }
                }
                if (ok_h && acc == t) {
                    SynthesisPlan hplan;
                    hplan.ok = true;
                    hplan.cost = static_cast<int>(hprods.size());
                    hplan.producers = std::move(hprods);
                    if (!best_plan.ok || hplan.cost < best_plan.cost) {
                        best_plan = std::move(hplan);
                    }
                }
            }
        }

        if (best_plan.ok) {
            for (const auto &pr : best_plan.producers) {
                if (committed.insert(pr.v).second) {
                    committed_vec.push_back(pr.v);
                    all_prods.push_back(pr);
                    pool.add_committed(pr.v);
                }
            }
        }
    }

    auto pruned = prune_dag(spec.starting_values, spec.targets, all_prods);
    if (verify_dag(spec.starting_values, spec.targets, spec.value_limit, pruned)) {
        result.producers = std::move(pruned);
        result.shared_hubs = extract_shared_hubs(spec.starting_values, result.producers);
        result.dag_cost = static_cast<int>(result.producers.size());
        result.hash = hash_producers(result.producers);
    }
    return result;
}

// ============================================================================
// Input Parsing & JSON Output
// ============================================================================

InputSpec parse_stdin() {
    InputSpec spec;
    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.empty()) continue;
        std::istringstream iss(line);
        std::string key;
        if (!(iss >> key)) continue;
        if (key == "value_limit") {
            iss >> spec.value_limit;
        } else if (key == "budget_ms") {
            iss >> spec.budget_ms;
        } else if (key == "mode") {
            iss >> spec.mode;
        } else if (key == "max_candidates") {
            iss >> spec.max_candidates;
        } else if (key == "starting_values") {
            int64_t v = 0;
            while (iss >> v) spec.starting_values.push_back(v);
        } else if (key == "targets") {
            int64_t v = 0;
            while (iss >> v) spec.targets.push_back(v);
        }
    }
    if (spec.max_candidates < 1) spec.max_candidates = 1;
    if (spec.budget_ms < 50) spec.budget_ms = 50;
    return spec;
}

void emit_json(const std::vector<CandidateResult> &candidates,
               const SearchStats &stats,
               double cpu_seconds,
               const std::string &status) {
    std::cout << "{\n";
    std::cout << "  \"status\": \"" << status << "\",\n";
    std::cout << "  \"cpu_seconds\": " << std::fixed << std::setprecision(6) << cpu_seconds << ",\n";
    std::cout << "  \"forward_states\": " << stats.forward_states << ",\n";
    std::cout << "  \"backward_obligations\": " << stats.backward_obligations << ",\n";
    std::cout << "  \"mitm_hits\": " << stats.mitm_hits << ",\n";
    std::cout << "  \"candidates\": [\n";
    for (size_t i = 0; i < candidates.size(); ++i) {
        const auto &c = candidates[i];
        std::cout << "    {\n";
        std::cout << "      \"schedule\": \"" << c.schedule_name << "\",\n";
        std::cout << "      \"dag_cost\": " << c.dag_cost << ",\n";
        std::cout << "      \"hash\": \"" << std::hex << std::setw(16) << std::setfill('0') << c.hash << std::dec << "\",\n";
        std::cout << "      \"shared_hubs\": [";
        for (size_t h = 0; h < c.shared_hubs.size(); ++h) {
            if (h > 0) std::cout << ", ";
            std::cout << c.shared_hubs[h];
        }
        std::cout << "],\n";
        std::cout << "      \"producers\": [";
        for (size_t p = 0; p < c.producers.size(); ++p) {
            if (p > 0) std::cout << ", ";
            const auto &pr = c.producers[p];
            std::cout << "[" << pr.v << ", \"" << pr.op << "\", " << pr.a << ", " << pr.b << "]";
        }
        std::cout << "]\n";
        std::cout << "    }" << (i + 1 < candidates.size() ? "," : "") << "\n";
    }
    std::cout << "  ]\n";
    std::cout << "}\n";
}

}  // namespace

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);

    auto t_start = Clock::now();
    InputSpec spec = parse_stdin();
    SearchStats stats;

    if (spec.starting_values.empty() || spec.targets.empty() || spec.value_limit < 1) {
        double secs = std::chrono::duration<double>(Clock::now() - t_start).count();
        emit_json({}, stats, secs, "invalid_input");
        return 0;
    }

    auto global_deadline = t_start + std::chrono::milliseconds(spec.budget_ms);

    std::vector<CandidateResult> pool_candidates;
    std::unordered_set<uint64_t> seen_hashes;

    auto register_candidate = [&](CandidateResult &&cr) {
        if (cr.producers.empty()) {
            // Valid only if all targets are already in starting_values
            if (!verify_dag(spec.starting_values, spec.targets, spec.value_limit, cr.producers)) {
                return;
            }
        }
        if (seen_hashes.insert(cr.hash).second) {
            pool_candidates.push_back(std::move(cr));
        }
    };

    // 1. Tiny exact/beam search when value_limit is small or mode == "tiny"
    if (spec.mode == "tiny" || (spec.value_limit <= 512 && spec.targets.size() <= 10)) {
        auto tiny_dl = t_start + std::chrono::milliseconds(spec.budget_ms * 7 / 10);
        auto tiny_res = solve_tiny_beam(spec, tiny_dl, stats);
        for (auto &cr : tiny_res) register_candidate(std::move(cr));
    }

    // 2. Round 1: Initial forward pool & shared hub discovery
    int max_fwd = (spec.budget_ms >= 800) ? 12000 : (spec.budget_ms >= 300 ? 6000 : 3000);
    ForwardPool init_pool;
    auto init_dl = t_start + std::chrono::milliseconds(std::max<int64_t>(30, spec.budget_ms / 5));
    expand_forward_pool(init_pool, spec.starting_values, spec.targets, spec.value_limit,
                        max_fwd, init_dl, stats);
    auto discovered_hubs = discover_shared_hubs(spec, init_pool);

    // Prepare target orders
    std::vector<int64_t> asc_targets = spec.targets;
    std::sort(asc_targets.begin(), asc_targets.end());
    asc_targets.erase(std::unique(asc_targets.begin(), asc_targets.end()), asc_targets.end());

    // Schedule A: Ascending targets (no pre-hubs)
    if (Clock::now() < global_deadline) {
        auto dl = t_start + std::chrono::milliseconds(spec.budget_ms * 4 / 10);
        register_candidate(run_assembly_schedule(
            spec, "ascending_mitm", asc_targets, {}, max_fwd / 2, 2, dl, stats));
    }

    // Schedule B: Hub-reinforced ascending (great for shared / multiplicative / mixed)
    if (!discovered_hubs.empty() && Clock::now() < global_deadline) {
        auto dl = t_start + std::chrono::milliseconds(spec.budget_ms * 6 / 10);
        register_candidate(run_assembly_schedule(
            spec, "hub_reinforced_asc", asc_targets, discovered_hubs, max_fwd / 2, 2, dl, stats));
    }

    // Schedule C: Greedy MST / nearest-neighbor MITM
    if (Clock::now() < global_deadline) {
        auto dl = t_start + std::chrono::milliseconds(spec.budget_ms * 8 / 10);
        register_candidate(run_greedy_mst_schedule(
            spec, (spec.mode == "shared" || spec.mode == "multiplicative") ? discovered_hubs : std::vector<int64_t>{},
            max_fwd / 2, 2, dl, stats));
    }

    // Schedule D: Shared-Base Signed Radix (B=16, B=64, B=256 — great for independent / mixed!)
    if (spec.value_limit >= 64 && Clock::now() < global_deadline) {
        register_candidate(run_shared_radix_schedule(spec, 4, global_deadline, stats));
    }
    if (spec.value_limit >= 256 && Clock::now() < global_deadline) {
        register_candidate(run_shared_radix_schedule(spec, 6, global_deadline, stats));
    }
    if (spec.value_limit >= 65536 && spec.targets.size() >= 12 && Clock::now() < global_deadline) {
        register_candidate(run_shared_radix_schedule(spec, 8, global_deadline, stats));
    }

    // Guarantee at least one verified candidate even if budget was extremely tight
    if (pool_candidates.empty()) {
        auto extra_dl = Clock::now() + std::chrono::milliseconds(200);
        register_candidate(run_assembly_schedule(
            spec, "fallback_asc", asc_targets, {}, 1500, 1, extra_dl, stats));
    }

    // Sort by dag_cost ascending and cap at max_candidates
    std::sort(pool_candidates.begin(), pool_candidates.end(),
              [](const CandidateResult &a, const CandidateResult &b) {
                  if (a.dag_cost != b.dag_cost) return a.dag_cost < b.dag_cost;
                  return a.hash < b.hash;
              });
    if (static_cast<int>(pool_candidates.size()) > spec.max_candidates) {
        pool_candidates.resize(spec.max_candidates);
    }

    double cpu_seconds = std::chrono::duration<double>(Clock::now() - t_start).count();
    std::string status = pool_candidates.empty() ? "failed" : "ok";
    emit_json(pool_candidates, stats, cpu_seconds, status);
    return 0;
}
