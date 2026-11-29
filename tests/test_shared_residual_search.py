import unittest

from scripts.shared_residual_search import scaled_target_groups


class SharedResidualSearchTest(unittest.TestCase):
    def test_finds_targets_with_common_scaled_differences(self):
        groups = scaled_target_groups([100, 110, 120, 130], max_coefficient=4)
        self.assertIn((100, 10, ((110, 1), (120, 2), (130, 3))), groups)

    def test_ignores_groups_without_a_shared_scale(self):
        groups = scaled_target_groups([100, 111, 125], max_coefficient=4)
        self.assertEqual(groups, [])

    def test_keeps_a_shared_group_when_an_outlier_target_is_present(self):
        groups = scaled_target_groups([100, 110, 120, 131], max_coefficient=4)
        self.assertIn((100, 10, ((110, 1), (120, 2))), groups)


if __name__ == '__main__':
    unittest.main()
