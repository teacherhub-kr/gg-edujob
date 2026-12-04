import sys
import types
import unittest

fake_playwright = types.ModuleType("playwright")
fake_async_api = types.ModuleType("playwright.async_api")
fake_async_api.async_playwright = object()
fake_async_api.Error = Exception
fake_async_api.TimeoutError = TimeoutError
sys.modules.setdefault("playwright", fake_playwright)
sys.modules.setdefault("playwright.async_api", fake_async_api)

from scripts.crawl_artmore_browser import consume_filter_restore


class ArtMoreFilterRestoreBudgetTest(unittest.TestCase):
    def test_allows_three_exact_contract_restores(self):
        count = 0
        for page in (201, 501, 731):
            count = consume_filter_restore(count, 3, page)
        self.assertEqual(count, 3)

    def test_fourth_restore_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "exceeded bounded restores"):
            consume_filter_restore(3, 3, 900)

    def test_invalid_limits_fail_closed(self):
        for limit in (0, 11):
            with self.subTest(limit=limit):
                with self.assertRaisesRegex(RuntimeError, "invalid filter restore limit"):
                    consume_filter_restore(0, limit, 1)


if __name__ == "__main__":
    unittest.main()
