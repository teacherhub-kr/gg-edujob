import unittest
from scripts.verify_yjcf_board import ROOT, detail_id, list_url, parse_page, scan_board, verify_detail


def page(n, ids, total=3, pages=2):
    rows = "".join(
        f'<tr><td>{i}</td><td><a href="{ROOT}?bbIdx={i}&amp;brdType=R">채용 {i}</a></td><td></td><td>2026-11-10</td><td>1</td></tr>'
        for i in ids
    )
    return f'<h1>여주세종문화관광재단</h1><p>총 : {total} 건, 페이지수 : {n}/ {pages}</p><table><caption>채용공고 목록</caption>{rows}</table>'


class YjcfProofTests(unittest.TestCase):
    def test_exact_native_route(self):
        self.assertEqual(detail_id(ROOT + "?bbIdx=2574&brdType=R&thisPage=1"), "2574")
        for suffix in ("?bbIdx=2574&brdType=L", "?bbIdx=1&bbIdx=2&brdType=R",
                       "?bbIdx=x&brdType=R", ""):
            self.assertIsNone(detail_id(ROOT + suffix))
        self.assertIsNone(detail_id(ROOT.replace("https:", "http:") + "?bbIdx=1&brdType=R"))
        self.assertIsNone(detail_id(ROOT.replace("www.yjcf.or.kr", "evil.example") + "?bbIdx=1&brdType=R"))

    def test_full_population(self):
        data = {list_url(1): page(1, [3, 2]), list_url(2): page(2, [1])}
        self.assertEqual(set(scan_board(lambda u: (data[u], u))), {"1", "2", "3"})

    def test_repeated_page(self):
        data = {list_url(1): page(1, [3, 2]), list_url(2): page(2, [2])}
        with self.assertRaisesRegex(ValueError, "pagination repeated"):
            scan_board(lambda u: (data[u], u))

    def test_missing_rows(self):
        data = {list_url(1): page(1, [3]), list_url(2): page(2, [1])}
        with self.assertRaisesRegex(ValueError, "declared count"):
            scan_board(lambda u: (data[u], u))

    def test_wrong_page_and_budget(self):
        with self.assertRaises(ValueError):
            parse_page(page(1, [3]), list_url(2), 2)
        with self.assertRaisesRegex(ValueError, "page budget"):
            scan_board(lambda u: (page(1, [3], total=410, pages=41), u))

    def test_details_require_native_id_and_do_not_infer_deadline(self):
        html = "<h1>여주세종문화관광재단</h1><h2>채용 3</h2><p>작성일 2026-11-10</p>"
        url = ROOT + "?bbIdx=3&brdType=R"
        self.assertFalse(verify_detail(html, url, "3", "채용 3", "2026-11-10")["publicationEligible"])
        with self.assertRaises(ValueError):
            verify_detail(html, url, "4", "채용 3", "2026-11-10")
