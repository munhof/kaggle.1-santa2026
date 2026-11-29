// G12 — Incumbent-Guided Cost-Bounded Bidirectional MITM Engine (C++20)
// Strictly forward-verified with __int128, ZERO free backward values.
// Compile: g++ -std=c++20 -O3 -march=native -Wall -Wextra -o guided_mitm guided_mitm.cpp

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <map>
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
using Clock = std::chrono::steady_clock;

struct Prod {
    i64 v;
    char op;
    i64 a;
    i64 b;
};

// ---------------------------------------------------------------------------
// Strict __int128 arithmetic checker
// ---------------------------------------------------------------------------

inline bool apply_op(char op, i64 a, i64 b, i64 limit, i64& out) {
    if (a < 1 || b < 1 || a > limit || b > limit) return false;
    switch (op) {
        case '+': {
            i128 r = static_cast<i128>(a) + static_cast<i128>(b);
            if (r < 1 || r > static_cast<i128>(limit)) return false;
            out = static_cast<i64>(r);
            return true;
        }
        case '-': {
            if (a <= b) return false;
            i64 r = a - b;
            if (r < 1 || r > limit) return false;
            out = r;
            return true;
        }
        case '*': {
            i128 r = static_cast<i128>(a) * static_cast<i128>(b);
            if (r < 1 || r > static_cast<i128>(limit)) return false;
            out = static_cast<i64>(r);
            return true;
        }
        case '/': {
            if (b <= 0 || a % b != 0) return false;
            i64 r = a / b;
            if (r < 1 || r > limit) return false;
            out = r;
            return true;
        }
        default:
            return false;
    }
}

inline i64 gcd64(i64 a, i64 b) {
    while (b != 0) {
        i64 t = a % b;
        a = b;
        b = t;
    }
    return a;
}

// ---------------------------------------------------------------------------
// Minimal self-contained JSON parser for input schema
// ---------------------------------------------------------------------------

struct InputConfig {
    std::vector<i64> starting_values;
    std::vector<i64> targets;
    i64 value_limit = 1000000;
    int cost_bound = 30;
    int margin = 4;
    int budget_ms = 200;
    std::string mode = "combined_guided";
    int max_candidates = 8;
    u64 seed = 42;
};

class MiniJsonParser {
public:
    explicit MiniJsonParser(const std::string& s) : s_(s), pos_(0) {}

    bool parse_config(InputConfig& cfg) {
        skip_ws();
        if (!consume('{')) return false;
        skip_ws();
        if (peek() == '}') {
            pos_++;
            return true;
        }
        while (pos_ < s_.size()) {
            skip_ws();
            std::string key;
            if (!parse_string(key)) return false;
            skip_ws();
            if (!consume(':')) return false;
            skip_ws();

            if (key == "starting_values") {
                if (!parse_int_array(cfg.starting_values)) return false;
            } else if (key == "targets") {
                if (!parse_int_array(cfg.targets)) return false;
            } else if (key == "value_limit") {
                if (!parse_i64(cfg.value_limit)) return false;
            } else if (key == "cost_bound") {
                i64 v = 0;
                if (!parse_i64(v)) return false;
                cfg.cost_bound = static_cast<int>(v);
            } else if (key == "margin") {
                i64 v = 0;
                if (!parse_i64(v)) return false;
                cfg.margin = static_cast<int>(v);
            } else if (key == "budget_ms") {
                i64 v = 0;
                if (!parse_i64(v)) return false;
                cfg.budget_ms = static_cast<int>(v);
            } else if (key == "mode") {
                if (!parse_string(cfg.mode)) return false;
            } else if (key == "max_candidates") {
                i64 v = 0;
                if (!parse_i64(v)) return false;
                cfg.max_candidates = static_cast<int>(v);
            } else if (key == "seed") {
                i64 v = 0;
                if (!parse_i64(v)) return false;
                cfg.seed = static_cast<u64>(v);
            } else {
                if (!skip_value()) return false;
            }

            skip_ws();
            if (consume(',')) continue;
            if (consume('}')) return true;
            return false;
        }
        return false;
    }

private:
    const std::string& s_;
    size_t pos_;

    void skip_ws() {
        while (pos_ < s_.size() &&
               (s_[pos_] == ' ' || s_[pos_] == '\n' || s_[pos_] == '\r' || s_[pos_] == '\t')) {
            pos_++;
        }
    }

    char peek() const { return pos_ < s_.size() ? s_[pos_] : '\0'; }

    bool consume(char c) {
        if (pos_ < s_.size() && s_[pos_] == c) {
            pos_++;
            return true;
        }
        return false;
    }

    bool parse_string(std::string& out) {
        if (!consume('"')) return false;
        out.clear();
        while (pos_ < s_.size()) {
            char c = s_[pos_++];
            if (c == '"') return true;
            if (c == '\\' && pos_ < s_.size()) {
                char e = s_[pos_++];
                out.push_back(e);
            } else {
                out.push_back(c);
            }
        }
        return false;
    }

    bool parse_i64(i64& out) {
        skip_ws();
        bool neg = false;
        if (peek() == '-') {
            neg = true;
            pos_++;
        }
        if (pos_ >= s_.size() || s_[pos_] < '0' || s_[pos_] > '9') return false;
        i128 val = 0;
        while (pos_ < s_.size() && s_[pos_] >= '0' && s_[pos_] <= '9') {
            val = val * 10 + (s_[pos_] - '0');
            pos_++;
        }
        // Skip optional fractional/exponent part if float was passed
        if (pos_ < s_.size() && (s_[pos_] == '.' || s_[pos_] == 'e' || s_[pos_] == 'E')) {
            while (pos_ < s_.size() &&
                   (std::isalnum(static_cast<unsigned char>(s_[pos_])) || s_[pos_] == '.' ||
                    s_[pos_] == '+' || s_[pos_] == '-')) {
                pos_++;
            }
        }
        if (neg) val = -val;
        out = static_cast<i64>(val);
        return true;
    }

    bool parse_int_array(std::vector<i64>& arr) {
        arr.clear();
        if (!consume('[')) return false;
        skip_ws();
        if (consume(']')) return true;
        while (pos_ < s_.size()) {
            i64 v = 0;
            if (!parse_i64(v)) return false;
            arr.push_back(v);
            skip_ws();
            if (consume(',')) {
                skip_ws();
                continue;
            }
            if (consume(']')) return true;
            return false;
        }
        return false;
    }

