"""Gyeonggi central cards may bind the source-native ID through a data attribute."""
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import scrape_jobs as primary  # noqa: E402
import verify_central_pagination as audit  # noqa: E402
import crawl_gyeonggi_central_recent as recent  # noqa: E402
import verify_gyeonggi_central_90d as independent90  # noqa: E402


def card(anchor):
    return BeautifulSoup(f'<li>{anchor}<p class="cont_tit">채용 공고</p></li>', "html.parser").li


class GyeonggiCentralPostingIdTests(unittest.TestCase):
    def test_current_data_bound_id_is_shared_by_collector_and_audit(self):
        li = card(
            '<a href="#" data-pbanclist-pbancsn="67875" '
            'onclick="goView(this.getAttribute(\'data-pbanclist-pbancsn\')); return false;">상세보기</a>'
        )
        self.assertEqual(primary.extract_gyeonggi_posting_id(li), "67875")
        self.assertEqual(audit.extract_gyeonggi_id(li), "67875")

    def test_legacy_direct_go_view_id_remains_supported(self):
        li = card('<a href="javascript:goView(12345)">상세보기</a>')
        self.assertEqual(primary.extract_gyeonggi_posting_id(li), "12345")
        self.assertEqual(audit.extract_gyeonggi_id(li), "12345")

    def test_unbound_semantic_link_fails_closed(self):
        li = card('<a href="#" onclick="goView(this.dataset.unknown)">상세보기</a>')
        self.assertEqual(primary.extract_gyeonggi_posting_id(li), "")
        self.assertEqual(audit.extract_gyeonggi_id(li), "")


    def test_recent_recovery_accepts_current_and_legacy_cards(self):
        date = primary.NOW.strftime("%Y/%m/%d")
        html = '<div class="recruit_list"><ul>' + ''.join(
            f'<li><div class="cont_top"><span>학교</span><span>등록일 {date}</span></div>'
            f'<p class="cont_tit">채용 공고</p>{anchor}</li>'
            for anchor in (
                '<a href="#" data-pbanclist-pbancsn="67875">상세보기</a>',
                '<a href="javascript:goView(12345)">상세보기</a>',
            )
        ) + '</ul></div>'
        from types import SimpleNamespace
        with patch.object(primary, "GYEONGGI_CATEGORIES", {"A": ("기간제/사립교원", "기간제교사")}), \
             patch.object(recent, "post_complete_central_page", return_value=SimpleNamespace(text=html)):
            rows = recent.scrape_gyeonggi_central_recent()
        self.assertEqual({r["id"] for r in rows}, {"goe-67875", "goe-12345"})
        self.assertTrue(recent.scrape_gyeonggi_central_recent.last_coverage[0]["coverageComplete"])

    def test_recent_recovery_rejects_unbound_card_immediately(self):
        from types import SimpleNamespace
        html = '<div class="recruit_list"><ul><li><p class="cont_tit">채용 공고</p><a href="#">상세보기</a></li></ul></div>'
        with patch.object(primary, "GYEONGGI_CATEGORIES", {"A": ("기간제/사립교원", "기간제교사")}), \
             patch.object(recent, "post_complete_central_page", return_value=SimpleNamespace(text=html)) as post:
            with self.assertRaisesRegex(RuntimeError, "native-ID parse failure"):
                recent.scrape_gyeonggi_central_recent()
        self.assertEqual(post.call_count, 1)


    def test_independent_90d_requires_bound_native_id(self):
        li = card('<a href="#" data-pbanclist-pbancsn="67875" '
                  'onclick="goView(this.getAttribute(\'data-pbanclist-pbancsn\'))">상세보기</a>')
        self.assertEqual(independent90.extract_id(li), "67875")
        self.assertTrue(independent90.semantic_row(li))

    def test_independent_90d_preserves_legacy_id(self):
        self.assertEqual(independent90.extract_id(card('<a href="javascript:goView(12345)">상세보기</a>')), "12345")

    def test_independent_90d_rejects_unbound_attribute(self):
        li = card('<a href="#" data-pbanclist-pbancsn="67875">상세보기</a>')
        self.assertEqual(independent90.extract_id(li), "")
        self.assertTrue(independent90.semantic_row(li))

    def test_independent_90d_rejects_conflicting_native_ids(self):
        li = card('<a href="#" data-pbanclist-pbancsn="67875" '
                  'onclick="goView(this.getAttribute(\'data-pbanclist-pbancsn\'))">상세보기</a>'
                  '<a href="javascript:goView(12345)">다른 공고</a>')
        self.assertEqual(independent90.extract_id(li), "")
        self.assertTrue(independent90.semantic_row(li))


if __name__ == "__main__":
    unittest.main()
