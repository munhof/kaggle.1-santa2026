"""Apply the same CPU deadline checks to both G9 and its G8 search control."""


def source_with_cpu_deadline(source):
    watchdog = "if ((states_explored & 4095ULL) == 0)"
    wall_check = "elapsed_wall() >= time_limit"
    if source.count(watchdog) != 1 or source.count(wall_check) != 2:
        raise ValueError("Unexpected timing checks in G8 source")
    return (source.replace(wall_check, "elapsed_cpu() >= time_limit")
            .replace(watchdog, "if ((states_explored & 63ULL) == 0)"))
