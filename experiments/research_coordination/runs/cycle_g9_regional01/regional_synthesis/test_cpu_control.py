"""Run G8 arithmetic unchanged with a CPU watchdog for the comparison."""

import unittest

from experiments.research_coordination.runs.cycle_g9_regional01.regional_synthesis.cpu_control import source_with_cpu_deadline


class CPUControlTests(unittest.TestCase):
    def test_patch_changes_only_clock_and_watchdog_frequency(self):
        source = "if ((states_explored & 4095ULL) == 0) {\n" + "if (elapsed_wall() >= time_limit) {\n" * 2
        patched = source_with_cpu_deadline(source)
        self.assertEqual(
            patched.replace("63ULL", "4095ULL").replace("elapsed_cpu()", "elapsed_wall()"),
            source,
        )

    def test_fails_closed_on_unknown_g8_source(self):
        with self.assertRaises(ValueError):
            source_with_cpu_deadline("different G8 source")
