"""Optional multi-strategy scheduling for a fixed value DAG."""
from elf_calculator.constructors.elf_baselines import validate
from elf_calculator.optimizers.elf_partial import ordered
from scripts.dag_scheduling_experiment import plan


def select_schedule(p, original, graph, *, enabled=True):
    validate(p, original)
    if not enabled:
        return original, {'winner':'original','candidates':{'original':len(original)}}
    candidates={'original':original}
    errors={}
    for strategy in ('S0','S1','S3'):
        try:
            code,_=plan(strategy,p,graph,original)
            validate(p,code)
            candidates[strategy]=code
        except (ValueError,TypeError,KeyError,IndexError,RecursionError) as exc:
            errors[strategy]=str(exc)
    winner=min(candidates,key=lambda name:len(candidates[name]))
    # Python insertion order gives original tie priority.
    return candidates[winner], {'winner':winner,'candidates':{k:len(v) for k,v in candidates.items()},
                                 'errors':errors}


def schedule_program(p, original, *, enabled=True):
    """Reconstruct first producers. Mark whether this changes the original DAG."""
    from elf_calculator.optimizers.elf_partial import recipes
    graph=recipes(p,original)
    live=ordered(set(p.starting_values),p.targets,graph)
    graph={v:graph[v] for v in live}
    code,stats=select_schedule(p,original,graph,enabled=enabled)
    stats['normalization_changed']=(len(graph)!=len(original))
    stats['dag_nodes']=len(graph)
    return code,stats