    bool skip_value() {
        skip_ws();
        char c = peek();
        if (c == '"') {
            std::string dummy;
            return parse_string(dummy);
        }
        if (c == '[') {
            pos_++;
            skip_ws();
            if (consume(']')) return true;
            while (pos_ < s_.size()) {
                if (!skip_value()) return false;
                skip_ws();
                if (consume(',')) continue;
                if (consume(']')) return true;
                return false;
            }
            return false;
        }
        if (c == '{') {
            pos_++;
            skip_ws();
            if (consume('}')) return true;
            while (pos_ < s_.size()) {
                std::string k;
                if (!parse_string(k)) return false;
                skip_ws();
                if (!consume(':')) return false;
                if (!skip_value()) return false;
                skip_ws();
                if (consume(',')) continue;
                if (consume('}')) return true;
                return false;
            }
            return false;
        }
        if (c == '-' || (c >= '0' && c <= '9')) {
            i64 dummy = 0;
            return parse_i64(dummy);
        }
        // true / false / null
        while (pos_ < s_.size() && std::isalpha(static_cast<unsigned char>(s_[pos_]))) pos_++;
        return true;
    }
};

// ---------------------------------------------------------------------------
// Candidate verification, pruning, and metrics
// ---------------------------------------------------------------------------

struct Candidate {
    std::vector<Prod> producers;
    int cost = 0;
    int shared_hubs = 0;
    int private_producers = 0;
    double score = 0.0;
    std::string strategy;
    u64 hash = 0;
};

u64 hash_producers(const std::vector<Prod>& prods) {
    u64 h = 14695981039346656037ULL;
    auto mix = [&](u64 x) {
        h ^= x;
        h *= 1099511628211ULL;
    };
    for (const auto& p : prods) {
        mix(static_cast<u64>(p.v));
        mix(static_cast<u64>(static_cast<unsigned char>(p.op)));
        mix(static_cast<u64>(p.a));
        mix(static_cast<u64>(p.b));
    }
    return h;
}

// Prune dead nodes via backward DFS from targets, topologically sort, and
// strictly forward-verify every instruction using __int128 from starting_values ONLY.
bool finalize_and_verify(
    const std::unordered_set<i64>& initial_set,
    const std::vector<i64>& targets,
    i64 limit,
    const std::unordered_map<i64, Prod>& graph,
    const std::string& mode,
    const std::string& strategy,
    Candidate& out_cand) {
    std::unordered_set<i64> done(initial_set.begin(), initial_set.end());
    std::unordered_set<i64> active;
    std::vector<Prod> ordered;
    ordered.reserve(graph.size());

    struct Frame {
        i64 val;
        bool closing;
    };
    std::vector<Frame> stack;
    for (auto it = targets.rbegin(); it != targets.rend(); ++it) {
        stack.push_back({*it, false});
    }

    while (!stack.empty()) {
        Frame f = stack.back();
        stack.pop_back();
        if (done.count(f.val)) continue;
        if (f.closing) {
            active.erase(f.val);
            done.insert(f.val);
            auto git = graph.find(f.val);
            if (git == graph.end()) return false;
            ordered.push_back(git->second);
            continue;
        }
        if (active.count(f.val)) return false;  // cycle
        auto git = graph.find(f.val);
        if (git == graph.end()) return false;  // missing producer (no free backward values!)
        active.insert(f.val);
        stack.push_back({f.val, true});
        stack.push_back({git->second.b, false});
        stack.push_back({git->second.a, false});
    }

    // Strict independent forward replay from initial_set ONLY
    std::unordered_set<i64> known(initial_set.begin(), initial_set.end());
    for (const auto& p : ordered) {
        if (p.v < 1 || p.v > limit) return false;
        if (known.count(p.v)) return false;
        if (!known.count(p.a) || !known.count(p.b)) return false;
        i64 res = 0;
        if (!apply_op(p.op, p.a, p.b, limit, res) || res != p.v) return false;
        known.insert(p.v);
    }
    for (i64 t : targets) {
        if (!known.count(t)) return false;
    }

    // Compute shared_hubs & private_producers on live non-target nodes
    std::unordered_set<i64> target_set(targets.begin(), targets.end());
    std::unordered_map<i64, std::unordered_set<i64>> consumers;
    for (const auto& p : ordered) {
        consumers[p.a].insert(p.v);
        consumers[p.b].insert(p.v);
    }
    int shared = 0;
    int priv = 0;
    for (const auto& p : ordered) {
        if (target_set.count(p.v)) continue;
        size_t deg = consumers[p.v].size();
        if (deg >= 2) {
            shared++;
        } else if (deg == 1) {
            priv++;
        }
    }

    int cost = static_cast<int>(ordered.size());
    double score = static_cast<double>(cost);
    if (mode == "reuse_guided" || mode == "combined_guided") {
        score = static_cast<double>(cost) - 0.5 * static_cast<double>(shared) +
                0.3 * static_cast<double>(priv);
    }

    out_cand.producers = std::move(ordered);
    out_cand.cost = cost;
    out_cand.shared_hubs = shared;
    out_cand.private_producers = priv;
    out_cand.score = score;
    out_cand.strategy = strategy;
    out_cand.hash = hash_producers(out_cand.producers);
    return true;
}

// ---------------------------------------------------------------------------
// Guided Bidirectional MITM Engine
// ---------------------------------------------------------------------------

struct FwdNode {
    char op = 0;
    i64 a = 0;
    i64 b = 0;
    int depth = 0;
};

struct Derivation {
    std::vector<Prod> steps;
    int added_cost = 0;
    int reuse_hint = 0;
};

class GuidedMitmEngine {
public:
    explicit GuidedMitmEngine(const InputConfig& cfg)
        : cfg_(cfg),
          limit_(cfg.value_limit),
          rng_(cfg.seed),
          start_time_(Clock::now()),
          deadline_(start_time_ + std::chrono::milliseconds(std::max(10, cfg.budget_ms))) {
        for (i64 s : cfg.starting_values) {
            if (s >= 1 && s <= limit_) {
                if (initial_set_.insert(s).second) {
                    initial_vec_.push_back(s);
                }
            }
        }
        std::sort(initial_vec_.begin(), initial_vec_.end());

        std::unordered_set<i64> tseen;
        for (i64 t : cfg.targets) {
            if (t >= 1 && t <= limit_ && tseen.insert(t).second) {
                all_targets_.push_back(t);
                if (!initial_set_.count(t)) {
                    unbuilt_targets_.push_back(t);
                }
            }
        }
        std::sort(unbuilt_targets_.begin(), unbuilt_targets_.end());

        if (cfg_.mode == "reuse_guided") {
            hard_cost_limit_ = cfg_.cost_bound + std::max(cfg_.margin, 8);
        } else {
            hard_cost_limit_ = cfg_.cost_bound + cfg_.margin;
        }
        if (hard_cost_limit_ < static_cast<int>(unbuilt_targets_.size())) {
            hard_cost_limit_ = static_cast<int>(unbuilt_targets_.size()) + std::max(0, cfg_.margin);
        }
    }

