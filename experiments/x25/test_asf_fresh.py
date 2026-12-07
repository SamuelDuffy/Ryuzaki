from experiments.x25.asf_fresh import retained_mbox_records


def test_body_records_are_emitted_only_for_frozen_header_membership(tmp_path):
    inbox = tmp_path / "2018-01.mbox"
    inbox.write_bytes(
        b"From first\nFrom: Old Sender <old@example.test>\n\nwithheld body\n"
        b"From second\nFrom: Fresh Sender <fresh@example.test>\n\nallowed body\n"
    )
    records = list(retained_mbox_records(inbox, {"fresh@example.test"}))
    assert len(records) == 1
    assert b"allowed body" in records[0]
    assert b"withheld body" not in records[0]
