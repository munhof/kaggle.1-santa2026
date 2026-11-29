import unittest
from unittest.mock import patch
from elf_calculator.constructors.elf_baselines import Puzzle,validate
from elf_calculator.optimizers.elf_schedule_select import select_schedule,schedule_program
from scripts import dag_scheduling_experiment as sched

class ScheduleSelectTest(unittest.TestCase):
 def test_reference_cases_preserve_best_options(self):
  p,base,_,cases=sched.load_cases()
  for g in cases.values():
   code,stats=select_schedule(p,base,g)
   self.assertEqual(len(code),199)
   self.assertIn(stats['winner'],('S1','S3'))
   validate(p,code)
 def test_fallback_invalid_compile_and_tie(self):
  p=Puzzle('p',[2,3],[5],30,48); original=[['+',0,1,2]]
  with patch('elf_calculator.optimizers.elf_schedule_select.plan',side_effect=ValueError('bad')):
   code,stats=select_schedule(p,original,{5:('+',2,3)})
  self.assertEqual(code,original);self.assertEqual(stats['winner'],'original')
  code,stats=select_schedule(p,original,{5:('+',2,3)})
  self.assertEqual(code,original);self.assertEqual(stats['winner'],'original')
 def test_disabled_and_provenance(self):
  p=Puzzle('p',[2,3],[5],30,48); original=[['+',0,1,2]]
  code,stats=select_schedule(p,original,{5:('+',2,3)},enabled=False)
  self.assertEqual(code,original)
  self.assertEqual(stats['winner'],'original')
  code,stats=schedule_program(p,original)
  self.assertEqual(code,original);self.assertFalse(stats['normalization_changed'])
