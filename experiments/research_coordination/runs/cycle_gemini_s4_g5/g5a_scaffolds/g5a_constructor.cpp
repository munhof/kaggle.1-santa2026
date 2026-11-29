// G5-A: Independent C++20 Multi-Base / Power-Ladder / Signed-Residue Backward Constructor
// Starts EXCLUSIVELY from (LIMIT, SEEDS, TARGETS, MAX_NODES, SECONDS, SEED).
// Uses __int128 for overflow-safe arithmetic up to and beyond 1e18.

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <map>
#include <numeric>
#include <random>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

using namespace std;

using i128 = __int128_t;
using u128 = __uint128_t;

static i128 parse_i128(const string &s) {
    if (s.empty()) throw runtime_error("empty integer");
    size_t i = 0;
    bool neg = false;
    if (s[i] == '-') {
        neg = true;
        ++i;
    } else if (s[i] == '+') {
        ++i;
    }
    i128 val = 0;
    for (; i < s.size(); ++i) {
        if (s[i] < '0' || s[i] > '9') throw runtime_error("invalid integer: " + s);
        val = val * 10 + (s[i] - '0');
    }
    return neg ? -val : val;
}

static string to_string_i128(i128 v) {
    if (v == 0) return "0";
    bool neg = v < 0;
    u128 x = neg ? static_cast<u128>(-v) : static_cast<u128>(v);
    string s;
    while (x > 0) {
        s.push_back(static_cast<char>('0' + (x % 10)));
        x /= 10;
    }
    if (neg) s.push_back('-');
    reverse(s.begin(), s.end());
    return s;
}

static int ctz_i128(i128 x) {
    if (x == 0) return 128;
    uint64_t lo = static_cast<uint64_t>(x);
    if (lo != 0) return __builtin_ctzll(lo);
    uint64_t hi = static_cast<uint64_t>(static_cast<u128>(x) >> 64);
    return 64 + __builtin_ctzll(hi);
}

static double log2_i128(i128 x) {
    if (x <= 1) return 0.0;
    return log2(static_cast<double>(x));
}

static uint64_t hash_i128(i128 v) {
    uint64_t lo = static_cast<uint64_t>(v);
    uint64_t hi = static_cast<uint64_t>(static_cast<u128>(v) >> 64);
    uint64_t h = lo ^ (hi * 0x9e3779b97f4a7c15ULL);
    h ^= h >> 30;
    h *= 0xbf58476d1ce4e5b9ULL;
    h ^= h >> 27;
    h *= 0x94d049bb133111ebULL;
    h ^= h >> 31;
    return h;
}

struct I128Hash {
    size_t operator()(i128 v) const noexcept {
        return static_cast<size_t>(hash_i128(v));
    }
};

static constexpr i128 FAST_U64_MAX = static_cast<i128>(numeric_limits<uint64_t>::max());

// Fast overflow-safe a * b <= limit check using u128 multiply (1 hardware mulq when a,b <= 2^64-1)
static inline bool fast_mul_ok(i128 a, i128 b, i128 limit, i128 &out) {
    if (a <= 0 || b <= 0) return false;
    if (a <= FAST_U64_MAX && b <= FAST_U64_MAX) {
        u128 prod = static_cast<u128>(static_cast<uint64_t>(a)) *
                    static_cast<u128>(static_cast<uint64_t>(b));
        if (prod <= static_cast<u128>(limit)) {
            out = static_cast<i128>(prod);
            return true;
        }
        return false;
    }
    if (a <= limit / b) {
        out = a * b;
        return true;
    }
    return false;
}

// Fast exact division/modulo using hardware 64-bit div when operands fit in uint64_t
static inline void fast_divmod(i128 a, i128 b, i128 &q, i128 &r) {
    if (a <= FAST_U64_MAX && b <= FAST_U64_MAX) {
        uint64_t ua = static_cast<uint64_t>(a);
        uint64_t ub = static_cast<uint64_t>(b);
        q = static_cast<i128>(ua / ub);
        r = static_cast<i128>(ua % ub);
    } else {
        q = a / b;
        r = a % b;
    }
}

struct Expr {
    i128 v = 0;
    int a = -1, b = -1;
    char op = 0;
    int cost = 0;
};

// Fast open-addressing integer-key hash table reused between targets.
// Zero is outside the calculator domain (1 <= v <= limit).
struct Index {
    vector<i128> keys;
    vector<int> ids;
    vector<size_t> used;
    size_t mask;

    explicit Index(int bits) : keys(size_t(1) << bits, 0), ids(keys.size(), -1), mask(keys.size() - 1) {}

    size_t slot(i128 v) const {
        size_t i = static_cast<size_t>(hash_i128(v)) & mask;
        while (keys[i] != 0 && keys[i] != v) {
            i = (i + 1) & mask;
        }
        return i;
    }

