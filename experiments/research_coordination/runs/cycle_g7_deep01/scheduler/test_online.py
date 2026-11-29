import unittest
from online import choose

class OnlineTest(unittest.TestCase):
    def test_p1_uses_only_current_observations_and_exploration(self):
        keys=[('a','shared'),('b','lns')]
        base={'a':10,'b':10}
        spent={keys[0]:5,keys[1]:0}
        rows={keys[0]:[dict(cpu=6,best_physical=9,best_dag=10,
                            states=1,unique=1,physical_valid=1)],keys[1]:[]}
        self.assertEqual(choose('P1',keys,spent,rows,base,0),keys[1])
        self.assertEqual(choose('P1',keys,spent,rows,base,1),keys[0])
        self.assertEqual(choose('P0',keys,spent,rows,base,1),keys[1])
