from experiments.forensic_research.robustness.diagnostic import run


def test_fragility_changes_false_support():
    report = run()["fragility_false_support"]
    assert report["baseline"]["error"]
    copied = report["scenarios"]["copied"]
    assert copied["target"]["crossing"]
    assert not copied["target"]["error"]
    assert copied["matched_random"]["mean_absolute_shift"] < abs(copied["target"]["shift"])


def test_fragility_stable_control():
    report = run()["fragility_same_author"]
    assert not report["baseline"]["error"]
    for scenario in report["scenarios"].values():
        assert scenario["target"]["shift"] == 0
        assert scenario["matched_random"]["mean_absolute_shift"] == 0


def test_accommodation_controls():
    report = run()
    uptake = report["accommodation_uptake"]
    assert uptake["contrast"] > 0
    assert not uptake["partner_pre"]["error"]
    assert uptake["partner_post"]["error"]
    assert report["accommodation_nonpartner"]["contrast"] < 0
    placebo = report["accommodation_quote_only"]
    assert placebo["excluded"] == 8
    assert placebo["contrast"] == 0
