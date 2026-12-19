"""Upstream sources in an evidence dependency graph (roadmap ER09). Pure, no I/O.

`upstream_sources` takes nodes and their upstream edges (a derived node -> the node it was
derived from; identical-bytes duplicates -> each other, both ways) and returns, for every node,
the root sources it counts as. Nodes joined in a cycle (duplicates, or links that loop through
duplicates) are one source. A root is a group with nothing further upstream; it is named by its
smallest member under `key`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence

DEPENDENCY_REVISION = "dependencies-2"
"""Bump when relation building or source counting changes. 2: a video exhibit's intake
`transcode_of` declaration is a declared derived-from link."""


def _components(nodes: Sequence[str], up: Mapping[str, Sequence[str]]) -> list[list[str]]:
    """Strongly connected components (Tarjan, iterative), in reverse topological order."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    out: list[list[str]] = []
    counter = 0
    for start in nodes:
        if start in index:
            continue
        work: list[tuple[str, int]] = [(start, 0)]
        while work:
            v, i = work.pop()
            if i == 0:
                index[v] = low[v] = counter
                counter += 1
                stack.append(v)
                on_stack.add(v)
            nexts = up.get(v, ())
            if i < len(nexts):
                work.append((v, i + 1))
                w = nexts[i]
                if w not in index:
                    work.append((w, 0))
                elif w in on_stack:
                    low[v] = min(low[v], index[w])
                continue
            if low[v] == index[v]:
                comp: list[str] = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                out.append(comp)
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[v])
    return out


def upstream_sources(
    nodes: Sequence[str],
    edges: Iterable[tuple[str, str]],
    key: Callable[[str], tuple[int, str]],
) -> dict[str, tuple[str, ...]]:
    """For each node, the root sources it depends on (sorted by `key`). `edges` are
    `(node, upstream)` pairs between listed nodes; a node with no upstream is its own source."""
    known = set(nodes)
    up: dict[str, list[str]] = {n: [] for n in nodes}
    for a, b in edges:
        if a in known and b in known and a != b and b not in up[a]:
            up[a].append(b)
    comps = _components(nodes, up)
    comp_of = {n: i for i, c in enumerate(comps) for n in c}
    name = [min(c, key=key) for c in comps]
    roots: list[frozenset[int]] = []
    # Tarjan emits a component after every component it reaches, so upstream ones come first.
    for i, c in enumerate(comps):
        ups = {comp_of[w] for v in c for w in up[v]} - {i}
        roots.append(frozenset().union(*(roots[j] for j in ups)) if ups else frozenset({i}))
    return {n: tuple(sorted((name[j] for j in roots[comp_of[n]]), key=key)) for n in nodes}
