import unittest
from scripts.global_regions import regions, solve, library
from elf_calculator.constructors.elf_baselines import Puzzle


class Contracts(unittest.TestCase):
    def test_live_and_transient(self):
        p = Puzzle('r', [2,3], [5,18], 50)
        code = [['+',0,1,2],['+',2,1,3],['+',3,0,4],['+',4,3,4]]
        rs = regions(p,code,3,3,3,3)
        cut = next(r for r in rs if r['nodes']==(0,1,2))
        self.assertEqual(cut['outputs'], (5,8,10))
        self.assertEqual(cut['inputs'], (2,3))

    def test_shared_exact_and_cutoff(self):
        found = solve((2,), (4,8), 80, 4, 'bfs', 1000, 1)
        self.assertEqual(len(found['path']),2)
        self.assertTrue(found['proven'])
        self.assertFalse(solve((2,), (31,), 80, 6, 'bfs', 0, 1)['proven'])

class Transfer(unittest.TestCase):
    def test_shorter_complete_program_and_fallback_boundary(self):
        from scripts.global_region_benchmark import patch, compare, recipes, ordered, validate
        p = Puzzle('r', [2,3], [5,10], 50)
        code = [['+',0,1,2],['+',2,0,3],['+',3,1,4]]
        cut = next(r for r in regions(p,code) if len(r['ops'])==3)
        own = recipes(p,code)
        reason, graph, delta = patch(p,code,own,ordered(p.starting_values,p.targets,own),cut,
                                    [(5,'+',2,3),(10,'+',5,5)])
        self.assertEqual((reason,delta),('compile',1))
        best,stats = compare(p,graph,code,code)
        self.assertEqual(validate(p,best)['steps'],2)
        self.assertEqual(stats['saved_instructions'],1)
        self.assertIn('live_through',cut)

    def test_index_excludes_self_and_preserves_other_producers(self):
        from scripts.global_regions import insert
        from scripts.global_region_benchmark import lookup
        from contextlib import closing
        with closing(library(':memory:')) as db:
            p = Puzzle('r',[2,3],[6],50)
            a,b = (next(regions(p,[op])) for op in (['*',0,1,2],['+',1,1,2]))
            for pid,r in [('self',a),('other',a),('third',b)]:
                insert(db,r,'practice',pid,pid)
            hits=list(lookup(db,(2,3),(6,),'self','self',False))
            self.assertEqual({h[2] for h in hits},{'other','third'})
