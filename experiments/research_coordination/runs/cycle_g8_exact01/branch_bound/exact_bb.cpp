#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>
#include <vector>

namespace {

constexpr int MAX_REGS = 48;
constexpr size_t TT_SIZE = 1ULL << 21;  // 2,097,152 slots (~32 MB)
constexpr size_t TT_MASK = TT_SIZE - 1;
constexpr size_t MAX_TT_ENTRIES = 1800000;
constexpr size_t MAX_ARENA_INTS = 28000000;  // ~224 MB
constexpr int MAX_PROBES = 16;

inline uint64_t splitmix64(uint64_t x) {
    x += 0x9e3779b97f4a7c15ULL;
    x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
    x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
    return x ^ (x >> 31);
}

struct Instruction {
    char op;
    int8_t i;
    int8_t j;
    int8_t d;
};

struct Candidate {
    int64_t val;
    char op;
    int8_t i;
    int8_t j;
    int8_t target_idx;  // -1 if not a missing target, else index in init_missing
};

struct TTEntry {
    uint64_t hash;
    uint32_t offset;
    uint8_t len;
    int8_t max_failed_rem;  // -1 if empty, else max rem_budget proved UNSAT
    uint16_t pad;
};

class ExactBBSolver {
   public:
    int64_t limit = 0;
    int max_steps = 0;
    int min_steps = 0;
    double time_limit = 5.0;
    std::string mode = "exact";

    std::vector<int64_t> seeds;
    std::vector<int64_t> raw_targets;
    std::vector<int64_t> init_missing;  // sorted unique targets not in seeds

    int num_initial_regs = 0;
    int effective_max_steps = 0;
    bool reg_capped = false;

    // State during DFS
    int64_t vals[MAX_REGS];
    int8_t regs[MAX_REGS];
    int n_vals = 0;
    uint64_t state_hash = 0;

    // Solution path
    Instruction path[MAX_REGS];
    std::vector<Instruction> best_program;

    // Transposition table
    std::vector<TTEntry> tt;
    std::vector<int64_t> arena;
    size_t tt_count = 0;
    uint64_t tt_hits = 0;

    // Stats & timing
    uint64_t states_explored = 0;
    bool time_exceeded = false;
    std::chrono::steady_clock::time_point wall_start;
    std::clock_t cpu_start = 0;

    // Per-depth scratch buffers to avoid allocations in DFS
    std::vector<Candidate> cand_buf[MAX_REGS + 1];

    ExactBBSolver() : tt(TT_SIZE) {
        for (auto& e : tt) {
            e.hash = 0;
            e.offset = 0;
            e.len = 0;
            e.max_failed_rem = -1;
            e.pad = 0;
        }
        arena.reserve(1 << 20);
        for (int d = 0; d <= MAX_REGS; ++d) {
            cand_buf[d].reserve(1024);
        }
    }

    inline double elapsed_wall() const {
        auto now = std::chrono::steady_clock::now();
        return std::chrono::duration<double>(now - wall_start).count();
    }

    inline double elapsed_cpu() const {
        std::clock_t now = std::clock();
        return static_cast<double>(now - cpu_start) / static_cast<double>(CLOCKS_PER_SEC);
    }

    inline bool check_time() {
        if ((states_explored & 4095ULL) == 0) {
            if (elapsed_wall() >= time_limit) {
                time_exceeded = true;
                return true;
            }
        }
        return time_exceeded;
    }

    inline int lb_reach(int64_t max_val, int64_t max_target) const {
        if (max_val >= max_target) return 0;
        int steps = 0;
        int64_t cur = max_val;
        while (cur < max_target) {
            __int128 nxt = (cur == 1) ? static_cast<__int128>(2)
                                      : (static_cast<__int128>(cur) * static_cast<__int128>(cur));
            if (nxt >= static_cast<__int128>(limit)) {
                cur = limit;
            } else {
                cur = static_cast<int64_t>(nxt);
            }
            ++steps;
            if (cur == limit && cur < max_target) {
                return MAX_REGS + 1;  // impossible
            }
        }
        return steps;
    }

