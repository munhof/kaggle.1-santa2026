import unittest

from resume_regional import choose_allocations


def case(dataset, pid, rid, size, bound, *, status="TIME_LIMIT", inputs=3):
    return dict(dataset=dataset, puzzle_id=pid, method="G9", attempts=[
        dict(status=status, lower_bound=bound, states_explored=10,
             checkpoint={"contract_sha256": "frozen", "min_steps": bound},
             region=dict(region_id=rid, region_size=size, input_count=inputs, output_count=1)),
    ])


class ResumeAllocationTests(unittest.TestCase):
    def test_selects_control_and_both_cohorts_deterministically(self):
        rows = [case("scored", "s1", "a", 8, 7), case("practice", "p1", "b", 6, 2),
                case("practice", "p2", "c", 8, 7), case("scored", "s2", "d", 8, 6),
                case("scored", "s3", "e", 7, 6, status="UNSAT"),
                case("practice", "p3", "f", 7, 7)]
        allocations = choose_allocations(rows, limit=3)
        self.assertEqual(allocations, choose_allocations(rows[::-1], limit=3))
        self.assertEqual(allocations[0]["role"], "small_contract_control")
        self.assertEqual([q["attempt"]["region"]["region_id"] for q in allocations], ["b", "a", "c"])

    def test_deduplicates_wrong_checkpoint_and_same_region(self):
        row = case("practice", "p1", "a", 8, 7)
        other = case("scored", "s2", "b", 6, 5)
        other["attempts"][0]["checkpoint"]["min_steps"] = 4
        allocations = choose_allocations([row, row, other])
        self.assertEqual(len(allocations), 1)

    def test_one_per_puzzle_before_repeated_work(self):
        rows = [case("practice", "p1", "a", 6, 5), case("practice", "p1", "b", 7, 6),
                case("practice", "p2", "c", 8, 5)]
        picked = choose_allocations(rows, limit=2)
        self.assertEqual([q["puzzle_id"] for q in picked], ["p1", "p2"])
