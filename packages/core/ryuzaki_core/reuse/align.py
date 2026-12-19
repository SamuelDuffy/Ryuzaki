"""Deterministic token alignment for reuse verification (roadmap Phase 03, handoff 2).

- `local_align`: Smith-Waterman over token sequences inside a window and a diagonal band
  (match +1, substitution / insertion / deletion `-penalty`). Ties prefer the earliest cell in
  row-major order and, on traceback, diagonal over deletion over insertion, so the same
  inputs always give the same path. With the band covering every diagonal and the window
  covering both sequences it is the exhaustive verifier.
- `levenshtein`: token edit distance, bounded (Ukkonen band) so long spans stay linear.
- `select_span`: from one alignment path, the span the policy accepts: the longest segment
  starting and ending on a match whose edits are within the near-copy ratio and that has
  enough aligned tokens on each side; otherwise the longest run of matches (an exact or
  normalized passage) if it clears the index floor.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

# Path operations. M and S consume one token on each side, D one on the left, I one on the right.
M, S, D, I = "M", "S", "D", "I"  # noqa: E741  (alignment op letters)

_STOP, _DIAG, _UP, _LEFT = 0, 1, 2, 3
EXHAUSTIVE_SEGMENT_MATCHES = 400
"""Paths with up to this many matched tokens search every segment for the policy; longer
ones (rare: two long messages that mostly agree but fail the ratio overall) sweep once."""


@dataclass(frozen=True)
class Op:
    op: str
    i: int
    """Left token position (the consumed one for M/S/D; the next one for I)."""
    j: int
    """Right token position (the consumed one for M/S/I; the next one for D)."""


@dataclass(frozen=True)
class Window:
    a_lo: int
    a_hi: int
    b_lo: int
    b_hi: int
    d_lo: int
    d_hi: int
    """Diagonals `j - i` in `[d_lo, d_hi]` are computed."""

    @property
    def cells(self) -> int:
        return (self.a_hi - self.a_lo) * (self.d_hi - self.d_lo + 1)


def full_window(len_a: int, len_b: int) -> Window:
    return Window(0, len_a, 0, len_b, -len_a, len_b)


def local_align(
    a: Sequence[str], b: Sequence[str], w: Window, penalty: int
) -> tuple[list[Op], int]:
    """The best local alignment inside `w` (path in order, and its score; [] when none)."""
    width = w.d_hi - w.d_lo + 1
    rows = w.a_hi - w.a_lo
    if rows <= 0 or width <= 0:
        return [], 0
    trace = bytearray(rows * width)
    prev = [0] * (width + 1)
    best, best_cell = 0, (-1, -1)
    for r in range(rows):
        i = w.a_lo + r
        ai = a[i]
        cur = [0] * (width + 1)
        base = i + w.d_lo
        k_lo = max(0, w.b_lo - base)
        k_hi = min(width, w.b_hi - base)
        row_off = r * width
        for k in range(k_lo, k_hi):
            j = base + k
            diag = (prev[k] if r > 0 and j > w.b_lo else 0) + (1 if ai == b[j] else -penalty)
            up = (prev[k + 1] if r > 0 else 0) - penalty
            left = (cur[k - 1] if k > k_lo else 0) - penalty
            h, d = 0, _STOP
            if diag > h:
                h, d = diag, _DIAG
            if up > h:
                h, d = up, _UP
            if left > h:
                h, d = left, _LEFT
            cur[k] = h
            trace[row_off + k] = d
            if h > best:
                best, best_cell = h, (r, k)
        prev = cur
    if best == 0:
        return [], 0
    return _traceback(a, b, w, trace, width, best_cell), best


def _traceback(
    a: Sequence[str],
    b: Sequence[str],
    w: Window,
    trace: bytearray,
    width: int,
    cell: tuple[int, int],
) -> list[Op]:
    r, k = cell
    path: list[Op] = []
    while r >= 0 and 0 <= k < width:
        d = trace[r * width + k]
        i = w.a_lo + r
        j = i + w.d_lo + k
        if d == _STOP:
            break
        if d == _DIAG:
            path.append(Op(M if a[i] == b[j] else S, i, j))
            r -= 1
        elif d == _UP:
            path.append(Op(D, i, j + 1))
            r, k = r - 1, k + 1
        else:
            path.append(Op(I, i + 1, j))
            k -= 1
    path.reverse()
    return path


def levenshtein(a: Sequence[str], b: Sequence[str], bound: int | None = None) -> int:
    """Token edit distance (unit substitution, insertion, deletion). With `bound`, any value
    above it is returned as `bound + 1` (only cells within the band are computed)."""
    la, lb = len(a), len(b)
    if bound is None:
        bound = max(la, lb)
    if abs(la - lb) > bound:
        return bound + 1
    if list(a) == list(b):
        return 0
    big = bound + 1
    prev = [j if j <= bound else big for j in range(lb + 1)]
    for i in range(1, la + 1):
        lo, hi = max(1, i - bound), min(lb, i + bound)
        cur = [big] * (lb + 1)
        cur[0] = i if i <= bound else big
        ai = a[i - 1]
        row_min = cur[0] if lo == 1 else big
        for j in range(lo, hi + 1):
            v = prev[j - 1] + (0 if ai == b[j - 1] else 1)
            if prev[j] + 1 < v:
                v = prev[j] + 1
            if cur[j - 1] + 1 < v:
                v = cur[j - 1] + 1
            cur[j] = min(v, big)
            row_min = min(row_min, cur[j])
        if row_min > bound:
            return big
        prev = cur
    return min(prev[lb], big)


@dataclass(frozen=True)
class Span:
    a_start: int
    a_end: int
    b_start: int
    b_end: int
    edits: int
    """Token edit distance between the two spans' normalized tokens."""
    longest_exact_run: int
    """Longest run of consecutive matched tokens on the path inside the span."""