    inline bool contains_val(int64_t v) const {
        return std::binary_search(vals, vals + n_vals, v);
    }

    inline int find_val_idx(int64_t v, int lo, int hi) const {
        while (lo <= hi) {
            int mid = lo + ((hi - lo) >> 1);
            if (vals[mid] == v) return mid;
            if (vals[mid] < v) {
                lo = mid + 1;
            } else {
                hi = mid - 1;
            }
        }
        return -1;
    }

    inline int find_target_idx(int64_t v, uint64_t missing_mask) const {
        if (missing_mask == 0) return -1;
        if (v < init_missing.front() || v > init_missing.back()) return -1;
        auto it = std::lower_bound(init_missing.begin(), init_missing.end(), v);
        if (it == init_missing.end() || *it != v) return -1;
        int idx = static_cast<int>(it - init_missing.begin());
        if ((missing_mask >> idx) & 1ULL) return idx;
        return -1;
    }

    // Exact O(|V| log |V|) check whether target t (not in vals) can be formed in 1 step
    bool find_one_step(int64_t t, int8_t dest, Instruction& out) const {
        if (t < 1 || t > limit) return false;
        // 1. t == 1: always v / v = 1
        if (t == 1) {
            out = {'/', regs[0], regs[0], dest};
            return true;
        }
        // 2. Addition: a + b == t (a <= b)
        {
            int l = 0, r = n_vals - 1;
            while (l <= r) {
                __int128 s = static_cast<__int128>(vals[l]) + static_cast<__int128>(vals[r]);
                if (s == t) {
                    out = {'+', regs[l], regs[r], dest};
                    return true;
                }
                if (s < t) {
                    ++l;
                } else {
                    --r;
                }
            }
        }
        // 3. Subtraction: b - a == t (b > a)
        {
            int l = 0, r = 1;
            while (l < n_vals && r < n_vals) {
                __int128 diff = static_cast<__int128>(vals[r]) - static_cast<__int128>(vals[l]);
                if (diff == t) {
                    out = {'-', regs[r], regs[l], dest};
                    return true;
                }
                if (diff < t) {
                    ++r;
                } else {
                    ++l;
                    if (l == r) ++r;
                }
            }
        }
        // 4. Multiplication: a * b == t (a <= b)
        for (int i = 0; i < n_vals; ++i) {
            __int128 sq = static_cast<__int128>(vals[i]) * static_cast<__int128>(vals[i]);
            if (sq > t) break;
            if (t % vals[i] == 0) {
                int64_t other = t / vals[i];
                int j = find_val_idx(other, i, n_vals - 1);
                if (j >= 0) {
                    out = {'*', regs[i], regs[j], dest};
                    return true;
                }
            }
        }
        // 5. Division: b / a == t (b == a * t, t >= 2)
        int64_t max_v = vals[n_vals - 1];
        for (int i = 0; i < n_vals; ++i) {
            __int128 prod = static_cast<__int128>(vals[i]) * static_cast<__int128>(t);
            if (prod > max_v) break;
            int j = find_val_idx(static_cast<int64_t>(prod), i + 1, n_vals - 1);
            if (j >= 0) {
                out = {'/', regs[j], regs[i], dest};
                return true;
            }
        }
        return false;
    }

    // Lookup TT: returns true if state is already proven UNSAT for >= rem_budget
    inline bool tt_lookup(int rem_budget) {
        size_t idx = static_cast<size_t>(state_hash) & TT_MASK;
        for (int p = 0; p < MAX_PROBES; ++p) {
            const TTEntry& e = tt[(idx + p) & TT_MASK];
            if (e.len == 0) return false;
            if (e.hash == state_hash && e.len == static_cast<uint8_t>(n_vals)) {
                if (std::memcmp(&arena[e.offset], vals, static_cast<size_t>(n_vals) * sizeof(int64_t)) == 0) {
                    if (e.max_failed_rem >= rem_budget) {
                        ++tt_hits;
                        return true;
                    }
                    return false;
                }
            }
        }
        return false;
    }