    void run() {
        // Trivial case: all targets already in starting_values
        if (unbuilt_targets_.empty()) {
            std::unordered_map<i64, Prod> empty_g;
            Candidate c;
            if (finalize_and_verify(initial_set_, all_targets_, limit_, empty_g, cfg_.mode,
                                    "trivial", c)) {
                record_candidate(std::move(c));
            }
            return;
        }

        // Phase 1: Target-relevant Forward Pool expansion (Layer 0, Layer 1, Layer 2)
        build_forward_pool();

        // Phase 2: Explicit Shared-Hub Discovery
        std::vector<i64> hubs = discover_shared_hubs();

        // Phase 3: Direct Branch-and-Bound (no pre-seeded hub)
        {
            SearchState st = make_initial_state();
            bnb_search(st, unbuilt_targets_, 0, "bnb_direct", 0);
        }

        // Phase 4: Shared-Hub-Seeded Branch-and-Bound
        size_t max_hubs = std::min<size_t>(hubs.size(), 20);
        for (size_t hi = 0; hi < max_hubs && !time_up(); ++hi) {
            i64 h = hubs[hi];
            if (initial_set_.count(h)) continue;
            SearchState st = make_initial_state();
            if (!build_value_into_state(h, st, hard_cost_limit_ - static_cast<int>(unbuilt_targets_.size()))) {
                continue;
            }
            hubs_tested_++;
            // Remove any target that happened to be built along the way
            std::vector<i64> rem;
            for (i64 t : unbuilt_targets_) {
                if (!st.avail.count(t)) rem.push_back(t);
            }
            bnb_search(st, rem, 0, "hub_seeded", 0);
        }

        // Phase 5: Randomized Tie-Breaking Restarts for controlled diversity
        int restart = 0;
        while (!time_up() && restart < 40) {
            restart++;
            SearchState st = make_initial_state();
            std::vector<i64> rem = unbuilt_targets_;
            if (restart % 4 == 1) {
                std::reverse(rem.begin(), rem.end());
            } else if (restart % 4 == 2 && !hubs.empty()) {
                // Seed with a random top hub
                size_t hi = rng_() % std::min<size_t>(hubs.size(), 12);
                build_value_into_state(hubs[hi], st, hard_cost_limit_ - static_cast<int>(rem.size()));
                std::vector<i64> filtered;
                for (i64 t : rem) {
                    if (!st.avail.count(t)) filtered.push_back(t);
                }
                rem = std::move(filtered);
            } else {
                std::shuffle(rem.begin(), rem.end(), rng_);
            }
            bnb_search(st, rem, 0, "restart_bnb", restart);

            // Also run a fast greedy randomized rollout to guarantee diverse complete candidates
            if (!time_up()) {
                greedy_rollout(restart);
            }
        }

        // If still no candidate within hard_cost_limit_, run one unconstrained compact fallback
        // so we can check if a valid candidate exists within hard_cost_limit_
        if (candidates_.empty()) {
            SearchState st = make_initial_state();
            bool ok = true;
            for (i64 t : unbuilt_targets_) {
                if (!st.avail.count(t)) {
                    if (!build_value_into_state(t, st, hard_cost_limit_ + 20)) {
                        ok = false;
                        break;
                    }
                }
            }
            if (ok) {
                Candidate c;
                if (finalize_and_verify(initial_set_, all_targets_, limit_, st.graph, cfg_.mode,
                                        "compact_fallback", c)) {
                    if (c.cost <= hard_cost_limit_) {
                        record_candidate(std::move(c));
                    }
                }
            }
        }
    }

    void print_json() {
        double elapsed =
            std::chrono::duration<double>(Clock::now() - start_time_).count();

        std::vector<Candidate> out;
        out.reserve(candidates_.size());
        for (auto& kv : candidates_) out.push_back(kv.second);

        std::sort(out.begin(), out.end(), [](const Candidate& a, const Candidate& b) {
            if (std::abs(a.score - b.score) > 1e-9) return a.score < b.score;
            if (a.cost != b.cost) return a.cost < b.cost;
            if (a.shared_hubs != b.shared_hubs) return a.shared_hubs > b.shared_hubs;
            return a.hash < b.hash;
        });
        if (static_cast<int>(out.size()) > cfg_.max_candidates) {
            out.resize(static_cast<size_t>(cfg_.max_candidates));
        }

        std::cout << "{\"status\":\"" << (out.empty() ? "no_candidate" : "ok") << "\""
                  << ",\"mode\":\"" << cfg_.mode << "\""
                  << ",\"cpu_seconds\":" << elapsed
                  << ",\"forward_nodes\":" << fwd_.size()
                  << ",\"hubs_tested\":" << hubs_tested_
                  << ",\"bnb_nodes\":" << bnb_nodes_
                  << ",\"candidates\":[";
        for (size_t i = 0; i < out.size(); ++i) {
            if (i > 0) std::cout << ",";
            const auto& c = out[i];
            std::cout << "{\"cost\":" << c.cost
                      << ",\"shared_hubs\":" << c.shared_hubs
                      << ",\"private_producers\":" << c.private_producers
                      << ",\"score\":" << c.score
                      << ",\"strategy\":\"" << c.strategy << "\""
                      << ",\"producers\":[";
            for (size_t j = 0; j < c.producers.size(); ++j) {
                if (j > 0) std::cout << ",";
                const auto& p = c.producers[j];
                std::cout << "[" << p.v << ",\"" << p.op << "\"," << p.a << "," << p.b << "]";
            }
            std::cout << "]}";
        }
        std::cout << "]}\n";
    }

private:
    struct SearchState {
        std::unordered_set<i64> avail;
        std::vector<i64> added_vals;
        std::unordered_map<i64, Prod> graph;
        int cost = 0;
    };

    InputConfig cfg_;
    i64 limit_;
    std::mt19937_64 rng_;
    Clock::time_point start_time_;
    Clock::time_point deadline_;

