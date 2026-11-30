import copy
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import full_metro_trial as trial

NOW = datetime(2026, 11, 30, 3, 0, tzinfo=timezone.utc)
STAMP = NOW - timedelta(hours=1)
STATE = {"generatedAt": NOW.isoformat(), "action": "fast",
         "activeTargets": [], "activePrivateTargets": [],
         "requiredRegistryComplete": True, "circuit": None}


def fixture():
    run = {"id": trial.PROOF_RUN, "run_attempt": trial.PROOF_ATTEMPT, "head_sha": trial.PROOF_HEAD,
           "event": "pull_request", "path": ".github/workflows/p0-incheon-regression.yml",
           "status": "completed", "conclusion": "success", "updated_at": STAMP.isoformat()}
    pr = {"number": 358, "merged": True, "head": {"sha": trial.PROOF_HEAD},
          "merge_commit_sha": trial.PROOF_MERGE, "merged_at": (STAMP + timedelta(minutes=10)).isoformat()}
    jobs = {"jobs": [{"name": n, "status": "completed", "conclusion": "success"}
                     for n in ("verify-incheon", "reconcile-live-proof / live-proof")]}
    return run, pr, jobs


class TrialTests(unittest.TestCase):
    def test_approved_proof_requires_both_successful_jobs_and_merged_exact_head(self):
        run, pr, jobs = fixture()
        self.assertEqual(trial.approved_proof_time(run, pr, jobs, NOW), STAMP)
        for key, val in (("run_attempt", 1), ("conclusion", "failure"), ("head_sha", "different")):
            bad = dict(run, **{key: val})
            self.assertIsNone(trial.approved_proof_time(bad, pr, jobs, NOW))
        self.assertIsNone(trial.approved_proof_time(run, dict(pr, merged=False), jobs, NOW))
        jobs["jobs"][1]["conclusion"] = "failure"
        self.assertIsNone(trial.approved_proof_time(run, pr, jobs, NOW))

    def test_one_attempt_even_if_failed_cancelled_or_retried(self):
        histories = {n: [] for n in trial.FULL_WRITERS}
        self.assertTrue(trial.no_attempt_since_proof(histories, STAMP, NOW))
        for conclusion in ("failure", "cancelled", "success"):
            histories[trial.FULL_WRITERS[0]] = [{"event": "workflow_dispatch", "head_branch": "main",
                "status": "completed", "conclusion": conclusion, "updated_at": NOW.isoformat()}]
            self.assertFalse(trial.no_attempt_since_proof(histories, STAMP, NOW))
        self.assertFalse(trial.no_attempt_since_proof({}, STAMP, NOW))

    def test_current_supervisor_requires_explicit_empty_active_lists_and_current_action(self):
        self.assertTrue(trial.current_supervisor(STATE, "fast", NOW))
        for changed in ({"activeTargets": ["fast"]}, {"activePrivateTargets": None},
                        {"generatedAt": (NOW - timedelta(minutes=11)).isoformat()}, {"action": "unified"}):
            self.assertFalse(trial.current_supervisor(dict(STATE, **changed), "fast", NOW))

    def invoke(self, state=STATE, selected="fast", repo=trial.REPOSITORY, *,
               code=True, histories=None, active_pr=False):
        run, pr, jobs = fixture()
        def api(_repo, path):
            if path == f"actions/runs/{trial.PROOF_RUN}":
                return run
            if path == "pulls/358":
                return pr
            if "/attempts/" in path:
                return jobs
            return {"total_count": int(active_pr), "workflow_runs": ([{"event": "pull_request",
                "path": ".github/workflows/p0-incheon-regression.yml"}] if active_pr else [])}
        with patch.object(trial, "matching_collector_code", return_value=code), \
             patch.object(trial, "_api", side_effect=api), \
             patch.object(trial, "_runs", side_effect=lambda _repo, name: (histories or {}).get(name, [])):
            return trial.trial_available(state, selected, NOW, repo)

    def test_only_current_approved_fast_with_no_conflict_can_run(self):
        self.assertTrue(self.invoke())
        self.assertFalse(self.invoke(selected="recovery"))
        self.assertFalse(self.invoke(state=dict(STATE, circuit="fast")))
        self.assertFalse(self.invoke(state=dict(STATE, requiredRegistryComplete=False)))
        self.assertFalse(self.invoke(code=False))
        self.assertFalse(self.invoke(active_pr=True))
        self.assertFalse(self.invoke(histories={"unified-search.yml": [{"status": "queued"}]}))
        self.assertFalse(self.invoke(histories={"update-jobs.yml": [{"event": "workflow_dispatch",
            "head_branch": "main", "status": "completed", "updated_at": NOW.isoformat()}]}))

    def test_unavailable_api_does_not_authorize_trial(self):
        with patch.object(trial, "matching_collector_code", return_value=True), \
             patch.object(trial, "_api", side_effect=ValueError("unavailable")):
            self.assertFalse(trial.trial_available(STATE, "fast", NOW, trial.REPOSITORY))


if __name__ == "__main__":
    unittest.main()