    int get(i128 v) const {
        if (v <= 0) return -1;
        size_t i = slot(v);
        return keys[i] != 0 ? ids[i] : -1;
    }

    bool insert(i128 v, int id) {
        if (v <= 0) return false;
        if (used.size() >= (keys.size() * 3) / 4) return false;
        size_t i = slot(v);
        if (keys[i] != 0) return false;
        used.push_back(i);
        keys[i] = v;
        ids[i] = id;
        return true;
    }

    void clear() {
        for (size_t i : used) keys[i] = 0;
        used.clear();
    }
};

struct Dictionary {
    i128 limit;
    size_t max_entries;
    Index index{18}; // 262,144 slots (~196k max entries, L3 cache friendly)
    vector<Expr> e;
    array<vector<pair<i128, int>>, 3> sorted;
    int n0 = 0, n1 = 0;

    explicit Dictionary(i128 limit, size_t max_entries = 90000)
        : limit(limit), max_entries(max_entries) {
        e.reserve(max_entries + 1024);
    }

    void add(i128 v, int a, int b, char op, int cost) {
        if (v <= 0 || v > limit || e.size() >= max_entries) return;
        if (index.insert(v, static_cast<int>(e.size()))) {
            e.push_back({v, a, b, op, cost});
        }
    }

    void combine(int i, int j, int cost) {
        i128 a = e[i].v, b = e[j].v;
        if (a <= limit - b) add(a + b, i, j, '+', cost);
        if (a != b) {
            if (a > b) add(a - b, i, j, '-', cost);
            else add(b - a, j, i, '-', cost);
        }
        i128 prod = 0;
        if (fast_mul_ok(a, b, limit, prod)) add(prod, i, j, '*', cost);
        if (a > b && b > 1) {
            i128 q = 0, r = 0;
            fast_divmod(a, b, q, r);
            if (r == 0) add(q, i, j, '/', cost);
        } else if (b > a && a > 1) {
            i128 q = 0, r = 0;
            fast_divmod(b, a, q, r);
            if (r == 0) add(q, j, i, '/', cost);
        }
    }

    void build(const vector<i128> &leaves) {
        index.clear();
        e.clear();
        for (auto &s : sorted) s.clear();
        for (i128 v : leaves) add(v, -1, -1, 0, 0);
        n0 = static_cast<int>(e.size());
        for (int i = 0; i < n0; ++i) {
            for (int j = 0; j <= i; ++j) {
                combine(i, j, 1);
            }
        }
        n1 = static_cast<int>(e.size());
        for (int i = n0; i < n1 && e.size() < max_entries; ++i) {
            for (int j = 0; j < n0 && e.size() < max_entries; ++j) {
                combine(i, j, 2);
            }
        }
        for (int i = 0; i < static_cast<int>(e.size()); ++i) {
            sorted[e[i].cost].emplace_back(e[i].v, i);
        }
        for (auto &s : sorted) sort(s.begin(), s.end());
    }
};

// A reduction encodes:
//   if op == '/': parent = child / factor
//   else:         parent = (child * factor) [op] atom, or atom - (child * factor) if op == 'r'
struct Link {
    int factor = -1;
    int atom = -1;
    char op = '+';
};

struct State {
    i128 v = 0;
    int cost = 0;
    int parent = -1;
    Link link;
    double rank = 0.0;
};

struct Search {
    Dictionary &d;
    int width;
    double alpha;
    int best = 1000;
    int end = -1;
    int terminal = -1;
    vector<State> history, next;
    unordered_map<i128, int, I128Hash> visited;

    Search(Dictionary &d, int width, double alpha)
        : d(d), width(width), alpha(alpha) {}

    int expr_cost(int id) const { return id < 0 ? 0 : 1 + d.e[id].cost; }

    void offer(int p, i128 v, int f, int a, char op) {
        if (v <= 0 || v > d.limit) return;
        int cost = history[p].cost + expr_cost(f) + expr_cost(a);
        if (cost >= best) return;
        int t = d.index.get(v);
        if (t >= 0) {
            if (cost + d.e[t].cost < best) {
                best = cost + d.e[t].cost;
                end = static_cast<int>(history.size());
                terminal = t;
                history.push_back({v, cost, p, {f, a, op}, 0.0});
            }
            return;
        }
        if (op == '/') return; // Only allow exact division as a terminal hit into d.index
        if (cost + 3 >= best || v >= history[p].v) return;

        double rank = cost + alpha * log2_i128(v);
        if (static_cast<int>(next.size()) == width && rank >= next.back().rank) return;
        auto prev = visited.find(v);
        if (prev != visited.end() && prev->second <= cost) return;
        for (auto it = next.begin(); it != next.end(); ++it) {
            if (it->v == v) {
                if (it->cost <= cost) return;
                next.erase(it);
                break;
            }
        }
        State s{v, cost, p, {f, a, op}, rank};
        auto it = upper_bound(next.begin(), next.end(), rank,
                              [](double k, const State &x) { return k < x.rank; });
        next.insert(it, s);
        if (static_cast<int>(next.size()) > width) next.pop_back();
    }

