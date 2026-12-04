"""Optimize integer household options and retain only feasible plans."""
from dataclasses import dataclass
from math import inf

import numpy as np


@dataclass(frozen=True, slots=True)
class Option:
    actions: tuple
    usage: tuple


def exact(tables, capacities, scores, *, limit=1_000_000, start=None):
    dims = len(capacities)
    count = len(tables)
    ordered = [sorted(range(len(options)), key=lambda i: (-values[i], i))
               for options, values in zip(tables, scores, strict=True)]
    upper = [0.0] * (count + 1)
    minimum = [(0,) * dims for _ in range(count + 1)]
    for d in range(count - 1, -1, -1):
        upper[d] = upper[d + 1] + scores[d][ordered[d][0]]
        minimum[d] = tuple(minimum[d + 1][i] + min(o.usage[i] for o in tables[d])
                           for i in range(dims))
    incumbent,best = start if start is not None else ((0,)*count,0.0)
    pending = [(0, (0,) * dims, 0.0, ())]
    nodes = 0
    while pending and nodes < limit:
        d, used, score, selected = pending.pop()
        nodes += 1
        if any(a + b > cap for a, b, cap in zip(used, minimum[d], capacities, strict=True)):
            continue
        if score + upper[d] <= best:
            continue
        if d == count:
            best = score
            incumbent = selected
            continue
        for index in reversed(ordered[d]):
            option = tables[d][index]
            pending.append((d + 1, tuple(a + b for a, b in zip(used, option.usage, strict=True)),
                            score + scores[d][index], (*selected, index)))
    return incumbent, best


def relaxed(tables, capacities, scores, *, iterations=32):
    """Price shared caps, repair violated rows, then improve feasible choices."""
    dims = len(capacities)
    bound = np.array(capacities, dtype=np.int64)
    sizes = np.array([len(group) for group in tables], dtype=np.int64)
    starts = np.r_[0, np.cumsum(sizes[:-1])]
    owner = np.repeat(np.arange(len(tables)), sizes)
    resource = np.array([o.usage for group in tables for o in group], dtype=np.int64)
    utility = np.concatenate([np.asarray(values, dtype=float) for values in scores])
    scale = np.maximum(np.max(np.abs(resource), axis=0), 1)
    prices = np.zeros(dims)
    best_score = 0.0
    winner = starts.copy()
    violation = lambda q: np.maximum(q-bound, 0)

    def repair(selected):
        used = resource[selected].sum(axis=0)
        # Capacity counts are integer. A replacement is accepted only when it
        # decreases the total weighted violation, which prevents cycling.
        for _ in range(96):
            excess = violation(used)
            if not excess.any():
                break
            deltas = resource - resource[selected[owner]]
            change = ((excess - violation(used + deltas)) / scale).sum(axis=1)
            gain = utility - utility[selected[owner]]
            priority = change - np.maximum(-gain, 0) / max(np.max(np.abs(utility))*100, 1)
            available = np.flatnonzero(change > 1e-12)
            if not available.size:
                return starts.copy()
            index = available[np.argmax(priority[available])]
            selected[owner[index]] = index
            used += deltas[index]
        if violation(used).any():
            return starts.copy()
        for _ in range(36):
            deltas = resource - resource[selected[owner]]
            gain = utility - utility[selected[owner]]
            valid = np.flatnonzero((gain > 0) & np.all(used + deltas <= bound, axis=1))
            if not valid.size:
                break
            index = valid[np.argmax(gain[valid])]
            selected[owner[index]] = index
            used += deltas[index]
        return selected

    for turn in range(iterations):
        adjusted = utility - (resource / scale) @ prices
        best_per_house = np.maximum.reduceat(adjusted, starts)
        matches = np.flatnonzero(adjusted == best_per_house[owner])
        first = np.r_[True, owner[matches][1:] != owner[matches][:-1]]
        proposal = matches[first]
        total = resource[proposal].sum(axis=0)
        step = max(np.max(np.abs(utility)), 1) / (max(len(tables), 1)**0.5 * (turn+1)**0.5)
        prices = np.maximum(prices + step * (total - bound) / scale, 0)
        if turn % 4 == 0 or not violation(total).any():
            proposal = repair(proposal)
            score = utility[proposal].sum()
            if score > best_score:
                winner, best_score = proposal.copy(), score
    return tuple(int(x) for x in winner-starts), best_score


def select(tables, capacities, scores):
    if not tables:
        return (), 0.0
    if len(tables) <= 18:
        return exact(tables, capacities, scores)
    return relaxed(tables, capacities, scores)
