import unittest
from merge import complementary

class MergeTests(unittest.TestCase):
    def test_requires_novelty_both_sides_and_shared_nonseed_port(self):
        base={(2,'+',1,1)}
        a={(4,'*',2,2)}
        b={(4,'+',1,3)}
        self.assertTrue(complementary(base,a,b))
        self.assertFalse(complementary(base,a,a))
        self.assertFalse(complementary(base,a,{(9,'*',3,3)}))
