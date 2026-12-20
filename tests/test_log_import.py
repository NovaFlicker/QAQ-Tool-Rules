import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import log_import as li


class TestLogImport(unittest.TestCase):
    def test_extract_and_registrable(self):
        domains = li.extract("GET https://www.example.co.uk/path and api.foo.com.cn")
        self.assertEqual(domains, ["www.example.co.uk", "api.foo.com.cn"])
        self.assertEqual(li.registrable("www.example.co.uk"), "example.co.uk")
        self.assertEqual(li.registrable("api.foo.com.cn"), "foo.com.cn")

    def test_covered(self):
        self.assertTrue(li.covered("www.example.com", ["example.com"], set(), []))
        self.assertFalse(li.covered("www.notexample.com", ["example.com"], set(), []))

    def test_suggest_is_only_a_hint(self):
        self.assertEqual(li.suggest("ads.example.com")[0], "REJECT?")
        self.assertEqual(li.suggest("example.cn")[0], "DIRECT?")
        self.assertEqual(li.suggest("example.com")[0], "?")


if __name__ == "__main__":
    unittest.main()
