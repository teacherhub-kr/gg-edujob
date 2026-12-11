import unittest
from scripts.verify_yjcf_board import ROOT, list_url, scan_board


def page(index, pairs, total=3, pages=2):
    rows = ''.join(
        f'<tr><td>{number}</td><td><a href="{ROOT}?bbIdx={native}&amp;brdType=R">채용 {native}</a></td><td></td><td>2026-11-10</td><td>1</td></tr>'
        for number, native in pairs
    )
    return f'<h1>여주세종문화관광재단</h1><p>총 : {total} 건, 페이지수 : {index}/{pages}</p><table><caption>채용공고 목록</caption>{rows}</table>'


class NumberedPopulationTests(unittest.TestCase):
    def scan(self, first, second):
        data = {list_url(1): page(1, first), list_url(2): page(2, second)}
        return scan_board(lambda u: (data[u], u))

    def test_count_matches_but_missing_ordinal_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'gaps or out-of-range'):
            self.scan([(4, 2575), (3, 2574)], [(1, 2572)])

    def test_numbers_need_not_equal_native_ids(self):
        result = self.scan([(3, 2575), (2, 2574)], [(1, 2572)])
        self.assertEqual(set(result), {'2575', '2574', '2572'})

    def test_pinned_duplicate_does_not_change_population(self):
        result = self.scan([('공지', 2575), (3, 2575), (2, 2574)], [('공지', 2575), (1, 2572)])
        self.assertEqual(set(result), {'2575', '2574', '2572'})
