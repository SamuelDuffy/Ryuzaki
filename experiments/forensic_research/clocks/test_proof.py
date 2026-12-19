from experiments.forensic_research.clocks.proof import Anchor, Reading, bounds, demo, order


def test_three_stream_fixture():
    result = demo()
    assert all(result["held_out_truth_covered"].values())
    assert result["cctv_vs_alarm"] == "ambiguous"
    assert result["cctv_vs_door"] == "before"
    assert result["unanchored_reset"] == "insufficient_anchors"
    assert all("held-out" not in row["anchors"] for row in result["events"].values())


def test_event_and_holdout_anchors_do_not_change_offset_fit():
    anchors = [
        Anchor(Reading("a", "x", 10), 12, 0),
        Anchor(Reading("b", "x", 20), 22, 0),
    ]
    target = Reading("target", "x", 15)
    additions = [
        Anchor(target, 1000, 0),
        Anchor(Reading("h", "x", 25), 500, 0),
    ]
    baseline = bounds(anchors, target)
    assert baseline["interval"] == [17, 17]
    assert bounds(anchors + additions, target, holdout_ids=("h",)) == baseline


def test_inconsistent_and_missing_segments_abstain():
    anchors = [
        Anchor(Reading("a", "x", 10), 12, 0),
        Anchor(Reading("b", "x", 20), 23, 0),
    ]
    invalid = bounds(anchors, Reading("e", "x", 15))
    unknown = bounds(anchors, Reading("e", "reset", 15))
    assert invalid["status"] == "inconsistent_anchors"
    assert unknown["status"] == "insufficient_anchors"
    assert order(invalid, unknown) == "unavailable"
    assert bounds(anchors + anchors, Reading("e", "x", 15))["status"] == "ambiguous_anchors"
    assert bounds(anchors, Reading("e", "x", 15), drift_ppm=100)["status"] == "insufficient_anchors"
