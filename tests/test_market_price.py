import math
import unittest

from dynasty import market_price as mp


class MarketPriceTest(unittest.TestCase):
    def test_package_and_bands(self):
        self.assertAlmostEqual(mp.package([1000.0]), 1000.0)
        two = mp.package([1000.0, 1000.0])
        self.assertAlmostEqual(two, 1000 * 2 ** (1 / mp.P))
        v = mp.verdict([1100.0], [1000.0])
        self.assertEqual(v["label"], "even")
        self.assertAlmostEqual(v["log_ratio"], round(math.log(1.1), 3))
        self.assertEqual(mp.verdict([1500.0], [1000.0])["label"], "uneven")
        self.assertEqual(mp.verdict([2000.0], [1000.0])["label"], "lopsided")

    def test_values(self):
        picks = {(2027, 1): 4000.0, (2028, 1): 3000.0}
        self.assertAlmostEqual(mp.pick_value(picks, 2028, 1, 2027), 3000 * 1.33)
        self.assertAlmostEqual(mp.pick_value(picks, 2029, 1, 2027), 3000.0)      # beyond the list: furthest year
        self.assertAlmostEqual(mp.player_value(5000, "RB"), 5000 * 0.92)
        self.assertEqual(mp.player_value(None, "WR"), mp.NO_FC_FLOOR)


if __name__ == "__main__":
    unittest.main()
