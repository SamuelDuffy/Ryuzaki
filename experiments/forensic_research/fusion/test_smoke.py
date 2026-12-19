import unittest

from experiments.forensic_research.fusion.smoke import run


class TestSmoke(unittest.TestCase):
    def test_signal_and_shortcut_controls(self):
        result = run()
        self.assertLess(result["paired_interval"][1], 0)
        self.assertTrue(result["shortcut_veto"])
        self.assertAlmostEqual(result["noise_cllr"], 1, delta=0.02)

    def test_reproducible_run(self):
        self.assertEqual(run(), run())
