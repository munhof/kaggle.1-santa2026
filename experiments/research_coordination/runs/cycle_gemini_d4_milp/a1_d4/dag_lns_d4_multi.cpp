// Multi-Target D4 Cluster DAG-LNS engine for Santa 2026 (The Elf Calculator).
// Extends dag_lns_d4.cpp with:
//   - Paired-auxiliary and coupled multi-target D4 destroy/reconstruct (D4_PAIR, D4_REGION)
//   - Enhanced shared-hub discovery across multi-target D4 regions
//   - Bank emission mode (ENABLE_PLATEAU / PERTURB_DELTA) emitting strictly improving
//     AND diverse equal-cost / +1 / +delta DAGs with distinct signatures for Guided MILP
//   - Preserves C3 materialization fix, downstream cycle protection, and __int128 safety.
// Compiles cleanly with: g++ -O3 -std=c++20 -o dag_lns_d4_multi dag_lns_d4_multi.cpp
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <ctime>
#include <deque>
#include <iomanip>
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

using Int = int64_t;
using i128 = __int128_t;

struct Recipe {
    char op = 0;
    Int a = 0;
    Int b = 0;
};

struct Config {
    double seconds = 5.0;
    uint64_t seed = 42;
    int max_cluster_size = 4;
    int beam_width = 16;
    int max_depth = 10;
    int max_dict_entries = 120000;
    int max_layer1_anchors = 64;
    int max_hub_candidates = 16;
    int max_candidates_emit = 40;
    int max_plateau_states = 24;
    int tabu_size = 64;
    double lambda_targets = 1.5;
    double lambda_private = 0.5;
    double penalty_lambda = 0.0;
    int perturb_delta = 0;
    std::string penalty_mode = "none"; // "none", "hubs", "frequent", "random"
    bool enable_d1 = true;
    bool enable_d2 = true;
    bool enable_d3 = true;
    bool enable_d4 = false;
    bool enable_d4_multi = false;
    bool d4_multi_explicit = false;
    bool enable_hubs = true;
    bool enable_division = true;
    bool enable_plateau = false;
};

struct Stats {
    uint64_t iterations = 0;
    uint64_t clusters_evaluated = 0;
    uint64_t d1_tries = 0;
    uint64_t d2_tries = 0;
    uint64_t d3_tries = 0;
    uint64_t d4_tries = 0;
    uint64_t d4_multi_tries = 0;
    uint64_t candidates_generated = 0;
    uint64_t invalid_arithmetic = 0;
    uint64_t invalid_cycle = 0;
    uint64_t invalid_missing_dep = 0;
    uint64_t pruned_safe_bound = 0;
    uint64_t pruned_budget = 0;
    uint64_t valid_no_improvement = 0;
    uint64_t structural_improvements = 0;
    uint64_t states_visited = 0;
    uint64_t plateau_moves = 0;
    uint64_t uphill_moves = 0;
    uint64_t tabu_rejections = 0;
    uint64_t internal_restarts = 0;
    uint64_t division_candidates = 0;
    uint64_t division_improvements = 0;
    uint64_t hub_candidates = 0;
    uint64_t hub_improvements = 0;
    uint64_t dict_builds = 0;
    uint64_t dict_layer0_sum = 0;
    uint64_t dict_layer1_sum = 0;
    uint64_t dict_capped = 0;
    uint64_t order_wins_hardest = 0;
    uint64_t order_wins_easiest = 0;
    uint64_t order_wins_random = 0;
    int initial_dag_nodes = 0;
    int best_dag_nodes = 0;
    int penalized_count = 0;
    double cpu_seconds = 0.0;
};

static inline bool safe_apply(char op, Int a, Int b, Int limit, Int &out) {
    if (a <= 0 || b <= 0 || a > limit || b > limit) return false;
    if (op == '+') {
        i128 r = (i128)a + (i128)b;
        if (r <= 0 || r > (i128)limit) return false;
        out = (Int)r;
        return true;
    }
    if (op == '-') {
        if (a <= b) return false;
        Int r = a - b;
        if (r <= 0 || r > limit) return false;
        out = r;
        return true;
    }
    if (op == '*') {
        i128 r = (i128)a * (i128)b;
        if (r <= 0 || r > (i128)limit) return false;
        out = (Int)r;
        return true;
    }
    if (op == '/') {
        if (b <= 0 || a % b != 0) return false;
        Int r = a / b;
        if (r <= 0 || r > limit) return false;
        out = r;
        return true;
    }
    return false;
}

static inline Int isqrt_exact(Int x) {
    if (x < 4) return 0;
    Int r = (Int)std::sqrt((long double)x);
    while ((i128)(r + 1) * (i128)(r + 1) <= (i128)x) r++;
    while ((i128)r * (i128)r > (i128)x) r--;
    return ((i128)r * (i128)r == (i128)x) ? r : 0;
}

static inline uint64_t splitmix64(uint64_t x) {
    x += 0x9e3779b97f4a7c15ULL;
    x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
    x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
    return x ^ (x >> 31);
}

static inline uint64_t canon_recipe_hash(Int v, const Recipe &r) {
    Int a = r.a, b = r.b;
    if ((r.op == '+' || r.op == '*') && a > b) std::swap(a, b);
    uint64_t rh = splitmix64((uint64_t)v);
    rh ^= splitmix64((uint64_t)(unsigned char)r.op * 0x100000001b3ULL);
    rh ^= splitmix64((uint64_t)a + 0x9e3779b97f4a7c15ULL);
    rh ^= splitmix64((uint64_t)b + 0x517cc1b727220a95ULL);
    return rh;
}

static inline uint64_t dag_signature(const std::vector<Int> &order,
                                     const std::unordered_map<Int, Recipe> &recs) {
    std::vector<Int> vals = order;
    std::sort(vals.begin(), vals.end());
    uint64_t h = 0x243f6a8885a308d3ULL ^ (uint64_t)vals.size();
    for (Int v : vals) {
        h = splitmix64(h ^ canon_recipe_hash(v, recs.at(v)));
    }
    return h;
}

static std::unordered_set<uint64_t> build_recipe_hash_set(const std::vector<Int> &order,
                                                          const std::unordered_map<Int, Recipe> &recs) {
    std::unordered_set<uint64_t> s;
    s.reserve(order.size() * 2);
    for (Int v : order) {
        s.insert(canon_recipe_hash(v, recs.at(v)));
    }
    return s;
}

static double jaccard_distance(const std::unordered_set<uint64_t> &r1,
                               const std::unordered_set<uint64_t> &r2) {
    if (r1.empty() && r2.empty()) return 0.0;
    size_t inter = 0;
    for (uint64_t h : r1) {
        if (r2.count(h)) inter++;
    }
    size_t uni = r1.size() + r2.size() - inter;
    return uni ? (1.0 - (double)inter / (double)uni) : 0.0;
}

struct ClosureResult {
    bool ok = false;
    bool has_cycle = false;
    bool missing_dep = false;
    bool bad_arith = false;
    std::vector<Int> order;
};

static ClosureResult live_closure(const std::unordered_set<Int> &seeds,
                                  const std::vector<Int> &targets,
                                  const std::unordered_map<Int, Recipe> &recs,
                                  Int limit) {
    ClosureResult res;
    std::unordered_set<Int> done = seeds;
    std::unordered_set<Int> active;
    struct Frame {
        Int v;
        bool closing;
    };
    std::vector<Frame> st;
    st.reserve(targets.size() * 4);
    for (auto it = targets.rbegin(); it != targets.rend(); ++it) {
        if (!done.count(*it)) st.push_back({*it, false});
    }
    while (!st.empty()) {
        Frame f = st.back();
        st.pop_back();
        if (done.count(f.v)) continue;
        if (f.closing) {
            active.erase(f.v);
            done.insert(f.v);
            res.order.push_back(f.v);
            continue;
        }
        if (active.count(f.v)) {
            res.has_cycle = true;
            return res;
        }
        auto it = recs.find(f.v);
        if (it == recs.end()) {
            res.missing_dep = true;
            return res;
        }
        Int check = 0;
        if (!safe_apply(it->second.op, it->second.a, it->second.b, limit, check) || check != f.v) {
            res.bad_arith = true;
            return res;
        }
        active.insert(f.v);
        st.push_back({f.v, true});
        if (!done.count(it->second.b)) st.push_back({it->second.b, false});
        if (!done.count(it->second.a)) st.push_back({it->second.a, false});
    }
    res.ok = true;
    return res;
}

struct FastIndex {
    std::vector<Int> keys;
    std::vector<int> ids;
    std::vector<size_t> used;
    size_t mask = 0;

    explicit FastIndex(int bits = 19)
        : keys(size_t(1) << bits, 0), ids(size_t(1) << bits, -1), mask((size_t(1) << bits) - 1) {
        used.reserve(1 << 16);
    }

    inline size_t slot(Int v) const {
        uint64_t h = (uint64_t)v * 0x9e3779b97f4a7c15ULL;
        h ^= h >> 31;
        size_t i = (size_t)h & mask;
        while (keys[i] != 0 && keys[i] != v) {
            i = (i + 1) & mask;
        }
        return i;
    }

    inline int get(Int v) const {
        if (v <= 0) return -1;
        size_t i = slot(v);
        return keys[i] == v ? ids[i] : -1;
    }