    std::unordered_set<i64> initial_set_;
    std::vector<i64> initial_vec_;
    std::vector<i64> all_targets_;
    std::vector<i64> unbuilt_targets_;
    int hard_cost_limit_ = 0;

    std::unordered_map<i64, FwdNode> fwd_;
    std::vector<i64> active_base_;
    std::vector<i64> l1_vals_;
    std::vector<i64> l2_vals_;

    std::unordered_map<u64, Candidate> candidates_;
    int hubs_tested_ = 0;
    int bnb_nodes_ = 0;

    bool time_up() const { return Clock::now() >= deadline_; }

    SearchState make_initial_state() const {
        SearchState st;
        st.avail = initial_set_;
        st.cost = 0;
        return st;
    }

    double relevance_score(i64 v) const {
        double best = 1e18;
        if (v <= 32) best = std::min(best, static_cast<double>(v) * 0.5);
        for (i64 t : unbuilt_targets_) {
            if (v == t) return -1000.0;
            if (v > 1 && t % v == 0) {
                best = std::min(best, 1.0 + std::log2(static_cast<double>(t / v) + 1.0));
            }
            i64 diff = (t > v) ? (t - v) : (v - t);
            best = std::min(best, 2.0 + std::log2(static_cast<double>(diff) + 1.0));
            if (v > 1 && v < t) {
                i64 rem = std::min(t % v, v - (t % v));
                best = std::min(best, 3.0 + std::log2(static_cast<double>(rem) + 1.0) +
                                          0.3 * std::log2(static_cast<double>(t / v) + 1.0));
            }
        }
        return best;
    }

    std::vector<i64> select_relevant(const std::vector<i64>& pool, size_t max_k) const {
        if (pool.size() <= max_k) return pool;
        std::vector<std::pair<double, i64>> scored;
        scored.reserve(pool.size());
        for (i64 v : pool) {
            scored.push_back({relevance_score(v), v});
        }
        std::sort(scored.begin(), scored.end());
        std::vector<i64> res;
        res.reserve(max_k);
        std::unordered_set<i64> seen;
        // Always keep smallest 8 values for small arithmetic adjustments
        for (size_t i = 0; i < std::min<size_t>(8, pool.size()); ++i) {
            if (seen.insert(pool[i]).second) res.push_back(pool[i]);
        }
        for (const auto& kv : scored) {
            if (res.size() >= max_k) break;
            if (seen.insert(kv.second).second) res.push_back(kv.second);
        }
        return res;
    }

    void add_fwd(i64 v, char op, i64 a, i64 b, int depth, std::vector<i64>& bucket) {
        if (fwd_.count(v)) return;
        fwd_[v] = FwdNode{op, a, b, depth};
        bucket.push_back(v);
    }

    void build_forward_pool() {
        for (i64 s : initial_vec_) {
            fwd_[s] = FwdNode{0, 0, 0, 0};
        }
        active_base_ = select_relevant(initial_vec_, 48);

        // Ensure 1 is in Layer 1 if not in initial_set_
        if (!fwd_.count(1) && !initial_vec_.empty()) {
            i64 s = initial_vec_.front();
            add_fwd(1, '/', s, s, 1, l1_vals_);
        }

        // Layer 1: 1-op combinations from active_base_
        constexpr size_t MAX_L1 = 2400;
        for (size_t i = 0; i < active_base_.size() && l1_vals_.size() < MAX_L1; ++i) {
            i64 a = active_base_[i];
            for (size_t j = i; j < active_base_.size() && l1_vals_.size() < MAX_L1; ++j) {
                i64 b = active_base_[j];
                i64 out = 0;
                if (apply_op('+', a, b, limit_, out)) add_fwd(out, '+', a, b, 1, l1_vals_);
                if (apply_op('*', a, b, limit_, out)) add_fwd(out, '*', a, b, 1, l1_vals_);
                if (a > b && apply_op('-', a, b, limit_, out)) add_fwd(out, '-', a, b, 1, l1_vals_);
                if (b > a && apply_op('-', b, a, limit_, out)) add_fwd(out, '-', b, a, 1, l1_vals_);
                if (apply_op('/', a, b, limit_, out)) add_fwd(out, '/', a, b, 1, l1_vals_);
                if (a != b && apply_op('/', b, a, limit_, out)) add_fwd(out, '/', b, a, 1, l1_vals_);
            }
        }

        // Layer 2: top relevant Layer-1 values x top relevant base/L1 values
        std::vector<i64> top_l1 = select_relevant(l1_vals_, 80);
        std::vector<i64> top_b0 = select_relevant(active_base_, 32);
        std::vector<i64> l2_rhs = top_b0;
        for (size_t i = 0; i < std::min<size_t>(24, top_l1.size()); ++i) {
            l2_rhs.push_back(top_l1[i]);
        }

        constexpr size_t MAX_L2 = 3200;
        for (i64 a : top_l1) {
            if (l2_vals_.size() >= MAX_L2 || time_up()) break;
            for (i64 b : l2_rhs) {
                if (l2_vals_.size() >= MAX_L2) break;
                i64 out = 0;
                if (apply_op('+', a, b, limit_, out)) add_fwd(out, '+', a, b, 2, l2_vals_);
                if (apply_op('*', a, b, limit_, out)) add_fwd(out, '*', a, b, 2, l2_vals_);
                if (a > b && apply_op('-', a, b, limit_, out)) add_fwd(out, '-', a, b, 2, l2_vals_);
                if (b > a && apply_op('-', b, a, limit_, out)) add_fwd(out, '-', b, a, 2, l2_vals_);
                if (apply_op('/', a, b, limit_, out)) add_fwd(out, '/', a, b, 2, l2_vals_);
                if (a != b && apply_op('/', b, a, limit_, out)) add_fwd(out, '/', b, a, 2, l2_vals_);
            }
        }
    }

    // Extract minimal forward chain for val from fwd_ stopping at avail
    bool extract_fwd_chain(i64 val, const std::unordered_set<i64>& avail,
                           std::vector<Prod>& steps,
                           std::unordered_set<i64>& local_seen) const {
        if (avail.count(val) || local_seen.count(val)) return true;
        auto it = fwd_.find(val);
        if (it == fwd_.end() || it->second.depth == 0) return false;
        const FwdNode& fn = it->second;
        if (!extract_fwd_chain(fn.a, avail, steps, local_seen)) return false;
        if (!extract_fwd_chain(fn.b, avail, steps, local_seen)) return false;
        if (!avail.count(val) && !local_seen.count(val)) {
            steps.push_back(Prod{val, fn.op, fn.a, fn.b});
            local_seen.insert(val);
        }
        return true;
    }

