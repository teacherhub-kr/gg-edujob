import unittest
from bs4 import BeautifulSoup
from scripts.prove_foundation_exact_details import pdf_links, snippets, inspect

class ExactDetailProofTests(unittest.TestCase):
    def test_pdf_links_are_literal_and_same_origin(self):
        html = '<a href="https://other.example/notice.pdf">채용 공고</a><a href="javascript:download()">채용 공고</a><a href="/notice.pdf">채용 공고</a>'
        self.assertEqual(pdf_links(BeautifulSoup(html, "html.parser"), "https://www.yjcf.or.kr/board"), ["https://www.yjcf.or.kr/notice.pdf"])

    def test_period_is_evidence_not_deadline(self):
        self.assertTrue(snippets("접수기간 2026.11.18 ~ 2026.12.08"))
        self.assertEqual(snippets("작성일 2026.11.18"), [])

    def test_refresh_fails_closed(self):
        class Reader:
            def get(self, url):
                return b'<meta http-equiv="refresh" content="0;url=/other">test'
        r = inspect(Reader(), "test", "https://example.org/detail", ("test",))
        self.assertFalse(r["identityEvidence"])
        self.assertFalse(r["publicationEligible"])
        self.assertIn("interstitial", r["error"])