    inline bool insert(Int v, int id) {
        if (v <= 0 || used.size() * 4 >= keys.size() * 3) return false;
        size_t i = slot(v);
        if (keys[i] == v) return false;
        keys[i] = v;
        ids[i] = id;
        used.push_back(i);
        return true;
    }

    void clear() {
        for (size_t i : used) {
            keys[i] = 0;
            ids[i] = -1;
        }
        used.clear();
    }
};

struct DictEntry {
    Int v = 0;
    int a_idx = -1;
    int b_idx = -1;
    char op = 0;
    int cost = 0;
};

struct LiveDictionary {
    Int limit = 0;
    int max_entries = 120000;
    int max_anchors = 64;
    FastIndex index{19};
    std::vector<DictEntry> entries;
    std::array<std::vector<std::pair<Int, int>>, 2> sorted_by_cost;
    int n0 = 0;
    int n1 = 0;
    bool capped = false;

    explicit LiveDictionary(Int lim, int max_ent, int max_anc)
        : limit(lim), max_entries(max_ent), max_anchors(max_anc) {
        entries.reserve(std::min(max_ent, 131072));
    }

    inline bool add(Int v, int ai, int bi, char op, int cost,
                    const std::unordered_set<uint64_t> *forbid_recs = nullptr) {
        if (v <= 0 || v > limit) return false;
        if (cost > 0 && forbid_recs != nullptr && ai >= 0 && bi >= 0) {
            if (forbid_recs->count(canon_recipe_hash(v, {op, entries[ai].v, entries[bi].v}))) {
                return false;
            }
        }
        if ((int)entries.size() >= max_entries) {
            capped = true;
            return false;
        }
        int id = (int)entries.size();
        if (!index.insert(v, id)) return false;
        entries.push_back({v, ai, bi, op, cost});
        return true;
    }

    inline void combine(int i, int j, int cost,
                        const std::unordered_set<uint64_t> *forbid_recs = nullptr) {
        Int a = entries[i].v;
        Int b = entries[j].v;
        Int out = 0;
        if (safe_apply('+', a, b, limit, out)) add(out, i, j, '+', cost, forbid_recs);
        if (a != b) {
            if (a > b) {
                if (safe_apply('-', a, b, limit, out)) add(out, i, j, '-', cost, forbid_recs);
            } else {
                if (safe_apply('-', b, a, limit, out)) add(out, j, i, '-', cost, forbid_recs);
            }
        }
        if (safe_apply('*', a, b, limit, out)) add(out, i, j, '*', cost, forbid_recs);
        if (a >= b && a % b == 0) {
            if (safe_apply('/', a, b, limit, out)) add(out, i, j, '/', cost, forbid_recs);
        } else if (b > a && b % a == 0) {
            if (safe_apply('/', b, a, limit, out)) add(out, j, i, '/', cost, forbid_recs);
        }
    }

    void build(const std::vector<Int> &layer0_values,
               Stats &stats,
               const std::unordered_set<uint64_t> *forbid_recs = nullptr) {
        index.clear();
        entries.clear();
        sorted_by_cost[0].clear();
        sorted_by_cost[1].clear();
        capped = false;

        std::vector<Int> uniq = layer0_values;
        std::sort(uniq.begin(), uniq.end());
        uniq.erase(std::unique(uniq.begin(), uniq.end()), uniq.end());

        for (Int v : uniq) {
            add(v, -1, -1, 0, 0, nullptr);
        }
        n0 = (int)entries.size();

        std::vector<int> anchors;
        if (n0 <= max_anchors) {
            anchors.resize(n0);
            std::iota(anchors.begin(), anchors.end(), 0);
        } else {
            int small_k = std::min(n0, max_anchors * 2 / 3);
            for (int i = 0; i < small_k; ++i) anchors.push_back(i);
            int rem = max_anchors - small_k;
            if (rem > 0) {
                int span = n0 - small_k;
                for (int k = 0; k < rem; ++k) {
                    int idx = small_k + (int)((int64_t)k * span / rem);
                    anchors.push_back(idx);
                }
            }
        }

        for (size_t ii = 0; ii < anchors.size() && !capped; ++ii) {
            int i = anchors[ii];
            for (size_t jj = 0; jj <= ii && !capped; ++jj) {
                combine(i, anchors[jj], 1, forbid_recs);
            }
        }
        int tiny_k = std::min(n0, 16);
        for (int i = 0; i < n0 && !capped; ++i) {
            for (int j = 0; j < tiny_k && !capped; ++j) {
                combine(i, j, 1, forbid_recs);
            }
        }
        n1 = (int)entries.size();

        sorted_by_cost[0].reserve(n0);
        sorted_by_cost[1].reserve(n1 - n0);
        for (int i = 0; i < n0; ++i) sorted_by_cost[0].push_back({entries[i].v, i});
        for (int i = n0; i < n1; ++i) sorted_by_cost[1].push_back({entries[i].v, i});
        std::sort(sorted_by_cost[0].begin(), sorted_by_cost[0].end());
        std::sort(sorted_by_cost[1].begin(), sorted_by_cost[1].end());

        stats.dict_builds++;
        stats.dict_layer0_sum += (uint64_t)n0;
        stats.dict_layer1_sum += (uint64_t)(n1 - n0);
        if (capped) stats.dict_capped++;
    }

    void materialize(int idx, std::unordered_map<Int, Recipe> &out_recs) const {
        if (idx < 0 || entries[idx].cost == 0) return;
        Int v = entries[idx].v;
        if (out_recs.count(v)) return;
        int ai = entries[idx].a_idx;
        int bi = entries[idx].b_idx;
        materialize(ai, out_recs);
        materialize(bi, out_recs);
        out_recs[v] = {entries[idx].op, entries[ai].v, entries[bi].v};
    }
};

struct BackLink {
    int factor = -1;
    int atom = -1;
    char kind = '+';
    bool used_division = false;
};

struct BackState {
    Int v = 0;
    int cost = 0;
    int parent = -1;
    BackLink link;
    double rank = 0.0;
};

struct SingleRepairResult {
    bool found = false;
    bool used_division = false;
    int cost = 1000000;
    std::unordered_map<Int, Recipe> new_recipes;
    std::vector<Int> visited_frontier;
};

