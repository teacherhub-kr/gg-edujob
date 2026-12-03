"""Regression for list traversal distinct from eligibility filtering."""
import unittest
from unittest.mock import AsyncMock, patch
from scripts import crawl_artmore_browser as base


class RawPageProgressTests(unittest.TestCase):
    def test_nonempty_raw_filtered_empty_continues(self):
        self.assertEqual(base.raw_page_progress(["a", "b"], [], {"a"}), "continue")

    def test_raw_empty_is_exhaustion_candidate(self):
        self.assertEqual(base.raw_page_progress([], [], {"a"}), "empty-raw-page")

    def test_repeat_is_not_proof_of_exhaustion(self):
        with self.assertRaisesRegex(RuntimeError, "repeated"):
            base.raw_page_progress(["a"], [], {"a"})

    def test_accepted_identity_must_exist_on_page(self):
        with self.assertRaisesRegex(RuntimeError, "not present"):
            base.raw_page_progress(["a"], ["b"], set())

    def test_overlap_with_new_native_identity_can_advance(self):
        self.assertEqual(base.raw_page_progress(["a", "b"], ["a"], {"a"}), "continue")


class CollectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_filtered_middle_page_does_not_hide_later_eligible_row(self):
        class Locator:
            def __init__(self, page, selector):
                self.page, self.selector = page, selector
            async def inner_text(self):
                return "정상 목록"
            async def evaluate_all(self, script):
                if self.selector == 'input[name="array_area_type"]':
                    return ["2083"]
                return [f"/sub/recruit/search_view.do?rec_idx={i}" for i in self.page.raw[self.page.index]]
            async def count(self):
                return 1
            async def input_value(self):
                return "Y"

        class Page:
            index = 0
            raw = [["10"], ["9"], ["8"], []]
            def locator(self, selector):
                return Locator(self, selector)
            async def close(self):
                pass

        page = Page()
        browser = type("Browser", (), {})()
        browser.new_page = AsyncMock(return_value=page)

        async def advance(p, n):
            p.index = n - 1
            return True

        async def selected(p, region):
            return [{"stableId": i} for i in p.raw[p.index] if i != "9"]

        with patch.object(base, "establish_filter", AsyncMock(return_value="2083")), \
             patch.object(base, "goto_page", side_effect=advance), \
             patch.object(base, "page_rows", side_effect=selected):
            rows, pages = await base.collect_surface(browser, "경기", "2083")
        self.assertEqual([r["stableId"] for r in rows], ["10", "8"])
        self.assertTrue(pages[1]["filteredEmpty"])
        self.assertEqual(pages[-1]["progress"], "empty-raw-page")
