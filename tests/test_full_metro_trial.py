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


class TrialTests(unittest.TestCase):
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
               code=True, histories=None, active_pr=False, active_lane=False):
        def api(_repo, path):
            if path.startswith("actions/workflows/independent-private-scheduler.yml/"):
                return {"workflow_runs": [{"status": "in_progress", "event": "schedule"}] if active_lane else []}
            return {"total_count": int(active_pr), "workflow_runs": ([{"event": "pull_request",
                "path": ".github/workflows/p0-incheon-regression.yml"}] if active_pr else [])}
        with patch.object(trial, "renewed_proof", return_value=(STAMP, "a" * 40, "b" * 40)), \
             patch.object(trial, "matching_collector_code", return_value=code), \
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
        self.assertFalse(self.invoke(active_lane=True))
        self.assertFalse(self.invoke(histories={"unified-search.yml": [{"status": "queued"}]}))
        self.assertFalse(self.invoke(histories={"update-jobs.yml": [{"event": "workflow_dispatch",
            "head_branch": "main", "status": "completed", "updated_at": NOW.isoformat()}]}))

    def test_missing_new_proof_never_reuses_consumed_historical_proof(self):
        with patch.object(trial, "renewed_proof", return_value=None), \
             patch.object(trial, "matching_collector_code") as compare:
            self.assertFalse(trial.trial_available(STATE, "fast", NOW, trial.REPOSITORY))
            compare.assert_not_called()

    def test_unavailable_api_does_not_authorize_trial(self):
        with patch.object(trial, "matching_collector_code", return_value=True), \
             patch.object(trial, "_api", side_effect=ValueError("unavailable")):
            self.assertFalse(trial.trial_available(STATE, "fast", NOW, trial.REPOSITORY))


if __name__ == "__main__":
    unittest.main()
