import copy
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import full_metro_promotion as gate

NOW = datetime(2026, 11, 30, 12, tzinfo=timezone(timedelta(hours=9)))
COMPLETE = (NOW - timedelta(minutes=10)).isoformat()
SCAN = (NOW - timedelta(minutes=20)).isoformat()
REGIONAL = {"regionalPublication": {"generatedAt": (NOW - timedelta(hours=2)).isoformat()}}


def fixture():
    jobs = {"officialSourceCount": 44, "jobs": [{"province": ("서울", "경기", "인천")[i % 3]} for i in range(120)]}
    recon = {
        "currentComplete": True, "expectedSources": 44, "reconciledSources": 44,
        "totalSources": 44, "missingAfter": 0, "datasetBound": True,
        "sameScanWindow": True, "exactLinks": True, "centralPaginationComplete": True,
        "requiredOfficialIds": 120, "currentMatchedOfficialIds": 120,
        "missingOfficialIdsFromCurrentDataset": 0,
        "generatedAt": SCAN, "ledgerGeneratedAt": SCAN, "centralGeneratedAt": SCAN,
    }
    support = {"currentComplete": True, "gyeonggiComplete": 25, "gyeonggiTotal": 25,
               "seoulComplete": 11, "seoulTotal": 11, "datasetBound": True,
               "exactLinks": True, "generatedAt": SCAN}
    evidence = {"currentComplete": True, "sourceReconciliation": recon, "supportCoverage": support}
    entry = {"state": "success", "stage": "complete", "lastSuccessAt": COMPLETE,
             "updatedAt": COMPLETE, "jobsCount": 120, "coverageEvidence": copy.deepcopy(evidence),
             "artifactGeneratedAt": {k: SCAN for k in ("sourceReconciliationReport",
                 "sourceIdLedger", "centralPaginationReport", "coverageReport", "incheonOfficialReport")}}
    reports = {
        "collector_status.json": {"fast": entry},
        "source_reconciliation_report.json": {"generatedAt": SCAN, "incompleteSources": [],
            "summary": {"lookbackDays": 90, "populationPolicy": "stable-id-44-v4-metro-support-90d",
                        "officialIdCount": 120, "reconciledSources": 44, "totalSources": 44, "missingAfter": 0}},
        "incheon_official_report.json": {"generatedAt": SCAN, "lookbackDays": 90, "merged": True,
            "coverageComplete": True, "paginationRepeated": False, "accessError": "",
            "requiredBoardCount": 2},
        "incheon_support_report.json": {"generatedAt": SCAN, "lookbackDays": 90, "merged": True,
            "officeCount": 5, "completeOffices": 5},
    }
    return jobs, evidence, reports


class FullMetroPromotionTests(unittest.TestCase):
    def invoke(self, jobs, evidence, reports, *, regional=REGIONAL, verified=True, disk=None):
        with patch.object(gate, "official_source_count", return_value=44), \
             patch.object(gate, "_read", side_effect=lambda name: reports.get(name, {})), \
             patch.object(gate.status, "jobs_payload", return_value=jobs if disk is None else disk), \
             patch.object(gate.status, "coverage_evidence", return_value=evidence), \
             patch.object(gate.required, "main", side_effect=None if verified else SystemExit("incomplete")):
            return gate.verified_full_metro_proof(jobs, regional, now=NOW)

    def test_fresh_production_proof_promotes_all_three_regions(self):
        j, e, r = fixture()
        result = self.invoke(j, e, r)
        self.assertEqual(result["reconciledSources"], 44)
        self.assertEqual(result["missingOfficialIds"], 0)
        self.assertEqual(result["workflow"], "fast")

    def test_recovery_can_prove_production_too(self):
        j, e, r = fixture()
        r["collector_status.json"]["recovery"] = r["collector_status.json"].pop("fast")
        self.assertEqual(self.invoke(j, e, r)["workflow"], "recovery")

    def test_ci_only_without_production_status_never_promotes(self):
        j, e, r = fixture()
        r["collector_status.json"] = {}
        self.assertIsNone(self.invoke(j, e, r))

    def test_stale_or_future_status_never_promotes(self):
        for delta in (timedelta(hours=-7), timedelta(minutes=1)):
            j, e, r = fixture()
            entry = r["collector_status.json"]["fast"]
            entry["lastSuccessAt"] = entry["updatedAt"] = (NOW + delta).isoformat()
            self.assertIsNone(self.invoke(j, e, r))

    def test_newer_regional_snapshot_is_not_displaced(self):
        j, e, r = fixture()
        newer = {"regionalPublication": {"generatedAt": (NOW - timedelta(minutes=5)).isoformat()}}
        self.assertIsNone(self.invoke(j, e, r, regional=newer))

    def test_42_of_44_or_missing_ids_do_not_promote(self):
        for field, value in (("reconciledSources", 42), ("missingAfter", 1),
                             ("missingOfficialIdsFromCurrentDataset", 1),
                             ("datasetBound", False)):
            j, e, r = fixture()
            e["sourceReconciliation"][field] = value
            self.assertIsNone(self.invoke(j, e, r))

    def test_other_dataset_or_changed_report_never_promotes(self):
        j, e, r = fixture()
        different = copy.deepcopy(j)
        different["jobs"].pop()
        self.assertIsNone(self.invoke(j, e, r, disk=different))
        r["collector_status.json"]["fast"]["artifactGeneratedAt"]["sourceIdLedger"] = "wrong"
        self.assertIsNone(self.invoke(j, e, r))

    def test_missing_ice_or_failed_required_region_gate_never_promotes(self):
        j, e, r = fixture()
        r["incheon_support_report.json"]["completeOffices"] = 4
        self.assertIsNone(self.invoke(j, e, r))
        j, e, r = fixture()
        self.assertIsNone(self.invoke(j, e, r, verified=False))

    def test_empty_incheon_or_partial_scope_never_promotes(self):
        j, e, r = fixture()
        for row in j["jobs"]:
            if row["province"] == "인천":
                row["province"] = "서울"
        self.assertIsNone(self.invoke(j, e, r))

    def test_old_ice_report_or_partial_reconciliation_never_promotes(self):
        j, e, r = fixture()
        r["incheon_official_report.json"]["generatedAt"] = (NOW - timedelta(days=1)).isoformat()
        self.assertIsNone(self.invoke(j, e, r))
        j, e, r = fixture()
        r["source_reconciliation_report.json"]["incompleteSources"] = ["연천교육지원청"]
        self.assertIsNone(self.invoke(j, e, r))


if __name__ == "__main__":
    unittest.main()
