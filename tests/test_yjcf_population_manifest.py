import unittest
from scripts.verify_yjcf_board import ROOT, detail_id
from scripts.yjcf_population_manifest import population_manifest


def link(i):
    return f'{ROOT}?bbIdx={i}&brdType=R'


class ManifestTests(unittest.TestCase):
    def test_deterministic_complete_population(self):
        rows = {'2': ('채용 2', '2026-11-10'), '1': ('채용 1', '2026-11-09')}
        links = {'1': link(1), '2': link(2)}
        a = population_manifest(rows, links, detail_id)
        b = population_manifest(dict(reversed(list(rows.items()))), links, detail_id)
        self.assertEqual(a, b)
        self.assertEqual(a['nativeIdCount'], 2)
        self.assertEqual([x['url'] for x in a['populationEntries']], [link(1), link(2)])
        self.assertEqual(len(a['populationSha256']), 64)

    def test_missing_extra_and_wrong_links_fail_closed(self):
        rows = {'1': ('채용 1', '2026-11-09')}
        for links in ({}, {'1': link(1), '2': link(2)}, {'1': link(2)},
                      {'1': link(1).replace('https:', 'http:')}):
            with self.subTest(links=links), self.assertRaises(ValueError):
                population_manifest(rows, links, detail_id)

    def test_population_change_changes_digest(self):
        links = {'1': link(1)}
        a = population_manifest({'1': ('채용 A', '2026-11-09')}, links, detail_id)
        b = population_manifest({'1': ('채용 B', '2026-11-09')}, links, detail_id)
        self.assertNotEqual(a['populationSha256'], b['populationSha256'])
