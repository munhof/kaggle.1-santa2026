"""Sparse binary producer choice with order variables only inside cyclic SCCs."""
from collections import defaultdict
import os
from time import process_time
import warnings

os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
os.environ.setdefault('OMP_NUM_THREADS','1')

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csc_matrix, csr_matrix
from scipy.sparse.csgraph import connected_components


def build_model(initial, targets, pool, cutoff):
    values = sorted(pool.keys() - initial)
    position = {v:i for i,v in enumerate(values)}
    rules = []
    producer = defaultdict(list)
    edges = defaultdict(list)
    for v in values:
        for recipe in pool[v]:
            operands = set(recipe[1:])-initial
            if v in operands or any(arg not in position for arg in operands):
                continue
            index=len(rules)
            rules.append((v,recipe))
            producer[v].append(index)
            for arg in sorted(operands):
                edges[v,arg].append(index)
    arcs = [(position[v],position[arg]) for v,arg in edges]
    shape=(len(values),len(values))
    adj = (csr_matrix((np.ones(len(arcs)),tuple(zip(*arcs))),shape=shape)
           if arcs else csr_matrix(shape))
    _, labels=connected_components(adj,directed=True,connection='strong')
    sizes=np.bincount(labels)
    rank = {v:index for index,v in enumerate(
        (v for v in values if sizes[labels[position[v]]]>1),len(rules))}
    height_bounds = [sizes[labels[position[v]]]-1 for v in rank]
    col_bounds = np.array([1]*len(rules)+height_bounds,dtype=float)
    lowers, uppers, rows, cols, coeffs = [],[],[],[],[]

    def add(coeff, *, lb=-np.inf, ub=np.inf):
        row=len(lowers)
        for i,c in coeff:
            rows.append(row)
            cols.append(i)
            coeffs.append(c)
        lowers.append(lb)
        uppers.append(ub)

    required = set(targets)-initial
    for v in sorted(set(values)|required):
        add(((j,1) for j in producer[v]),lb=1 if v in required else 0,ub=1)
    for (v,arg), used in edges.items():
        add([(j,1) for j in used]+[(j,-1) for j in producer[arg]],ub=0)
        component=labels[position[v]]
        if component==labels[position[arg]]:
            m=sizes[component]
            add([(j,m) for j in used]+[(rank[arg],1),(rank[v],-1)],ub=m-1)
    add(((j,1) for j in range(len(rules))),ub=cutoff)
    n=len(col_bounds)
    matrix=csc_matrix((coeffs,(rows,cols)),shape=(len(lowers),n),dtype=float)
    constraint=LinearConstraint(matrix,np.array(lowers),np.array(uppers))
    objective=np.r_[np.ones(len(rules)), np.zeros(len(rank))]
    integer=np.r_[np.ones(len(rules),dtype=np.uint8), np.zeros(len(rank),dtype=np.uint8)]
    return rules, objective, integer, Bounds(np.zeros(n),col_bounds), constraint


def choose(initial, targets, pool, incumbent, seconds):
    """Find a better structural witness under a cutoff, or preserve incumbent."""
    start = process_time()
    if not incumbent or seconds <= 0:
        return incumbent, {'milp_status':None,'milp_cpu':0}
    rules, objective, integer, bounds, constraint = build_model(initial,targets,pool,len(incumbent)-1)
    if not rules:
        return incumbent, {'milp_status':None, 'milp_cpu':process_time()-start}
    limit=seconds-(process_time()-start)
    if limit<=0:
        return incumbent, {'milp_status':None,'milp_cpu':process_time()-start}
    with warnings.catch_warnings():
        # SciPy passes backend-specific options to HiGHS.
        warnings.filterwarnings('ignore',message='Unrecognized options detected')
        result = milp(objective, integrality=integer, bounds=bounds,constraints=constraint,
                      options={'time_limit':limit,'threads':1,'parallel':False,'mip_rel_gap':0.0})
    graph = ({v:recipe for i,(v,recipe) in enumerate(rules) if result.x[i]>0.5}
             if result.x is not None else incumbent)
    bound=getattr(result,'mip_dual_bound',None)
    return graph, dict(milp_status=result.status, milp_gap=getattr(result,'mip_gap',None),
                       milp_dual_bound=bound if bound is None or np.isfinite(bound) else None,
                       milp_nodes=getattr(result,'mip_node_count',None), milp_cpu=process_time()-start)
