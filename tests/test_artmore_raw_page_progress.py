"""Regression for native raw population, terminal proof, and fail-closed coverage."""
import unittest
from unittest.mock import AsyncMock, patch
from scripts import crawl_artmore_browser as base


class RawPageProgressTests(unittest.TestCase):
    def test_filtered_empty_continues(self):
        self.assertEqual(base.raw_page_progress(["b"], [], {"a"}), "continue")

    def test_empty_is_not_a_successful_collection_terminal(self):
        self.assertEqual(base.raw_page_progress([], [], {"a"}), "empty-raw-page")

    def test_repeat_fails(self):
        with self.assertRaisesRegex(RuntimeError, "repeated"):
            base.raw_page_progress(["a"], [], {"a"})

    def test_partial_overlap_fails(self):
        with self.assertRaisesRegex(RuntimeError, "overlapped"):
            base.raw_page_progress(["a", "b"], ["b"], {"a"})

    def test_accepted_identity_must_exist_on_page(self):
        with self.assertRaisesRegex(RuntimeError, "not present"):
            base.raw_page_progress(["a"], ["b"], set())


class PagerTests(unittest.TestCase):
    def test_observed_696_first_and_last_contract(self):
        self.assertEqual(base.validate_pager({"page":"1","size":"10","targets":[2,3,696]}, 1), (696,10))
        self.assertEqual(base.validate_pager({"page":"696","size":"10","targets":[1,691,695]}, 696,696,10), (696,10))

    def test_pager_range_shrink_and_growth_fail(self):
        for targets in ([1,3],[1,3,5]):
            with self.assertRaisesRegex(RuntimeError, "range drift"):
                base.validate_pager({"page":"2","size":"10","targets":targets},2,4,10)

    def test_wrong_page_and_size_fail(self):
        with self.assertRaisesRegex(RuntimeError, "identity mismatch"):
            base.validate_pager({"page":"1","size":"10","targets":[2,4]},2,4,10)
        with self.assertRaisesRegex(RuntimeError, "size drift"):
            base.validate_pager({"page":"2","size":"20","targets":[1,3,4]},2,4,10)

    def test_missing_next_control_fails(self):
        with self.assertRaisesRegex(RuntimeError, "next-page control"):
            base.validate_pager({"page":"2","size":"10","targets":[1,4]},2,4,10)


class RegionLocationTests(unittest.TestCase):
    def test_title_keyword_does_not_override_gyeonggi_address(self):
        text = ("마감 서울 경기북부 유아체육 강사모집 "
                "경기도 의정부시 용현로105번길 27")
        self.assertTrue(base.verified_region_location(text, "경기").startswith("경기도 의정부시"))

    def test_other_metro_address_is_excluded_without_hiding_later_rows(self):
        self.assertEqual(
            base.verified_region_location("강사모집 서울특별시 강남구 테헤란로", "경기"),
            "",
        )

    def test_two_address_shaped_metros_are_ambiguous(self):
        with self.assertRaisesRegex(RuntimeError, "ambiguous"):
            base.verified_region_location(
                "서울특별시 강남구 공고 경기도 의정부시 근무", "경기")


class EligibilityOrderTests(unittest.TestCase):
    def test_exact_closed_42696_does_not_abort_raw_scan(self):
        row = ("꽃그리는아이 마감 (구리시,남양주시,서울 중랑구 지역) "
               "꽃그리는아이 경력무관 대학교(2~3년) 경기도 구리시 갈매중앙로 132 "
               "시급 17,500원 ~ 35,000원 시간선택제 주5일 채용시까지 2022-05-12 등록")
        self.assertEqual(base.eligible_region_location(row, "경기"), "")
        self.assertEqual(base.raw_page_progress(["42696", "next"], ["next"], set()), "continue")

    def test_active_ambiguous_still_fails_closed(self):
        row = "진행중 서울 중랑구 지역 경기도 구리시 갈매중앙로 132"
        with self.assertRaisesRegex(RuntimeError, "ambiguous"):
            base.eligible_region_location(row, "경기")

    def test_active_valid_address_still_selected(self):
        self.assertTrue(base.eligible_region_location("진행중 강사 모집 경기도 구리시 갈매중앙로", "경기").startswith("경기도 구리시"))