def _segment(path: Sequence[Op], s: int, e: int) -> tuple[int, int, int, int]:
    """Token bounds of path ops `s..e` (both match ops)."""
    return path[s].i, path[e].i + 1, path[s].j, path[e].j + 1


def _longest_run(path: Sequence[Op], s: int, e: int) -> tuple[int, int, int]:
    """Longest run of consecutive M ops in `s..e`: (length, first op, last op)."""
    best = (0, -1, -1)
    run_start = -1
    for x in range(s, e + 1):
        if path[x].op == M:
            if run_start < 0:
                run_start = x
            if x - run_start + 1 > best[0]:
                best = (x - run_start + 1, run_start, x)
        else:
            run_start = -1
    return best


def select_span(
    a: Sequence[str],
    b: Sequence[str],
    path: Sequence[Op],
    *,
    near_min_tokens: int,
    near_max_edit_ratio: float,
    min_exact_tokens: int,
    near_copy: bool,
) -> Span | None:
    """The span a path supports under the policy, or None."""
    matches = [x for x, o in enumerate(path) if o.op == M]
    if not matches:
        return None
    if near_copy:
        found = _near_segment(a, b, path, matches, near_min_tokens, near_max_edit_ratio)
        if found is not None:
            return found
    run, rs, re_ = _longest_run(path, matches[0], matches[-1])
    if run < min_exact_tokens:
        return None
    a0, a1, b0, b1 = _segment(path, rs, re_)
    return Span(a0, a1, b0, b1, 0, run)


_Key = tuple[int, int, int, int]


def _best_segment(ok: Callable[[int, int], _Key | None], matches: list[int]) -> _Key | None:
    """The smallest key `ok` gives over segments between two match ops (None: none)."""
    best = ok(matches[0], matches[-1])  # the whole path: the common case
    if best is not None:
        return best
    candidates: Iterable[_Key | None]
    if len(matches) <= EXHAUSTIVE_SEGMENT_MATCHES:
        candidates = (ok(s, e) for x, s in enumerate(matches) for e in matches[x:])
    else:  # very long paths: one forward sweep (may miss a feasible segment)
        swept: list[_Key | None] = []
        lo = 0
        for hi in range(len(matches)):
            while lo < hi and ok(matches[lo], matches[hi]) is None:
                lo += 1
            swept.append(ok(matches[lo], matches[hi]))
        candidates = swept
    return min((k for k in candidates if k is not None), default=None)


def _near_segment(
    a: Sequence[str],
    b: Sequence[str],
    path: Sequence[Op],
    matches: list[int],
    min_tokens: int,
    ratio: float,
) -> Span | None:
    """Longest segment (by its longer side, then fewer path edits, then earliest) between two
    match ops whose path edits are within `ratio` of its longer side; then exact check."""
    n = len(path)
    ca = [0] * (n + 1)
    cb = [0] * (n + 1)
    ce = [0] * (n + 1)
    for x, o in enumerate(path):
        ca[x + 1] = ca[x] + (o.op != I)
        cb[x + 1] = cb[x] + (o.op != D)
        ce[x + 1] = ce[x] + (o.op != M)

    def measures(s: int, e: int) -> tuple[int, int, int]:
        return ca[e + 1] - ca[s], cb[e + 1] - cb[s], ce[e + 1] - ce[s]

    def ok(s: int, e: int) -> _Key | None:
        la, lb, ed = measures(s, e)
        if la < min_tokens or lb < min_tokens or ed > ratio * max(la, lb) + 1e-9:
            return None
        return (-max(la, lb), ed, s, e)

    best = _best_segment(ok, matches)
    if best is None:
        return None
    s, e = best[2], best[3]
    a0, a1, b0, b1 = _segment(path, s, e)
    longer = max(a1 - a0, b1 - b0)
    edits = levenshtein(a[a0:a1], b[b0:b1], bound=int(ratio * longer + 1e-9))
    if edits > ratio * longer + 1e-9:  # unreachable: the path is one alignment of the span
        return None
    return Span(a0, a1, b0, b1, edits, _longest_run(path, s, e)[0])