    void shifted(int p, i128 diff, int atom, char op) {
        int k = ctz_i128(diff);
        if (k > 120) k = 120;
        while (k >= 4) {
            i128 pw = (i128(1) << k);
            if (pw <= d.limit) {
                int f = d.index.get(pw);
                if (f >= 0) {
                    offer(p, diff >> k, f, atom, op);
                    break;
                }
            }
            --k;
        }
    }

    void expand(int p) {
        i128 v = history[p].v;
        // 1. Nearest neighbors in sorted depth 0/1/2
        for (auto &arr : d.sorted) {
            if (arr.empty()) continue;
            auto it = lower_bound(arr.begin(), arr.end(), make_pair(v, -1));
            ptrdiff_t base = it - arr.begin();
            for (int k = -3; k <= 3; ++k) {
                ptrdiff_t pos = base + k;
                if (pos < 0 || pos >= static_cast<ptrdiff_t>(arr.size())) continue;
                auto [a, id] = arr[pos];
                if (a == v) continue;
                i128 diff = (v > a) ? (v - a) : (a - v);
                offer(p, diff, -1, id, v > a ? '+' : 'r');
            }
        }

        // 2. Exact division terminal check: v = u / b where u = v * b in d.index
        for (const auto &[b, bi] : d.sorted[0]) {
            if (b <= 1) continue;
            i128 u = 0;
            if (!fast_mul_ok(v, b, d.limit, u)) break;
            if (d.index.get(u) >= 0) {
                offer(p, u, bi, -1, '/');
            }
        }

        // 3. Signed quotient/remainder, additive/subtractive shifts, approximate products
        for (int i = 0; i < d.n1; ++i) {
            i128 a = d.e[i].v;
            if (a <= 1) continue;

            if (a != v) {
                i128 diff = (v > a) ? (v - a) : (a - v);
                if (d.index.get(diff) >= 0) {
                    offer(p, diff, -1, i, v > a ? '+' : 'r');
                }
                if ((diff & 15) == 0) {
                    shifted(p, diff, i, v > a ? '+' : 'r');
                }
            }
            if (a <= d.limit - v) {
                i128 sum = a + v;
                if (d.index.get(sum) >= 0) {
                    offer(p, sum, -1, i, '-');
                }
                if ((sum & 15) == 0) {
                    shifted(p, sum, i, '-');
                }
            }

            if (a >= v) continue;
            i128 q = 0, r = 0;
            fast_divmod(v, a, q, r);
            if (r == 0) {
                offer(p, q, i, -1, '+');
                continue;
            }
            int rid = d.index.get(r);
            if (rid >= 0) {
                offer(p, q, i, rid, '+');
            }
            i128 comp = a - r;
            if (comp <= d.limit - v) {
                int cid = d.index.get(comp);
                if (cid >= 0) {
                    offer(p, q + 1, i, cid, '-');
                }
            }

            // Approximate product a * b +/- err (check depth 0 and 1 for speed)
            if (i < d.n0 && q > 16) {
                for (int level = 0; level < 2; ++level) {
                    const auto &arr = d.sorted[level];
                    if (arr.empty()) continue;
                    auto it = lower_bound(arr.begin(), arr.end(), make_pair(q, -1));
                    ptrdiff_t base = it - arr.begin();
                    for (int k = -1; k <= 0; ++k) {
                        ptrdiff_t pos = base + k;
                        if (pos < 0 || pos >= static_cast<ptrdiff_t>(arr.size())) continue;
                        auto [b, bi] = arr[pos];
                        i128 mul = 0;
                        if (!fast_mul_ok(a, b, d.limit, mul)) continue;
                        if (mul == v) continue;
                        int mid = d.index.get(mul);
                        if (mid >= 0) {
                            i128 err = (mul < v) ? (v - mul) : (mul - v);
                            offer(p, err, -1, mid, mul < v ? '+' : 'r');
                        }
                    }
                }
            }
        }
    }

    void run(i128 target) {
        history.push_back({target, 0, -1, {}, 0.0});
        int id = d.index.get(target);
        if (id >= 0) {
            end = 0;
            terminal = id;
            best = d.e[id].cost;
            return;
        }
        vector<int> front{0};
        for (int depth = 0; depth < 14 && !front.empty(); ++depth) {
            next.clear();
            for (int p : front) {
                if (history[p].cost + 3 < best) expand(p);
            }
            front.clear();
            for (const State &s : next) {
                if (s.cost + 3 >= best) continue;
                visited[s.v] = s.cost;
                front.push_back(static_cast<int>(history.size()));
                history.push_back(s);
            }
        }
    }
};

struct Recipe {
    i128 v;
    char op;
    i128 a;
    i128 b;
};

