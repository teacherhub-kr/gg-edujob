#!/usr/bin/env python3
"""Promote a fresh, dataset-bound full-metro production proof over an isolated snapshot.

An isolated PR/read-only CI pass is never production evidence. A valid regional
snapshot stays the safe fallback until the canonical full production data and
all official proof artifacts independently agree. This module never writes files
or dispatches a collector.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import update_collector_status as status
import verify_required_regions as required
from source_registry import official_source_count

MAX_PUBLIC_AGE = timedelta(hours=6)
EXPECTED_SOURCES = 44
POLICY = "full-metro-production-proof-v1"


def _fresh(raw, now, completed=None):
    ts = status.parse_timestamp(raw)
    return (
        ts is not None
        and timedelta(0) <= now - ts <= MAX_PUBLIC_AGE
        and (completed is None or ts <= completed)
    )


def _read(name):
    return status.load_json(status.ROOT / name, {})


def verified_full_metro_proof(official, regional, *, now=None):
    """Return proof metadata only for newer, independently verified production."""
    if not isinstance(official, dict) or not isinstance(regional, dict):
        return None
    now = now or datetime.now(status.KST)
    try:
        regional_at = status.parse_timestamp(regional["regionalPublication"]["generatedAt"])
        if regional_at is None or regional_at > now:
            return None
        rows = official.get("jobs")
        if (official_source_count() != EXPECTED_SOURCES
                or official.get("officialSourceCount") != EXPECTED_SOURCES
                or not isinstance(rows, list) or len(rows) < 100
                or any(not isinstance(row, dict) for row in rows)
                or not {"경기", "서울", "인천"}.issubset({row.get("province") for row in rows})):
            return None

        entries = _read("collector_status.json")
        if not isinstance(entries, dict):
            return None
        candidates = []
        for workflow in ("fast", "recovery"):
            entry = entries.get(workflow)
            if not isinstance(entry, dict):
                continue
            completed = status.parse_timestamp(entry.get("lastSuccessAt"))
            updated = status.parse_timestamp(entry.get("updatedAt"))
            if (entry.get("state") == "success" and entry.get("stage") == "complete"
                    and completed is not None and completed == updated
                    and completed >= regional_at and _fresh(entry.get("lastSuccessAt"), now)
                    and entry.get("jobsCount") == len(rows)):
                candidates.append((completed, workflow, entry))
        if not candidates:
            return None
        completed, workflow, entry = max(candidates, key=lambda item: item[0])

        # Recompute on the actual checkout, not the saved 'healthy' flag.
        if status.jobs_payload() != official:
            return None
        current = status.coverage_evidence()
        saved = entry.get("coverageEvidence") or {}
        current_recon = current.get("sourceReconciliation") or {}
        saved_recon = saved.get("sourceReconciliation") or {}
        current_support = current.get("supportCoverage") or {}
        saved_support = saved.get("supportCoverage") or {}
        if any(proof.get("currentComplete") is not True
               for proof in (current, saved, current_recon, saved_recon, current_support, saved_support)):
            return None
        for proof in (current_recon, saved_recon):
            if (proof.get("expectedSources") != EXPECTED_SOURCES
                    or proof.get("reconciledSources") != EXPECTED_SOURCES
                    or proof.get("totalSources") != EXPECTED_SOURCES
                    or proof.get("missingAfter") != 0
                    or proof.get("missingOfficialIdsFromCurrentDataset") != 0
                    or proof.get("datasetBound") is not True
                    or proof.get("sameScanWindow") is not True
                    or proof.get("exactLinks") is not True
                    or proof.get("centralPaginationComplete") is not True
                    or not isinstance(proof.get("requiredOfficialIds"), int)
                    or proof["requiredOfficialIds"] <= 0
                    or proof.get("currentMatchedOfficialIds") != proof["requiredOfficialIds"]):
                return None
        for proof in (current_support, saved_support):
            if (proof.get("gyeonggiComplete") != 25 or proof.get("gyeonggiTotal") != 25
                    or proof.get("seoulComplete") != 11 or proof.get("seoulTotal") != 11
                    or proof.get("datasetBound") is not True
                    or proof.get("exactLinks") is not True):
                return None

        for key in ("generatedAt", "ledgerGeneratedAt", "centralGeneratedAt", "requiredOfficialIds"):
            if current_recon.get(key) != saved_recon.get(key):
                return None
        if current_support.get("generatedAt") != saved_support.get("generatedAt"):
            return None
        # The independent full scan must be at least as recent as the isolated snapshot.
        scan_at = status.parse_timestamp(current_recon.get("generatedAt"))
        if scan_at is None or scan_at < regional_at:
            return None

        reconciliation = _read("source_reconciliation_report.json")
        summary = reconciliation.get("summary") or {}
        central = _read("incheon_official_report.json")
        offices = _read("incheon_support_report.json")
        if (summary.get("lookbackDays") != 90
                or summary.get("populationPolicy") != "stable-id-44-v4-metro-support-90d"
                or summary.get("officialIdCount") != current_recon["requiredOfficialIds"]
                or summary.get("reconciledSources") != EXPECTED_SOURCES
                or summary.get("totalSources") != EXPECTED_SOURCES
                or summary.get("missingAfter") != 0
                or reconciliation.get("incompleteSources") != []
                or reconciliation.get("generatedAt") != current_recon.get("generatedAt")
                or central.get("lookbackDays") != 90
                or central.get("merged") is not True
                or central.get("coverageComplete") is not True
                or central.get("paginationRepeated") is not False
                or central.get("accessError")
                or central.get("requiredBoardCount") != 2
                or offices.get("lookbackDays") != 90
                or offices.get("merged") is not True
                or offices.get("officeCount") != 5
                or offices.get("completeOffices") != 5):
            return None
        artifacts = entry.get("artifactGeneratedAt") or {}
        times = {
            "sourceReconciliationReport": current_recon.get("generatedAt"),
            "sourceIdLedger": current_recon.get("ledgerGeneratedAt"),
            "centralPaginationReport": current_recon.get("centralGeneratedAt"),
            "coverageReport": current_support.get("generatedAt"),
            "incheonOfficialReport": central.get("generatedAt"),
        }
        if any(artifacts.get(key) != raw or not _fresh(raw, now, completed)
               for key, raw in times.items()):
            return None
        if not _fresh(offices.get("generatedAt"), now, completed):
            return None
        # Existing production region/board/support-office and native-link guard.
        required.main()
        return {
            "policy": POLICY,
            "state": "verified",
            "generatedAt": completed.isoformat(timespec="seconds"),
            "workflow": workflow,
            "lookbackDays": 90,
            "reconciledSources": EXPECTED_SOURCES,
            "missingOfficialIds": 0,
            "requiredOfficialIds": current_recon["requiredOfficialIds"],
            "reconciliationGeneratedAt": current_recon["generatedAt"],
            "incheonRequiredBoards": 2,
            "incheonSupportOffices": 5,
        }
    except (KeyError, TypeError, ValueError, OSError, AttributeError, SystemExit):
        # An unproven full snapshot must never displace verified regional data.
        return None