static SingleRepairResult backward_search(const LiveDictionary &d,
                                          Int target,
                                          int max_cost,
                                          const Config &cfg,
                                          const std::unordered_set<Int> &penalized_vals,
                                          bool collect_frontier,
                                          Stats &stats,
                                          const std::unordered_set<uint64_t> *forbid_recs = nullptr) {
    SingleRepairResult res;
    int tid = d.index.get(target);
    if (tid >= 0) {
        bool allowed = true;
        if (forbid_recs != nullptr && d.entries[tid].cost > 0) {
            int ai = d.entries[tid].a_idx;
            int bi = d.entries[tid].b_idx;
            if (ai >= 0 && bi >= 0 &&
                forbid_recs->count(canon_recipe_hash(target, {d.entries[tid].op, d.entries[ai].v, d.entries[bi].v}))) {
                allowed = false;
            }
        }
        if (allowed && d.entries[tid].cost <= max_cost) {
            res.found = true;
            res.cost = d.entries[tid].cost;
            d.materialize(tid, res.new_recipes);
            res.used_division = (d.entries[tid].op == '/');
            return res;
        }
    }
    if (max_cost <= 0) return res;

    std::vector<BackState> history;
    history.reserve(cfg.beam_width * cfg.max_depth + 32);
    history.push_back({target, 0, -1, {}, 0.0});

    std::unordered_map<Int, int> visited;
    visited.reserve(cfg.beam_width * cfg.max_depth * 2 + 64);
    visited[target] = 0;

    int best_cost = max_cost + 1;
    double best_score = 1e18;
    int best_end = -1;
    int best_term = -1;
    bool best_used_div = false;

    auto expr_cost = [&](int id) -> int {
        return id < 0 ? 0 : 1 + d.entries[id].cost;
    };

    auto val_penalty = [&](Int v) -> double {
        return (cfg.penalty_lambda > 0.0 && penalized_vals.count(v)) ? cfg.penalty_lambda : 0.0;
    };

    std::vector<int> front{0};
    std::vector<BackState> next_front;
    next_front.reserve(cfg.beam_width + 4);

    auto is_forbidden_top = [&](int p, Int v, int factor, int atom, char kind) -> bool {
        if (forbid_recs == nullptr || p != 0) return false;
        Int pval = history[p].v;
        if (kind == '*' && factor >= 0) {
            return forbid_recs->count(canon_recipe_hash(pval, {'*', v, d.entries[factor].v})) > 0;
        }
        if (kind == '/' && factor >= 0) {
            return forbid_recs->count(canon_recipe_hash(pval, {'/', v, d.entries[factor].v})) > 0;
        }
        if (factor < 0 && atom >= 0) {
            Int aval = d.entries[atom].v;
            if (kind == '+') return forbid_recs->count(canon_recipe_hash(pval, {'+', v, aval})) > 0;
            if (kind == '-') return forbid_recs->count(canon_recipe_hash(pval, {'-', v, aval})) > 0;
            if (kind == 'r') return forbid_recs->count(canon_recipe_hash(pval, {'-', aval, v})) > 0;
        }
        return false;
    };

    auto offer = [&](int p, Int v, int factor, int atom, char kind, bool is_div) {
        if (v <= 0 || v > d.limit) return;
        if (is_forbidden_top(p, v, factor, atom, kind)) return;
        int step_cost = 0;
        if (kind == '*' || kind == '/') {
            step_cost = expr_cost(factor);
        } else {
            step_cost = expr_cost(factor) + expr_cost(atom);
        }
        int cost = history[p].cost + step_cost;
        if (cost > max_cost) return;

        double pen = val_penalty(v);
        if (factor >= 0) pen += val_penalty(d.entries[factor].v);
        if (atom >= 0) pen += val_penalty(d.entries[atom].v);

        bool div_flag = is_div || history[p].link.used_division;
        int hit = d.index.get(v);
        if (hit >= 0) {
            int total = cost + d.entries[hit].cost;
            double total_score = (double)total + pen;
            if (total <= max_cost && (total_score < best_score - 1e-9 ||
                                      (std::abs(total_score - best_score) <= 1e-9 && total < best_cost))) {
                best_cost = total;
                best_score = total_score;
                best_end = (int)history.size();
                best_term = hit;
                best_used_div = div_flag || (d.entries[hit].op == '/');
                history.push_back({v, cost, p, {factor, atom, kind, div_flag}, 0.0});
                if (best_used_div) stats.division_candidates++;
            }
            return;
        }
        // Safe lower bound: at least 2 more operations needed since v is not in Layer 0/1.
        if (cost + 2 > max_cost || (cfg.penalty_lambda == 0.0 && cost + 2 >= best_cost)) {
            stats.pruned_safe_bound++;
            return;
        }
        if (!is_div && v >= history[p].v) return;
        if (is_div && history[p].cost > 2) return;

        double rank = (double)cost + pen + 0.20 * std::log2((double)v + 1.0);
        if ((int)next_front.size() >= cfg.beam_width && rank >= next_front.back().rank) {
            stats.pruned_budget++;
            return;
        }
        auto itv = visited.find(v);
        if (itv != visited.end() && itv->second <= cost) return;
        for (auto it = next_front.begin(); it != next_front.end(); ++it) {
            if (it->v == v) {
                if (it->cost <= cost) return;
                next_front.erase(it);
                break;
            }
        }
        BackState s{v, cost, p, {factor, atom, kind, div_flag}, rank};
        auto pos = std::upper_bound(next_front.begin(), next_front.end(), rank,
                                    [](double r, const BackState &x) { return r < x.rank; });
        next_front.insert(pos, s);
        if ((int)next_front.size() > cfg.beam_width) next_front.pop_back();
    };

    std::vector<int> div_indices;
    if (cfg.enable_division) {
        int lim0 = std::min(d.n0, 48);
        for (int i = 0; i < lim0; ++i) {
            if (d.entries[i].v >= 2) div_indices.push_back(i);
        }
        for (const auto &[val, idx] : d.sorted_by_cost[1]) {
            if (val > 128) break;
            if (val >= 2) div_indices.push_back(idx);
            if ((int)div_indices.size() >= 96) break;
        }
    }

    for (int depth = 0; depth < cfg.max_depth && !front.empty(); ++depth) {
        next_front.clear();
        for (int p : front) {
            if (history[p].cost + 1 > max_cost) continue;
            if (cfg.penalty_lambda == 0.0 && history[p].cost + 1 >= best_cost) continue;
            Int v = history[p].v;

            // 1. Nearest neighbors in Layer 0 and Layer 1
            for (int c = 0; c < 2; ++c) {
                const auto &arr = d.sorted_by_cost[c];
                if (arr.empty()) continue;
                auto it = std::lower_bound(arr.begin(), arr.end(), std::make_pair(v, -1));
                int base = (int)(it - arr.begin());
                for (int k = -4; k <= 4; ++k) {
                    int pos = base + k;
                    if (pos < 0 || pos >= (int)arr.size()) continue;
                    Int a = arr[pos].first;
                    int id = arr[pos].second;
                    if (a == v) continue;
                    if (v > a) {
                        offer(p, v - a, -1, id, '+', false);
                    } else {
                        offer(p, a - v, -1, id, 'r', false);
                    }
                }
            }

            // 2. Direct hits and signed quotient/remainder
            int scan_limit = std::min(d.n1, d.n0 + 256);
            for (int i = 0; i < scan_limit; ++i) {
                Int a = d.entries[i].v;
                if (a <= 0) continue;

                if (v > a) {
                    Int diff = v - a;
                    if (d.index.get(diff) >= 0) offer(p, diff, -1, i, '+', false);
                } else if (a > v) {
                    Int diff = a - v;
                    if (d.index.get(diff) >= 0) offer(p, diff, -1, i, 'r', false);
                }
                Int sum = 0;
                if (safe_apply('+', v, a, d.limit, sum)) {
                    if (d.index.get(sum) >= 0) offer(p, sum, -1, i, '-', false);
                }

                if (a == 1) continue;

                if (a < v) {
                    Int q = v / a;
                    Int r = v % a;
                    if (r == 0) {
                        offer(p, q, i, -1, '*', false);
                    } else {
                        int rid = d.index.get(r);
                        if (rid >= 0) offer(p, q, i, rid, '+', false);
                        Int ar = a - r;
                        if (ar <= d.limit - v) {
                            int rid2 = d.index.get(ar);
                            if (rid2 >= 0) offer(p, q + 1, i, rid2, '-', false);
                        }
                    }
                }

                if (i < d.n0 && a < v && v / a > 16) {
                    Int q = v / a;
                    const auto &arr0 = d.sorted_by_cost[0];
                    auto it = std::lower_bound(arr0.begin(), arr0.end(), std::make_pair(q, -1));
                    int base = (int)(it - arr0.begin());
                    for (int k = -1; k <= 1; ++k) {
                        int pos = base + k;
                        if (pos < 0 || pos >= (int)arr0.size()) continue;
                        Int b = arr0[pos].first;
                        Int mul = 0;
                        if (!safe_apply('*', a, b, d.limit, mul) || mul == v) continue;
                        int mid = d.index.get(mul);
                        if (mid >= 0) {
                            if (mul < v)
                                offer(p, v - mul, -1, mid, '+', false);
                            else
                                offer(p, mul - v, -1, mid, 'r', false);
                        }
                    }
                }
            }

            // 3. Exact-division backward expansion: v = u / d <=> u = v * d <= limit
            if (cfg.enable_division && depth <= 2) {
                for (int did : div_indices) {
                    Int dv = d.entries[did].v;
                    Int u = 0;
                    if (!safe_apply('*', v, dv, d.limit, u)) continue;
                    if (d.index.get(u) >= 0) {
                        offer(p, u, did, -1, '/', true);
                        continue;
                    }
                    bool fast_hit = false;
                    int lim0 = std::min(d.n0, 64);
                    for (int i = 0; i < lim0; ++i) {
                        Int a = d.entries[i].v;
                        if (a <= 1 || a == dv || a == v) continue;
                        if (u % a == 0) {
                            Int b = u / a;
                            if (d.index.get(b) >= 0) {
                                offer(p, u, did, -1, '/', true);
                                fast_hit = true;
                                break;
                            }
                        }
                    }
                    if (!fast_hit && depth == 0 && d.entries[did].cost == 0) {
                        const auto &arr0 = d.sorted_by_cost[0];
                        auto it = std::lower_bound(arr0.begin(), arr0.end(), std::make_pair(u, -1));
                        int base = (int)(it - arr0.begin());
                        for (int k = -1; k <= 1; ++k) {
                            int pos = base + k;
                            if (pos < 0 || pos >= (int)arr0.size()) continue;
                            Int x = arr0[pos].first;
                            if (x == u) continue;
                            Int diff = (u > x) ? (u - x) : (x - u);
                            if (d.index.get(diff) >= 0) {
                                offer(p, u, did, -1, '/', true);
                                break;
                            }
                        }
                    }
                }
            }
        }

        front.clear();
        for (const auto &s : next_front) {
            auto itv = visited.find(s.v);
            if (itv != visited.end() && itv->second <= s.cost) continue;
            visited[s.v] = s.cost;
            int idx = (int)history.size();
            history.push_back(s);
            front.push_back(idx);
        }
    }

    if (collect_frontier) {
        res.visited_frontier.reserve(visited.size());
        for (const auto &[val, c] : visited) {
            if (val != target && d.index.get(val) < 0) {
                res.visited_frontier.push_back(val);
            }
        }
    }

    if (best_end < 0) return res;

    res.found = true;
    res.cost = best_cost;
    res.used_division = best_used_div;
    d.materialize(best_term, res.new_recipes);

    int cur = best_end;
    while (cur > 0) {
        int par = history[cur].parent;
        Int cval = history[cur].v;
        Int pval = history[par].v;
        const BackLink &lk = history[cur].link;
        if (lk.factor >= 0) d.materialize(lk.factor, res.new_recipes);
        if (lk.atom >= 0) d.materialize(lk.atom, res.new_recipes);

        if (lk.kind == '*') {
            Int fval = d.entries[lk.factor].v;
            res.new_recipes[pval] = {'*', cval, fval};
        } else if (lk.kind == '/') {
            Int fval = d.entries[lk.factor].v;
            res.new_recipes[pval] = {'/', cval, fval};
        } else {
            Int prod = cval;
            if (lk.factor >= 0) {
                Int fval = d.entries[lk.factor].v;
                Int mul = 0;
                if (!safe_apply('*', cval, fval, d.limit, mul)) {
                    res.found = false;
                    return res;
                }
                // C3 FIX: if `mul` is a Layer 1 entry in `d`, materialize its recipe!
                int mid = d.index.get(mul);
                if (mid >= 0) {
                    d.materialize(mid, res.new_recipes);
                } else if (!res.new_recipes.count(mul)) {
                    res.new_recipes[mul] = {'*', cval, fval};
                }
                prod = mul;
            }
            Int aval = d.entries[lk.atom].v;
            if (lk.kind == '+') {
                res.new_recipes[pval] = {'+', prod, aval};
            } else if (lk.kind == '-') {
                res.new_recipes[pval] = {'-', prod, aval};
            } else if (lk.kind == 'r') {
                res.new_recipes[pval] = {'-', aval, prod};
            }
        }
        cur = par;
    }

    return res;
}