struct StrategyConfig {
    string name;
    int scaffold_kind; // 0..11
    int order_kind;    // 0: desc, 1: asc, 2: closest_desc, 3: closest_asc, 4: random, 5: alternating
    int beam_width;
    double alpha;
    int max_leaves;
    int param; // extra base/seed selector
};

struct Constructor {
    i128 limit;
    vector<i128> seeds;
    vector<i128> targets;
    unordered_set<i128, I128Hash> seed_set;
    unordered_map<i128, Recipe, I128Hash> defs;
    vector<i128> order_created;
    vector<i128> palette;

    Constructor(i128 limit, const vector<i128> &seeds, const vector<i128> &targets)
        : limit(limit), seeds(seeds), targets(targets) {
        for (i128 s : seeds) seed_set.insert(s);
    }

    bool has(i128 v) const {
        return seed_set.count(v) > 0 || defs.count(v) > 0;
    }

    i128 try_make(char op, i128 a, i128 b) {
        if (!has(a) || !has(b)) return -1;
        i128 v = 0;
        if (op == '+') {
            if (a > limit - b) return -1;
            v = a + b;
        } else if (op == '-') {
            if (a <= b) return -1;
            v = a - b;
        } else if (op == '*') {
            if (b <= 0 || a > limit / b) return -1;
            v = a * b;
        } else if (op == '/') {
            if (b <= 0 || a % b != 0) return -1;
            v = a / b;
        } else {
            return -1;
        }
        if (v <= 0 || v > limit) return -1;
        if (!has(v)) {
            defs[v] = {v, op, a, b};
            order_created.push_back(v);
        }
        return v;
    }

    i128 make_checked(char op, i128 a, i128 b) {
        i128 v = try_make(op, a, b);
        if (v < 0) throw runtime_error("invalid construction in make_checked");
        return v;
    }

    void add_palette(i128 v) {
        if (v > 0 && v <= limit && has(v)) palette.push_back(v);
    }

    void ensure_one() {
        if (!has(1)) {
            make_checked('/', seeds[0], seeds[0]);
        }
        add_palette(1);
    }

    i128 build_binary(i128 v) {
        if (v <= 0 || v > limit) throw runtime_error("binary target out of bounds");
        if (has(v)) return v;
        ensure_one();
        if (has(v)) return v;
        i128 h = build_binary(v / 2);
        i128 twice = make_checked('+', h, h);
        return (v % 2 != 0) ? make_checked('+', twice, 1) : twice;
    }

    i128 build_pow2(int k) {
        if (k < 0 || k > 125) return -1;
        i128 v = (i128(1) << k);
        if (v > limit) return -1;
        if (has(v)) return v;
        ensure_one();
        if (k == 0) return 1;
        if (k == 1) return try_make('+', 1, 1);
        i128 r = build_pow2(k - k / 2);
        i128 l = build_pow2(k / 2);
        if (l < 0 || r < 0) return -1;
        return try_make('*', l, r);
    }

    void build_power_ladder(i128 base, int max_steps) {
        if (base < 2 || base > limit || !has(base)) return;
        add_palette(base);
        // Squaring ladder: b^2, b^4, b^8, ...
        vector<i128> sq = {base};
        i128 cur = base;
        while (cur <= limit / cur && static_cast<int>(sq.size()) < max_steps) {
            i128 nxt = try_make('*', cur, cur);
            if (nxt < 0) break;
            add_palette(nxt);
            sq.push_back(nxt);
            cur = nxt;
        }
        // Intermediate powers: b^3, b^5, b^6, b^12, ...
        if (sq.size() >= 2 && sq[0] <= limit / sq[1]) {
            i128 b3 = try_make('*', sq[1], sq[0]);
            if (b3 > 0) {
                add_palette(b3);
                if (b3 <= limit / b3) {
                    i128 b6 = try_make('*', b3, b3);
                    if (b6 > 0) add_palette(b6);
                }
            }
        }
        for (size_t i = 1; i + 1 < sq.size(); ++i) {
            if (sq[i] <= limit / sq[i + 1]) {
                i128 prod = try_make('*', sq[i], sq[i + 1]);
                if (prod > 0) add_palette(prod);
            }
        }
    }

    void build_small_const(i128 c) {
        if (c <= 0 || c > limit) return;
        if (!has(c)) build_binary(c);
        add_palette(c);
    }

