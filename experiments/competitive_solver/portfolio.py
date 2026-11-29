"""Immutable accepted versions; validation precedes every state transition."""
import hashlib
import json
class Portfolio:
    def __init__(self, directory, programs, validator):
        self.directory=directory
        directory.mkdir(parents=True,exist_ok=True)
        self.programs=dict(programs)
        self.validator=validator
        self.improvements=[]
    def accept(self,pid,program,strategy):
        if len(program)>=len(self.programs[pid]):
            return False
        self.validator(pid,program)
        payload=json.dumps(program,separators=(',',':'))
        digest=hashlib.sha256(payload.encode()).hexdigest()
        row=dict(puzzle_id=pid,strategy=strategy,before=len(self.programs[pid]),after=len(program),sha256=digest,program=program)
        path=self.directory/f'{pid}_{digest}.json'
        if not path.exists():
            with path.open('x') as f: json.dump(row,f)
        self.programs[pid]=program
        self.improvements.append(row)
        return True