struct DestroyCluster {
    std::string kind;
    std::vector<Int> affected_targets;
    std::unordered_set<Int> dead_nodes;
    double priority = 0.0;
    std::unordered_set<Int> downstream;
};

struct DAGState {
    std::vector<Int> seeds_vec;
    std::unordered_set<Int> seeds;
    std::vector<Int> targets;
    std::unordered_set<Int> target_set;
    Int limit = 0;
    std::unordered_map<Int, Recipe> recipes;
    std::vector<Int> live_order;
};

static void analyze_destroy(const DAGState &dag,
                            const std::vector<Int> &removed_targets,
                            std::unordered_set<Int> &dead_out,
                            std::vector<Int> &survivor_values_out,
                            int &private_chain_len_out) {
    std::unordered_set<Int> rem_set(removed_targets.begin(), removed_targets.end());
    std::vector<Int> kept_targets;
    kept_targets.reserve(dag.targets.size());
    for (Int t : dag.targets) {
        if (!rem_set.count(t)) kept_targets.push_back(t);
    }
    ClosureResult kept = live_closure(dag.seeds, kept_targets, dag.recipes, dag.limit);
    std::unordered_set<Int> kept_set(kept.order.begin(), kept.order.end());

    dead_out.clear();
    survivor_values_out.clear();
    survivor_values_out.insert(survivor_values_out.end(), dag.seeds_vec.begin(), dag.seeds_vec.end());
    for (Int v : kept.order) survivor_values_out.push_back(v);

    std::unordered_map<Int, int> outdeg;
    for (Int v : dag.live_order) {
        const Recipe &r = dag.recipes.at(v);
        outdeg[r.a]++;
        outdeg[r.b]++;
    }
    private_chain_len_out = 0;
    for (Int v : dag.live_order) {
        if (!kept_set.count(v)) {
            dead_out.insert(v);
            if (!dag.target_set.count(v) && outdeg[v] == 1) {
                private_chain_len_out++;
            }
        }
    }
}

static std::unordered_set<Int> select_penalized_nodes(const DAGState &dag,
                                                      const Config &cfg,
                                                      std::mt19937_64 &rng) {
    std::unordered_set<Int> pen;
    if (cfg.penalty_mode == "none" || cfg.penalty_lambda <= 0.0) return pen;

    std::vector<Int> aux_nodes;
    std::unordered_map<Int, int> outdeg;
    for (Int v : dag.live_order) {
        const Recipe &r = dag.recipes.at(v);
        outdeg[r.a]++;
        outdeg[r.b]++;
        if (!dag.target_set.count(v) && !dag.seeds.count(v)) {
            aux_nodes.push_back(v);
        }
    }
    if (aux_nodes.empty()) return pen;

    int k = std::max(1, std::min((int)aux_nodes.size(), std::max(4, (int)aux_nodes.size() / 4)));

    if (cfg.penalty_mode == "hubs") {
        std::sort(aux_nodes.begin(), aux_nodes.end(), [&](Int x, Int y) {
            if (outdeg[x] != outdeg[y]) return outdeg[x] > outdeg[y];
            return x < y;
        });
        for (int i = 0; i < k; ++i) pen.insert(aux_nodes[i]);
    } else if (cfg.penalty_mode == "frequent") {
        std::unordered_map<Int, int> cone_freq;
        for (Int t : dag.targets) {
            if (dag.seeds.count(t)) continue;
            ClosureResult cl = live_closure(dag.seeds, {t}, dag.recipes, dag.limit);
            for (Int v : cl.order) cone_freq[v]++;
        }
        std::sort(aux_nodes.begin(), aux_nodes.end(), [&](Int x, Int y) {
            if (cone_freq[x] != cone_freq[y]) return cone_freq[x] > cone_freq[y];
            return x < y;
        });
        for (int i = 0; i < k; ++i) pen.insert(aux_nodes[i]);
    } else if (cfg.penalty_mode == "random") {
        std::shuffle(aux_nodes.begin(), aux_nodes.end(), rng);
        for (int i = 0; i < k; ++i) pen.insert(aux_nodes[i]);
    }
    return pen;
}