    // Check if t is 1-step reachable from avail; if found, optionally return up to max_out derivations
    std::vector<Derivation> find_1step(i64 t, const SearchState& st, int max_out) const {
        std::vector<Derivation> res;
        if (st.avail.count(t)) return res;

        // Build candidate operand list: always include added_vals + initial_vec_ (bounded if huge)
        std::vector<i64> scan;
        if (st.avail.size() <= 512) {
            scan.assign(st.avail.begin(), st.avail.end());
        } else {
            scan = active_base_;
            for (i64 v : st.added_vals) scan.push_back(v);
        }

        std::unordered_set<u64> seen_keys;
        auto try_add = [&](char op, i64 a, i64 b) {
            if (static_cast<int>(res.size()) >= max_out) return;
            i64 out = 0;
            if (!apply_op(op, a, b, limit_, out) || out != t) return;
            i64 ka = a, kb = b;
            if ((op == '+' || op == '*') && ka > kb) std::swap(ka, kb);
            u64 key = (static_cast<u64>(ka) * 1315423911ULL) ^ (static_cast<u64>(kb) * 2654435761ULL) ^
                      static_cast<u64>(op);
            if (!seen_keys.insert(key).second) return;
            int reuse = (initial_set_.count(a) ? 0 : 1) + (initial_set_.count(b) ? 0 : 1);
            res.push_back(Derivation{{Prod{t, op, a, b}}, 1, reuse});
        };

        for (i64 x : scan) {
            if (static_cast<int>(res.size()) >= max_out) break;
            // t = x + y
            if (t > x && st.avail.count(t - x)) try_add('+', x, t - x);
            // t = y - x -> y = t + x
            if ((i128)t + x <= limit_ && st.avail.count(t + x)) try_add('-', t + x, x);
            // t = x - y -> y = x - t
            if (x > t && st.avail.count(x - t)) try_add('-', x, x - t);
            // t = x * y
            if (t % x == 0 && st.avail.count(t / x)) try_add('*', x, t / x);
            // t = y / x -> y = t * x
            if ((i128)t * x <= limit_ && st.avail.count(t * x)) try_add('/', t * x, x);
            // t = x / y -> y = x / t
            if (x > t && x % t == 0 && st.avail.count(x / t)) try_add('/', x, x / t);
        }
        return res;
    }

    bool is_1step_reachable(i64 t, const SearchState& st) const {
        return !find_1step(t, st, 1).empty();
    }

