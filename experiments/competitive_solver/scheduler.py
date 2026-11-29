"""Physical reward per CPU first, with explicit twenty percent exploration."""
EXPLORATION_FRACTION=.2
def choose(pid,prediction,tier,index,history=()):
    if tier=='T1': return 'physical'
    if tier=='T2': return 'mixed'
    arms=['G7_LNS','G11+G8_M2','G9','physical']
    if index%5==0:return arms[(index//5)%len(arms)]
    rewards={a:sum(r.get('saved',0) for r in history if r['strategy']==a)/max(.001,sum(r['cpu_seconds'] for r in history if r['strategy']==a)) for a in arms}
    if max(rewards.values())>0:return max(arms,key=lambda a:rewards[a])
    return 'G11+G8_M2' if float(prediction.get('p_shared',0))>.5 else 'G7_LNS'
def priority(row):
    return (-row.get('saved',0)/max(.001,row['cpu_seconds']),-int(row.get('structural_progress',False)),row['cpu_seconds'],row['puzzle_id'])
