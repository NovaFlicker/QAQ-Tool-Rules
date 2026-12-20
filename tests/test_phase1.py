import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import apply_review as ar
import generator as g
import log_import as li
import upstream_candidates as up
import validate_dist as vd


def entry(t, v, cat="Test"):
    return {"type": t, "value": v, "category": cat, "route": "Proxy"}


class TestSingBoxAndFull(unittest.TestCase):
    def test_singbox_rendering(self):
        dropped = []
        out = g.render_singbox_json([
            entry("DOMAIN-SUFFIX", "example.com"),
            entry("DOMAIN", "api.example.com"),
            entry("DOMAIN-KEYWORD", "trackerx"),
            entry("IP-CIDR", "203.0.113.0/24"),
            entry("IP-CIDR6", "2001:db8::/32"),
            entry("GEOIP", "CN"),
            entry("PROCESS-NAME", "curl"),
        ], "Test", dropped)
        doc = json.loads(out)
        self.assertEqual(doc["version"], 1)
        rule = doc["rules"][0]
        self.assertEqual(rule["domain_suffix"], ["example.com"])
        self.assertEqual(rule["domain"], ["api.example.com"])
        self.assertEqual(rule["domain_keyword"], ["trackerx"])
        self.assertEqual(rule["ip_cidr"],
                         ["203.0.113.0/24", "2001:db8::/32"])
        self.assertEqual(len(dropped), 2)

    def test_full_seed_and_metadata(self):
        entries = g.expand_seed({"OpenAI": {
            "route": "AI",
            "full": [{"value": "tenant.azureedge.net",
                      "source": "dlc:openai", "note": "shared CDN"}],
            "suffix": ["ai.example.com"],
        }})
        full = [e for e in entries if e.get("full")]
        self.assertEqual(len(full), 1)
        self.assertEqual(full[0]["type"], "DOMAIN")
        self.assertEqual(full[0]["source"], "dlc:openai")
        # full renders as exact host on every client, never a suffix
        self.assertIn("DOMAIN,tenant.azureedge.net",
                      g.render_list(full, "Surge", "OpenAI", []))
        doc = json.loads(g.render_singbox_json(full, "OpenAI", []))
        self.assertEqual(doc["rules"][0]["domain"],
                         ["tenant.azureedge.net"])
        self.assertNotIn("domain_suffix", doc["rules"][0])

    def test_shared_cdn_suffix_rejected(self):
        with self.assertRaises(ValueError):
            g.validate(entry("DOMAIN-SUFFIX", "azureedge.net"))
        g.validate(entry("DOMAIN", "tenant.azureedge.net"))  # full is fine
        g.validate(entry("DOMAIN-SUFFIX", "brandcdn.example.com"))  # brand root

    def test_snippets_geoip_fallback(self):
        out = g.snippets(["Google"], {"Google": "Proxy"},
                         "https://example.com/rules")
        self.assertIn("GEOIP,CN,DIRECT", out["surge.conf"])
        self.assertIn("GEOIP,CN,DIRECT", out["shadowrocket.conf"])
        self.assertIn("geoip,cn,direct", out["quantumultx.conf"])
        sb = json.loads(out["singbox.json"])
        tags = [r["tag"] for r in sb["route"]["rule_set"]]
        self.assertEqual(tags, ["Google", "geoip-cn"])
        self.assertEqual(sb["route"]["rules"][-1]["outbound"], "DIRECT")