    // Find 2-step and 3-step MITM derivations via fwd_ + quotient-remainder / factor-residual
    std::vector<Derivation> find_derivations(i64 t, const SearchState& st, int max_cost_allowed,
                                             int max_out) const {
        std::vector<Derivation> res;
        if (st.avail.count(t)) {
            res.push_back(Derivation{{}, 0, 0});
            return res;
        }
        if (max_cost_allowed < 1) return res;

        // 1. Direct 1-step
        auto d1 = find_1step(t, st, max_out);
        for (auto& d : d1) res.push_back(std::move(d));
        if (max_cost_allowed < 2) return res;

        // 2. Check if t itself is in fwd_ (depth 1 or 2)
        {
            auto it = fwd_.find(t);
            if (it != fwd_.end() && it->second.depth > 0) {
                std::vector<Prod> steps;
                std::unordered_set<i64> local_seen;
                if (extract_fwd_chain(t, st.avail, steps, local_seen) &&
                    static_cast<int>(steps.size()) <= max_cost_allowed) {
                    res.push_back(Derivation{std::move(steps), static_cast<int>(local_seen.size()), 1});
                }
            }
        }

        // Build compact relevant y-pool from st.avail (active_base_ + all newly added values)
        std::vector<i64> y_pool = active_base_;
        for (i64 v : st.added_vals) y_pool.push_back(v);

        // 3. 2-step & 3-step MITM: t = x op y where y in y_pool and x in fwd_ (depth 1 or 2)
        int max_mitm_depth = (max_cost_allowed >= 3) ? 2 : 1;
        auto try_mitm_pair = [&](i64 x, char op, i64 a_arg, i64 b_arg) {
            if (static_cast<int>(res.size()) >= max_out * 3) return;
            if (x < 1 || x > limit_ || st.avail.count(x)) return;
            auto it = fwd_.find(x);
            if (it == fwd_.end() || it->second.depth == 0 || it->second.depth > max_mitm_depth) return;
            std::vector<Prod> steps;
            std::unordered_set<i64> local_seen;
            if (!extract_fwd_chain(x, st.avail, steps, local_seen)) return;
            if (static_cast<int>(steps.size()) + 1 > max_cost_allowed) return;
            i64 out = 0;
            if (!apply_op(op, a_arg, b_arg, limit_, out) || out != t) return;
            steps.push_back(Prod{t, op, a_arg, b_arg});
            int cost = static_cast<int>(steps.size());
            int reuse = (!initial_set_.count(a_arg) || !initial_set_.count(b_arg)) ? 1 : 0;
            res.push_back(Derivation{std::move(steps), cost, reuse});
        };

        for (i64 y : y_pool) {
            if (static_cast<int>(res.size()) >= max_out * 3) break;
            if (t > y) try_mitm_pair(t - y, '+', t - y, y);
            if ((i128)t + y <= limit_) try_mitm_pair(t + y, '-', t + y, y);
            if (y > t) try_mitm_pair(y - t, '-', y, y - t);
            if (t % y == 0) try_mitm_pair(t / y, '*', t / y, y);
            if ((i128)t * y <= limit_) try_mitm_pair(t * y, '/', t * y, y);
            if (y > t && y % t == 0) try_mitm_pair(y / t, '/', y, y / t);
        }
        // Self-op MITM: t = x + x (doubling) and t = x * x (squaring)
        if ((t & 1LL) == 0) {
            try_mitm_pair(t / 2, '+', t / 2, t / 2);
        }
        {
            i64 r = static_cast<i64>(std::llround(std::sqrt(static_cast<long double>(t))));
            if (r > 1 && static_cast<i128>(r) * r == static_cast<i128>(t)) {
                try_mitm_pair(r, '*', r, r);
            }
        }

        // 4. Dynamic 2-step MITM using newly added values (e.g., new_val op small -> x, x op y -> t)
        if (!st.added_vals.empty() && max_cost_allowed >= 2) {
            std::vector<i64> smalls;
            for (i64 v : y_pool) {
                if (v <= 64) smalls.push_back(v);
            }
            if (smalls.size() > 16) smalls.resize(16);
            std::unordered_map<i64, Prod> dyn_l1;
            for (i64 a : st.added_vals) {
                for (i64 b : smalls) {
                    i64 out = 0;
                    if (apply_op('+', a, b, limit_, out) && !st.avail.count(out))
                        dyn_l1.try_emplace(out, Prod{out, '+', a, b});
                    if (apply_op('-', a, b, limit_, out) && !st.avail.count(out))
                        dyn_l1.try_emplace(out, Prod{out, '-', a, b});
                    if (apply_op('*', a, b, limit_, out) && !st.avail.count(out))
                        dyn_l1.try_emplace(out, Prod{out, '*', a, b});
                    if (apply_op('/', a, b, limit_, out) && !st.avail.count(out))
                        dyn_l1.try_emplace(out, Prod{out, '/', a, b});
                }
            }
            auto try_dyn = [&](i64 x, char op, i64 a_arg, i64 b_arg) {
                auto it = dyn_l1.find(x);
                if (it == dyn_l1.end()) return;
                i64 out = 0;
                if (!apply_op(op, a_arg, b_arg, limit_, out) || out != t) return;
                res.push_back(Derivation{{it->second, Prod{t, op, a_arg, b_arg}}, 2, 2});
            };
            for (i64 y : y_pool) {
                if (static_cast<int>(res.size()) >= max_out * 4) break;
                if (t > y) try_dyn(t - y, '+', t - y, y);
                if ((i128)t + y <= limit_) try_dyn(t + y, '-', t + y, y);
                if (y > t) try_dyn(y - t, '-', y, y - t);
                if (t % y == 0) try_dyn(t / y, '*', t / y, y);
                if ((i128)t * y <= limit_) try_dyn(t * y, '/', t * y, y);
            }
        }

        // 5. Quotient-remainder & factor-residual when <= 3 ops or few derivations so far
        if (static_cast<int>(res.size()) < max_out && max_cost_allowed >= 2) {
            for (i64 b : y_pool) {
                if (b < 2 || b >= t) continue;
                i64 q = t / b;
                i64 r = t % b;
                // t = q * b + r
                if (r > 0 && st.avail.count(q) && st.avail.count(r)) {
                    i64 qb = 0;
                    if (apply_op('*', q, b, limit_, qb) && !st.avail.count(qb)) {
                        i64 check = 0;
                        if (apply_op('+', qb, r, limit_, check) && check == t) {
                            res.push_back(Derivation{{Prod{qb, '*', q, b}, Prod{t, '+', qb, r}}, 2, 1});
                        }
                    }
                }
                // t = (q + 1) * b - (b - r)
                i64 q1 = q + 1;
                i64 r1 = b - r;
                if (r > 0 && st.avail.count(q1) && st.avail.count(r1)) {
                    i64 qb = 0;
                    if (apply_op('*', q1, b, limit_, qb) && !st.avail.count(qb)) {
                        i64 check = 0;
                        if (apply_op('-', qb, r1, limit_, check) && check == t) {
                            res.push_back(Derivation{{Prod{qb, '*', q1, b}, Prod{t, '-', qb, r1}}, 2, 1});
                        }
                    }
                }
            }
        }

        // 6. Compact strictly-forward builder fallback if needed
        if (res.empty() || (static_cast<int>(res.size()) < 2 && max_cost_allowed >= 4)) {
            SearchState tmp = st;
            int before = tmp.cost;
            if (build_value_into_state(t, tmp, max_cost_allowed)) {
                std::vector<Prod> steps;
                for (size_t i = st.added_vals.size(); i < tmp.added_vals.size(); ++i) {
                    i64 v = tmp.added_vals[i];
                    steps.push_back(tmp.graph[v]);
                }
                int added = tmp.cost - before;
                if (added <= max_cost_allowed) {
                    res.push_back(Derivation{std::move(steps), added, 0});
                }
            }
        }

        // Deduplicate & sort derivations
        std::sort(res.begin(), res.end(), [](const Derivation& a, const Derivation& b) {
            if (a.added_cost != b.added_cost) return a.added_cost < b.added_cost;
            return a.reuse_hint > b.reuse_hint;
        });

        std::vector<Derivation> dedup;
        std::unordered_set<u64> seen;
        for (auto& d : res) {
            u64 h = hash_producers(d.steps);
            if (seen.insert(h).second) {
                dedup.push_back(std::move(d));
                if (static_cast<int>(dedup.size()) >= max_out) break;
            }
        }
        return dedup;
    }

    // Helper: add a single producer to SearchState safely
    bool add_prod(SearchState& st, char op, i64 a, i64 b, i64& out) const {
        if (!st.avail.count(a) || !st.avail.count(b)) return false;
        if (!apply_op(op, a, b, limit_, out)) return false;
        if (!st.avail.count(out)) {
            st.avail.insert(out);
            st.added_vals.push_back(out);
            st.graph[out] = Prod{out, op, a, b};
            st.cost++;
        }
        return true;
    }

    bool ensure_one(SearchState& st, int max_add, int& added) const {
        if (st.avail.count(1)) return true;
        if (added >= max_add) return false;
        i64 s = *st.avail.begin();
        i64 out = 0;
        if (!add_prod(st, '/', s, s, out) || out != 1) return false;
        added++;
        return true;
    }

    bool ensure_two(SearchState& st, int max_add, int& added) const {
        if (st.avail.count(2)) return true;
        auto d1 = find_1step(2, st, 1);
        if (!d1.empty()) {
            if (added >= max_add) return false;
            i64 out = 0;
            const auto& p = d1[0].steps[0];
            if (add_prod(st, p.op, p.a, p.b, out) && out == 2) {
                added++;
                return true;
            }
        }
        if (!ensure_one(st, max_add, added)) return false;
        if (added >= max_add) return false;
        i64 out = 0;
        if (!add_prod(st, '+', 1, 1, out) || out != 2) return false;
        added++;
        return true;
    }