static std::vector<DestroyCluster> generate_clusters(const DAGState &dag,
                                                     const Config &cfg,
                                                     const std::unordered_set<Int> &penalized_vals,
                                                     std::mt19937_64 &rng) {
    std::vector<DestroyCluster> clusters;
    std::unordered_set<uint64_t> seen_target_sets;
    std::unordered_set<uint64_t> seen_d4_sets;

    auto cluster_key = [](std::vector<Int> ts) -> uint64_t {
        std::sort(ts.begin(), ts.end());
        uint64_t h = 0x517cc1b727220a95ULL ^ (uint64_t)ts.size();
        for (Int t : ts) h = splitmix64(h ^ (uint64_t)t);
        return h;
    };

    auto add_cluster = [&](const std::string &kind, std::vector<Int> ts) {
        std::sort(ts.begin(), ts.end());
        ts.erase(std::unique(ts.begin(), ts.end()), ts.end());
        if (ts.empty() || (int)ts.size() > cfg.max_cluster_size) return;
        uint64_t k = cluster_key(ts);
        if (!seen_target_sets.insert(k).second) return;
        DestroyCluster c;
        c.kind = kind;
        c.affected_targets = std::move(ts);
        std::vector<Int> surv;
        int priv = 0;
        analyze_destroy(dag, c.affected_targets, c.dead_nodes, surv, priv);
        if (c.dead_nodes.empty()) return;
        int pen_dead = 0;
        if (!penalized_vals.empty()) {
            for (Int v : c.dead_nodes) {
                if (penalized_vals.count(v)) pen_dead++;
            }
        }
        c.priority = (double)c.dead_nodes.size()
                   + cfg.lambda_targets * (double)c.affected_targets.size()
                   + cfg.lambda_private * (double)priv
                   + cfg.penalty_lambda * 2.0 * (double)pen_dead;
        clusters.push_back(std::move(c));
    };

    std::unordered_map<Int, std::unordered_set<Int>> target_cones;
    std::unordered_map<Int, std::vector<Int>> node_to_targets;
    for (Int t : dag.targets) {
        if (dag.seeds.count(t)) continue;
        ClosureResult cl = live_closure(dag.seeds, {t}, dag.recipes, dag.limit);
        auto &cone = target_cones[t];
        for (Int v : cl.order) {
            cone.insert(v);
            node_to_targets[v].push_back(t);
        }
    }

    if (cfg.enable_d1) {
        for (Int t : dag.targets) {
            if (!dag.seeds.count(t)) add_cluster("D1", {t});
        }
    }

    if (cfg.enable_d2) {
        for (const auto &[node, ts] : node_to_targets) {
            if (dag.seeds.count(node) || dag.target_set.count(node)) continue;
            if ((int)ts.size() >= 2 && (int)ts.size() <= cfg.max_cluster_size) {
                add_cluster("D2", ts);
            }
        }
    }

    if (cfg.enable_d3 && cfg.max_cluster_size >= 2) {
        std::vector<Int> non_seed_targets;
        for (Int t : dag.targets) {
            if (!dag.seeds.count(t)) non_seed_targets.push_back(t);
        }
        std::sort(non_seed_targets.begin(), non_seed_targets.end());
        int m = (int)non_seed_targets.size();

        for (int sz = 2; sz <= std::min(cfg.max_cluster_size, m); ++sz) {
            for (int i = 0; i + sz <= m; ++i) {
                std::vector<Int> grp(non_seed_targets.begin() + i, non_seed_targets.begin() + i + sz);
                Int lo = grp.front(), hi = grp.back();
                if (hi - lo <= 100000 || (lo > 0 && hi <= lo * 2)) {
                    add_cluster("D3", grp);
                }
            }
        }

        std::vector<std::tuple<int, Int, Int>> overlaps;
        for (int i = 0; i < m; ++i) {
            for (int j = i + 1; j < m; ++j) {
                Int ti = non_seed_targets[i], tj = non_seed_targets[j];
                int common = 0;
                const auto &ci = target_cones[ti];
                const auto &cj = target_cones[tj];
                for (Int v : ci) {
                    if (cj.count(v)) common++;
                }
                if (common > 0) overlaps.push_back({common, ti, tj});
            }
        }
        std::sort(overlaps.begin(), overlaps.end(),
                  [](const auto &x, const auto &y) { return std::get<0>(x) > std::get<0>(y); });
        int take = std::min((int)overlaps.size(), 24);
        for (int k = 0; k < take; ++k) {
            add_cluster("D3", {std::get<1>(overlaps[k]), std::get<2>(overlaps[k])});
        }

        if (m >= 2) {
            for (int i = 0; i < m; ++i) {
                for (int j = i + 1; j < m; ++j) {
                    Int g = std::gcd(non_seed_targets[i], non_seed_targets[j]);
                    if (g >= 7) add_cluster("D3", {non_seed_targets[i], non_seed_targets[j]});
                }
            }
            std::vector<Int> perm = non_seed_targets;
            for (int trial = 0; trial < 12; ++trial) {
                std::shuffle(perm.begin(), perm.end(), rng);
                int sz = 2 + (int)(rng() % std::min(cfg.max_cluster_size - 1, m - 1));
                add_cluster("D3", std::vector<Int>(perm.begin(), perm.begin() + sz));
            }
        }
    }

    if (cfg.enable_d4 || cfg.enable_d4_multi) {
        std::unordered_map<Int, size_t> consumers;
        std::unordered_map<Int, std::vector<Int>> node_consumers;
        for (Int value : dag.live_order) {
            const auto &recipe = dag.recipes.at(value);
            consumers[recipe.a]++;
            node_consumers[recipe.a].push_back(value);
            if (recipe.b != recipe.a) {
                consumers[recipe.b]++;
                node_consumers[recipe.b].push_back(value);
            }
        }

        bool bank_mode = (cfg.enable_plateau || cfg.perturb_delta > 0);

        auto add_d4_cluster = [&](const std::string &kind, std::vector<Int> roots) {
            std::vector<Int> clean_roots;
            clean_roots.reserve(roots.size());
            for (Int r : roots) {
                if (!dag.seeds.count(r) && dag.recipes.count(r)) clean_roots.push_back(r);
            }
            std::sort(clean_roots.begin(), clean_roots.end());
            clean_roots.erase(std::unique(clean_roots.begin(), clean_roots.end()), clean_roots.end());
            if (clean_roots.empty() || (int)clean_roots.size() > cfg.max_cluster_size) return;
            uint64_t k = cluster_key(clean_roots);
            if (!seen_d4_sets.insert(k).second) return;

            // Pin all roots simultaneously to measure which upstream producers disappear.
            // Every real target and every remaining producer stays fixed.
            auto pinned_seeds = dag.seeds;
            for (Int r : clean_roots) pinned_seeds.insert(r);
            auto kept = live_closure(pinned_seeds, dag.targets, dag.recipes, dag.limit);
            if (!kept.ok) return;

            std::unordered_set<Int> kept_values(kept.order.begin(), kept.order.end());
            DestroyCluster cluster;
            cluster.kind = kind;
            cluster.affected_targets = clean_roots;
            for (Int r : clean_roots) cluster.downstream.insert(r);

            for (Int value : dag.live_order) {
                if (!kept_values.count(value)) cluster.dead_nodes.insert(value);
                const auto &recipe = dag.recipes.at(value);
                if (cluster.downstream.count(recipe.a) || cluster.downstream.count(recipe.b)) {
                    cluster.downstream.insert(value);
                }
            }
            if (cluster.dead_nodes.empty()) return;
            // For strict improvement only, we need at least one removable upstream producer beyond the roots.
            if (!bank_mode && cluster.dead_nodes.size() <= clean_roots.size()) return;

            size_t total_cons = 0;
            for (Int r : clean_roots) total_cons += consumers[r];
            int pen_dead = 0;
            if (!penalized_vals.empty()) {
                for (Int v : cluster.dead_nodes) {
                    if (penalized_vals.count(v)) pen_dead++;
                }
            }
            double extra_upstream = (cluster.dead_nodes.size() > clean_roots.size())
                                        ? (double)(cluster.dead_nodes.size() - clean_roots.size())
                                        : 0.0;
            cluster.priority = (double)cluster.dead_nodes.size()
                             + cfg.lambda_targets * (double)total_cons
                             + 1.25 * extra_upstream
                             + cfg.penalty_lambda * 2.0 * (double)pen_dead;
            clusters.push_back(std::move(cluster));
        };

        // (a) Single shared-auxiliary D4 (preserved from dag_lns_d4.cpp)
        std::vector<Int> shared_aux;
        for (Int root : dag.live_order) {
            if (dag.target_set.count(root) || consumers[root] < 2) continue;
            shared_aux.push_back(root);
            if (cfg.enable_d4) {
                add_d4_cluster("D4", {root});
            }
        }

        // (b) Paired-auxiliary and coupled multi-target D4 (D4_PAIR, D4_REGION)
        if (cfg.enable_d4_multi && cfg.max_cluster_size >= 2) {
            // Sort shared auxiliaries by consumer count descending
            std::sort(shared_aux.begin(), shared_aux.end(), [&](Int x, Int y) {
                if (consumers[x] != consumers[y]) return consumers[x] > consumers[y];
                return x < y;
            });

            // 1. Paired shared auxiliaries (h1, h2)
            int aux_cap = std::min((int)shared_aux.size(), 32);
            std::vector<std::tuple<int, Int, Int>> aux_pairs;
            for (int i = 0; i < aux_cap; ++i) {
                Int h1 = shared_aux[i];
                const auto &c1 = node_consumers[h1];
                std::unordered_set<Int> c1_set(c1.begin(), c1.end());
                const auto &t1 = node_to_targets[h1];
                std::unordered_set<Int> t1_set(t1.begin(), t1.end());

                for (int j = i + 1; j < aux_cap; ++j) {
                    Int h2 = shared_aux[j];
                    int affinity = 1;
                    for (Int u : node_consumers[h2]) {
                        if (c1_set.count(u)) {
                            affinity += 3;
                            break;
                        }
                    }
                    for (Int t : node_to_targets[h2]) {
                        if (t1_set.count(t)) {
                            affinity += 2;
                            break;
                        }
                    }
                    if (std::gcd(h1, h2) >= 2) affinity += 2;
                    Int lo = std::min(h1, h2), hi = std::max(h1, h2);
                    if (hi - lo <= 100000 || (lo > 0 && hi <= lo * 2)) affinity += 2;
                    aux_pairs.push_back({affinity, h1, h2});
                }
            }
            std::sort(aux_pairs.begin(), aux_pairs.end(),
                      [](const auto &x, const auto &y) {
                          if (std::get<0>(x) != std::get<0>(y)) return std::get<0>(x) > std::get<0>(y);
                          return std::make_pair(std::get<1>(x), std::get<2>(x)) <
                                 std::make_pair(std::get<1>(y), std::get<2>(y));
                      });
            int pair_take = std::min((int)aux_pairs.size(), 28);
            for (int k = 0; k < pair_take; ++k) {
                add_d4_cluster("D4_PAIR", {std::get<1>(aux_pairs[k]), std::get<2>(aux_pairs[k])});
            }

            // 2. Co-consumed operand pairs (a, b) feeding the same node u
            std::vector<std::tuple<size_t, Int, Int>> coconsumed;
            for (Int u : dag.live_order) {
                const auto &rec = dag.recipes.at(u);
                if (rec.a == rec.b) continue;
                if (dag.seeds.count(rec.a) || dag.seeds.count(rec.b)) continue;
                size_t score = consumers[rec.a] + consumers[rec.b];
                coconsumed.push_back({score, rec.a, rec.b});
            }
            std::sort(coconsumed.begin(), coconsumed.end(),
                      [](const auto &x, const auto &y) { return std::get<0>(x) > std::get<0>(y); });
            int co_take = std::min((int)coconsumed.size(), 16);
            for (int k = 0; k < co_take; ++k) {
                add_d4_cluster("D4_PAIR", {std::get<1>(coconsumed[k]), std::get<2>(coconsumed[k])});
            }

            // 3. Coupled multi-target regions (2..4 nodes sharing consumers or cones)
            int region_cap = std::min((int)shared_aux.size(), 16);
            for (int i = 0; i < region_cap; ++i) {
                Int h = shared_aux[i];
                const auto &cons = node_consumers[h];
                if ((int)cons.size() >= 2 && (int)cons.size() <= std::min(cfg.max_cluster_size, 4)) {
                    add_d4_cluster("D4_REGION", cons);
                }
            }

            // 4. Triples of top shared auxiliaries when max_cluster_size >= 3
            if (cfg.max_cluster_size >= 3 && shared_aux.size() >= 3) {
                int tri_cap = std::min((int)shared_aux.size(), 6);
                int added_tri = 0;
                for (int i = 0; i < tri_cap && added_tri < 8; ++i) {
                    for (int j = i + 1; j < tri_cap && added_tri < 8; ++j) {
                        for (int l = j + 1; l < tri_cap && added_tri < 8; ++l) {
                            add_d4_cluster("D4_REGION", {shared_aux[i], shared_aux[j], shared_aux[l]});
                            added_tri++;
                        }
                    }
                }
            }
        }
    }

    std::stable_sort(clusters.begin(), clusters.end(), [](const DestroyCluster &x, const DestroyCluster &y) {
        int gx = (x.kind == "D1") ? 0 : 1;
        int gy = (y.kind == "D1") ? 0 : 1;
        if (gx != gy) return gx < gy;
        if (x.priority != y.priority) return x.priority > y.priority;
        return x.affected_targets < y.affected_targets;
    });
    return clusters;
}