    void setup_scaffold(const StrategyConfig &cfg) {
        palette.clear();
        for (i128 s : seeds) add_palette(s);
        ensure_one();

        int kind = cfg.scaffold_kind;
        if (kind == 0) {
            // Classic pow2 + odd constants
            for (int k : {1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 16, 20, 24, 32, 40, 48, 56}) {
                i128 pw = build_pow2(k);
                if (pw > 0) add_palette(pw);
            }
            for (int c : {3, 5, 7, 9, 11, 13, 15, 17, 19, 23, 31}) build_small_const(c);
        } else if (kind == 1) {
            // Sparse squaring pow2 ladder
            for (int k : {1, 2, 4, 8, 16, 32, 3, 6, 12, 24, 48}) {
                i128 pw = build_pow2(k);
                if (pw > 0) add_palette(pw);
            }
            for (int c : {3, 5, 7, 9}) build_small_const(c);
        } else if (kind == 2) {
            // Base-3 power ladder
            build_small_const(2);
            build_small_const(3);
            build_power_ladder(3, 10);
            for (int c : {4, 5, 6, 7, 8}) build_small_const(c);
        } else if (kind == 3) {
            // Base-5 / Base-10 power ladder
            build_small_const(2);
            build_small_const(5);
            i128 ten = try_make('*', 2, 5);
            if (ten > 0) build_power_ladder(ten, 8);
            build_power_ladder(5, 8);
            for (int c : {3, 4, 7, 8, 9}) build_small_const(c);
        } else if (kind == 4) {
            // Seed squaring ladder
            vector<i128> cand_seeds;
            for (i128 s : seeds) if (s >= 2) cand_seeds.push_back(s);
            if (!cand_seeds.empty()) {
                i128 b = cand_seeds[cfg.param % cand_seeds.size()];
                build_power_ladder(b, 10);
            }
            for (int k : {1, 2, 4, 8, 16}) {
                i128 pw = build_pow2(k);
                if (pw > 0) add_palette(pw);
            }
            for (size_t i = 0; i < seeds.size(); ++i) {
                for (size_t j = i + 1; j < seeds.size(); ++j) {
                    i128 a = seeds[i], b = seeds[j];
                    i128 d = (a > b) ? try_make('-', a, b) : try_make('-', b, a);
                    if (d > 0) add_palette(d);
                    i128 sm = try_make('+', a, b);
                    if (sm > 0) add_palette(sm);
                }
            }
        } else if (kind == 5) {
            // Seed product ladder
            vector<i128> prods;
            for (size_t i = 0; i < seeds.size(); ++i) {
                for (size_t j = i; j < seeds.size(); ++j) {
                    i128 p = try_make('*', seeds[i], seeds[j]);
                    if (p >= 2) {
                        add_palette(p);
                        prods.push_back(p);
                    }
                }
            }
            if (!prods.empty()) {
                i128 b = prods[cfg.param % prods.size()];
                build_power_ladder(b, 8);
            }
            for (int c : {2, 3, 4, 5, 7, 8}) build_small_const(c);
        } else if (kind == 6) {
            // Seed sum ladder
            vector<i128> sums;
            for (size_t i = 0; i < seeds.size(); ++i) {
                for (size_t j = i; j < seeds.size(); ++j) {
                    i128 sm = try_make('+', seeds[i], seeds[j]);
                    if (sm >= 2) {
                        add_palette(sm);
                        sums.push_back(sm);
                    }
                }
            }
            if (!sums.empty()) {
                i128 b = sums[cfg.param % sums.size()];
                build_power_ladder(b, 8);
            }
            for (int c : {2, 3, 4, 5, 6, 8, 12}) build_small_const(c);
        } else if (kind == 7) {
            // Mixed base 6 / 12
            build_small_const(2);
            build_small_const(3);
            i128 six = try_make('*', 2, 3);
            if (six > 0) {
                build_power_ladder(six, 8);
                i128 twelve = try_make('+', six, six);
                if (twelve > 0) build_power_ladder(twelve, 8);
            }
            for (int c : {4, 5, 7, 8, 9, 10, 11}) build_small_const(c);
        } else if (kind == 8) {
            // Prime base ladder (7, 11, 13, 17, 19, 23, 29, 31)
            static const int primes[] = {7, 11, 13, 17, 19, 23, 29, 31};
            int p = primes[cfg.param % 8];
            for (int c : {2, 3, 4, 5, 6}) build_small_const(c);
            if (p <= limit) {
                build_small_const(p);
                build_power_ladder(p, 8);
            }
        } else if (kind == 9) {
            // Minimal seeds-only scaffold (grows purely from seeds + solved targets)
            build_small_const(2);
            for (size_t i = 0; i < seeds.size(); ++i) {
                for (size_t j = i; j < seeds.size(); ++j) {
                    i128 sm = try_make('+', seeds[i], seeds[j]);
                    if (sm > 0) add_palette(sm);
                    i128 pr = try_make('*', seeds[i], seeds[j]);
                    if (pr > 0) add_palette(pr);
                    if (seeds[i] != seeds[j]) {
                        i128 df = (seeds[i] > seeds[j]) ? try_make('-', seeds[i], seeds[j])
                                                        : try_make('-', seeds[j], seeds[i]);
                        if (df > 0) add_palette(df);
                    }
                }
            }
        } else if (kind == 10) {
            // Fibonacci-like additive ladder from seeds + squaring
            build_small_const(2);
            i128 a = seeds[0];
            i128 b = (seeds.size() > 1) ? seeds[1] : (try_make('+', a, 1) > 0 ? a + 1 : a);
            for (int step = 0; step < 10; ++step) {
                i128 c = try_make('+', a, b);
                if (c < 0) break;
                add_palette(c);
                a = b;
                b = c;
            }
            if (b >= 2) build_power_ladder(b, 6);
            for (int k : {2, 4, 8, 16, 32}) {
                i128 pw = build_pow2(k);
                if (pw > 0) add_palette(pw);
            }
        } else {
            // Hybrid: pow2 + seed base ladder
            for (int k : {1, 2, 3, 4, 6, 8, 12, 16, 24, 32}) {
                i128 pw = build_pow2(k);
                if (pw > 0) add_palette(pw);
            }
            for (i128 s : seeds) {
                if (s >= 2) {
                    build_power_ladder(s, 7);
                    break;
                }
            }
            for (int c : {3, 5, 7, 11, 13}) build_small_const(c);
        }
    }

