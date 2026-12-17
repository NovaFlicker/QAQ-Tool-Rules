import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import generator as g


def entry(t, v, cat="Test"):
    return {"type": t, "value": v, "category": cat, "route": "Proxy"}


class TestGenerator(unittest.TestCase):
    def test_subsumption(self):
        entries = g.dedupe_and_subsume([
            g.validate(entry("DOMAIN-SUFFIX", "apple.com")),
            g.validate(entry("DOMAIN", "apps.apple.com")),
            g.validate(entry("DOMAIN-SUFFIX", "apple.com")),
        ])
        self.assertEqual(len(entries), 1)

    def test_broad_keyword_rejected(self):
        with self.assertRaises(ValueError):
            g.validate(entry("DOMAIN-KEYWORD", "ad"))

    def test_zero_network_rejected(self):
        with self.assertRaises(ValueError):
            g.validate(entry("IP-CIDR", "0.0.0.0/0"))

    def test_qx_rendering(self):
        dropped = []
        out = g.render_list(
            [entry("DOMAIN-SUFFIX", "google.com"),
             entry("PROCESS-NAME", "curl")],
            "QuantumultX", "Google", dropped)
        self.assertIn("host-suffix,google.com,Google", out)
        self.assertEqual(len(dropped), 1)

    def test_expand_seed(self):
        entries = g.expand_seed({
            "_comment": "ignored",
            "Telegram": {"route": "Proxy", "suffix": ["t.me"],
                         "ip": ["91.108.4.0/22", "2001:db8::/32"]},
        })
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[2]["type"], "IP-CIDR6")

    def test_priority_order(self):
        self.assertEqual(
            g.ordered(["Google", "LAN", "Advertising", "Apple"]),
            ["LAN", "Advertising", "Apple", "Google"])

    def test_bare_tld_suffix_rejected(self):
        with self.assertRaises(ValueError):
            g.validate(entry("DOMAIN-SUFFIX", "com"))
        g.validate(entry("DOMAIN-SUFFIX", "local"))  # LAN name allowed

    def test_domain_set_rendering(self):
        out = g.render_domain_set(
            [entry("DOMAIN", "a.example.com"),
             entry("DOMAIN-SUFFIX", "example.com")],
            "Surge", "Test")
        self.assertIn("\na.example.com\n", out)
        self.assertIn("\n.example.com\n", out)


if __name__ == "__main__":
    unittest.main()