static std::vector<Int> discover_hub_candidates(const std::vector<Int> &targets,
                                                const LiveDictionary &dict,
                                                const std::vector<std::vector<Int>> &frontiers,
                                                Int limit,
                                                int max_hubs) {
    std::unordered_map<Int, int> votes;
    std::unordered_set<Int> tset(targets.begin(), targets.end());

    auto vote = [&](Int h, int w) {
        if (h <= 0 || h > limit) return;
        if (tset.count(h)) return;
        int idx = dict.index.get(h);
        if (idx >= 0 && dict.entries[idx].cost == 0) return;
        votes[h] += w;
    };

    for (const auto &fr : frontiers) {
        std::unordered_set<Int> uniq(fr.begin(), fr.end());
        for (Int h : uniq) vote(h, 2);
    }

    int small_lim = std::min(dict.n0, 64);
    for (Int t : targets) {
        std::unordered_set<Int> local_hits;
        for (int i = 0; i < small_lim; ++i) {
            Int a = dict.entries[i].v;
            Int out = 0;
            if (safe_apply('+', t, a, limit, out)) local_hits.insert(out);
            if (safe_apply('-', t, a, limit, out)) local_hits.insert(out);
            if (safe_apply('-', a, t, limit, out)) local_hits.insert(out);
            if (a > 1 && t % a == 0) local_hits.insert(t / a);
            if (a > 1 && safe_apply('*', t, a, limit, out)) local_hits.insert(out);
        }
        for (const auto &[val, idx] : dict.sorted_by_cost[1]) {
            if (val > 64) break;
            Int out = 0;
            if (safe_apply('+', t, val, limit, out)) local_hits.insert(out);
            if (safe_apply('-', t, val, limit, out)) local_hits.insert(out);
            if (safe_apply('-', val, t, limit, out)) local_hits.insert(out);
            if (val > 1 && t % val == 0) local_hits.insert(t / val);
        }
        Int sq = isqrt_exact(t);
        if (sq >= 2) local_hits.insert(sq);
        for (Int h : local_hits) vote(h, 3);
    }

    for (size_t i = 0; i < targets.size(); ++i) {
        for (size_t j = i + 1; j < targets.size(); ++j) {
            Int ti = targets[i], tj = targets[j];
            if ((ti & 1) == (tj & 1)) {
                i128 mid = ((i128)ti + (i128)tj) / 2;
                if (mid > 0 && mid <= (i128)limit) vote((Int)mid, 2);
            }
            Int g = std::gcd(ti, tj);
            if (g >= 2) vote(g, 2);
        }
    }

    std::vector<std::pair<int, Int>> ranked;
    ranked.reserve(votes.size());
    for (const auto &[h, sc] : votes) {
        if (sc >= 4) {
            int bonus = (dict.index.get(h) >= 0) ? 4 : 0;
            ranked.push_back({sc + bonus, h});
        }
    }
    std::sort(ranked.begin(), ranked.end(), [](const auto &x, const auto &y) {
        if (x.first != y.first) return x.first > y.first;
        return x.second < y.second;
    });

    std::vector<Int> hubs;
    for (size_t i = 0; i < ranked.size() && (int)hubs.size() < max_hubs; ++i) {
        hubs.push_back(ranked[i].second);
    }
    return hubs;
}

