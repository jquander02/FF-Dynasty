"""FantasyCalc's terms (effective Oct 10, 2026): attribution 'FantasyCalc' linking to fantasycalc.com,
visible near the data, in the initial HTML without JavaScript; only GET /values/current may be
called programmatically."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class AttributionTest(unittest.TestCase):
    def test_static_credit(self):
        html = (ROOT / "site" / "index.html").read_text()
        self.assertRegex(html, r'<a href="https://fantasycalc.com"[^>]*>FantasyCalc</a>')
        # outside <main>, which the app script replaces: it's in the page without JavaScript
        self.assertGreater(html.index("fantasycalc.com"), html.index('<main id="view"'))

    def test_only_the_allowed_endpoint(self):
        urls = set()
        for p in list((ROOT / "dynasty").rglob("*.py")) + list((ROOT / "tools").rglob("*.py")):
            urls |= set(re.findall(r"https?://[a-z.]*fantasycalc\.com[^\s\"')]*", p.read_text()))
        self.assertEqual(urls, {"https://api.fantasycalc.com/values/current"})


if __name__ == "__main__":
    unittest.main()