    vector<i128> order_targets(int order_kind, mt19937_64 &rng) const {
        vector<i128> ts = targets;
        sort(ts.begin(), ts.end());
        ts.erase(unique(ts.begin(), ts.end()), ts.end());
        if (ts.size() <= 1) return ts;

        if (order_kind == 0) {
            reverse(ts.begin(), ts.end()); // largest-first
        } else if (order_kind == 1) {
            // smallest-first (already sorted)
        } else if (order_kind == 2 || order_kind == 3) {
            // closest-to-previous greedy chain
            vector<i128> rem = ts;
            vector<i128> out;
            out.reserve(ts.size());
            size_t idx = (order_kind == 2) ? (rem.size() - 1) : 0;
            out.push_back(rem[idx]);
            rem.erase(rem.begin() + static_cast<ptrdiff_t>(idx));
            while (!rem.empty()) {
                i128 prev = out.back();
                size_t best_i = 0;
                i128 best_d = (rem[0] > prev) ? (rem[0] - prev) : (prev - rem[0]);
                for (size_t i = 1; i < rem.size(); ++i) {
                    i128 d = (rem[i] > prev) ? (rem[i] - prev) : (prev - rem[i]);
                    if (d < best_d) {
                        best_d = d;
                        best_i = i;
                    }
                }
                out.push_back(rem[best_i]);
                rem.erase(rem.begin() + static_cast<ptrdiff_t>(best_i));
            }
            ts = std::move(out);
        } else if (order_kind == 4) {
            shuffle(ts.begin(), ts.end(), rng);
        } else {
            // alternating large / small
            vector<i128> out;
            out.reserve(ts.size());
            size_t lo = 0, hi = ts.size() - 1;
            while (lo <= hi) {
                out.push_back(ts[hi]);
                if (lo < hi) out.push_back(ts[lo]);
                if (hi == 0) break;
                ++lo;
                --hi;
            }
            ts = std::move(out);
        }
        return ts;
    }

    i128 materialize(const Dictionary &d, int id) {
        const Expr &ex = d.e[id];
        if (has(ex.v)) return ex.v;
        i128 r = materialize(d, ex.b);
        i128 l = materialize(d, ex.a);
        return make_checked(ex.op, l, r);
    }

    bool solve(const StrategyConfig &cfg, mt19937_64 &rng,
               chrono::steady_clock::time_point deadline, bool enforce_deadline) {
        setup_scaffold(cfg);
        vector<i128> ordered_targets = order_targets(cfg.order_kind, rng);
        Dictionary d(limit, 85000);
        vector<i128> done_targets;

        for (i128 target : ordered_targets) {
            if (enforce_deadline && chrono::steady_clock::now() >= deadline) {
                return false;
            }
            if (!has(target)) {
                vector<i128> leaves;
                unordered_set<i128, I128Hash> used;
                auto add_leaf = [&](i128 v) {
                    if (static_cast<int>(leaves.size()) >= cfg.max_leaves) return;
                    if (v > 0 && v <= limit && has(v) && used.insert(v).second) {
                        leaves.push_back(v);
                    }
                };
                for (i128 s : seeds) add_leaf(s);
                // Keep a compact core from palette so solved targets and hubs always fit
                int pal_cap = min(static_cast<int>(palette.size()), max(12, cfg.max_leaves / 2));
                for (int pi = 0; pi < pal_cap; ++pi) add_leaf(palette[pi]);
                // Prioritize already-solved targets closest to the current target
                if (!done_targets.empty()) {
                    vector<pair<i128, i128>> by_dist;
                    by_dist.reserve(done_targets.size());
                    for (i128 dt : done_targets) {
                        i128 dist = (dt > target) ? (dt - target) : (target - dt);
                        by_dist.emplace_back(dist, dt);
                    }
                    sort(by_dist.begin(), by_dist.end());
                    int dt_cap = min(static_cast<int>(by_dist.size()), max(8, cfg.max_leaves / 3));
                    for (int di = 0; di < dt_cap; ++di) add_leaf(by_dist[di].second);
                }
                for (auto it = order_created.rbegin(); it != order_created.rend(); ++it) {
                    add_leaf(*it);
                }
                for (i128 v : palette) add_leaf(v);

                d.build(leaves);
                Search s(d, cfg.beam_width, cfg.alpha);
                s.run(target);
                if (s.end < 0) {
                    build_binary(target);
                } else {
                    i128 v = materialize(d, s.terminal);
                    for (int p = s.end; s.history[p].parent >= 0; p = s.history[p].parent) {
                        Link l = s.history[p].link;
                        if (l.op == '/') {
                            i128 f = materialize(d, l.factor);
                            v = make_checked('/', v, f);
                        } else {
                            if (l.factor >= 0) {
                                i128 f = materialize(d, l.factor);
                                v = make_checked('*', v, f);
                            }
                            if (l.atom >= 0) {
                                i128 a = materialize(d, l.atom);
                                v = (l.op == 'r') ? make_checked('-', a, v)
                                                  : make_checked(l.op, v, a);
                            }
                        }
                    }
                    if (v != target) {
                        build_binary(target);
                    }
                }
            }
            done_targets.push_back(target);
        }
        return true;
    }

