import unittest
from controls import accept
from elf_calculator.constructors.elf_baselines import Puzzle

class ControlsTest(unittest.TestCase):
    def test_fallback_and_replay(self):
        p=Puzzle('toy',[2],[4],10)
        original=[['+',0,0,1]]
        self.assertIs(accept(p,original,[]),original)
        self.assertIs(accept(p,original,[['*',0,0,1]]),original)
