"""Acceptance gate: existing independent G11 replay and official portfolio replay."""
from pathlib import Path
import csv
import hashlib
from elf_calculator.constructors.elf_baselines import Puzzle
from experiments.research_coordination.runs.cycle_g11_macro01.validator.validate_g11 import validate_program_independent
from scripts.validate_submission import verify


def validate_candidate(puzzle, program):
    """Raise ValueError on invalid physical programs; cross-check two replays."""
    return validate_program_independent(puzzle, program)


def validate_portfolio(puzzles_path, portfolio_path):
    puzzles_path, portfolio_path = Path(puzzles_path), Path(portfolio_path)
    count, official_steps = verify(puzzles_path, portfolio_path)
    with puzzles_path.open(newline='', encoding='utf-8') as fp:
        puzzles = {row['id']: Puzzle.from_dict(row) for row in csv.DictReader(fp)}
    records = []
    with portfolio_path.open(newline='', encoding='utf-8') as fp:
        for row in csv.DictReader(fp):
            records.append(validate_candidate(puzzles[row['id']], row['program']))
    if sum(row['steps'] for row in records) != official_steps:
        raise ValueError('Independent/official portfolio disagreement')
    return {'valid': True, 'puzzle_count': count, 'steps': official_steps,
            'sha256': hashlib.sha256(portfolio_path.read_bytes()).hexdigest(),
            'puzzles_sha256': hashlib.sha256(puzzles_path.read_bytes()).hexdigest(),
            'official_replay': True, 'independent_replay': True, 'programs': records}