    // Exact global live_closure(seeds, targets, defs, limit)
    // Verifies acyclicity, exact arithmetic, and 1 <= v <= limit.
    bool live_closure(vector<Recipe> &out_live) const {
        out_live.clear();
        unordered_map<i128, int, I128Hash> color; // 0: unvisited, 1: active, 2: done

        auto dfs = [&](auto &&self, i128 v) -> bool {
            if (v <= 0 || v > limit) return false;
            if (seed_set.count(v) > 0) return true;
            auto cit = color.find(v);
            if (cit != color.end()) {
                return cit->second == 2; // cycle if == 1
            }
            auto dit = defs.find(v);
            if (dit == defs.end()) return false;
            const Recipe &rec = dit->second;
            color[v] = 1;
            if (!self(self, rec.a) || !self(self, rec.b)) return false;

            // Verify exact arithmetic & bounds
            if (rec.op == '+') {
                if (rec.a > limit - rec.b || rec.a + rec.b != rec.v) return false;
            } else if (rec.op == '-') {
                if (rec.a <= rec.b || rec.a - rec.b != rec.v) return false;
            } else if (rec.op == '*') {
                if (rec.b <= 0 || rec.a > limit / rec.b || rec.a * rec.b != rec.v) return false;
            } else if (rec.op == '/') {
                if (rec.b <= 0 || rec.a % rec.b != 0 || rec.a / rec.b != rec.v) return false;
            } else {
                return false;
            }

            color[v] = 2;
            out_live.push_back(rec);
            return true;
        };

        for (i128 t : targets) {
            if (!dfs(dfs, t)) return false;
        }
        return true;
    }
};

static uint64_t dag_signature(const vector<Recipe> &recs) {
    vector<uint64_t> hashes;
    hashes.reserve(recs.size());
    for (const auto &r : recs) {
        i128 a = r.a, b = r.b;
        if ((r.op == '+' || r.op == '*') && a > b) swap(a, b);
        uint64_t h = hash_i128(r.v);
        h ^= hash_i128(a) * 0x9e3779b97f4a7c15ULL;
        h ^= hash_i128(b) * 0xbf58476d1ce4e5b9ULL;
        h ^= static_cast<uint64_t>(r.op) * 0x94d049bb133111ebULL;
        hashes.push_back(h);
    }
    sort(hashes.begin(), hashes.end());
    uint64_t acc = 0xcbf29ce484222325ULL;
    for (uint64_t h : hashes) {
        acc ^= h;
        acc *= 0x100000001b3ULL;
    }
    return acc;
}

