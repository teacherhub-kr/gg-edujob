import sys
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from metro_trial_evidence import renewed_proof, REPAIR_BRANCH, PROOF_PATH, REQUIRED_STEPS

REPO = "teacherhub-kr/gg-edujob"
NOW = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
STAMP = NOW - timedelta(hours=1)
SHA = "a" * 40
MERGE = "b" * 40


def timestamp(raw):
    return datetime.fromisoformat(raw) if raw else None


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.prs = [{"number": 500}]
        self.pr = {"number": 500, "merged": True, "merge_commit_sha": MERGE,
                   "merged_at": (STAMP + timedelta(minutes=10)).isoformat(),
                   "head": {"sha": SHA, "ref": REPAIR_BRANCH, "repo": {"full_name": REPO}},
                   "base": {"ref": "main", "repo": {"full_name": REPO}}}
        self.run = {"id": 100, "run_attempt": 1, "head_sha": SHA,
                    "head_branch": REPAIR_BRANCH, "head_repository": {"full_name": REPO},
                    "event": "pull_request", "path": PROOF_PATH, "status": "completed",
                    "conclusion": "success", "updated_at": STAMP.isoformat()}
        self.runs = [self.run]
        self.jobs = [{"name": name, "status": "completed", "conclusion": "success",
                      "steps": [{"name": s, "conclusion": "success"} for s in sorted(steps)]}
                     for name, steps in REQUIRED_STEPS.items()]

    def api(self, repo, path):
        self.assertEqual(repo, REPO)
        if path.startswith("pulls?"):
            return self.prs
        if path == "pulls/500":
            return self.pr
        if path.startswith("actions/workflows/"):
            return {"workflow_runs": self.runs, "total_count": len(self.runs)}
        return {"jobs": self.jobs}

    def invoke(self):
        return renewed_proof(self.api, REPO, NOW, timestamp)

    def test_exact_merged_head_and_required_proof(self):
        self.assertEqual(self.invoke(), (STAMP, SHA, MERGE))

    def test_retired_stage_budget_branch_is_not_renewal(self):
        self.assertEqual(REPAIR_BRANCH, "fix/metro-proof-renewal-20261202")
        self.pr["head"]["ref"] = "fix/metro-fast-stage-budget-20261130"
        self.run["head_branch"] = self.pr["head"]["ref"]
        self.assertIsNone(self.invoke())

    def test_unmerged(self):
        self.pr["merged"] = False
        self.assertIsNone(self.invoke())

    def test_wrong_repo(self):
        self.pr["head"]["repo"]["full_name"] = "other/gg-edujob"
        self.assertIsNone(self.invoke())

    def test_old_proof(self):
        self.run["updated_at"] = (NOW - timedelta(hours=25)).isoformat()
        self.assertIsNone(self.invoke())

    def test_post_merge_rerun(self):
        self.run["updated_at"] = NOW.isoformat()
        self.assertIsNone(self.invoke())

    def test_newer_failed_run_blocks_old_success(self):
        self.runs.append(dict(self.run, id=101, conclusion="failure"))
        self.assertIsNone(self.invoke())

    def test_missing_required_step(self):
        self.jobs[0]["steps"].pop()
        self.assertIsNone(self.invoke())

    def test_wrong_head(self):
        self.run["head_sha"] = "c" * 40
        self.assertIsNone(self.invoke())

    def test_ambiguous_pr(self):
        self.prs.append({"number": 501})
        self.assertIsNone(self.invoke())


if __name__ == "__main__":
    unittest.main()
