"""Reuse audited G12 circuits, ranked by marginal novelty then structural gap."""
import json
from pathlib import Path

def load(pid,incumbent_graph,path=None):
    path=path or Path(__file__).parent/'runs/campaign_v1/audit/reconstructed_candidates.jsonl'
    candidates=[];seen=set()
    for line in path.read_text().splitlines():
        row=json.loads(line)
        if row['puzzle_id']!=pid:continue
        producers=row.get('producers',[])
        novel=sum(incumbent_graph.get(v)!=(op,a,b) for v,op,a,b in producers)
        key=row['candidate_hash']
        if key in seen or not novel:continue
        seen.add(key)
        candidates.append(dict(row,marginal_new_recipes=novel))
    return sorted(candidates,key=lambda r:(r['structural_gap'],-r['marginal_new_recipes'],r['candidate_hash']))