    // Record UNSAT proof for (vals, rem_budget)
    inline void tt_store_failed(int rem_budget) {
        size_t idx = static_cast<size_t>(state_hash) & TT_MASK;
        for (int p = 0; p < MAX_PROBES; ++p) {
            TTEntry& e = tt[(idx + p) & TT_MASK];
            if (e.len == 0) {
                if (tt_count >= MAX_TT_ENTRIES ||
                    arena.size() + static_cast<size_t>(n_vals) > MAX_ARENA_INTS) {
                    return;
                }
                e.hash = state_hash;
                e.offset = static_cast<uint32_t>(arena.size());
                e.len = static_cast<uint8_t>(n_vals);
                e.max_failed_rem = static_cast<int8_t>(rem_budget);
                arena.insert(arena.end(), vals, vals + n_vals);
                ++tt_count;
                return;
            }
            if (e.hash == state_hash && e.len == static_cast<uint8_t>(n_vals)) {
                if (std::memcmp(&arena[e.offset], vals, static_cast<size_t>(n_vals) * sizeof(int64_t)) == 0) {
                    if (rem_budget > e.max_failed_rem) {
                        e.max_failed_rem = static_cast<int8_t>(rem_budget);
                    }
                    return;
                }
            }
        }
    }

    inline int insert_val(int64_t v, int8_t r) {
        int pos = static_cast<int>(std::lower_bound(vals, vals + n_vals, v) - vals);
        if (pos < n_vals) {
            std::memmove(vals + pos + 1, vals + pos, static_cast<size_t>(n_vals - pos) * sizeof(int64_t));
            std::memmove(regs + pos + 1, regs + pos, static_cast<size_t>(n_vals - pos) * sizeof(int8_t));
        }
        vals[pos] = v;
        regs[pos] = r;
        ++n_vals;
        state_hash ^= splitmix64(static_cast<uint64_t>(v));
        return pos;
    }

    inline void remove_val(int pos, int64_t v) {
        state_hash ^= splitmix64(static_cast<uint64_t>(v));
        --n_vals;
        if (pos < n_vals) {
            std::memmove(vals + pos, vals + pos + 1, static_cast<size_t>(n_vals - pos) * sizeof(int64_t));
            std::memmove(regs + pos, regs + pos + 1, static_cast<size_t>(n_vals - pos) * sizeof(int8_t));
        }
    }