static vector<StrategyConfig> build_portfolio() {
    return {
        {"pow2_classic_desc",      0, 0, 14, 0.18, 40, 0},
        {"pow2_classic_asc",       0, 1, 14, 0.18, 40, 0},
        {"pow2_classic_close_d",   0, 2, 16, 0.14, 42, 0},
        {"pow2_sparse_desc",       1, 0, 12, 0.16, 36, 0},
        {"pow2_sparse_close_a",    1, 3, 14, 0.22, 36, 0},
        {"pow3_ladder_desc",       2, 0, 12, 0.18, 36, 0},
        {"pow3_ladder_asc",        2, 1, 12, 0.14, 36, 0},
        {"pow10_ladder_desc",      3, 0, 12, 0.18, 36, 0},
        {"pow10_ladder_close_d",   3, 2, 12, 0.22, 36, 0},
        {"seed_sq_0_desc",         4, 0, 12, 0.16, 36, 0},
        {"seed_sq_1_asc",          4, 1, 12, 0.20, 36, 1},
        {"seed_sq_2_rand",         4, 4, 12, 0.14, 36, 2},
        {"seed_prod_0_desc",       5, 0, 12, 0.18, 36, 0},
        {"seed_prod_1_close_d",    5, 2, 12, 0.15, 36, 1},
        {"seed_sum_0_desc",        6, 0, 12, 0.18, 36, 0},
        {"seed_sum_1_alt",         6, 5, 12, 0.22, 36, 1},
        {"base6_12_desc",          7, 0, 12, 0.18, 36, 0},
        {"base6_12_asc",           7, 1, 12, 0.14, 36, 0},
        {"prime_7_desc",           8, 0, 12, 0.18, 36, 0},
        {"prime_11_asc",           8, 1, 12, 0.18, 36, 1},
        {"prime_13_close_d",       8, 2, 12, 0.16, 36, 2},
        {"prime_17_rand",          8, 4, 12, 0.22, 36, 3},
        {"minimal_seeds_desc",     9, 0, 16, 0.16, 40, 0},
        {"minimal_seeds_asc",      9, 1, 16, 0.16, 40, 0},
        {"minimal_seeds_close_d",  9, 2, 16, 0.20, 40, 0},
        {"fib_ladder_desc",       10, 0, 12, 0.18, 36, 0},
        {"hybrid_pow2_seed_desc", 11, 0, 16, 0.15, 42, 0},
        {"hybrid_pow2_seed_rand", 11, 4, 16, 0.24, 42, 0},
        {"pow2_classic_rand_1",    0, 4, 16, 0.12, 42, 1},
        {"pow2_classic_alt",       0, 5, 14, 0.26, 40, 2},
    };
}

static void emit_candidate(const vector<Recipe> &live, const string &strategy, uint64_t seed) {
    cout << "{\"type\":\"candidate\",\"dag_nodes\":" << live.size()
         << ",\"strategy\":\"" << strategy
         << "\",\"seed\":" << seed
         << ",\"recipes\":[";
    for (size_t i = 0; i < live.size(); ++i) {
        if (i > 0) cout << ',';
        cout << '[' << to_string_i128(live[i].v)
             << ",\"" << live[i].op << "\","
             << to_string_i128(live[i].a) << ','
             << to_string_i128(live[i].b) << ']';
    }
    cout << "]}\n";
    cout.flush();
}

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);

    i128 limit = 0;
    vector<i128> seeds;
    vector<i128> targets;
    int max_nodes = 4096;
    double seconds = 2.0;
    uint64_t base_seed = 42;

    string key;
    while (cin >> key) {
        if (key == "LIMIT") {
            string tok;
            cin >> tok;
            limit = parse_i128(tok);
        } else if (key == "SEEDS") {
            int n = 0;
            cin >> n;
            seeds.clear();
            for (int i = 0; i < n; ++i) {
                string tok;
                cin >> tok;
                seeds.push_back(parse_i128(tok));
            }
        } else if (key == "TARGETS") {
            int m = 0;
            cin >> m;
            targets.clear();
            for (int i = 0; i < m; ++i) {
                string tok;
                cin >> tok;
                targets.push_back(parse_i128(tok));
            }
        } else if (key == "MAX_NODES") {
            cin >> max_nodes;
        } else if (key == "SECONDS") {
            cin >> seconds;
        } else if (key == "SEED") {
            cin >> base_seed;
        } else {
            cerr << "Unknown input key: " << key << "\n";
            return 2;
        }
    }

    if (limit <= 0 || seeds.empty() || targets.empty()) {
        cerr << "Invalid input: LIMIT, SEEDS, TARGETS required\n";
        return 2;
    }

    auto t_start = chrono::steady_clock::now();
    auto deadline = t_start + chrono::duration_cast<chrono::steady_clock::duration>(
                                  chrono::duration<double>(max(0.05, seconds)));

    vector<StrategyConfig> portfolio = build_portfolio();
    unordered_set<uint64_t> seen_sigs;

    int completed_restarts = 0;
    for (size_t idx = 0; idx < portfolio.size(); ++idx) {
        if (completed_restarts > 0 && chrono::steady_clock::now() >= deadline) {
            break;
        }
        const StrategyConfig &cfg = portfolio[idx];
        uint64_t run_seed = base_seed + static_cast<uint64_t>(idx) * 1000003ULL;
        mt19937_64 rng(run_seed);

        Constructor ctor(limit, seeds, targets);
        bool ok = ctor.solve(cfg, rng, deadline, completed_restarts > 0);
        if (!ok) break;
        ++completed_restarts;

        vector<Recipe> live;
        if (!ctor.live_closure(live)) continue;
        if (static_cast<int>(live.size()) > max_nodes) continue;

        uint64_t sig = dag_signature(live);
        if (seen_sigs.insert(sig).second) {
            emit_candidate(live, cfg.name, run_seed);
        }
    }

    return 0;
}
