import unittest
from pathlib import Path

import yaml
from copy import deepcopy
from unittest.mock import patch

from check_approval import (
    APP_BOT, check_approval, independent_approval, read_requester,
    is_initial_registration,
)


HEAD_SHA = "a" * 40
OLD_SHA = "b" * 40
REQUESTER_ID = 100
REVIEWER_ID = 200


def review(
    user_id=REVIEWER_ID,
    state="APPROVED",
    commit_id=HEAD_SHA,
    review_id=1,
):
    return {
        "id": review_id,
        "state": state,
        "commit_id": commit_id,
        "user": {
            "id": user_id,
            "login": f"user-{user_id}",
            "type": "User",
        },
    }


def write_permission(login):
    return "write"


class TestIndependentApproval(unittest.TestCase):

    def test_no_approval_rejected(self):
        self.assertFalse(
            independent_approval(
                [], REQUESTER_ID, HEAD_SHA, write_permission
            )
        )

    def test_requester_approval_rejected(self):
        self.assertFalse(
            independent_approval(
                [review(user_id=REQUESTER_ID)],
                REQUESTER_ID,
                HEAD_SHA,
                write_permission,
            )
        )

    def test_independent_approval_accepted(self):
        self.assertTrue(
            independent_approval(
                [review()],
                REQUESTER_ID,
                HEAD_SHA,
                write_permission,
            )
        )

    def test_old_commit_approval_rejected(self):
        self.assertFalse(
            independent_approval(
                [review(commit_id=OLD_SHA)],
                REQUESTER_ID,
                HEAD_SHA,
                write_permission,
            )
        )

    def test_dismissed_approval_rejected(self):
        self.assertFalse(
            independent_approval(
                [
                    review(),
                    review(state="DISMISSED", review_id=2),
                ],
                REQUESTER_ID,
                HEAD_SHA,
                write_permission,
            )
        )

    def test_read_only_reviewer_rejected(self):
        self.assertFalse(
            independent_approval(
                [review()],
                REQUESTER_ID,
                HEAD_SHA,
                lambda login: "read",
            )
        )

    def test_verified_requester_identity(self):
        commit = {
            "message": "Promotion-Requester-ID: 100",
            "author": {
                "user": {"login": "teambravo-gitops[bot]"}
            },
            "signature": {
                "isValid": True,
                "wasSignedByGitHub": True,
            },
        }

        self.assertEqual(read_requester(commit), REQUESTER_ID)

    def test_unverified_requester_identity_rejected(self):
        commit = {
            "message": "Promotion-Requester-ID: 100",
            "author": {
                "user": {"login": "teambravo-gitops[bot]"}
            },
            "signature": {
                "isValid": False,
                "wasSignedByGitHub": False,
            },
        }

        with self.assertRaises(ValueError):
            read_requester(commit)


