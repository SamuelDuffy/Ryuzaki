import numpy as np

from experiments.x26.train import FIXED, INTERACTION, LUAR, NAMES, substitute


def test_luar_context_substitution_changes_only_the_score_and_its_centroid_interaction():
    reference = np.arange(3 * len(NAMES), dtype=float).reshape(3, -1)
    original = reference.copy()
    wider = np.array([0.13, 0.22, 0.33])
    candidate = substitute(reference, wider)
    np.testing.assert_array_equal(reference, original)
    np.testing.assert_array_equal(candidate[:, FIXED], original[:, FIXED])
    np.testing.assert_array_equal(candidate[:, LUAR], wider)
    np.testing.assert_array_equal(candidate[:, INTERACTION], wider * original[:, 0])
