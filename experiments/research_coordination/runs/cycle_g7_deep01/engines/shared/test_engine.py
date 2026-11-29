import json
import unittest
from unittest.mock import patch

import engine
from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import allocate, ordered


class SharedEngineTest(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle("fixture", [2, 3, 5], [97, 102, 103, 105], 1000)
        self.code = [
            ["*", 2, 2, 3], ["+", 3, 3, 4], ["-", 4, 1, 5],
            ["+", 0, 4, 6], ["+", 1, 4, 7], ["+", 2, 4, 8],
            ["+", 5, 4, 9], ["+", 4, 6, 10], ["+", 4, 7, 11], ["+", 4, 8, 12],
        ]

    def test_joint_circuits_are_complete_and_replay(self):
        result = engine.step(self.puzzle, self.code, 42, None, 0.5)
        self.assertTrue(result["dags"])
        found_shared = False
        for rows in result["dags"]:
            graph = {v:(op,a,b) for v,op,a,b in rows}
            order = ordered(self.puzzle.starting_values,self.puzzle.targets,graph)
            self.assertTrue(validate(self.puzzle,allocate(self.puzzle,graph,order))["valid"])
            users = [a for _,a,b in graph.values()] + [b for _,a,b in graph.values()]
            found_shared |= any(users.count(v) >= 2 for v in graph)
        self.assertTrue(found_shared)

    def test_resume_visits_disjoint_tasks(self):
        clock = [0.0]
        visits = []

        def synthesize(puzzle, graph, contract, *, mode, cpu_budget, seed):
            visits.append((contract["region_id"],seed))
            clock[0] += 0.25
            return {"dags":[], "metrics":{"candidates_tested":3}}

        with patch.object(engine,"process_time",lambda:clock[0]), patch.object(
            engine.hubs,"synthesize_for_contract",synthesize
        ):
            first=engine.step(self.puzzle,self.code,42,None,0.3)
            second=engine.step(self.puzzle,self.code,42,json.loads(json.dumps(first["state"])),0.3)
        self.assertEqual((first["states"],second["states"]),(2,2))
        self.assertEqual(len(set(visits)),4)
        self.assertEqual(second["state"]["completed"],4)
        self.assertEqual(second["metrics"]["circuits_tested"],6)

    def test_single_target_exhausts(self):
        puzzle = Puzzle("one", [2,3], [5], 100)
        result = engine.step(puzzle,[["+",0,1,2]],42,None,0.1)
        self.assertEqual(result["status"],"exhausted")
        self.assertEqual(result["states"],0)