class TestRegistration(unittest.TestCase):
    def setUp(self):
        self.repo = "golden-path-teambravo/golden-path-gitops"
        self.pr = {
            "commits": 1,
            "user": {"login": APP_BOT, "id": 999},
            "head": {"sha": HEAD_SHA,
                     "ref": "feat/initial-values-growth-eid-python-demo",
                     "repo": {"full_name": self.repo}},
        }
        self.files = [
            {"filename": f"services/growth/eid-python-demo/values-{env}.yaml",
             "status": "added"} for env in ("dev", "prod")
        ]
        self.reviews = [review()]

    def fake_api(self, path, paginated=False):
        if path.endswith("/files"):
            return self.files
        if path.endswith("/reviews"):
            return self.reviews
        if path.endswith("/permission"):
            return {"permission": "write"}
        return deepcopy(self.pr)

    def run_check(self):
        with patch("check_approval.api", side_effect=self.fake_api), patch(
            "check_approval.get_commit"
        ) as commit:
            check_approval(self.repo, 28, HEAD_SHA)
            commit.assert_not_called()

    def test_registration_requires_current_human_approval(self):
        self.run_check()
        for reviews in ([], [review(commit_id=OLD_SHA)],
                        [review(state="DISMISSED")]):
            with self.subTest(reviews=reviews):
                self.reviews = reviews
                with self.assertRaisesRegex(ValueError, "reviewer must approve"):
                    self.run_check()

    def test_bot_review_does_not_count(self):
        self.reviews[0]["user"]["type"] = "Bot"
        with self.assertRaisesRegex(ValueError, "reviewer must approve"):
            self.run_check()

    def test_read_only_reviewer_rejected(self):
        with patch("check_approval.api", side_effect=lambda path, paginated=False:
                   {"permission": "read"} if path.endswith("/permission")
                   else self.fake_api(path, paginated)):
            with self.assertRaisesRegex(ValueError, "reviewer must approve"):
                check_approval(self.repo, 28, HEAD_SHA)

    def test_registration_shape_is_narrow(self):
        cases = []
        for status in ("modified", "renamed", "removed"):
            files = deepcopy(self.files)
            files[1]["status"] = status
            cases.append((deepcopy(self.pr), files))
        files = deepcopy(self.files)
        files[0]["filename"] = "services/links/other/values-dev.yaml"
        cases.append((deepcopy(self.pr), files))
        cases.append((deepcopy(self.pr), self.files + [
            {"filename": "README.md", "status": "modified"}]))
        for branch in ("ci/promote/growth/eid-python-demo", "feat/arbitrary"):
            pr = deepcopy(self.pr)
            pr["head"]["ref"] = branch
            cases.append((pr, deepcopy(self.files)))
        pr = deepcopy(self.pr)
        pr["commits"] = 2
        cases.append((pr, deepcopy(self.files)))
        for pr, files in cases:
            with self.subTest(pr=pr, files=files):
                self.assertFalse(is_initial_registration(pr, files))

    def test_wrong_app_or_fork_rejected(self):
        self.pr["user"]["login"] = "other[bot]"
        with self.assertRaisesRegex(ValueError, "approved GitHub App"):
            self.run_check()
        self.pr["user"]["login"] = APP_BOT
        self.pr["head"]["repo"]["full_name"] = "other/fork"
        with self.assertRaisesRegex(ValueError, "must belong"):
            self.run_check()

    def test_existing_prod_cannot_use_registration(self):
        self.files[1]["status"] = "modified"
        with self.assertRaisesRegex(ValueError, "one prod values file"):
            self.run_check()

    def test_promotion_still_checks_signed_requester(self):
        self.files = [self.files[1]]
        self.files[0]["status"] = "modified"
        self.pr["head"]["ref"] = "ci/promote/example"
        commit = {
            "oid": HEAD_SHA,
            "message": "Promotion-Requester-ID: 100",
            "author": {"user": {"login": APP_BOT}},
            "signature": {"isValid": True, "wasSignedByGitHub": True},
        }
        with patch("check_approval.api", side_effect=self.fake_api), patch(
            "check_approval.get_commit", return_value=commit
        ):
            check_approval(self.repo, 28, HEAD_SHA)
            self.reviews = [review(user_id=REQUESTER_ID)]
            with self.assertRaisesRegex(ValueError, "reviewer must approve"):
                check_approval(self.repo, 28, HEAD_SHA)
            commit["signature"]["isValid"] = False
            with self.assertRaisesRegex(ValueError, "verified GitHub App signature"):
                check_approval(self.repo, 28, HEAD_SHA)

    def test_head_change_during_check_rejected(self):
        calls = 0
        def api(path, paginated=False):
            nonlocal calls
            result = self.fake_api(path, paginated)
            if path.endswith("/28"):
                calls += 1
                if calls == 2:
                    result["head"]["sha"] = OLD_SHA
            return result
        with patch("check_approval.api", side_effect=api):
            with self.assertRaisesRegex(ValueError, "changed during"):
                check_approval(self.repo, 28, HEAD_SHA)


class TestApprovalWorkflowConcurrency(unittest.TestCase):
    def test_review_event_cannot_cancel_required_pull_request_check(self):
        path = Path(__file__).resolve().parents[2] / ".github/workflows/promotion-approval.yml"
        workflow = yaml.safe_load(path.read_text())
        self.assertNotIn("concurrency", workflow)
        self.assertNotIn("concurrency", workflow["jobs"]["approval"])
        self.assertEqual(workflow["jobs"]["approval"]["name"], "Independent promotion approval")
        self.assertEqual(workflow["permissions"], {"contents": "read", "pull-requests": "read"})


if __name__ == "__main__":
    unittest.main()