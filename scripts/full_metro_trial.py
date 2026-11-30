#!/usr/bin/env python3
"""One controlled post-merge production trial, not a release of the ICE hold.

The approved Nov 30 read-only 90-day proof authorizes at most one production
Fast attempt on matching collector code. The ordinary supervisor still owns
circuit/backoff, and existing production guards still own publication.
A failed/aborted attempt consumes this evidence; obtain a new reviewed proof
instead of repeatedly probing official sites. No scheduling or writes here.
"""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

PROOF_RUN = 45936326796
PROOF_ATTEMPT = 2
PROOF_HEAD = "9976a8896401a0d36106f17a8998b52b4e576d55"
PROOF_MERGE = "bea695ee995eea16e07a6cf4a58aba37855ac349"
REPOSITORY = "teacherhub-kr/gg-edujob"
PROOF_MAX_AGE = timedelta(hours=24)
ACTIVE = {"queued", "in_progress", "waiting", "requested", "pending"}
FULL_WRITERS = ("update-jobs.yml", "recover-missing-jobs.yml", "official-completeness-audit.yml")
OTHER_WRITERS = ("seoul-gyeonggi-official.yml", "unified-search.yml", "update-lessoninfo-jobs.yml",
                 "lessoninfo-culture-cold-verify.yml", "update-jobteacher-jobs.yml",
                 "update-artmore-candidate.yml", "promote-artmore.yml",
                 "update-gonggonggangsa-jobs.yml", "update-cleaneye-jobs.yml",
                 "update-seekle-instructor-jobs.yml", "update-boramyc-instructor-jobs.yml",
                 "cultural-foundation-coverage.yml")
# Only the reviewed publication selector and this control-plane change may
# differ in scripts from the proven SHA. Changes to any collector or registry
# require a new proof; generated root-level datasets are not code.
NON_COLLECTOR_CHANGES = {
    "scripts/build_unified_search_multi.py", "scripts/full_metro_promotion.py",
    "scripts/seoul_gyeonggi_watchdog.py", "scripts/full_metro_trial.py",
}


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


def approved_proof_time(proof, pr, jobs, now):
    if not all(isinstance(x, dict) for x in (proof, pr, jobs)):
        return None
    stamp = timestamp(proof.get("updated_at"))
    merged_at = timestamp(pr.get("merged_at"))
    if (proof.get("id") != PROOF_RUN or proof.get("run_attempt") != PROOF_ATTEMPT
            or proof.get("head_sha") != PROOF_HEAD or proof.get("event") != "pull_request"
            or proof.get("path") != ".github/workflows/p0-incheon-regression.yml"
            or proof.get("status") != "completed" or proof.get("conclusion") != "success"
            or stamp is None or not timedelta(0) <= now - stamp <= PROOF_MAX_AGE
            or pr.get("number") != 358 or pr.get("merged") is not True
            or (pr.get("head") or {}).get("sha") != PROOF_HEAD
            or pr.get("merge_commit_sha") != PROOF_MERGE
            or merged_at is None or not stamp <= merged_at <= now):
        return None
    records = jobs.get("jobs")
    if not isinstance(records, list) or any(not isinstance(j, dict) for j in records):
        return None
    if {j.get("name") for j in records} != {"verify-incheon", "reconcile-live-proof / live-proof"}:
        return None
    if any(j.get("status") != "completed" or j.get("conclusion") != "success" for j in records):
        return None
    return stamp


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


def matching_collector_code():
    _run("git", "merge-base", "--is-ancestor", PROOF_MERGE, "HEAD")
    changed = set(_run("git", "diff", "--name-only", PROOF_HEAD, "HEAD", "--", "scripts",
                       "sources.json", "requirements.txt", "pyproject.toml",
                       ".github/workflows/update-jobs.yml", ".github/workflows/recover-missing-jobs.yml",
                       ".github/workflows/official-completeness-audit.yml",
                       ".github/workflows/p0-incheon-regression.yml",
                       ".github/workflows/reconciliation-population-preflight.yml").splitlines())
    return changed <= NON_COLLECTOR_CHANGES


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
        if not matching_collector_code():
            return False
        proof = _api(repo, f"actions/runs/{PROOF_RUN}")
        pr = _api(repo, "pulls/358")
        jobs = _api(repo, f"actions/runs/{PROOF_RUN}/attempts/{PROOF_ATTEMPT}/jobs?per_page=100")
        stamp = approved_proof_time(proof, pr, jobs, now)
        if stamp is None:
            return False
        histories = {name: _runs(repo, name) for name in FULL_WRITERS}
        if not no_attempt_since_proof(histories, stamp, now):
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
