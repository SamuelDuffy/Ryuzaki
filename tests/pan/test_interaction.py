from textstyle_core.behaviour import INTERACTION_FEATURES, interaction_features


def test_shared_partners_score_high_and_own_identities_are_excluded() -> None:
    out_a = {"carol": 5, "dave": 3, "b": 10}
    out_b = {"carol": 4, "dave": 2, "a": 10}
    inc_a = {"carol": 2}
    inc_b = {"carol": 1, "erin": 1}
    f = interaction_features(out_a, inc_a, out_b, inc_b, "a", "b")
    assert set(f) == set(INTERACTION_FEATURES)
    assert f["out_profile_cosine"] > 0.99  # a<->b contact excluded from profiles
    assert f["shared_partner_jaccard"] == 2 / 3
    assert f["mutual_rate"] == 20 / 34


def test_disjoint_and_empty_accounts_score_zero() -> None:
    f = interaction_features({"x": 1}, {}, {"y": 1}, {}, "a", "b")
    assert f["out_profile_cosine"] == 0.0 and f["shared_partner_jaccard"] == 0.0
    g = interaction_features({}, {}, {}, {}, "a", "b")
    assert all(v == 0.0 for v in g.values())


def test_aliases_under_one_identity_do_not_leak_as_shared_partner() -> None:
    f = interaction_features({"k": 3, "z": 1}, {"k": 2}, {"k": 4, "z": 1}, {}, "k", "k")
    assert f["shared_partner_jaccard"] == 1.0  # only z remains
    assert f["mutual_rate"] == 7 / 9
