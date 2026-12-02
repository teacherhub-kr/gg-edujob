import unittest
from unittest.mock import MagicMock

from scripts.run_yjcf_board_proof import BoardTransport, diagnostic
from scripts.verify_yjcf_board import ROOT, list_url


class TransportTests(unittest.TestCase):
    def response(self, url, status=200, html="<html></html>"):
        r = MagicMock(status_code=status, url=url, headers={"Content-Type": "text/html; charset=utf-8"})
        r.__enter__.return_value = r
        r.iter_content.return_value = [html.encode()]
        return r

    def test_access_denial_stops_without_retry(self):
        for status in (301, 403, 429, 503):
            session = MagicMock()
            session.get.return_value = self.response(ROOT, status)
            fetch = BoardTransport(session, sleep=lambda _: None)
            with self.assertRaisesRegex(ValueError, "no retry"):
                fetch(ROOT)
            self.assertEqual(session.get.call_count, 1)
            self.assertFalse(session.get.call_args.kwargs["allow_redirects"])

    def test_external_url_rejected_before_network(self):
        session = MagicMock()
        with self.assertRaises(ValueError):
            BoardTransport(session)("https://example.org/other")
        session.get.assert_not_called()

    def test_budget_prevents_network(self):
        session = MagicMock()
        fetch = BoardTransport(session)
        fetch.requests = 46
        with self.assertRaisesRegex(ValueError, "budget"):
            fetch(ROOT)
        session.get.assert_not_called()

    def test_population_and_exact_source_detail_link(self):
        link = ROOT + "?bbIdx=9&brdType=R&thisPage=1"
        listing = ('여주세종문화관광재단 총 : 1 건, 페이지수 : 1/1'
                   '<table><caption>채용공고 목록</caption>'
                   f'<tr><td>1</td><td><a href="{link.replace("&", "&amp;")}">채용 9</a></td>'
                   '<td></td><td>2026-11-10</td><td>1</td></tr></table>')
        detail = "<h1>여주세종문화관광재단</h1><h2>채용 9</h2><p>작성일 2026-11-10</p>"
        session = MagicMock()
        session.get.side_effect = lambda url, **_: self.response(url, html=detail if url == link else listing)
        fetch = BoardTransport(session, sleep=lambda _: None)
        result = diagnostic(fetch)
        self.assertTrue(result["populationComplete"])
        self.assertEqual(result["nativeIdCount"], 1)
        self.assertEqual(result["populationEntries"][0]["nativeId"], "9")
        self.assertEqual(result["populationEntries"][0]["url"], link)
        self.assertEqual(len(result["populationSha256"]), 64)
        self.assertEqual(result["detailSamples"][0]["url"], link)
        self.assertEqual(session.get.call_args_list[-1].args[0], link)
        self.assertFalse(result["publicationEligible"])
        self.assertFalse(result["deadlineCoverageComplete"])
