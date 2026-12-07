from experiments.x25.luar_context import cache_identity, cache_path


def test_token_cap_separates_luar_cache_namespace():
    signature = ("pinned-revision", "split16-meannorm-v1")
    small = cache_identity(*signature, 32, "q2")
    large = cache_identity(*signature, 128, "q2")
    later = cache_identity(*signature, 128, "q3")
    assert len({small, large, later}) == 3
    assert len({cache_path(choice) for choice in (small, large, later)}) == 3
