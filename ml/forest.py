"""A small random forest for yes/no questions, in NumPy.

Each tree is grown on a bootstrap sample. Each split looks at a random subset of the inputs
and takes the one that lowers the Gini impurity most. Inputs are first cut into at most 64
quantile bins, so finding a split is counting, not sorting.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

BINS = 64


@dataclass(frozen=True)
class Tree:
    feature: np.ndarray  # -1 marks a leaf
    cut: np.ndarray  # go left if bin <= cut
    left: np.ndarray  # the right child is always left + 1
    value: np.ndarray  # share of "yes" among the training rows of the node

    def predict(self, binned: np.ndarray) -> np.ndarray:
        node = np.zeros(len(binned), int)
        while (inside := self.feature[node] >= 0).any():
            rows, at = np.flatnonzero(inside), node[inside]
            goes_right = binned[rows, self.feature[at]] > self.cut[at]
            node[rows] = self.left[at] + goes_right
        return self.value[node]


@dataclass(frozen=True)
class Forest:
    edges: list[np.ndarray]
    trees: list[Tree]

    def probability(self, x: np.ndarray) -> np.ndarray:
        binned = to_bins(x, self.edges)
        return np.mean([t.predict(binned) for t in self.trees], axis=0)


def to_bins(x: np.ndarray, edges: list[np.ndarray]) -> np.ndarray:
    return np.column_stack([np.searchsorted(e, x[:, j], side="left") for j, e in enumerate(edges)])


def best_split(binned: np.ndarray, y: np.ndarray, candidates: np.ndarray, min_leaf: int):
    """(feature, cut) with the lowest Gini impurity, or None if no split is allowed or helps."""
    n, yes = len(y), y.sum()
    best, best_gain = None, 1e-9
    for j in candidates:
        n_left = np.cumsum(np.bincount(binned[:, j], minlength=BINS))[:-1]
        yes_left = np.cumsum(np.bincount(binned[:, j], weights=y, minlength=BINS))[:-1]
        n_right, yes_right = n - n_left, yes - yes_left
        allowed = (n_left >= min_leaf) & (n_right >= min_leaf)
        if not allowed.any():
            continue
        # Lowest impurity = highest sum of yes^2 / n over the two sides
        gain = yes_left**2 / np.maximum(n_left, 1) + yes_right**2 / np.maximum(n_right, 1) - yes**2 / n
        gain = np.where(allowed, gain, -np.inf)
        cut = int(np.argmax(gain))
        if gain[cut] > best_gain:
            best, best_gain = (int(j), cut), gain[cut]
    return best


def grow(binned: np.ndarray, y: np.ndarray, rng, depth: int, min_leaf: int, n_candidates: int) -> Tree:
    feature, cut, left, value = [-1], [0], [0], [float(y.mean())]
    todo = [(0, np.arange(len(y)), 0)]
    while todo:
        node, rows, level = todo.pop()
        if level == depth or len(rows) < 2 * min_leaf:
            continue
        candidates = rng.choice(binned.shape[1], n_candidates, replace=False)
        split = best_split(binned[rows], y[rows], candidates, min_leaf)
        if split is None:
            continue
        feature[node], cut[node] = split
        left[node] = len(feature)
        goes_right = binned[rows, split[0]] > split[1]
        for child in (rows[~goes_right], rows[goes_right]):
            todo.append((len(feature), child, level + 1))
            feature.append(-1)
            cut.append(0)
            left.append(0)
            value.append(float(y[child].mean()))
    return Tree(np.array(feature), np.array(cut), np.array(left), np.array(value))


def fit_forest(x: np.ndarray, y: np.ndarray, trees=60, depth=8, min_leaf=40, seed=0) -> Forest:
    rng = np.random.default_rng(seed)
    edges = [np.unique(np.quantile(column, np.arange(1, BINS) / BINS)) for column in x.T]
    binned = to_bins(x, edges)
    n_candidates = max(1, round(np.sqrt(x.shape[1])))
    grown = []
    for _ in range(trees):
        sample = rng.integers(0, len(y), len(y))
        grown.append(grow(binned[sample], y[sample], rng, depth, min_leaf, n_candidates))
    return Forest(edges, grown)
