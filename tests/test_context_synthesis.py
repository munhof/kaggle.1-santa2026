import unittest
from elf_calculator.constructors.elf_baselines import Puzzle, validate
from scripts.context_synthesis import boundary, emit_tail, rank_values, compile_repair, bfs_result
from scripts.global_regions import regions


class PhysicalTest(unittest.TestCase):
    def setUp(self):
        self.p = Puzzle('fixture',[2,3,7,7],[5,12],100)
        # 5 is a transient target. r2 holds 7 before the region.
        self.code = [['+',0,1,4],['+',4,0,5],['+',5,4,6]]
        self.r = next(r for r in regions(self.p,self.code) if len(r['ops'])==3)

    def test_frontier_duplicates_future_transient_and_selector(self):
        ext, tail = boundary(self.p,self.code,self.r)
        self.assertEqual(ext,{7:[2,3]})
        self.assertNotIn(12,ext)
        result=bfs_result(self.p,self.r,7,500,1)
        self.assertEqual(result['status'],'IMPROVED')
        candidate,stats=compile_repair(self.p,self.code,self.r,7,result['path'],tail)
        self.assertEqual(validate(self.p,candidate)['steps'],2)
        self.assertTrue(all(k in stats['lengths'] for k in ('S0','S1','S3')))
        self.assertEqual(candidate[0][0],'+')

    def test_noncontiguous_and_unavailable(self):
        code=self.code[:1]+[['+',1,1,7]]+self.code[1:]
        ext, tail=boundary(self.p,code,dict(self.r,nodes=(0,2,3)))
        self.assertNotIn(6,ext)
        self.assertEqual(len(tail),1)
        with self.assertRaises(ValueError):
            emit_tail([2]+[None]*47,[(5,'+',2,3)])

    def test_status_and_order(self):
        self.assertEqual(bfs_result(self.p,self.r,11,0,1)['status'],'TIMEOUT')
        self.assertEqual(bfs_result(self.p,self.r,99,500,1)['status'],'OPTIMAL')
        for mode in ('Random','Guided'):
            args=(self.r,[4,7,9],100,mode,'fixture',1)
            self.assertEqual(rank_values(*args),rank_values(*args))

    def test_invalid_replacement_keeps_original(self):
        _,tail=boundary(self.p,self.code,self.r)
        code,row=compile_repair(self.p,self.code,self.r,7,[],tail)
        self.assertEqual(code,self.code)
        self.assertIn('error',row)

    def test_cut_input_generated_later_is_excluded(self):
        with self.assertRaisesRegex(ValueError, 'entradas ausentes'):
            boundary(self.p,self.code,dict(self.r,inputs=(2,5)))

    def test_external_read_before_overwrite_and_live_suffix(self):
        p=Puzzle('suffix',[2,3,7,7],[5,12,15],100)
        code=self.code+[['+',6,1,4]]
        r=next(r for r in regions(p,code) if r['nodes']==(0,1,2))
        _,tail=boundary(p,code,r)
        sol=bfs_result(p,r,7,500,1)
        candidate,stats=compile_repair(p,code,r,7,sol['path'],tail)
        self.assertEqual(stats['lengths']['direct'],3)
        self.assertTrue(validate(p,candidate)['valid'])

    def test_48_live_values_cannot_be_overwritten(self):
        registers=list(range(1,49))
        ops=[(49,'+',1,48)]+[(i+48,'+',i,48) for i in registers]
        with self.assertRaisesRegex(ValueError,'48 registros'):
            emit_tail(registers,ops)

    def test_zero_op_witness_and_wrong_witness(self):
        r=dict(self.r,outputs=(7,))
        self.assertEqual(bfs_result(self.p,r,7,500,1)['path'],())
        _,tail=boundary(self.p,self.code,self.r)
        for path in ([(5,'/',7,2)], [(101,'+',7,2)], [(12,'+',7,5)]):
            candidate,row=compile_repair(self.p,self.code,self.r,7,path,tail)
            self.assertEqual(row['winner'],'original')
            self.assertEqual(candidate,self.code)

    def test_late_search_keeps_limit(self):
        from scripts.f1_contextual_pilot import remaining_slot
        self.assertEqual(remaining_slot(0.02, 0.15, 0.1),0)
        self.assertAlmostEqual(remaining_slot(0.055,0.25,0.275),0.025)
        self.assertEqual(remaining_slot(0.055,0.01,0.275),0.055)
