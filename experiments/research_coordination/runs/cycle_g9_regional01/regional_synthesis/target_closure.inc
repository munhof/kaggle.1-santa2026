    uint64_t forced_targets = 0;

    bool dfs(int depth, int depth_limit, uint64_t missing_mask) {
        // Make every required output that is already reachable before trying
        // another auxiliary. A feasible completion must make those outputs
        // anyway, and can read all prior values throughout the search.
        int positions[MAX_REGS];
        int64_t values[MAX_REGS];
        int added = 0;
        int pending = __builtin_popcountll(missing_mask);
        if (pending <= depth_limit - depth && elapsed_cpu() < time_limit) {
            while (missing_mask) {
                bool advanced = false;
                uint64_t candidates = missing_mask;
                while (candidates != 0) {
                    int bit = __builtin_ctzll(candidates);
                    uint64_t flag = 1ULL << bit;
                    candidates ^= flag;
                    int64_t v = init_missing[bit];
                    Instruction instruction;
                    int8_t dest = static_cast<int8_t>(num_initial_regs + depth + added);
                    if (!find_one_step(v, dest, instruction)) continue;
                    path[depth + added] = instruction;
                    values[added] = v;
                    positions[added++] = insert_val(v, dest);
                    ++forced_targets;
                    missing_mask ^= flag;
                    advanced = true;
                    break;
                }
                if (!advanced) break;
            }
        }
        bool found = dfs_open(depth + added, depth_limit, missing_mask);
        while (added > 0) {
            --added;
            remove_val(positions[added], values[added]);
        }
        return found;
    }
