from experiments.forensic_research.scorer_fragility.run import removal_indices


def test_removals_have_matched_counts_and_keep_original_order():
    assert removal_indices(40, 5, "prefix") == (0, 1, 2, 3, 4)
    assert removal_indices(40, 5, "suffix") == (35, 36, 37, 38, 39)
    assert removal_indices(40, 5, "even") == (0, 9, 19, 29, 39)