    bool dfs(int depth, int depth_limit, uint64_t missing_mask) {
        ++states_explored;
        if (check_time()) return false;

        if (missing_mask == 0) {
            best_program.assign(path, path + depth);
            return true;
        }

        int rem_budget = depth_limit - depth;
        int rem_targets = __builtin_popcountll(missing_mask);
        if (rem_targets > rem_budget) return false;

        int top_bit = 63 - __builtin_clzll(missing_mask);
        int64_t max_missing = init_missing[top_bit];
        int lbr = lb_reach(vals[n_vals - 1], max_missing);
        if (lbr > rem_budget) return false;

        int8_t dest = static_cast<int8_t>(num_initial_regs + depth);

        // Exact 1-step check when rem_budget == 1 (rem_targets must be 1)
        if (rem_budget == 1) {
            Instruction instr;
            if (find_one_step(max_missing, dest, instr)) {
                path[depth] = instr;
                best_program.assign(path, path + depth + 1);
                return true;
            }
            return false;
        }

        // TT lookup
        if (tt_lookup(rem_budget)) {
            return false;
        }

        // Exact forced-target case: every remaining step MUST cover a missing target!
        if (rem_targets == rem_budget) {
            uint64_t m = missing_mask;
            while (m) {
                int bit = __builtin_ctzll(m);
                m &= (m - 1);
                int64_t t = init_missing[bit];
                Instruction instr;
                if (find_one_step(t, dest, instr)) {
                    path[depth] = instr;
                    int pos = insert_val(t, dest);
                    bool ok = dfs(depth + 1, depth_limit, missing_mask ^ (1ULL << bit));
                    remove_val(pos, t);
                    if (ok) return true;
                    if (time_exceeded) return false;
                }
            }
            if (!time_exceeded) {
                tt_store_failed(rem_budget);
            }
            return false;
        }

        // General case: generate all distinct new reachable values in 1 step
        auto& cands = cand_buf[depth];
        cands.clear();

        // 1 via a / a if 1 not in vals
        if (vals[0] > 1) {
            int tidx = find_target_idx(1, missing_mask);
            cands.push_back({1, '/', regs[0], regs[0], static_cast<int8_t>(tidx)});
        }

        for (int i = 0; i < n_vals; ++i) {
            int64_t a = vals[i];
            int8_t ra = regs[i];

            // a + a
            {
                __int128 s = static_cast<__int128>(a) + static_cast<__int128>(a);
                if (s <= limit) {
                    int64_t v = static_cast<int64_t>(s);
                    if (!contains_val(v)) {
                        cands.push_back({v, '+', ra, ra, static_cast<int8_t>(find_target_idx(v, missing_mask))});
                    }
                }
            }
            // a * a
            {
                __int128 p = static_cast<__int128>(a) * static_cast<__int128>(a);
                if (p <= limit) {
                    int64_t v = static_cast<int64_t>(p);
                    if (!contains_val(v)) {
                        cands.push_back({v, '*', ra, ra, static_cast<int8_t>(find_target_idx(v, missing_mask))});
                    }
                }
            }

            for (int j = i + 1; j < n_vals; ++j) {
                int64_t b = vals[j];
                int8_t rb = regs[j];

                // a + b
                {
                    __int128 s = static_cast<__int128>(a) + static_cast<__int128>(b);
                    if (s <= limit) {
                        int64_t v = static_cast<int64_t>(s);
                        if (!contains_val(v)) {
                            cands.push_back({v, '+', ra, rb, static_cast<int8_t>(find_target_idx(v, missing_mask))});
                        }
                    }
                }
                // b - a (since b > a, always >= 1 and <= limit)
                {
                    int64_t v = b - a;
                    if (!contains_val(v)) {
                        cands.push_back({v, '-', rb, ra, static_cast<int8_t>(find_target_idx(v, missing_mask))});
                    }
                }
                // a * b
                {
                    __int128 p = static_cast<__int128>(a) * static_cast<__int128>(b);
                    if (p <= limit) {
                        int64_t v = static_cast<int64_t>(p);
                        if (!contains_val(v)) {
                            cands.push_back({v, '*', ra, rb, static_cast<int8_t>(find_target_idx(v, missing_mask))});
                        }
                    }
                }
                // b / a if exact
                if (b % a == 0) {
                    int64_t v = b / a;
                    if (!contains_val(v)) {
                        cands.push_back({v, '/', rb, ra, static_cast<int8_t>(find_target_idx(v, missing_mask))});
                    }
                }
            }
        }

        if (cands.empty()) {
            tt_store_failed(rem_budget);
            return false;
        }

        // Deduplicate by value (100% lossless)
        std::sort(cands.begin(), cands.end(), [](const Candidate& x, const Candidate& y) {
            return x.val < y.val;
        });
        size_t uniq = 0;
        for (size_t k = 0; k < cands.size(); ++k) {
            if (uniq == 0 || cands[k].val != cands[uniq - 1].val) {
                cands[uniq++] = cands[k];
            }
        }
        cands.resize(uniq);

        // Move ordering: missing targets first (for faster SAT)
        std::stable_partition(cands.begin(), cands.end(), [](const Candidate& c) {
            return c.target_idx >= 0;
        });

        // Iterate over a local copy? No, cand_buf[depth] is unique to this depth!
        for (size_t k = 0; k < cands.size(); ++k) {
            const Candidate& c = cands[k];
            path[depth] = {c.op, c.i, c.j, dest};
            int pos = insert_val(c.val, dest);
            uint64_t next_mask = (c.target_idx >= 0) ? (missing_mask ^ (1ULL << c.target_idx)) : missing_mask;
            bool ok = dfs(depth + 1, depth_limit, next_mask);
            remove_val(pos, c.val);
            if (ok) return true;
            if (time_exceeded) return false;
        }

        if (!time_exceeded) {
            tt_store_failed(rem_budget);
        }
        return false;
    }

