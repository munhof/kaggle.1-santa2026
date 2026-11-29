import unittest

from late_control import choose_late_control
from test_resume_regional import case


class LateControlTests(unittest.TestCase):
    def test_r3_prefers_smaller_input_boundary_then_slack(self):
        rows = [case("scored", "s1", "a", 6, 5, inputs=6),
                case("scored", "s2", "b", 8, 7, inputs=5),
                case("scored", "s3", "c", 8, 6, inputs=5)]
        selected, = choose_late_control(rows)
        self.assertEqual((selected["puzzle_id"], selected["role"]), ("s2", "late_scored_control"))