class CollectionTests(unittest.IsolatedAsyncioTestCase):
    async def scan(self, raw, *, blocked=None, drift=None, head=None, stuck=None,
                   filter_drift=None, persistent_filter_drift=False, ceiling="1000", reread=None):
        class Locator:
            def __init__(self, page, selector):
                self.page, self.selector = page, selector
            async def inner_text(self):
                return "접근이 제한" if self.page.index == blocked else "정상 목록"
            async def evaluate_all(self, script):
                if self.selector == 'input[name="array_area_type"]':
                    if self.page.index == filter_drift:
                        if persistent_filter_drift or not self.page.filter_drift_seen:
                            self.page.filter_drift_seen = True
                            return ["wrong"]
                    return ["2083"]
                ids = head if self.page.returned and head is not None else current_raw(self.page)
                return [f"/sub/recruit/search_view.do?rec_idx={i}" for i in ids]
            async def count(self):
                return 1
            async def input_value(self):
                return "Y"

        class Page:
            index = 0
            returned = False
            filter_drift_seen = False
            def locator(self, selector):
                return Locator(self, selector)
            async def close(self):
                pass

        page = Page()
        visits = {}
        def current_raw(p):
            if visits.get(p.index, 0) >= 2 and reread and p.index in reread:
                return reread[p.index]
            return raw[p.index]

        async def establish(p, region, code):
            # Real establish_filter submits page=1, not the last visited page.
            p.index = 0
            p.returned = False
            return "2083"
        browser = type("Browser", (), {})()
        browser.new_page = AsyncMock(return_value=page)

        async def advance(p, n):
            if n == stuck:
                return False
            p.returned = n == 1
            p.index = n - 1
            visits[p.index] = visits.get(p.index, 0) + 1
            return True

        async def pager(p):
            n = p.index + 1
            last = len(raw)
            targets = [i for i in range(1, last+1) if i != n]
            if p.index == drift:
                targets.append(last+1)
            return {"page":str(n),"size":"2","targets":targets}

        async def selected(p, region):
            return [{"stableId": i} for i in current_raw(p) if i not in {"7","8","1"}]

        with patch.dict("os.environ", {"ARTMORE_MAX_PAGES":ceiling}), \
             patch.object(base,"establish_filter",side_effect=establish), \
             patch.object(base,"goto_page",side_effect=advance), \
             patch.object(base,"read_pager",side_effect=pager), \
             patch.object(base,"page_rows",side_effect=selected):
            return await base.collect_surface(browser,"경기","2083")

    async def test_filtered_middle_and_nonempty_filtered_terminal(self):
        rows, pages = await self.scan([["10","9"],["8","7"],["6","5"],["1"]])
        self.assertEqual([r["stableId"] for r in rows],["10","9","6","5"])
        self.assertTrue(pages[1]["filteredEmpty"])
        self.assertEqual(pages[-1]["progress"],"advertised-last-page")
        self.assertEqual(pages[-1]["rawIdCount"],1)
        self.assertEqual(pages[-1]["forwardTargets"],[])

    async def test_empty_or_short_middle_fails(self):
        for middle in ([],["8"]):
            with self.assertRaisesRegex(RuntimeError,"raw page population mismatch"):
                await self.scan([["10","9"],middle,["6"]])

    async def test_empty_advertised_terminal_fails(self):
        with self.assertRaisesRegex(RuntimeError,"raw page population mismatch"):
            await self.scan([["10","9"],[]])

    async def test_repeated_raw_id_fails(self):
        with self.assertRaisesRegex(RuntimeError,"overlapped"):
            await self.scan([["10","9"],["9","8"],["6"]])

    async def test_transient_overlap_revalidates_and_continues(self):
        rows, pages = await self.scan([["10","9"],["9","8"],["6"]],
                                      reread={1:["8","7"]})
        self.assertEqual([r["stableId"] for r in rows], ["10","9","6"])
        self.assertEqual([p["page"] for p in pages], [1,2,3])
        self.assertTrue(pages[1]["overlapReread"])
        self.assertEqual(pages[1]["rawNewIdCount"], 2)

    async def test_second_overlap_exhausts_budget(self):
        with self.assertRaisesRegex(RuntimeError,"reread budget exhausted"):
            await self.scan([["10","9"],["9","8"],["8"]],
                            reread={1:["8","7"]})

    async def test_changed_range_fails(self):
        with self.assertRaisesRegex(RuntimeError,"range drift"):
            await self.scan([["10","9"],["8","7"],["6"]],drift=1)

    async def test_block_and_persistent_filter_drift_fail(self):
        with self.assertRaisesRegex(RuntimeError,"block"):
            await self.scan([["10","9"],["8","7"],["6"]],blocked=1)
        with self.assertRaisesRegex(RuntimeError,"filter drift after one restore"):
            await self.scan(
                [["10","9"],["8","7"],["6"]],
                filter_drift=1,
                persistent_filter_drift=True,
            )

    async def test_one_filter_drift_is_restored_without_losing_progress(self):
        rows, pages = await self.scan(
            [["10","9"],["8","7"],["6"]],
            filter_drift=1,
        )
        self.assertEqual([r["stableId"] for r in rows], ["10","9","6"])
        self.assertEqual([p["page"] for p in pages], [1,2,3])
        self.assertEqual(pages[-1]["progress"], "advertised-last-page")

    async def test_unchanged_page_fails(self):
        with self.assertRaisesRegex(RuntimeError,"did not advance"):
            await self.scan([["10","9"],["8","7"],["6"]],stuck=2)

    async def test_head_movement_fails(self):
        with self.assertRaisesRegex(RuntimeError,"head population changed"):
            await self.scan([["10","9"],["8","7"],["6"]],head=["11","10"])

    async def test_safety_ceiling_is_not_terminal(self):
        with self.assertRaisesRegex(RuntimeError,"exceeds safety ceiling"):
            await self.scan([["10","9"],["8","7"],["6"]],ceiling="2")