    void solve_and_print() {
        wall_start = std::chrono::steady_clock::now();
        cpu_start = std::clock();

        num_initial_regs = static_cast<int>(seeds.size());
        if (num_initial_regs <= 0 || num_initial_regs > MAX_REGS) {
            std::cerr << "Invalid seeds count\n";
            std::exit(2);
        }

        // Initialize vals/regs with unique seeds
        std::vector<std::pair<int64_t, int8_t>> seed_pairs;
        seed_pairs.reserve(seeds.size());
        for (size_t idx = 0; idx < seeds.size(); ++idx) {
            seed_pairs.push_back({seeds[idx], static_cast<int8_t>(idx)});
        }
        std::sort(seed_pairs.begin(), seed_pairs.end(), [](const auto& a, const auto& b) {
            if (a.first != b.first) return a.first < b.first;
            return a.second < b.second;
        });
        n_vals = 0;
        state_hash = 0;
        for (const auto& sp : seed_pairs) {
            if (n_vals == 0 || sp.first != vals[n_vals - 1]) {
                vals[n_vals] = sp.first;
                regs[n_vals] = sp.second;
                state_hash ^= splitmix64(static_cast<uint64_t>(sp.first));
                ++n_vals;
            }
        }

        // Deduplicate targets and compute init_missing
        std::vector<int64_t> uniq_targets = raw_targets;
        std::sort(uniq_targets.begin(), uniq_targets.end());
        uniq_targets.erase(std::unique(uniq_targets.begin(), uniq_targets.end()), uniq_targets.end());

        bool impossible_target = false;
        init_missing.clear();
        for (int64_t t : uniq_targets) {
            if (t < 1 || t > limit) {
                impossible_target = true;
            }
            if (!contains_val(t)) {
                init_missing.push_back(t);
            }
        }

        int reg_cap = MAX_REGS - num_initial_regs;
        effective_max_steps = max_steps;
        reg_capped = false;
        if (effective_max_steps > reg_cap) {
            effective_max_steps = reg_cap;
            reg_capped = true;
        }

        std::string status = "UNSAT";
        int best_len = -1;
        int proven_lb = 0;

        if (impossible_target) {
            status = "UNSAT";
            proven_lb = max_steps + 1;
        } else if (init_missing.empty()) {
            status = "SAT";
            best_len = 0;
            proven_lb = 0;
            best_program.clear();
        } else {
            int lb_c = static_cast<int>(init_missing.size());
            int lb_r = lb_reach(vals[n_vals - 1], init_missing.back());
            int lb_init = std::max(lb_c, lb_r);
            proven_lb = lb_init;

            if (lb_init > effective_max_steps) {
                status = reg_capped ? "TIME_LIMIT" : "UNSAT";
            } else {
                uint64_t init_mask = (init_missing.size() == 64)
                                         ? ~0ULL
                                         : ((1ULL << init_missing.size()) - 1ULL);
                int start_d = std::max(lb_init, min_steps);
                for (int d = start_d; d <= effective_max_steps; ++d) {
                    if (elapsed_wall() >= time_limit) {
                        time_exceeded = true;
                        status = "TIME_LIMIT";
                        proven_lb = d;
                        break;
                    }
                    bool found = dfs(0, d, init_mask);
                    if (found) {
                        status = "SAT";
                        best_len = d;
                        proven_lb = (min_steps <= lb_init) ? d : lb_init;
                        break;
                    }
                    if (time_exceeded) {
                        status = "TIME_LIMIT";
                        proven_lb = d;
                        break;
                    }
                    proven_lb = d + 1;
                }
                if (status != "SAT" && status != "TIME_LIMIT") {
                    status = reg_capped ? "TIME_LIMIT" : "UNSAT";
                }
            }
        }

        double wall_s = elapsed_wall();
        double cpu_s = elapsed_cpu();

        // Emit clean JSON
        std::cout << "{";
        std::cout << "\"status\":\"" << status << "\",";
        if (best_len >= 0) {
            std::cout << "\"best_found_length\":" << best_len << ",";
        } else {
            std::cout << "\"best_found_length\":null,";
        }
        std::cout << "\"lower_bound\":" << proven_lb << ",";
        std::cout << "\"states_explored\":" << states_explored << ",";
        std::cout << "\"tt_hits\":" << tt_hits << ",";
        std::cout << "\"tt_entries\":" << tt_count << ",";
        std::cout << "\"is_globally_complete\":" << ((!reg_capped && mode == "exact") ? "true" : "false") << ",";
        std::cout << "\"cpu_seconds\":" << cpu_s << ",";
        std::cout << "\"wall_seconds\":" << wall_s << ",";
        if (status == "SAT") {
            std::cout << "\"program\":[";
            for (size_t k = 0; k < best_program.size(); ++k) {
                if (k > 0) std::cout << ",";
                const auto& ins = best_program[k];
                std::cout << "[\"" << ins.op << "\"," << static_cast<int>(ins.i) << ","
                          << static_cast<int>(ins.j) << "," << static_cast<int>(ins.d) << "]";
            }
            std::cout << "]";
        } else {
            std::cout << "\"program\":null";
        }
        std::cout << "}\n";
    }
};

std::vector<int64_t> parse_csv_int64(const std::string& s) {
    std::vector<int64_t> res;
    std::stringstream ss(s);
    std::string item;
    while (std::getline(ss, item, ',')) {
        if (!item.empty()) {
            res.push_back(std::stoll(item));
        }
    }
    return res;
}

}  // namespace