    // Strictly forward compact value builder (1-step -> fwd_ -> factor/quot-rem -> binary)
    bool build_value_into_state(i64 val, SearchState& st, int max_add) const {
        if (val < 1 || val > limit_) return false;
        if (st.avail.count(val)) return true;
        if (max_add <= 0) return false;

        int before_cost = st.cost;

        // 1. Try 1-step
        auto d1 = find_1step(val, st, 1);
        if (!d1.empty()) {
            i64 out = 0;
            const auto& p = d1[0].steps[0];
            return add_prod(st, p.op, p.a, p.b, out) && out == val;
        }

        // 2. Try fwd_ pool
        {
            auto it = fwd_.find(val);
            if (it != fwd_.end() && it->second.depth > 0) {
                std::vector<Prod> steps;
                std::unordered_set<i64> local_seen;
                if (extract_fwd_chain(val, st.avail, steps, local_seen) &&
                    static_cast<int>(steps.size()) <= max_add) {
                    for (const auto& p : steps) {
                        i64 out = 0;
                        if (!add_prod(st, p.op, p.a, p.b, out) || out != p.v) return false;
                    }
                    return st.avail.count(val) > 0;
                }
            }
        }

        // 3. Try factoring via an existing divisor d in st.avail
        if (max_add >= 2) {
            i64 best_d = 0;
            for (i64 d : active_base_) {
                if (d >= 2 && d < val && val % d == 0) {
                    if (d > best_d) best_d = d;
                }
            }
            for (i64 d : st.added_vals) {
                if (d >= 2 && d < val && val % d == 0) {
                    if (d > best_d) best_d = d;
                }
            }
            if (best_d > 0) {
                SearchState copy = st;
                if (build_value_into_state(val / best_d, copy, max_add - 1)) {
                    i64 out = 0;
                    if (add_prod(copy, '*', val / best_d, best_d, out) && out == val &&
                        copy.cost - before_cost <= max_add) {
                        st = std::move(copy);
                        return true;
                    }
                }
            }
        }

        // 4. Try best quotient-remainder with a large available value b < val
        if (max_add >= 3 && val > 16) {
            i64 best_b = 0;
            i64 best_metric = val;
            for (i64 b : active_base_) {
                if (b < 4 || b >= val) continue;
                i64 q = val / b;
                i64 r = val % b;
                i64 r_alt = b - r;
                i64 m = q + std::min(r, r_alt);
                if (m < best_metric && q <= 256 && std::min(r, r_alt) <= 256) {
                    best_metric = m;
                    best_b = b;
                }
            }
            if (best_b > 0) {
                i64 q = val / best_b;
                i64 r = val % best_b;
                bool use_sub = (r > best_b - r) && ((i128)(q + 1) * best_b <= limit_);
                i64 q_use = use_sub ? (q + 1) : q;
                i64 r_use = use_sub ? (best_b - r) : r;
                SearchState copy = st;
                int rem_budget = max_add;
                bool ok = build_value_into_state(q_use, copy, rem_budget - 2);
                if (ok) {
                    i64 qb = 0;
                    ok = add_prod(copy, '*', q_use, best_b, qb);
                    if (ok && r_use > 0) {
                        ok = build_value_into_state(r_use, copy, max_add - (copy.cost - before_cost) - 1);
                        if (ok) {
                            i64 out = 0;
                            ok = add_prod(copy, use_sub ? '-' : '+', qb, r_use, out) && out == val;
                        }
                    }
                }
                if (ok && copy.cost - before_cost <= max_add && copy.avail.count(val)) {
                    st = std::move(copy);
                    return true;
                }
            }
        }

        // 5. Fallback: strictly forward binary / doubling from 1
        SearchState copy = st;
        int added = 0;
        if (!ensure_one(copy, max_add, added)) return false;
        if (val == 1) {
            st = std::move(copy);
            return true;
        }
        // Find highest bit of val
        int msb = 63 - __builtin_clzll(static_cast<u64>(val));
        i64 acc = 1;
        for (int bit = msb - 1; bit >= 0; --bit) {
            if (copy.cost - before_cost >= max_add) return false;
            i64 next_acc = 0;
            if (!add_prod(copy, '+', acc, acc, next_acc)) return false;
            acc = next_acc;
            if ((val >> bit) & 1LL) {
                if (copy.cost - before_cost >= max_add) return false;
                if (!add_prod(copy, '+', acc, 1, next_acc)) return false;
                acc = next_acc;
            }
        }
        if (acc == val && copy.cost - before_cost <= max_add) {
            st = std::move(copy);
            return true;
        }
        return false;
    }

    // Explicit Shared-Hub Discovery
    std::vector<i64> discover_shared_hubs() {
        std::unordered_map<i64, int> votes;
        if (unbuilt_targets_.size() < 2) return {};

        auto vote = [&](i64 h, int w) {
            if (h < 1 || h > limit_ || initial_set_.count(h)) return;
            votes[h] += w;
        };

        // 1. Pairwise GCD, differences, midpoints, sums
        size_t nt = std::min<size_t>(unbuilt_targets_.size(), 16);
        for (size_t i = 0; i < nt; ++i) {
            i64 ti = unbuilt_targets_[i];
            for (size_t j = i + 1; j < nt; ++j) {
                i64 tj = unbuilt_targets_[j];
                i64 g = gcd64(ti, tj);
                if (g > 1) {
                    vote(g, 4);
                    if (g % 2 == 0) vote(g / 2, 2);
                    if (g % 3 == 0) vote(g / 3, 2);
                }
                i64 diff = (tj > ti) ? (tj - ti) : (ti - tj);
                if (diff > 0) vote(diff, 2);
                if (((ti ^ tj) & 1LL) == 0) {
                    i64 mid = ti + (tj - ti) / 2;
                    vote(mid, 3);
                }
            }
            // Small exact quotients of each target
            for (i64 d : {2LL, 3LL, 4LL, 5LL, 6LL, 8LL, 10LL, 12LL}) {
                if (ti % d == 0) vote(ti / d, 2);
            }
        }

        // 2. Forward-pool reverse voting: values x that are 1 op away from >= 2 targets!
        std::vector<i64> y_scan = select_relevant(initial_vec_, 64);
        std::unordered_map<i64, int> target_hits;
        for (i64 t : unbuilt_targets_) {
            std::unordered_set<i64> seen_for_t;
            auto hit = [&](i64 x) {
                if (x < 1 || x > limit_ || initial_set_.count(x)) return;
                if (seen_for_t.insert(x).second) target_hits[x]++;
            };
            for (i64 y : y_scan) {
                if (t > y) hit(t - y);
                if ((i128)t + y <= limit_) hit(t + y);
                if (y > t) hit(y - t);
                if (t % y == 0) hit(t / y);
                if ((i128)t * y <= limit_) hit(t * y);
                if (y > t && y % t == 0) hit(y / t);
            }
        }
        for (const auto& kv : target_hits) {
            if (kv.second >= 2) {
                int bonus = fwd_.count(kv.first) ? (6 - fwd_[kv.first].depth * 2) : 0;
                vote(kv.first, kv.second * 5 + bonus);
            }
        }

        // Rank candidate hubs
        std::vector<std::pair<int, i64>> ranked;
        ranked.reserve(votes.size());
        for (const auto& kv : votes) {
            if (kv.second >= 3) {
                int fwd_bonus = fwd_.count(kv.first) ? 5 : 0;
                ranked.push_back({kv.second + fwd_bonus, kv.first});
            }
        }
        std::sort(ranked.begin(), ranked.end(), [](const auto& a, const auto& b) {
            if (a.first != b.first) return a.first > b.first;
            return a.second < b.second;
        });

        std::vector<i64> hubs;
        for (size_t i = 0; i < std::min<size_t>(ranked.size(), 24); ++i) {
            hubs.push_back(ranked[i].second);
        }
        return hubs;
    }

