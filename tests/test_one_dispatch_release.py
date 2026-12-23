import sys
from pathlib import Path
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    from check_one_dispatch_release import REQUIRED, verify_ci, verify_owner
finally:
    sys.path.remove(str(SCRIPTS))


class ExactMainReleaseChecks(unittest.TestCase):
    sha = "a" * 40

    def setUp(self):
        self.run = dict(head_sha=self.sha, head_branch="main", event="push",
                        status="completed", conclusion="success",
                        head_repository={"full_name": "kunaldrafts25/OriginSpan-MCP"})
        self.jobs = [dict(name=name, status="completed", conclusion="success") for name in REQUIRED]

    def test_exact_completed_platform_matrix(self):
        verify_ci([self.run], self.jobs, self.sha)

    def test_missing_wrong_or_unfinished_ci(self):
        for patch in (dict(head_sha="b"*40), dict(head_branch="other"),
                      dict(event="pull_request"), dict(status="in_progress"),
                      dict(conclusion="failure"), dict(head_repository={"full_name": "fork/OriginSpan-MCP"})):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                verify_ci([{**self.run, **patch}], self.jobs, self.sha)
        with self.assertRaises(ValueError):
            verify_ci([], self.jobs, self.sha)
        with self.assertRaises(ValueError):
            verify_ci([self.run], self.jobs[:-1], self.sha)
        with self.assertRaises(ValueError):
            verify_ci([self.run], [{**self.jobs[0], "conclusion": "skipped"}, *self.jobs[1:]], self.sha)
        with self.assertRaises(ValueError):
            verify_ci([self.run], self.jobs + self.jobs[:1], self.sha)

    def test_newer_failed_run_cannot_be_hidden_by_old_success(self):
        with self.assertRaises(ValueError):
            verify_ci([{**self.run, "conclusion": "failure"}, self.run], self.jobs, self.sha)

    def test_owner_dispatch_and_rerun_are_both_required(self):
        verify_owner({"GITHUB_ACTOR": "kunaldrafts25", "GITHUB_TRIGGERING_ACTOR": "kunaldrafts25"})
        for actor, triggering in (("contributor", "kunaldrafts25"), ("kunaldrafts25", "other"), ("kunaldrafts25", "")):
            with self.assertRaises(ValueError):
                verify_owner({"GITHUB_ACTOR": actor, "GITHUB_TRIGGERING_ACTOR": triggering})
