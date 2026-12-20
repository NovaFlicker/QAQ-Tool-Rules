import unittest

import sync_upstream as su


def spec(items):
    return {"route": "Proxy", "suffix": items}


class SyncCategory(unittest.TestCase):
    def test_add_remove_follow_upstream_manual_kept(self):
        s = spec(["manual.example.com",
                  {"value": "old.example.com", "source": "dlc:cat"},
                  {"value": "keep.example.com", "source": "dlc:cat"},
                  {"value": "log.example.com", "source": "log-extract"}])
        upstream = {("DOMAIN-SUFFIX", "keep.example.com"),
                    ("DOMAIN-SUFFIX", "new.example.com"),
                    ("DOMAIN", "api.new.example.com")}
        new, added, removed, skip = su.sync_category(
            "Cat", s, upstream, ["cat"])
        self.assertIsNone(skip)
        self.assertEqual([v for _, v in removed], ["old.example.com"])
        values = [su._item_value(i) for i in new["suffix"]]
        self.assertIn("manual.example.com", values)
        self.assertIn("log.example.com", values)
        self.assertIn("new.example.com", values)
        self.assertEqual(new["full"][0]["source"], "dlc:cat")

    def test_covered_by_manual_suffix_not_added(self):
        s = spec(["example.com"])
        upstream = {("DOMAIN-SUFFIX", "sub.example.com"),
                    ("DOMAIN-SUFFIX", "other.example.org")}
        new, added, _, skip = su.sync_category("Cat", s, upstream, ["cat"])
        self.assertIsNone(skip)
        self.assertEqual([v for _, v in added], ["other.example.org"])

    def test_gross_change_gate_skips(self):
        s = spec(["manual.example.com"])
        upstream = {("DOMAIN-SUFFIX", f"d{i}.example.org")
                    for i in range(su.MAX_GROSS_CHANGE + 1)}
        new, added, _, skip = su.sync_category("Cat", s, upstream, ["cat"])
        self.assertIsNotNone(skip)
        self.assertEqual(new, s)

    def test_drop_gate_and_empty_upstream_skip(self):
        s = spec([{"value": f"d{i}.example.com", "source": "dlc:cat"}
                  for i in range(10)])
        _, _, _, skip = su.sync_category(
            "Cat", s, {("DOMAIN-SUFFIX", "d0.example.com")}, ["cat"])
        self.assertIsNotNone(skip)
        _, _, _, skip = su.sync_category("Cat", s, set(), ["cat"])
        self.assertEqual(skip, "upstream empty")

    def test_usable_filters_mainland_ads_and_shared(self):
        entries = [("DOMAIN-SUFFIX", "a.example.cn"),
                   ("DOMAIN-SUFFIX", "b.cn.example.com"),
                   ("DOMAIN-SUFFIX", "cloudfront.net"),
                   ("DOMAIN-KEYWORD", "ab"),
                   ("REGEXP-SKIPPED", "x.*"),
                   ("DOMAIN-SUFFIX", "ok.example.com")]
        self.assertEqual(su.usable(entries),
                         {("DOMAIN-SUFFIX", "ok.example.com")})


class SyncWhole(unittest.TestCase):
    def test_diff_not_merged_and_fetch_failure_keeps_old(self):
        seed = {"OpenAI": spec(["openai.com"]),
                "AI": spec(["ai.example.com"])}

        def fetch(url, pause=0):
            if url.endswith("/openai"):
                return "openai.com\nnewai.example.com\ncn.example.com @cn\n"
            raise OSError("boom")

        new, report = su.sync(seed, ["OpenAI", "AI"], fetch=fetch)
        values = [su._item_value(i) for i in new["OpenAI"]["suffix"]]
        self.assertIn("newai.example.com", values)
        self.assertNotIn("cn.example.com", values)
        self.assertIn("AI", report["fetch_failed"])
        self.assertEqual(new["AI"], seed["AI"])


if __name__ == "__main__":
    unittest.main()
