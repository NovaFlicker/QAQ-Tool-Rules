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
            g.validate(entry("DOMAIN-SUFFIX", "fruit.example.com")),
            g.validate(entry("DOMAIN", "apps.fruit.example.com")),
            g.validate(entry("DOMAIN-SUFFIX", "fruit.example.com")),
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
            [entry("DOMAIN-SUFFIX", "example.com"),
             entry("PROCESS-NAME", "curl")],
            "QuantumultX", "Google", dropped)
        self.assertIn("host-suffix,example.com,Google", out)
        self.assertEqual(len(dropped), 1)

    def test_expand_seed(self):
        entries = g.expand_seed({
            "_comment": "ignored",
            "Telegram": {"route": "Proxy", "suffix": ["chat.example.org"],
                         "ip": ["192.0.2.0/24", "2001:db8::/32"]},
        })
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[2]["type"], "IP-CIDR6")

    def test_priority_order(self):
        self.assertEqual(
            g.ordered(["Google", "LAN", "Advertising", "Apple"]),
            ["LAN", "Advertising", "Apple", "Google"])

    def test_aggregate_union_and_folders(self):
        by_cat = {"AI": [entry("DOMAIN-SUFFIX", "ai.example.com", "AI")],
                  "OpenAI": [entry("DOMAIN-SUFFIX", "ai.example.com", "OpenAI"),
                             entry("DOMAIN", "api.example.net", "OpenAI")]}
        merged = g.aggregate_entries("AI", ["AI", "OpenAI"], by_cat)
        self.assertEqual(len(merged), 2)  # deduped across categories
        files = g.service_files(merged, "AI", [], "https://example.com/r",
                                ["AI", "OpenAI"])
        self.assertIn("Mihomo/AI/AI.yaml", files)
        self.assertIn("SingBox/AI/AI.json", files)
        self.assertIn("https://example.com/r/Mihomo/AI/AI.yaml",
                      files["Mihomo/AI/README.md"])
        readme = g.root_readme(["AI"], {"AI": 2}, {"AI": "AI"},
                               {"AI": {"route": "AI",
                                       "include": ["AI", "OpenAI"]}},
                               "https://example.com/r")
        self.assertIn("AI（聚合）", readme)
        self.assertIn("_comment", readme)
        aggs = g.parse_aggregates({"_aggregates": {
            "AI": {"route": "AI", "include": ["AI", "OpenAI"]}}})
        self.assertEqual(aggs["AI"]["include"], ["AI", "OpenAI"])

    def test_bare_tld_suffix_rejected(self):
        with self.assertRaises(ValueError):
            g.validate(entry("DOMAIN-SUFFIX", "com"))
        g.validate(entry("DOMAIN-SUFFIX", "local"))  # LAN name allowed
        g.validate(entry("DOMAIN-SUFFIX", "lan"))
        g.validate(entry("DOMAIN-SUFFIX", "home"))

    def test_lan_repcz_entries_render_all_clients(self):
        entries = [g.validate(e) for e in g.expand_seed({"LAN": {
            "route": "DIRECT",
            "suffix": [{"value": "home",
                        "source": "repcz-tool:Lan.list"}],
            "ip": [{"value": "0.0.0.0/8",
                    "source": "repcz-tool:Lan.list"},
                   {"value": "224.0.0.0/4",
                    "source": "repcz-tool:Lan.list"},
                   {"value": "::1/128",
                    "source": "repcz-tool:Lan.list"},
                   {"value": "fc00::/7",
                    "source": "repcz-tool:Lan.list"},
                   {"value": "fe80::/10",
                    "source": "repcz-tool:Lan.list"}],
        }})]
        self.assertTrue(all(e["source"] == "repcz-tool:Lan.list"
                            for e in entries))
        files = g.service_files(entries, "LAN", [],
                                "https://example.com/r")
        self.assertIn("DOMAIN-SUFFIX,home", files["Surge/LAN/LAN.list"])
        self.assertIn("IP-CIDR6,fc00::/7,no-resolve",
                      files["Mihomo/LAN/LAN.yaml"])
        self.assertIn("ip6-cidr,fe80::/10,LAN,no-resolve",
                      files["QuantumultX/LAN/LAN.list"])
        self.assertIn("IP-CIDR,224.0.0.0/4,no-resolve",
                      files["Loon/LAN/LAN.list"])
        self.assertIn("IP-CIDR6,::1/128,no-resolve",
                      files["Shadowrocket/LAN/LAN.list"])
        import json
        rule = json.loads(files["SingBox/LAN/LAN.json"])["rules"][0]
        self.assertEqual(rule["domain_suffix"], ["home"])
        self.assertIn("fc00::/7", rule["ip_cidr"])
        self.assertIn("0.0.0.0/8", rule["ip_cidr"])

    def test_lan_loyalsoldier_entries_render_all_clients(self):
        src = "loyalsoldier-surge-rules:private.txt"
        for bare in ("example", "internal", "invalid", "localdomain",
                     "localhost", "test"):
            g.validate(entry("DOMAIN-SUFFIX", bare))
        entries = [g.validate(e) for e in g.expand_seed({"LAN": {
            "route": "DIRECT",
            "suffix": [{"value": "internal", "source": src},
                       {"value": "168.192.in-addr.arpa", "source": src},
                       {"value": "ts.net", "source": src}],
            "full": [{"value": "tplogin.cn", "source": src}],
        }})]
        self.assertTrue(all(e["source"] == src for e in entries))
        files = g.service_files(entries, "LAN", [],
                                "https://example.com/r")
        self.assertIn("DOMAIN-SUFFIX,internal", files["Surge/LAN/LAN.list"])
        self.assertIn("DOMAIN-SUFFIX,168.192.in-addr.arpa",
                      files["Mihomo/LAN/LAN.yaml"])
        self.assertIn("host,tplogin.cn,LAN",
                      files["QuantumultX/LAN/LAN.list"])
        self.assertIn("DOMAIN-SUFFIX,ts.net", files["Loon/LAN/LAN.list"])
        self.assertIn("DOMAIN,tplogin.cn",
                      files["Shadowrocket/LAN/LAN.list"])
        import json
        rule = json.loads(files["SingBox/LAN/LAN.json"])["rules"][0]
        self.assertIn("internal", rule["domain_suffix"])
        self.assertEqual(rule["domain"], ["tplogin.cn"])

    def test_domain_set_rendering(self):
        out = g.render_domain_set(
            [entry("DOMAIN", "a.example.com"),
             entry("DOMAIN-SUFFIX", "example.com")],
            "Surge", "Test")
        self.assertIn("\na.example.com\n", out)
        self.assertIn("\n.example.com\n", out)


if __name__ == "__main__":
    unittest.main()
