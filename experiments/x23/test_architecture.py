"""Scientific invariants for the research architecture (synthetic vectors only)."""

import numpy as np
import torch

from experiments.x23.analyze import distribution_features, half
from experiments.x23.hierarchy import SetEncoder
from experiments.x23.plda import score


def test_distribution_symmetry_and_permutation():
    rng = np.random.default_rng(2305)
    a, b = rng.normal(size=(25, 16)), rng.normal(size=(5, 16))
    a /= np.linalg.norm(a, axis=1, keepdims=True)
    b /= np.linalg.norm(b, axis=1, keepdims=True)
    expected = distribution_features(a, b)
    np.testing.assert_allclose(expected, distribution_features(b, a))
    np.testing.assert_allclose(expected, distribution_features(a[::-1], b[::-1]))
    assert np.isfinite(expected).all()


def test_collection_permutation_invariant_and_normalized():
    torch.manual_seed(2305)
    model = SetEncoder(dim=16).eval()
    a = torch.randn(3, 10, 16)
    with torch.inference_mode():
        z = model(a)
        torch.testing.assert_close(z, model(a.flip(-2)))
        torch.testing.assert_close(z.norm(dim=-1), torch.ones(3))


def test_author_assignment_stable_across_pairs_and_size():
    authors = [f"synthetic-{i}" for i in range(100)]
    dev = {a for a in authors if half("synthetic", a) == 0}
    confirm = {a for a in authors if half("synthetic", a) == 1}
    assert dev and confirm and not dev & confirm
    for a in authors:
        assert half("synthetic", a) == half("synthetic", a)


def test_plda_matches_gaussian_density_ratio():
    a, b = np.array([[1.0], [2.0]]), np.array([[0.5], [1.0], [1.5]])
    latent = 0.7
    params = ({"test": np.zeros(1)}, np.eye(1), np.array([latent]))
    v = np.array([a.mean(), b.mean()])
    different = np.diag([latent + 1 / len(a), latent + 1 / len(b)])
    same = different.copy()
    same[0, 1] = same[1, 0] = latent
    expected = 0.5 * (
        np.linalg.slogdet(different)[1]
        - np.linalg.slogdet(same)[1]
        + v @ np.linalg.solve(different, v)
        - v @ np.linalg.solve(same, v)
    )
    np.testing.assert_allclose(score(a, b, params, "test"), expected)
    np.testing.assert_allclose(score(b, a, params, "test"), expected)