class TestPrivacyChannel(unittest.TestCase):
    def test_filter_list(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "sensitive.local.txt"
            f.write_text("# comment\nbank.example\n=exact.example\n"
                         "keyword:medical\n", encoding="utf-8")
            filt = li.load_filter_list(f)
            self.assertTrue(li.filtered("www.bank.example", filt))
            self.assertTrue(li.filtered("exact.example", filt))
            self.assertFalse(li.filtered("sub.exact.example", filt))
            self.assertTrue(li.filtered("my-medical.example", filt))
            self.assertFalse(li.filtered("example.com", filt))
        self.assertEqual(li.load_filter_list("/nonexistent"), ([], set(), []))

    def test_reject_memory_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "rejected.local.txt"
            ar.record_rejects(f, ["noisy.example", "noisy.example"])
            ar.record_rejects(f, ["other.example"])
            filt = li.load_filter_list(f)
            self.assertTrue(li.filtered("cdn.noisy.example", filt))
            self.assertTrue(li.filtered("other.example", filt))

    def test_confirmed_gate_and_full_merge(self):
        seed = {"OpenAI": {"route": "AI", "suffix": ["ai.example.com"]}}
        merged, skipped = ar.merge(seed, [
            {"category": "OpenAI", "route": "AI", "type": "DOMAIN",
             "value": "tenant.azureedge.net", "confirmed": "",
             "full": "yes"},
            {"category": "OpenAI", "route": "AI", "type": "DOMAIN",
             "value": "tenant2.azureedge.net", "confirmed": "yes",
             "full": "yes"},
        ])
        self.assertEqual(len(merged), 1)
        self.assertEqual(len(skipped), 1)
        self.assertEqual(seed["OpenAI"]["full"], ["tenant2.azureedge.net"])


class TestUpstreamCandidates(unittest.TestCase):
    def test_parse_dlc(self):
        entries, includes = up.parse_dlc(
            "# comment\ninclude:other\ndomain:example.com @cn\n"
            "full:api.example.net\nkeyword:trackerx\n"
            "regexp:^x\\.example\\.org$\nbare.example.org\n")
        self.assertEqual(includes, ["other"])
        self.assertIn(("DOMAIN-SUFFIX", "example.com"), entries)
        self.assertIn(("DOMAIN", "api.example.net"), entries)
        self.assertIn(("DOMAIN-KEYWORD", "trackerx"), entries)
        self.assertIn(("DOMAIN-SUFFIX", "bare.example.org"), entries)
        cn, _ = up.parse_dlc("domain:a.example @cn\ndomain:b.example\n",
                             attr="cn")
        self.assertEqual(cn, [("DOMAIN-SUFFIX", "a.example")])
        not_cn, _ = up.parse_dlc(
            "domain:a.example @cn\ndomain:b.example\n", attr="!cn")
        self.assertEqual(not_cn, [("DOMAIN-SUFFIX", "b.example")])

    def test_candidate_diff_offline_cache(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            seed = td / "seed.json"
            seed.write_text(json.dumps(
                {"OpenAI": {"route": "AI", "suffix": ["ai.example.com"]}}),
                encoding="utf-8")
            cache = td / "cache"
            cache.mkdir()
            # Pre-seed the fetch cache with synthetic DLC content.
            url = up.DLC_RAW + "openai"
            name = up.re.sub(r"[^A-Za-z0-9_.-]+", "_",
                             url.split("://", 1)[1])
            (cache / name).write_text(
                "domain:ai.example.com\nfull:tenant.azureedge.net\n"
                "domain:chat.example.net\n", encoding="utf-8")
            rows = up.candidate_rows("dlc", ["OpenAI"], seed, cache,
                                     offline=True)
            values = {(r["type"], r["value"]) for r in rows}
            self.assertEqual(values, {("DOMAIN", "tenant.azureedge.net"),
                                      ("DOMAIN-SUFFIX", "chat.example.net")})
            self.assertTrue(all(r["confirmed"] == "" for r in rows))
            self.assertTrue(all(r["license"] == "MIT" for r in rows))

    def test_parse_rule_list(self):
        entries = up.parse_rule_list(
            "# c\nDOMAIN-SUFFIX,example.com\nDOMAIN,api.example.com,no-resolve\n"
            ".cdn.example.net\nexact.example.org\nPROCESS-NAME,curl\n")
        self.assertIn(("DOMAIN-SUFFIX", "example.com"), entries)
        self.assertIn(("DOMAIN", "api.example.com"), entries)
        self.assertIn(("DOMAIN-SUFFIX", "cdn.example.net"), entries)
        self.assertIn(("DOMAIN", "exact.example.org"), entries)
        self.assertEqual(len(entries), 4)


class TestValidateSingBox(unittest.TestCase):
    def test_singbox_lines_and_broad_checks(self):
        errors = []
        lines = vd._singbox_lines(
            Path("X.json"),
            json.dumps({"version": 1, "rules": [
                {"domain_suffix": ["example.com", "com"],
                 "ip_cidr": ["0.0.0.0/0"]}]}),
            errors)
        self.assertIn("DOMAIN-SUFFIX,com", lines)
        self.assertIn("IP-CIDR,0.0.0.0/0", lines)
        self.assertEqual(errors, [])
        errors = []
        self.assertEqual(vd._singbox_lines(Path("X.json"), "not json",
                                           errors), [])
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