int main(int argc, char** argv) {
    ExactBBSolver solver;
    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        auto next_arg = [&]() -> std::string {
            if (i + 1 >= argc) {
                std::cerr << "Missing value for " << arg << "\n";
                std::exit(2);
            }
            return argv[++i];
        };
        if (arg == "--limit") {
            solver.limit = std::stoll(next_arg());
        } else if (arg == "--max-steps") {
            solver.max_steps = std::stoi(next_arg());
        } else if (arg == "--min-steps") {
            solver.min_steps = std::stoi(next_arg());
        } else if (arg == "--time-limit") {
            solver.time_limit = std::stod(next_arg());
        } else if (arg == "--seeds") {
            solver.seeds = parse_csv_int64(next_arg());
        } else if (arg == "--targets") {
            solver.raw_targets = parse_csv_int64(next_arg());
        } else if (arg == "--mode") {
            solver.mode = next_arg();
        } else {
            std::cerr << "Unknown argument: " << arg << "\n";
            return 2;
        }
    }
    if (solver.limit <= 0 || solver.seeds.empty()) {
        std::cerr << "Usage: exact_bb --limit <int> --max-steps <int> --time-limit <double> "
                     "--seeds <csv> --targets <csv> [--mode exact|bounded] [--min-steps <int>]\n";
        return 2;
    }
    solver.solve_and_print();
    return 0;
}