    void record_candidate(Candidate&& c) {
        auto it = candidates_.find(c.hash);
        if (it == candidates_.end() || c.score < it->second.score) {
            candidates_[c.hash] = std::move(c);
        }
    }

    void bnb_search(const SearchState& st, const std::vector<i64>& rem_targets, int depth,
                    const std::string& strategy, int restart_id) {
        if (time_up() || bnb_nodes_ > 40000) return;
        bnb_nodes_++;

        // Filter out already built targets
        std::vector<i64> rem;
        rem.reserve(rem_targets.size());
        for (i64 t : rem_targets) {
            if (!st.avail.count(t)) rem.push_back(t);
        }

        if (rem.empty()) {
            Candidate c;
            if (finalize_and_verify(initial_set_, all_targets_, limit_, st.graph, cfg_.mode,
                                    strategy, c)) {
                if (c.cost <= hard_cost_limit_) {
                    record_candidate(std::move(c));
                }
            }
            return;
        }

        // Admissible lower bound
        int lb = static_cast<int>(rem.size());
        if (rem.size() == 1 && !is_1step_reachable(rem[0], st)) {
            lb = 2;
        }
        if (st.cost + lb > hard_cost_limit_) return;

        // Pick next target: prefer any 1-step reachable target first!
        int chosen_idx = 0;
        if (restart_id == 0) {
            for (size_t i = 0; i < rem.size(); ++i) {
                if (is_1step_reachable(rem[i], st)) {
                    chosen_idx = static_cast<int>(i);
                    break;
                }
            }
        } else {
            // In restarts, still prefer 1-step targets with 70% probability
            if ((rng_() % 10) < 7) {
                for (size_t i = 0; i < rem.size(); ++i) {
                    if (is_1step_reachable(rem[i], st)) {
                        chosen_idx = static_cast<int>(i);
                        break;
                    }
                }
            }
        }

        i64 target = rem[static_cast<size_t>(chosen_idx)];
        std::vector<i64> next_rem;
        next_rem.reserve(rem.size() - 1);
        for (size_t i = 0; i < rem.size(); ++i) {
            if (static_cast<int>(i) != chosen_idx) next_rem.push_back(rem[i]);
        }

        int max_for_this = hard_cost_limit_ - st.cost - static_cast<int>(next_rem.size());
        if (max_for_this < 1) return;

        int branch_width = (depth <= 1) ? 4 : (depth <= 3 ? 2 : 1);
        if (restart_id > 0) branch_width = std::min(branch_width, 2);

        auto derivs = find_derivations(target, st, max_for_this, branch_width);
        if (restart_id > 0 && derivs.size() > 1) {
            // Controlled tie-breaking shuffle among equal-cost derivations
            if ((rng_() % 2) == 0) {
                std::swap(derivs[0], derivs[1]);
            }
        }

        for (const auto& d : derivs) {
            if (time_up()) break;
            if (st.cost + d.added_cost + static_cast<int>(next_rem.size()) > hard_cost_limit_) {
                continue;
            }
            SearchState next_st = st;
            bool ok = true;
            for (const auto& p : d.steps) {
                i64 out = 0;
                if (!add_prod(next_st, p.op, p.a, p.b, out) || out != p.v) {
                    ok = false;
                    break;
                }
            }
            if (!ok || !next_st.avail.count(target)) continue;
            bnb_search(next_st, next_rem, depth + 1, strategy, restart_id);
        }
    }

    void greedy_rollout(int restart_id) {
        SearchState st = make_initial_state();
        std::vector<i64> rem = unbuilt_targets_;
        std::shuffle(rem.begin(), rem.end(), rng_);

        while (!rem.empty() && !time_up()) {
            // Find any 1-step target first
            int pick = 0;
            for (size_t i = 0; i < rem.size(); ++i) {
                if (st.avail.count(rem[i]) || is_1step_reachable(rem[i], st)) {
                    pick = static_cast<int>(i);
                    break;
                }
            }
            i64 t = rem[static_cast<size_t>(pick)];
            rem.erase(rem.begin() + pick);
            if (st.avail.count(t)) continue;

            int max_for_this = hard_cost_limit_ - st.cost - static_cast<int>(rem.size());
            if (max_for_this < 1) return;
            auto derivs = find_derivations(t, st, max_for_this, 3);
            if (derivs.empty()) return;
            size_t di = (derivs.size() > 1 && (rng_() % 3 == 0)) ? 1 : 0;
            for (const auto& p : derivs[di].steps) {
                i64 out = 0;
                if (!add_prod(st, p.op, p.a, p.b, out) || out != p.v) return;
            }
        }

        if (rem.empty()) {
            Candidate c;
            if (finalize_and_verify(initial_set_, all_targets_, limit_, st.graph, cfg_.mode,
                                    "rollout_" + std::to_string(restart_id), c)) {
                if (c.cost <= hard_cost_limit_) {
                    record_candidate(std::move(c));
                }
            }
        }
    }
};

}  // namespace

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);

    std::ostringstream ss;
    ss << std::cin.rdbuf();
    std::string input = ss.str();

    InputConfig cfg;
    MiniJsonParser parser(input);
    if (!parser.parse_config(cfg)) {
        std::cout << "{\"status\":\"parse_error\",\"candidates\":[]}\n";
        return 1;
    }

    GuidedMitmEngine engine(cfg);
    engine.run();
    engine.print_json();
    return 0;
}
