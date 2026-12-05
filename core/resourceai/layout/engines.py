"""Deterministic layouts. Same input always gives identical coordinates.

Nodes are ids, edges are (source, target) pairs. Inputs are sorted internally, so the
order in which callers pass them does not change the result.
"""
from __future__ import annotations

import math
from collections import defaultdict

Positions = dict[str, tuple[float, float]]

SPACING = 120.0
MIN_DISTANCE = 40.0


def _r(v: float) -> float:
    return round(v, 3) + 0.0


def layered_layout(nodes: list[str], edges: list[tuple[str, str]],
                   spacing: float = SPACING) -> tuple[Positions, dict[str, int]]:
    """Layer nodes so that edge sources sit above targets (longest path layering).

    Cycles are broken by ignoring edges that close a cycle in a sorted depth-first walk.
    Returns positions and the layer index of each node.
    """
    ids = sorted(set(nodes))
    known = set(ids)
    adj: dict[str, list[str]] = defaultdict(list)
    for a, b in sorted(set(edges)):
        if a in known and b in known and a != b:
            adj[a].append(b)
    # Break cycles: keep only edges that do not point back into the current DFS stack.
    state: dict[str, int] = {}
    dag: dict[str, list[str]] = defaultdict(list)

    def visit(start: str) -> None:
        stack = [(start, iter(adj[start]))]
        state[start] = 1
        while stack:
            node, it = stack[-1]
            for nxt in it:
                if state.get(nxt) == 1:
                    continue
                dag[node].append(nxt)
                if nxt not in state:
                    state[nxt] = 1
                    stack.append((nxt, iter(adj[nxt])))
                    break
            else:
                state[node] = 2
                stack.pop()

    for n in ids:
        if n not in state:
            visit(n)
    layer = {n: 0 for n in ids}
    # Relax in topological order (Kahn) for longest-path layers.
    indeg = {n: 0 for n in ids}
    for targets in dag.values():
        for b in targets:
            indeg[b] += 1
    queue = [n for n in ids if indeg[n] == 0]
    while queue:
        n = queue.pop(0)
        for b in sorted(dag[n]):
            layer[b] = max(layer[b], layer[n] + 1)
            indeg[b] -= 1
            if indeg[b] == 0:
                queue.append(b)
    rows: dict[int, list[str]] = defaultdict(list)
    for n in ids:
        rows[layer[n]].append(n)
    pos: Positions = {}
    for lv, members in rows.items():
        for i, n in enumerate(sorted(members)):
            pos[n] = (_r(i * spacing), _r(lv * spacing))
    return pos, layer


def force_layout(nodes: list[str], edges: list[tuple[str, str]], groups: dict[str, str],
                 iterations: int = 120, seed: int = 7, min_distance: float = MIN_DISTANCE,
                 ) -> Positions:
    """Grouped force-directed layout. Each group gets a fixed anchor on a ring and its
    members are pulled to it, repel each other and are joined by springs along edges.
    Start positions come from a seeded integer generator, never from `random`.
    """
    ids = sorted(set(nodes))
    n = len(ids)
    if n == 0:
        return {}
    names = sorted({groups.get(i, "") for i in ids})
    biggest = max(sum(1 for i in ids if groups.get(i, "") == g) for g in names)
    cluster_r = max(min_distance, min_distance * math.sqrt(biggest) * 1.2)
    ring = max(cluster_r * 3, cluster_r * len(names) / math.pi * 1.6) if len(names) > 1 else 0.0
    anchor = {}
    for k, g in enumerate(names):
        ang = 2 * math.pi * k / len(names)
        anchor[g] = (ring * math.cos(ang), ring * math.sin(ang))

    state = seed & 0x7FFFFFFF or 1

    def rnd() -> float:
        nonlocal state
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        return state / 0x7FFFFFFF

    x: dict[str, float] = {}
    y: dict[str, float] = {}
    for i in ids:
        ax, ay = anchor[groups.get(i, "")]
        a, r = rnd() * 2 * math.pi, rnd() * cluster_r
        x[i], y[i] = ax + r * math.cos(a), ay + r * math.sin(a)
    links = sorted({(a, b) for a, b in edges if a in x and b in x and a != b})
    k_len = min_distance * 2.0
    for step in range(iterations):
        cool = 1.0 - step / iterations
        fx = dict.fromkeys(ids, 0.0)
        fy = dict.fromkeys(ids, 0.0)
        for ai in range(n):
            a = ids[ai]
            for bi in range(ai + 1, n):
                b = ids[bi]
                dx, dy = x[a] - x[b], y[a] - y[b]
                d2 = dx * dx + dy * dy
                if d2 < 1e-9:
                    ang = 2 * math.pi * ((ai * 31 + bi) % 97) / 97
                    dx, dy, d2 = math.cos(ang), math.sin(ang), 1.0
                d = math.sqrt(d2)
                f = (k_len * k_len) / d2
                fx[a] += dx / d * f
                fy[a] += dy / d * f
                fx[b] -= dx / d * f
                fy[b] -= dy / d * f
        for a, b in links:
            dx, dy = x[b] - x[a], y[b] - y[a]
            d = math.hypot(dx, dy) or 1.0
            f = (d - k_len) * 0.05
            fx[a] += dx / d * f
            fy[a] += dy / d * f
            fx[b] -= dx / d * f
            fy[b] -= dy / d * f
        for i in ids:
            ax, ay = anchor[groups.get(i, "")]
            fx[i] += (ax - x[i]) * 0.08
            fy[i] += (ay - y[i]) * 0.08
            mag = math.hypot(fx[i], fy[i])
            cap = 10.0 * cool + 0.5
            if mag > cap:
                fx[i], fy[i] = fx[i] / mag * cap, fy[i] / mag * cap
            x[i] += fx[i]
            y[i] += fy[i]
    _separate(ids, x, y, min_distance)
    return {i: (_r(x[i]), _r(y[i])) for i in ids}


def _separate(ids: list[str], x: dict[str, float], y: dict[str, float], dist: float) -> None:
    """Push apart any pair closer than `dist`. Slightly over-separates so rounding is safe."""
    target = dist * 1.02
    for _ in range(500):
        moved = False
        for ai in range(len(ids)):
            a = ids[ai]
            for bi in range(ai + 1, len(ids)):
                b = ids[bi]
                dx, dy = x[b] - x[a], y[b] - y[a]
                d = math.hypot(dx, dy)
                if d >= target:
                    continue
                if d < 1e-9:
                    ang = 2 * math.pi * ((ai * 31 + bi) % 97) / 97
                    ux, uy = math.cos(ang), math.sin(ang)
                else:
                    ux, uy = dx / d, dy / d
                push = (target - d) / 2
                x[a] -= ux * push
                y[a] -= uy * push
                x[b] += ux * push
                y[b] += uy * push
                moved = True
        if not moved:
            return
