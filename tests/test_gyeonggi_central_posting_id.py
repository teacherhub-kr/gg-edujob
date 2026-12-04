"""Gyeonggi central cards may bind the source-native ID through a data attribute."""
import sys
import unittest
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import scrape_jobs as primary  # noqa: E402
import verify_central_pagination as audit  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
