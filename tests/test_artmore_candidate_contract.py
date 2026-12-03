"""Offline candidate proof tests; no network or data writes."""
import copy
import unittest
from scripts.artmore_candidate_contract import verify


def fixture():
    stamp = "2026-12-03T12:00:00+09:00"
    jobs = [{"sourceIdentity": f"artmore:{n}", "stableId": str(n),
             "originalUrl": f"https://www.artmore.kr/sub/recruit/search_view.do?rec_idx={n}",
             "province": region} for n, region in [(1, "서울"), (2, "경기")]]
    surfaces = []
    for region in ("서울", "경기"):
        surfaces.append({"region": region, "pagesVisited": 2, "ids": 1, "pages": [
            {"page": 1, "advertisedLast": 2, "pageSize": 10, "rawIdCount": 10,
             "rawNewIdCount": 10, "newIdCount": 0, "rowCount": 0,
             "forwardTargets": [2], "progress": "continue"},
            {"page": 2, "advertisedLast": 2, "pageSize": 10, "rawIdCount": 7,
             "rawNewIdCount": 7, "newIdCount": 1, "rowCount": 1,
             "forwardTargets": [], "progress": "advertised-last-page"}]})
    return [{"generatedAt": stamp, "publicationEnabled": False, "healthy": True,
             "traversalComplete": True, "missingAfterCount": 0, "errors": [],
             "candidateIdCount": 2, "sourceReports": surfaces},
            {"generatedAt": stamp, "jobs": jobs},
            {"generatedAt": stamp, "entries": {j["sourceIdentity"]: {} for j in jobs}},
            {"generatedAt": stamp, "healthyCandidate": True, "candidateJobs": 2}]


class CandidateContractTests(unittest.TestCase):
    def test_both_regions_valid_filtered_empty_middle(self):
        self.assertEqual(verify(*fixture()), 2)

    def test_legacy_false_green_terminal_rejected(self):
        f = fixture()
        f[0]["sourceReports"][0]["pages"][-1] = {"page": 2, "rowCount": 0}
        with self.assertRaises(RuntimeError):
            verify(*f)

    def test_missing_region_rejected(self):
        f = fixture()
        f[0]["sourceReports"].pop()
        with self.assertRaisesRegex(RuntimeError, "both regions"):
            verify(*f)

    def test_stale_mixed_artifacts_rejected(self):
        f = fixture()
        f[2]["generatedAt"] = "old"
        with self.assertRaisesRegex(RuntimeError, "timestamps"):
            verify(*f)

    def test_overlap_or_short_raw_page_rejected(self):
        for change in ({"rawNewIdCount": 9}, {"rawIdCount": 9, "rawNewIdCount": 9}):
            f = fixture()
            f[0]["sourceReports"][0]["pages"][0].update(change)
            with self.assertRaisesRegex(RuntimeError, "raw page"):
                verify(*f)

    def test_terminal_forward_target_rejected(self):
        f = fixture()
        f[0]["sourceReports"][1]["pages"][-1]["forwardTargets"] = [3]
        with self.assertRaisesRegex(RuntimeError, "terminal"):
            verify(*f)

    def test_missing_ledger_identity_rejected(self):
        f = fixture()
        f[2]["entries"].pop("artmore:2")
        with self.assertRaisesRegex(RuntimeError, "ledger"):
            verify(*f)
