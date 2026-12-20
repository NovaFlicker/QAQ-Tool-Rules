import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import apply_review as ar


class TestApplyReview(unittest.TestCase):
    def test_only_confirmed_rows_merge(self):
        seed = {"Google": {"route": "Proxy", "suffix": ["example.com"]}}
        merged, skipped = ar.merge(seed, [
            {"category": "Unknown", "route": "REVIEW",
             "type": "DOMAIN-SUFFIX", "value": "pending.com"},
            {"category": "Google", "route": "Proxy",
             "type": "DOMAIN-SUFFIX", "value": "video.example.net"},
            {"category": "Google", "route": "DIRECT",
             "type": "DOMAIN-SUFFIX", "value": "conflict.com"},
            {"category": "Google", "route": "Proxy",
             "type": "DOMAIN-SUFFIX", "value": "example.com"},
        ])
        self.assertEqual(len(merged), 1)
        self.assertEqual(len(skipped), 3)
        self.assertIn("video.example.net", seed["Google"]["suffix"])


if __name__ == "__main__":
    unittest.main()
