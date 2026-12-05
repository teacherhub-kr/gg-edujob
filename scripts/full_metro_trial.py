#!/usr/bin/env python3
"""One controlled post-merge production trial, not a release of the ICE hold.

The explicitly reviewed renewal branch must supply a fresh merged-head
read-only 90-day proof before at most one new production Fast attempt. The ordinary supervisor still owns
circuit/backoff, and existing production guards still own publication.
A failed/aborted attempt consumes this evidence; obtain a new reviewed proof
instead of repeatedly probing official sites. No scheduling or writes here.
"""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

from metro_trial_evidence import renewed_proof

REPOSITORY = "teacherhub-kr/gg-edujob"
ACTIVE = {"queued", "in_progress", "waiting", "requested", "pending"}
FULL_WRITERS = ("update-jobs.yml", "recover-missing-jobs.yml", "official-completeness-audit.yml")
OTHER_WRITERS = ("seoul-gyeonggi-official.yml", "unified-search.yml", "update-lessoninfo-jobs.yml",
                 "lessoninfo-culture-cold-verify.yml", "update-jobteacher-jobs.yml",
                 "update-artmore-candidate.yml", "promote-artmore.yml",
                 "update-gonggonggangsa-jobs.yml", "update-cleaneye-jobs.yml",
                 "update-seekle-instructor-jobs.yml", "update-boramyc-instructor-jobs.yml",
                 "cultural-foundation-coverage.yml")


def timestamp(raw):
    try:
        value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return value if value.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def current_supervisor(state, selected, now):
    if not isinstance(state, dict):
        return False
    stamp = timestamp(state.get("generatedAt"))
    return bool(stamp is not None and timedelta(0) <= now - stamp <= timedelta(minutes=10)
                and state.get("action") == selected
                and state.get("activeTargets") == []
                and state.get("activePrivateTargets") == [])


def no_attempt_since_proof(histories, stamp, now):
    if not isinstance(histories, dict) or set(histories) != set(FULL_WRITERS):
        return False
    for records in histories.values():
        if not isinstance(records, list):
            return False
        for run in records:
            if not isinstance(run, dict):
                return False
            if run.get("head_branch") != "main" or run.get("event") != "workflow_dispatch":
                continue
            ended = timestamp(run.get("updated_at"))
            if (run.get("status") in ACTIVE or run.get("status") != "completed"
                    or ended is None or ended > now or ended >= stamp):
                return False
    return True


def _run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=45).stdout


def _api(repo, suffix):
    return json.loads(_run("gh", "api", f"/repos/{repo}/{suffix}"))


def _runs(repo, filename):
    response = _api(repo, f"actions/workflows/{filename}/runs?branch=main&event=workflow_dispatch&per_page=50")
    runs = response.get("workflow_runs")
    if not isinstance(runs, list):
        raise ValueError("workflow history unavailable")
    return runs


def matching_collector_code(proof_head, proof_merge):
    _run("git", "merge-base", "--is-ancestor", proof_merge, "HEAD")
    # Require the exact tested code and control-plane definitions; only
    # generated data may change after merge.
    changed = _run("git", "diff", "--name-only", proof_head, "HEAD", "--", "scripts", "tests",
                   "sources.json", "requirements.txt", "pyproject.toml",
                   ".github/workflows/update-jobs.yml", ".github/workflows/recover-missing-jobs.yml",
                   ".github/workflows/official-completeness-audit.yml",
                   ".github/workflows/p0-incheon-regression.yml",
                   ".github/workflows/reconciliation-population-preflight.yml",
                   ".github/workflows/production-operations-watchdog.yml",
                   ".github/workflows/seoul-gyeonggi-official.yml",
                   ".github/workflows/independent-private-scheduler.yml",
                   ".github/workflows/unified-search.yml").strip()
    return not changed


def unconsumed_reviewed_proof(repo, now):
    """Read-only bounded reservation: no TTL extension or dispatch authority."""
    if repo != REPOSITORY:
        return False
    evidence = renewed_proof(_api, repo, now, timestamp)
    if evidence is None:
        return False
    stamp, proof_head, proof_merge = evidence
    if not matching_collector_code(proof_head, proof_merge):
        return False
    histories = {name: _runs(repo, name) for name in FULL_WRITERS}
    return no_attempt_since_proof(histories, stamp, now)


def trial_available(state, selected, now, repo=None):
    """Fail closed on any unavailable proof, writer history, or code comparison."""
    if (selected != "fast" or not current_supervisor(state, selected, now)
            or state.get("requiredRegistryComplete") is not True
            or state.get("circuit") is not None):
        return False
    repo = repo or os.environ.get("GITHUB_REPOSITORY")
    if repo != REPOSITORY:
        return False
    try:
        if not unconsumed_reviewed_proof(repo, now):
            return False
        # The private drain may be between child dispatches. Wait for its
        # scheduler itself (schedule OR dispatch) to finish, not just children.
        lane = _api(repo, "actions/workflows/independent-private-scheduler.yml/runs?branch=main&per_page=100")
        lane_runs = lane.get("workflow_runs")
        if not isinstance(lane_runs, list):
            return False
        if any(r.get("status") in ACTIVE for r in lane_runs):
            return False
        # Fresh per-target reads protect the shared publication slot.
        for name in OTHER_WRITERS:
            if any(r.get("status") in ACTIVE for r in _runs(repo, name)):
                return False
        # A live PR proof reads the same upstream boards. Do not overlap it.
        for active_state in ACTIVE:
            response = _api(repo, f"actions/runs?status={active_state}&per_page=100")
            records = response.get("workflow_runs")
            if not isinstance(records, list) or int(response.get("total_count", 0)) > 100:
                return False
            if any(r.get("event") == "pull_request" and (
                    r.get("path") in {".github/workflows/p0-incheon-regression.yml",
                                      ".github/workflows/reconciliation-population-preflight.yml",
                                      ".github/workflows/seoul-gyeonggi-official.yml",
                                      ".github/workflows/ice-page-size-probe.yml"})
                   for r in records):
                return False
        return True
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        return False
