"""Synthetic artifact fixtures for aggregate verification."""

import hashlib
import unittest

from experiments.forensic_research.forum.audit import verified_json


class ChecksumTests(unittest.TestCase):
    def test_accepts_exact_bytes(self):
        raw = b'{"count": 1}'
        checksum = f"{hashlib.sha256(raw).hexdigest()}  report.json\n".encode()
        files = {"run/checksums.sha256": checksum, "run/report.json": raw}
        self.assertEqual(verified_json("run", "report.json", files.__getitem__), {"count": 1})

    def test_rejects_tampered_or_unlisted_file(self):
        original = b'{"count": 1}'
        digest = hashlib.sha256(original).hexdigest()
        for filename in ("report.json", "other.json"):
            with self.subTest(filename=filename):
                files = {
                    "run/checksums.sha256": f"{digest}  {filename}\n".encode(),
                    "run/report.json": b'{"count": 2}',
                }
                with self.assertRaises(ValueError):
                    verified_json("run", "report.json", files.__getitem__)
