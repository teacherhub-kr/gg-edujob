"""Read-only evidence selection for one explicitly reviewed renewal branch.

Rotation requires a new reviewed PR and a fresh exact-head live proof before
merge. Retired branches and post-merge reruns cannot renew the evidence.
"""
import re
from datetime import timedelta
from urllib.parse import urlencode

REPAIR_BRANCH = "fix/metro-proof-renewal-20261202"
# PR #409 proof expired 2026-12-02 16:55:24 KST; never fall back to it.
PROOF_PATH = ".github/workflows/p0-incheon-regression.yml"
REQUIRED_STEPS = {
    "verify-incheon": {
        "Verify registry coverage and strong identities",
        "Prove full 90-day Incheon central and Neulbom boards on live official site",
        "Prove full 90-day coverage for five Incheon support offices on live official sites",
    },
    "reconcile-live-proof / live-proof": {
        "Reconcile current official source IDs without publishing",
        "Re-prove the same live population and require agreement",
        "Assert structural IDs are never hidden by recruitment filtering",
    },
}


def renewed_proof(api, repo, now, timestamp):
    """Return (completed_at, tested_head, merge_sha) or None; no writes or retries."""
    query = urlencode({"state": "closed", "head": f"{repo.split('/')[0]}:{REPAIR_BRANCH}",
                       "base": "main", "per_page": 100})
    prs = api(repo, f"pulls?{query}")
    if not isinstance(prs, list) or len(prs) != 1:
        return None
    number = prs[0].get("number")
    if type(number) is not int:
        return None
    pr = api(repo, f"pulls/{number}")
    head, base = pr.get("head") or {}, pr.get("base") or {}
    sha, merge = head.get("sha"), pr.get("merge_commit_sha")
    merged_at = timestamp(pr.get("merged_at"))
    if (pr.get("number") != number or pr.get("merged") is not True
            or head.get("ref") != REPAIR_BRANCH or base.get("ref") != "main"
            or (head.get("repo") or {}).get("full_name") != repo
            or (base.get("repo") or {}).get("full_name") != repo
            or not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha)
            or not isinstance(merge, str) or not re.fullmatch(r"[0-9a-f]{40}", merge)
            or merged_at is None or merged_at > now):
        return None
    query = urlencode({"head_sha": sha, "event": "pull_request", "per_page": 100})
    response = api(repo, f"actions/workflows/p0-incheon-regression.yml/runs?{query}")
    runs = response.get("workflow_runs")
    if (not isinstance(runs, list) or not runs or len(runs) >= 100
            or response.get("total_count") != len(runs)):
        return None
    if any(type(r.get("id")) is not int for r in runs):
        return None
    run = max(runs, key=lambda r: r["id"])
    stamp = timestamp(run.get("updated_at"))
    attempt = run.get("run_attempt")
    if (run.get("head_sha") != sha or run.get("head_branch") != REPAIR_BRANCH
            or (run.get("head_repository") or {}).get("full_name") != repo
            or run.get("event") != "pull_request" or run.get("path") != PROOF_PATH
            or run.get("status") != "completed" or run.get("conclusion") != "success"
            or type(attempt) is not int or attempt < 1 or stamp is None
            or not timedelta(0) <= now - stamp <= timedelta(hours=24)
            or stamp > merged_at):
        return None
    response = api(repo, f"actions/runs/{run['id']}/attempts/{attempt}/jobs?per_page=100")
    jobs = response.get("jobs")
    if (not isinstance(jobs, list) or len(jobs) != 2
            or {j.get("name") for j in jobs} != set(REQUIRED_STEPS)):
        return None
    for job in jobs:
        if job.get("status") != "completed" or job.get("conclusion") != "success":
            return None
        steps = job.get("steps") or []
        passed = {s.get("name") for s in steps if s.get("conclusion") == "success"}
        if not REQUIRED_STEPS[job["name"]] <= passed:
            return None
    return stamp, sha, merge