static void emit_candidate_json(int dag_nodes,
                                double search_cost,
                                int penalized_used,
                                double dist_to_incumbent,
                                uint64_t sig,
                                const std::string &destroy_kind,
                                const std::string &order_kind,
                                bool used_hub,
                                bool used_division,
                                bool is_plateau,
                                bool is_uphill,
                                const std::vector<Int> &order,
                                const std::unordered_map<Int, Recipe> &recs) {
    std::cout << "{\"type\":\"candidate\",\"dag_nodes\":" << dag_nodes
              << ",\"search_cost\":" << std::fixed << std::setprecision(4) << search_cost
              << ",\"penalized_used\":" << penalized_used
              << ",\"distance_to_incumbent\":" << std::fixed << std::setprecision(4) << dist_to_incumbent
              << ",\"signature\":\"" << std::hex << sig << std::dec << "\""
              << ",\"destroy\":\"" << destroy_kind << "\""
              << ",\"order\":\"" << order_kind << "\""
              << ",\"used_hub\":" << (used_hub ? "true" : "false")
              << ",\"used_division\":" << (used_division ? "true" : "false")
              << ",\"is_plateau\":" << (is_plateau ? "true" : "false")
              << ",\"is_uphill\":" << (is_uphill ? "true" : "false")
              << ",\"recipes\":[";
    for (size_t i = 0; i < order.size(); ++i) {
        Int v = order[i];
        const Recipe &r = recs.at(v);
        if (i) std::cout << ",";
        std::cout << "[" << v << ",\"" << r.op << "\"," << r.a << "," << r.b << "]";
    }
    std::cout << "]}\n" << std::flush;
}

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);

    Config cfg;
    DAGState dag;

    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.empty()) continue;
        std::istringstream iss(line);
        std::string tag;
        iss >> tag;
        if (tag == "LIMIT") {
            iss >> dag.limit;
        } else if (tag == "SECONDS") {
            iss >> cfg.seconds;
        } else if (tag == "SEED") {
            iss >> cfg.seed;
        } else if (tag == "MAX_CLUSTER") {
            iss >> cfg.max_cluster_size;
        } else if (tag == "BEAM_WIDTH") {
            iss >> cfg.beam_width;
        } else if (tag == "MAX_DEPTH") {
            iss >> cfg.max_depth;
        } else if (tag == "MAX_DICT") {
            iss >> cfg.max_dict_entries;
        } else if (tag == "LAMBDA_TARGETS") {
            iss >> cfg.lambda_targets;
        } else if (tag == "LAMBDA_PRIVATE") {
            iss >> cfg.lambda_private;
        } else if (tag == "PENALTY_LAMBDA") {
            iss >> cfg.penalty_lambda;
        } else if (tag == "PERTURB_DELTA") {
            iss >> cfg.perturb_delta;
        } else if (tag == "PENALTY_MODE") {
            iss >> cfg.penalty_mode;
        } else if (tag == "MAX_PLATEAU") {
            iss >> cfg.max_plateau_states;
        } else if (tag == "MAX_EMIT") {
            iss >> cfg.max_candidates_emit;
        } else if (tag == "ENABLE_D1") {
            int v; iss >> v; cfg.enable_d1 = (v != 0);
        } else if (tag == "ENABLE_D2") {
            int v; iss >> v; cfg.enable_d2 = (v != 0);
        } else if (tag == "ENABLE_D3") {
            int v; iss >> v; cfg.enable_d3 = (v != 0);
        } else if (tag == "ENABLE_D4") {
            int v; iss >> v; cfg.enable_d4 = (v != 0);
            if (cfg.enable_d4 && !cfg.d4_multi_explicit) cfg.enable_d4_multi = true;
        } else if (tag == "ENABLE_D4_MULTI") {
            int v; iss >> v; cfg.enable_d4_multi = (v != 0); cfg.d4_multi_explicit = true;
        } else if (tag == "ENABLE_HUBS") {
            int v; iss >> v; cfg.enable_hubs = (v != 0);
        } else if (tag == "ENABLE_DIVISION") {
            int v; iss >> v; cfg.enable_division = (v != 0);
        } else if (tag == "ENABLE_PLATEAU") {
            int v; iss >> v; cfg.enable_plateau = (v != 0);
        } else if (tag == "SEEDS") {
            Int v;
            while (iss >> v) {
                dag.seeds_vec.push_back(v);
                dag.seeds.insert(v);
            }
        } else if (tag == "TARGETS") {
            Int v;
            while (iss >> v) {
                dag.targets.push_back(v);
                dag.target_set.insert(v);
            }
        } else if (tag == "RECIPE") {
            Int v, a, b;
            std::string op_s;
            iss >> v >> op_s >> a >> b;
            if (!op_s.empty()) dag.recipes[v] = {op_s[0], a, b};
        } else if (tag == "END") {
            break;
        }
    }

    auto t_start = std::clock();
    Stats stats;

    ClosureResult init_cl = live_closure(dag.seeds, dag.targets, dag.recipes, dag.limit);
    if (!init_cl.ok) {
        std::cout << "{\"type\":\"error\",\"message\":\"invalid initial DAG\"}\n";
        return 1;
    }
    dag.live_order = init_cl.order;
    {
        std::unordered_map<Int, Recipe> pruned;
        for (Int v : dag.live_order) pruned[v] = dag.recipes[v];
        dag.recipes = std::move(pruned);
    }

    stats.initial_dag_nodes = (int)dag.live_order.size();
    stats.best_dag_nodes = stats.initial_dag_nodes;

    DAGState best_dag = dag;
    const auto incumbent_recipe_set = build_recipe_hash_set(dag.live_order, dag.recipes);

    std::mt19937_64 rng(cfg.seed);
    std::unordered_set<Int> penalized_vals = select_penalized_nodes(dag, cfg, rng);
    stats.penalized_count = (int)penalized_vals.size();

    auto count_penalized = [&](const std::vector<Int> &order) -> int {
        if (penalized_vals.empty()) return 0;
        int c = 0;
        for (Int v : order) {
            if (penalized_vals.count(v)) c++;
        }
        return c;
    };

    double current_search_cost = (double)dag.live_order.size() + cfg.penalty_lambda * count_penalized(dag.live_order);

    std::unordered_set<uint64_t> seen_sigs;
    std::deque<uint64_t> tabu_queue;
    std::unordered_set<uint64_t> tabu_set;
    uint64_t init_sig = dag_signature(dag.live_order, dag.recipes);
    seen_sigs.insert(init_sig);
    tabu_queue.push_back(init_sig);
    tabu_set.insert(init_sig);
    stats.states_visited = 1;

    LiveDictionary dict(dag.limit, cfg.max_dict_entries, cfg.max_layer1_anchors);
    LiveDictionary alt_dict(dag.limit, cfg.max_dict_entries, cfg.max_layer1_anchors);

    int emitted = 0;
    int non_improving_moves = 0;
    bool bank_mode = (cfg.enable_plateau || cfg.perturb_delta > 0);

    auto elapsed_sec = [&]() -> double {
        return (double)(std::clock() - t_start) / CLOCKS_PER_SEC;
    };

    while (elapsed_sec() < cfg.seconds && emitted < cfg.max_candidates_emit) {
        stats.iterations++;
        auto clusters = generate_clusters(dag, cfg, penalized_vals, rng);
        if (clusters.empty()) break;

        if (stats.iterations > 1 && bank_mode) {
            auto mid = std::partition_point(clusters.begin(), clusters.end(),
                                            [](const DestroyCluster &c) { return c.kind == "D1"; });
            std::shuffle(mid, clusters.end(), rng);
        }

        bool strict_improved_this_round = false;
        bool has_plateau_step = false;
        DAGState next_plateau_dag;
        double next_plateau_cost = 0.0;
        int hub_clusters_tried = 0;

        for (const auto &cl : clusters) {
            if (elapsed_sec() >= cfg.seconds || emitted >= cfg.max_candidates_emit) break;
            stats.clusters_evaluated++;
            if (cl.kind == "D1") stats.d1_tries++;
            else if (cl.kind == "D2") stats.d2_tries++;
            else if (cl.kind == "D3") stats.d3_tries++;
            else if (cl.kind == "D4") stats.d4_tries++;
            else stats.d4_multi_tries++;

            std::unordered_map<Int, Recipe> base_recs;
            std::vector<Int> survivor_vals = dag.seeds_vec;
            for (Int v : dag.live_order) {
                if (!cl.dead_nodes.count(v)) {
                    base_recs[v] = dag.recipes.at(v);
                    if (!cl.downstream.count(v)) survivor_vals.push_back(v);
                }
            }

            dict.build(survivor_vals, stats, nullptr);

            int cur_nodes = (int)dag.live_order.size();
            int dead_cnt = (int)cl.dead_nodes.size();
            int max_allowed_total = bank_mode
                                        ? (stats.initial_dag_nodes + cfg.perturb_delta)
                                        : (stats.best_dag_nodes - 1);
            int survivor_nodes = cur_nodes - dead_cnt;
            int allowed_new = max_allowed_total - survivor_nodes;

            int missing_t = 0;
            for (Int t : cl.affected_targets) {
                if (dict.index.get(t) < 0 || dict.entries[dict.index.get(t)].cost > 0) missing_t++;
            }
            if (allowed_new < missing_t) {
                stats.pruned_safe_bound++;
                continue;
            }

            // Returns: 0 = rejected, 1 = bank emitted (non-strict), 2 = strict improvement
            auto try_accept = [&](const std::unordered_map<Int, Recipe> &cand_recs,
                                  const std::string &order_name,
                                  bool used_hub,
                                  bool used_div) -> int {
                stats.candidates_generated++;
                ClosureResult c_res = live_closure(dag.seeds, dag.targets, cand_recs, dag.limit);
                if (!c_res.ok) {
                    if (c_res.bad_arith) stats.invalid_arithmetic++;
                    else if (c_res.has_cycle) stats.invalid_cycle++;
                    else stats.invalid_missing_dep++;
                    return 0;
                }
                int new_nodes = (int)c_res.order.size();
                bool is_strict_best = (new_nodes < stats.best_dag_nodes);

                if (!is_strict_best) {
                    if (!bank_mode) {
                        stats.valid_no_improvement++;
                        return 0;
                    }
                    if (new_nodes > stats.initial_dag_nodes + cfg.perturb_delta) {
                        stats.valid_no_improvement++;
                        return 0;
                    }
                    if (new_nodes > stats.best_dag_nodes && cfg.perturb_delta == 0) {
                        stats.valid_no_improvement++;
                        return 0;
                    }
                }

                std::unordered_map<Int, Recipe> clean_recs;
                clean_recs.reserve(c_res.order.size() * 2);
                for (Int v : c_res.order) clean_recs[v] = cand_recs.at(v);

                uint64_t sig = dag_signature(c_res.order, clean_recs);
                if (tabu_set.count(sig) || seen_sigs.count(sig)) {
                    stats.tabu_rejections++;
                    return 0;
                }

                int pen_used = count_penalized(c_res.order);
                double cand_search_cost = (double)new_nodes + cfg.penalty_lambda * pen_used;
                auto cand_rset = build_recipe_hash_set(c_res.order, clean_recs);
                double dist_inc = jaccard_distance(incumbent_recipe_set, cand_rset);

                bool is_plateau = (!is_strict_best && new_nodes <= stats.initial_dag_nodes);
                bool is_uphill = (!is_strict_best && new_nodes > stats.initial_dag_nodes);

                if (!is_strict_best) {
                    if (non_improving_moves >= cfg.max_plateau_states) {
                        stats.valid_no_improvement++;
                        return 0;
                    }
                    if (dist_inc <= 1e-6) {
                        stats.valid_no_improvement++;
                        return 0;
                    }
                }

                seen_sigs.insert(sig);
                tabu_queue.push_back(sig);
                tabu_set.insert(sig);
                if ((int)tabu_queue.size() > cfg.tabu_size) {
                    tabu_set.erase(tabu_queue.front());
                    tabu_queue.pop_front();
                }
                stats.states_visited++;

                if (is_strict_best) {
                    stats.best_dag_nodes = new_nodes;
                    stats.structural_improvements++;
                    if (used_div) stats.division_improvements++;
                    if (used_hub) stats.hub_improvements++;
                    if (order_name == "hardest") stats.order_wins_hardest++;
                    else if (order_name == "easiest") stats.order_wins_easiest++;
                    else stats.order_wins_random++;
                } else if (is_uphill) {
                    stats.uphill_moves++;
                    non_improving_moves++;
                } else {
                    stats.plateau_moves++;
                    non_improving_moves++;
                }

                emit_candidate_json(new_nodes, cand_search_cost, pen_used, dist_inc, sig,
                                    cl.kind, order_name, used_hub, used_div, is_plateau, is_uphill,
                                    c_res.order, clean_recs);
                emitted++;

                if (is_strict_best) {
                    dag.recipes = std::move(clean_recs);
                    dag.live_order = std::move(c_res.order);
                    current_search_cost = cand_search_cost;
                    best_dag = dag;
                    return 2;
                } else {
                    if (!has_plateau_step) {
                        next_plateau_dag = dag;
                        next_plateau_dag.recipes = std::move(clean_recs);
                        next_plateau_dag.live_order = std::move(c_res.order);
                        next_plateau_cost = cand_search_cost;
                        has_plateau_step = true;
                    }
                    return 1;
                }
            };

            auto repair_sequence = [&](const std::vector<Int> &seq,
                                       const std::unordered_map<Int, Recipe> &start_recs,
                                       const std::vector<Int> &start_vals,
                                       const LiveDictionary &base_dict,
                                       int seq_budget,
                                       bool initial_div,
                                       const std::unordered_set<uint64_t> *forbid_recs,
                                       std::unordered_map<Int, Recipe> &out_recs,
                                       bool &out_div) -> bool {
                out_recs = start_recs;
                std::vector<Int> cur_vals = start_vals;
                out_div = initial_div;
                int used_new = 0;

                bool need_rebuild = (cur_vals.size() != survivor_vals.size());
                LiveDictionary local_dict(dag.limit, cfg.max_dict_entries, cfg.max_layer1_anchors);

                for (size_t i = 0; i < seq.size(); ++i) {
                    Int t = seq[i];
                    if (dag.seeds.count(t) || out_recs.count(t)) continue;
                    int rem_targets = (int)(seq.size() - i - 1);
                    int step_budget = seq_budget - used_new - rem_targets;
                    if (step_budget < 1) return false;

                    const LiveDictionary *active_dict = &base_dict;
                    if (need_rebuild) {
                        local_dict.build(cur_vals, stats, forbid_recs);
                        active_dict = &local_dict;
                    }

                    auto r = backward_search(*active_dict, t, step_budget, cfg, penalized_vals,
                                             false, stats, forbid_recs);
                    if (!r.found) return false;

                    int added_here = 0;
                    for (const auto &[nv, nrec] : r.new_recipes) {
                        if (!dag.seeds.count(nv) && !out_recs.count(nv)) {
                            out_recs[nv] = nrec;
                            cur_vals.push_back(nv);
                            added_here++;
                        }
                    }
                    used_new += added_here;
                    if (used_new > seq_budget) return false;
                    if (r.used_division) out_div = true;
                    if (added_here > 0 && i + 1 < seq.size()) need_rebuild = true;
                }
                return true;
            };

            std::vector<std::pair<std::string, std::vector<Int>>> orderings;
            {
                std::vector<Int> hardest = cl.affected_targets;
                std::sort(hardest.begin(), hardest.end(), std::greater<Int>());
                orderings.push_back({"hardest", hardest});

                if (cl.affected_targets.size() >= 2) {
                    std::vector<Int> easiest = cl.affected_targets;
                    std::sort(easiest.begin(), easiest.end());
                    orderings.push_back({"easiest", easiest});

                    std::vector<Int> rnd = cl.affected_targets;
                    std::shuffle(rnd.begin(), rnd.end(), rng);
                    if (rnd != hardest && rnd != easiest) orderings.push_back({"random", rnd});
                }
            }

            bool emitted_for_cluster = false;

            // Phase A: Direct sequential repair
            for (const auto &[oname, seq] : orderings) {
                if (elapsed_sec() >= cfg.seconds || emitted >= cfg.max_candidates_emit) break;
                std::unordered_map<Int, Recipe> cand_recs;
                bool used_div = false;
                if (repair_sequence(seq, base_recs, survivor_vals, dict, allowed_new, false,
                                    nullptr, cand_recs, used_div)) {
                    int acc = try_accept(cand_recs, oname, false, used_div);
                    if (acc == 2) {
                        strict_improved_this_round = true;
                        emitted_for_cluster = true;
                        break;
                    } else if (acc == 1) {
                        emitted_for_cluster = true;
                    }
                }
            }
            if (strict_improved_this_round) break;

            // Phase B: Multi-target shared hub discovery
            if (cfg.enable_hubs && cl.affected_targets.size() >= 2 && hub_clusters_tried < 48 &&
                elapsed_sec() < cfg.seconds && emitted < cfg.max_candidates_emit) {
                hub_clusters_tried++;
                std::vector<std::vector<Int>> frontiers;
                frontiers.reserve(cl.affected_targets.size());
                int per_t_budget = std::max(2, allowed_new - (int)cl.affected_targets.size() + 1);
                for (Int t : cl.affected_targets) {
                    auto fr = backward_search(dict, t, std::min(per_t_budget, 4), cfg, penalized_vals,
                                              true, stats, nullptr);
                    frontiers.push_back(std::move(fr.visited_frontier));
                }

                auto hubs = discover_hub_candidates(cl.affected_targets, dict, frontiers,
                                                    dag.limit, cfg.max_hub_candidates);
                for (Int h : hubs) {
                    if (elapsed_sec() >= cfg.seconds || emitted >= cfg.max_candidates_emit) break;
                    stats.hub_candidates++;
                    int hub_budget = allowed_new - (int)cl.affected_targets.size();
                    if (hub_budget < 1) continue;

                    auto hr = backward_search(dict, h, std::min(hub_budget, 4), cfg, penalized_vals,
                                              false, stats, nullptr);
                    if (!hr.found) continue;

                    std::unordered_map<Int, Recipe> with_hub_recs = base_recs;
                    std::vector<Int> with_hub_vals = survivor_vals;
                    int hub_added = 0;
                    for (const auto &[nv, nrec] : hr.new_recipes) {
                        if (!dag.seeds.count(nv) && !with_hub_recs.count(nv)) {
                            with_hub_recs[nv] = nrec;
                            with_hub_vals.push_back(nv);
                            hub_added++;
                        }
                    }
                    if (hub_added == 0 || hub_added > hub_budget) continue;

                    int rem_budget = allowed_new - hub_added;
                    for (const auto &[oname, seq] : orderings) {
                        std::unordered_map<Int, Recipe> cand_recs;
                        bool used_div = hr.used_division;
                        if (repair_sequence(seq, with_hub_recs, with_hub_vals, dict, rem_budget,
                                            hr.used_division, nullptr, cand_recs, used_div)) {
                            int acc = try_accept(cand_recs, oname, true, used_div);
                            if (acc == 2) {
                                strict_improved_this_round = true;
                                emitted_for_cluster = true;
                                break;
                            } else if (acc == 1) {
                                emitted_for_cluster = true;
                            }
                        }
                    }
                    if (strict_improved_this_round) break;
                }
            }
            if (strict_improved_this_round) break;

            // Phase C: Bank diversity pass (forbid incumbent recipes for destroyed nodes
            // to emit genuinely distinct equal-cost / +delta DAGs for Guided MILP)
            if (bank_mode && !emitted_for_cluster && non_improving_moves < cfg.max_plateau_states &&
                elapsed_sec() < cfg.seconds && emitted < cfg.max_candidates_emit) {
                alt_dict.build(survivor_vals, stats, &incumbent_recipe_set);
                const auto &[oname, seq] = orderings.front();
                std::unordered_map<Int, Recipe> cand_recs;
                bool used_div = false;
                if (repair_sequence(seq, base_recs, survivor_vals, alt_dict, allowed_new, false,
                                    &incumbent_recipe_set, cand_recs, used_div)) {
                    int acc = try_accept(cand_recs, oname + "_alt", false, used_div);
                    if (acc == 2) {
                        strict_improved_this_round = true;
                        break;
                    }
                }
            }
        }

        if (!strict_improved_this_round) {
            if (bank_mode && has_plateau_step && non_improving_moves < cfg.max_plateau_states) {
                dag = std::move(next_plateau_dag);
                current_search_cost = next_plateau_cost;
            } else if (bank_mode &&
                       dag_signature(dag.live_order, dag.recipes) != dag_signature(best_dag.live_order, best_dag.recipes) &&
                       stats.internal_restarts < 4) {
                dag = best_dag;
                current_search_cost = (double)dag.live_order.size() + cfg.penalty_lambda * count_penalized(dag.live_order);
                stats.internal_restarts++;
            } else {
                break;
            }
        }
    }

    stats.cpu_seconds = elapsed_sec();

    std::cout << "{\"type\":\"summary\""
              << ",\"initial_dag_nodes\":" << stats.initial_dag_nodes
              << ",\"best_dag_nodes\":" << stats.best_dag_nodes
              << ",\"penalized_count\":" << stats.penalized_count
              << ",\"iterations\":" << stats.iterations
              << ",\"clusters_evaluated\":" << stats.clusters_evaluated
              << ",\"d1_tries\":" << stats.d1_tries
              << ",\"d2_tries\":" << stats.d2_tries
              << ",\"d3_tries\":" << stats.d3_tries
              << ",\"d4_tries\":" << stats.d4_tries
              << ",\"d4_multi_tries\":" << stats.d4_multi_tries
              << ",\"candidates_generated\":" << stats.candidates_generated
              << ",\"emitted\":" << emitted
              << ",\"invalid_arithmetic\":" << stats.invalid_arithmetic
              << ",\"invalid_cycle\":" << stats.invalid_cycle
              << ",\"invalid_missing_dep\":" << stats.invalid_missing_dep
              << ",\"invalid_cycle_or_missing\":" << (stats.invalid_cycle + stats.invalid_missing_dep)
              << ",\"pruned_safe_bound\":" << stats.pruned_safe_bound
              << ",\"pruned_budget\":" << stats.pruned_budget
              << ",\"valid_no_improvement\":" << stats.valid_no_improvement
              << ",\"structural_improvements\":" << stats.structural_improvements
              << ",\"states_visited\":" << stats.states_visited
              << ",\"plateau_moves\":" << stats.plateau_moves
              << ",\"uphill_moves\":" << stats.uphill_moves
              << ",\"tabu_rejections\":" << stats.tabu_rejections
              << ",\"internal_restarts\":" << stats.internal_restarts
              << ",\"division_candidates\":" << stats.division_candidates
              << ",\"division_improvements\":" << stats.division_improvements
              << ",\"hub_candidates\":" << stats.hub_candidates
              << ",\"hub_improvements\":" << stats.hub_improvements
              << ",\"dict_builds\":" << stats.dict_builds
              << ",\"dict_layer0_avg\":" << (stats.dict_builds ? (double)stats.dict_layer0_sum / stats.dict_builds : 0.0)
              << ",\"dict_layer1_avg\":" << (stats.dict_builds ? (double)stats.dict_layer1_sum / stats.dict_builds : 0.0)
              << ",\"dict_capped\":" << stats.dict_capped
              << ",\"order_wins\":{\"hardest\":" << stats.order_wins_hardest
              << ",\"easiest\":" << stats.order_wins_easiest
              << ",\"random\":" << stats.order_wins_random << "}"
              << ",\"cpu_seconds\":" << std::fixed << std::setprecision(4) << stats.cpu_seconds
              << "}\n" << std::flush;

    return 0;
}
