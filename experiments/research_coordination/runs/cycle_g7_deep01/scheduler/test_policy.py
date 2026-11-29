import unittest
from policy import compare, visible, promote

def row(cpu, unique=0, best=10, status='running'):
    return dict(cpu=cpu, states=unique, unique=unique, physical_valid=0,
                best_dag=best, best_physical=best, status=status)

class PolicyTest(unittest.TestCase):
    def test_future_is_not_visible(self):
        self.assertEqual(visible([row(3),row(5.02,best=1)],5),row(3))

    def test_fixed_budget_and_deterministic(self):
        traces={('a','deep'):[row(5,3),row(10,5,8)],('b','lns'):[row(5,1),row(10,2)]}
        base={'a':10,'b':10}
        out=compare(traces,base,20)
        self.assertEqual(out,compare(dict(reversed(list(traces.items()))),base,20))
        for policy in out.values():
            self.assertEqual(sum(i['cpu'] for i in policy['allocations']),20)
        self.assertGreaterEqual(sum(i['exploration'] for i in out['P1']['allocations']),1)

    def test_exhausted_not_promoted(self):
        traces={('a','deep'):[row(9,5,status='exhausted')],('b','lns'):[row(9,1)],('c','shared'):[row(9)]}
        self.assertEqual({tuple(j) for j in promote(traces,{'a':10,'b':10,'c':10},60,102)},
                         {('b','lns',60),('c','shared',60)})

    def test_t3_requires_measured_t2_progress(self):
        traces={('a','deep'):[row(10,100)],('b','lns'):[row(60,1)]}
        self.assertEqual(promote(traces,{'a':10,'b':10},300,300,min_cpu=59),
                         [['b','lns',300]])

    def test_load_frozen_trace_and_scope(self):
        import json
        import tempfile
        from pathlib import Path
        from policy import read_traces
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/'a.json').write_text(json.dumps(dict(puzzle_id='a',engine='deep',trace=[row(3)])))
            (p/'b.json').write_text(json.dumps(dict(puzzle_id='b',engine='lns',trace=[row(2)])))
            self.assertEqual(read_traces(p,['a']),{('a','deep'):[row(3)]})
