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

from scripts.crawl_artmore_browser import consume_filter_restore, verify_overlap_reread
from unittest.mock import AsyncMock, Mock, patch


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


class ArtMoreOverlapRereadTest(unittest.IsolatedAsyncioTestCase):
    async def check_reread(self, head, candidate, *, expected_error=None, current="Y"):
        page = Mock()
        body = Mock(inner_text=AsyncMock(return_value="채용"))
        areas = Mock(evaluate_all=AsyncMock(return_value=["2000-11"]))
        current_input = Mock(count=AsyncMock(return_value=1), input_value=AsyncMock(return_value=current))
        anchors = Mock(evaluate_all=AsyncMock(side_effect=[
            [f"?rec_idx={i}" for i in head],
            [f"?rec_idx={i}" for i in candidate],
        ]))
        page.locator.side_effect = lambda selector: {
            "body": body, 'input[name="array_area_type"]': areas,
            "#exclude_end_yn": current_input, 'a[href*="rec_idx="]': anchors,
        }[selector]
        module = "scripts.crawl_artmore_browser"
        with patch(module + ".establish_filter", new_callable=AsyncMock, return_value="2000-11"), \
             patch(module + ".read_pager", new_callable=AsyncMock, side_effect=[
                 {"page": "1", "size": "2", "targets": [2, 3]},
                 {"page": "2", "size": "2", "targets": [1, 3]},
             ]), \
             patch(module + ".goto_page", new_callable=AsyncMock, return_value=True), \
             patch(module + ".page_rows", new_callable=AsyncMock, return_value=[]):
            call = verify_overlap_reread(page, "서울", "11", "2000-11", 2, 3, 2, ["10", "11"], {"10", "11"})
            if expected_error:
                with self.assertRaisesRegex(RuntimeError, expected_error):
                    await call
            else:
                _, ids, rows = await call
                self.assertEqual(ids, candidate)
                self.assertEqual(rows, [])

    async def test_disjoint_reread_keeps_raw_coverage(self):
        await self.check_reread(["10", "11"], ["12", "13"])

    async def test_persistent_overlap_fails_closed(self):
        await self.check_reread(["10", "11"], ["11", "12"], expected_error="repeated or overlapped")

    async def test_changed_head_fails_closed(self):
        await self.check_reread(["9", "10"], ["12", "13"], expected_error="head changed")

    async def test_filter_drift_fails_closed(self):
        await self.check_reread(["10", "11"], ["12", "13"], current="N", expected_error="filter drift")

    async def test_short_middle_page_fails_closed(self):
        await self.check_reread(["10", "11"], ["12"], expected_error="population mismatch")


if __name__ == "__main__":
    unittest.main()
