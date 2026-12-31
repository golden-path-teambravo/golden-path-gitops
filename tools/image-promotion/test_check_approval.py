import shutil
import tempfile
import unittest
from pathlib import Path

import yaml
from copy import deepcopy
from unittest.mock import patch

from check_approval import (
    APP_BOT, check_approval, independent_approval, read_requester,
    is_initial_registration, is_prod_file, is_chart_file,
    check_rendered_images, is_governance_file,
)

HEAD_SHA = "a" * 40
OLD_SHA = "b" * 40
REQUESTER_ID = 100
REVIEWER_ID = 200

PROD_IMAGE = "example@sha256:" + "1" * 64
OTHER_IMAGE = "evil.example/app@sha256:" + "2" * 64
ROOT = Path(__file__).resolve().parents[2]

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
        self.commits = [{"sha": HEAD_SHA, "author": {"id": 999}, "committer": {"id": 999}}]

    def fake_api(self, path, paginated=False):
        if path.endswith("/files"):
            return self.files
        if path.endswith("/reviews"):
            return self.reviews
        if path.endswith("/commits"):
            return self.commits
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

class TestHumanProdChange(unittest.TestCase):
    """A person's PR to prod: never a new image, always an independent approval (TEAMBRAVO-119)."""

    AUTHOR_ID = 300
    PATH = "services/growth/orders/values-prod.yaml"
    BASE_SHA = "c" * 40
    OLD_DIGEST = "sha256:" + "1" * 64
    NEW_DIGEST = "sha256:" + "2" * 64

    def setUp(self):
        self.repo = "golden-path-teambravo/golden-path-gitops"
        self.pr = {
            "commits": 1,
            "user": {"login": "someone", "id": self.AUTHOR_ID, "type": "User"},
            "base": {"sha": self.BASE_SHA, "ref": "main"},
            "head": {"sha": HEAD_SHA, "ref": "chore/scale-orders",
                     "repo": {"full_name": self.repo}},
        }
        self.files = [{"filename": self.PATH, "status": "modified"}]
        self.reviews = [review()]
        self.digests = {self.BASE_SHA: self.OLD_DIGEST, HEAD_SHA: self.OLD_DIGEST}
        # Rendered prod images at the base and the PR head (render_prod_images.py).
        self.base_images = {"growth/orders": [PROD_IMAGE]}
        self.head_images = {"growth/orders": [PROD_IMAGE]}
        self.rendered_base = self.BASE_SHA
        self.commits = [{"sha": HEAD_SHA, "author": {"id": self.AUTHOR_ID},
                         "committer": {"id": self.AUTHOR_ID}}]
        self.comparison = {"status": "ahead", "behind_by": 0, "ahead_by": 1,
                           "merge_base_commit": {"sha": self.BASE_SHA}}

    def values(self, ref):
        text = f"replicaCount: 2\nimage:\n repository: example\n digest: \"{self.digests[ref]}\"\n"
        import base64
        return {"content": base64.b64encode(text.encode()).decode()}

    def fake_api(self, path, paginated=False):
        if path.endswith("/files"):
            return self.files
        if path.endswith("/reviews"):
            return self.reviews
        if path.endswith("/permission"):
            return {"permission": "write"}
        if "/contents/" in path:
            return self.values(path.rsplit("?ref=", 1)[1])
        if path.endswith("/commits"):
            return self.commits
        if "/compare/" in path:
            self.compared = path
            return self.comparison
        return deepcopy(self.pr)

    def run_check(self):
        with patch("check_approval.api", side_effect=self.fake_api), patch(
            "check_approval.get_commit"
        ) as commit:
            check_approval(self.repo, 50, HEAD_SHA,
                           self.base_images, self.head_images, self.rendered_base)
            commit.assert_not_called()

    def test_prod_setting_change_needs_an_independent_approval(self):
        self.run_check()
        for reviews in ([], [review(user_id=self.AUTHOR_ID)], [review(commit_id=OLD_SHA)]):
            with self.subTest(reviews=reviews):
                self.reviews = reviews
                with self.assertRaisesRegex(ValueError, "reviewer must approve"):
                    self.run_check()

    def test_prod_image_change_is_refused_even_when_approved(self):
        self.digests[HEAD_SHA] = self.NEW_DIGEST
        with self.assertRaisesRegex(ValueError, "only through the promotion workflow"):
            self.run_check()

    def test_new_or_renamed_prod_file_is_refused(self):
        for status in ("added", "renamed"):
            with self.subTest(status=status):
                self.files[0]["status"] = status
                with self.assertRaisesRegex(ValueError, "only from the platform's registration"):
                    self.run_check()

    def test_removing_a_prod_file_needs_an_independent_approval(self):
        self.files[0]["status"] = "removed"
        self.head_images = {}
        self.run_check()
        self.reviews = [review(user_id=self.AUTHOR_ID)]
        with self.assertRaisesRegex(ValueError, "reviewer must approve"):
            self.run_check()

    def test_promotion_branch_or_fork_is_refused(self):
        self.pr["head"]["ref"] = "ci/promote/growth/orders/1-1"
        with self.assertRaisesRegex(ValueError, "Only the promotion workflow"):
            self.run_check()
        self.pr["head"]["ref"] = "chore/scale-orders"
        self.pr["head"]["repo"]["full_name"] = "someone/fork"
        with self.assertRaisesRegex(ValueError, "branch in the GitOps repository"):
            self.run_check()

    def test_pr_that_does_not_touch_prod_passes_without_approval(self):
        self.files = [{"filename": "services/growth/orders/values-dev.yaml", "status": "modified"}]
        self.reviews = []
        self.run_check()

    def test_shared_chart_change_needs_an_independent_approval(self):
        # The chart renders every prod service, which now syncs automatically.
        self.files = [{"filename": "charts/service/templates/deployment.yaml", "status": "modified"}]
        self.run_check()
        for reviews in ([], [review(user_id=self.AUTHOR_ID)]):
            with self.subTest(reviews=reviews):
                self.reviews = reviews
                with self.assertRaisesRegex(ValueError, "reviewer must approve"):
                    self.run_check()

    def test_another_bot_is_still_refused(self):
        self.pr["user"] = {"login": "other[bot]", "id": 5, "type": "Bot"}
        with self.assertRaisesRegex(ValueError, "approved GitHub App"):
            self.run_check()

    # --- Review finding P1: an image change through the chart ---------------

    def test_chart_only_image_change_is_refused_even_when_approved(self):
        # The chart hard-codes another image; no values file changes.
        self.files = [{"filename": "charts/service/templates/deployment.yaml", "status": "modified"}]
        self.head_images = {"growth/orders": [OTHER_IMAGE]}
        with self.assertRaisesRegex(ValueError, "rendered prod images change"):
            self.run_check()

    def test_extra_rendered_image_is_refused(self):
        # A chart edit that adds a sidecar image is also an image change.
        self.files = [{"filename": "charts/service/templates/deployment.yaml", "status": "modified"}]
        self.head_images = {"growth/orders": sorted([PROD_IMAGE, OTHER_IMAGE])}
        with self.assertRaisesRegex(ValueError, "rendered prod images change"):
            self.run_check()

    def test_missing_rendered_images_fail_closed(self):
        self.base_images = None
        self.head_images = None
        with self.assertRaisesRegex(ValueError, "Rendered prod images are required"):
            self.run_check()

    # --- Review finding P2: renames out of a protected path -----------------

    def test_prod_values_renamed_out_of_services_is_refused(self):
        self.files = [{"filename": "docs/orders-values.yaml", "status": "renamed",
                       "previous_filename": self.PATH}]
        self.head_images = {}
        with self.assertRaisesRegex(ValueError, "only from the platform's registration"):
            self.run_check()

    def test_chart_file_renamed_out_of_charts_needs_an_independent_approval(self):
        self.files = [{"filename": "docs/deployment.yaml", "status": "renamed",
                       "previous_filename": "charts/service/templates/deployment.yaml"}]
        self.reviews = []
        with self.assertRaisesRegex(ValueError, "reviewer must approve"):
            self.run_check()

    # --- Governance gaps: the gate's own files, co-authors, stale branches ---

    def test_governance_files_need_an_independent_approval(self):
        # The workflow, this tooling, the Argo CD config and the code owners
        # decide how prod is deployed and checked.
        for path in (".github/workflows/promotion-approval.yml", ".github/CODEOWNERS",
                     "tools/image-promotion/check_approval.py",
                     "tools/image-promotion/render_prod_images.py",
                     "argocd/applicationsets/prod-services.yaml", "argocd/projects/prod.yaml"):
            with self.subTest(path=path):
                self.files = [{"filename": path, "status": "modified"}]
                self.reviews = [review()]
                self.run_check()
                for reviews in ([], [review(user_id=self.AUTHOR_ID)],
                                [review(commit_id=OLD_SHA)], [review(state="DISMISSED")]):
                    self.reviews = reviews
                    with self.assertRaisesRegex(ValueError, "reviewer must approve"):
                        self.run_check()

    def test_governance_file_renamed_away_needs_an_independent_approval(self):
        self.files = [{"filename": "docs/old-approval.yml", "status": "renamed",
                       "previous_filename": ".github/workflows/promotion-approval.yml"}]
        self.reviews = []
        with self.assertRaisesRegex(ValueError, "reviewer must approve"):
            self.run_check()

    def test_governance_change_cannot_change_a_prod_image(self):
        self.files = [{"filename": "argocd/applicationsets/prod-services.yaml",
                       "status": "modified"}]
        self.head_images = {"growth/orders": [OTHER_IMAGE]}
        with self.assertRaisesRegex(ValueError, "rendered prod images change"):
            self.run_check()

    def test_co_author_cannot_approve_their_own_commit(self):
        # Reviewer 200 pushed the latest commit to someone else's PR.
        self.pr["commits"] = 2
        self.commits = [
            {"sha": OLD_SHA, "author": {"id": self.AUTHOR_ID}, "committer": {"id": self.AUTHOR_ID}},
            {"sha": HEAD_SHA, "author": {"id": REVIEWER_ID}, "committer": {"id": REVIEWER_ID}},
        ]
        with self.assertRaisesRegex(ValueError, "reviewer must approve"):
            self.run_check()
        # A third person's approval still counts.
        self.reviews = [review(user_id=400)]
        self.run_check()

    def test_committer_of_a_rebase_cannot_approve(self):
        self.commits[0]["committer"] = {"id": REVIEWER_ID}
        with self.assertRaisesRegex(ValueError, "reviewer must approve"):
            self.run_check()

    def test_later_changes_requested_cancels_an_approval(self):
        self.reviews = [review(review_id=1), review(state="CHANGES_REQUESTED", review_id=2)]
        with self.assertRaisesRegex(ValueError, "reviewer must approve"):
            self.run_check()
        # A comment after an approval does not cancel it.
        self.reviews = [review(review_id=1), review(state="COMMENTED", review_id=2)]
        self.run_check()

    def test_commit_not_linked_to_an_account_excludes_no_one_else(self):
        # Some people's commits are not linked to an account (as on #41); that
        # must not block their PRs. The PR author still cannot approve, and the
        # ruleset's last-push approval covers whoever pushed.
        for role in ("author", "committer"):
            with self.subTest(role=role):
                self.commits = [{"sha": HEAD_SHA, "author": {"id": self.AUTHOR_ID},
                                 "committer": {"id": self.AUTHOR_ID}}]
                self.commits[0][role] = None
                self.reviews = [review()]
                self.run_check()
                self.reviews = [review(user_id=self.AUTHOR_ID)]
                with self.assertRaisesRegex(ValueError, "reviewer must approve"):
                    self.run_check()

    def test_incomplete_commit_list_fails_closed(self):
        self.pr["commits"] = 2
        with self.assertRaisesRegex(ValueError, "Could not read every commit"):
            self.run_check()

    def test_branch_behind_main_is_refused(self):
        # main moved after the branch was cut: what merges is not what was rendered.
        for status in ("diverged", "behind"):
            with self.subTest(status=status):
                self.comparison = {"status": status, "behind_by": 1, "ahead_by": 1,
                                   "merge_base_commit": {"sha": OLD_SHA}}
                with self.assertRaisesRegex(ValueError, "branch is behind main"):
                    self.run_check()
        self.assertIn("/compare/main..." + HEAD_SHA, self.compared)

    def test_partial_or_inconsistent_comparison_fails_closed(self):
        for comparison in ({"status": "ahead"},
                           {"status": "ahead", "behind_by": 2},
                           {"status": "diverged", "behind_by": 0},
                           {"behind_by": 0}):
            with self.subTest(comparison=comparison):
                self.comparison = {**comparison, "merge_base_commit": {"sha": self.BASE_SHA}}
                with self.assertRaisesRegex(ValueError, "branch is behind main"):
                    self.run_check()

    def test_images_rendered_at_an_older_main_are_refused(self):
        self.comparison["merge_base_commit"] = {"sha": "e" * 40}
        with self.assertRaisesRegex(ValueError, "not at the latest main commit"):
            self.run_check()

    def test_missing_rendered_base_fails_closed(self):
        self.rendered_base = None
        with self.assertRaisesRegex(ValueError, "--base-sha"):
            self.run_check()

    def test_mixed_dev_and_prod_change_is_still_checked(self):
        self.files = [{"filename": "services/growth/orders/values-dev.yaml", "status": "modified"},
                      {"filename": self.PATH, "status": "modified"}]
        self.digests[HEAD_SHA] = self.NEW_DIGEST
        with self.assertRaisesRegex(ValueError, "only through the promotion workflow"):
            self.run_check()
        self.digests[HEAD_SHA] = self.OLD_DIGEST
        self.reviews = []
        with self.assertRaisesRegex(ValueError, "reviewer must approve"):
            self.run_check()

    def test_api_failure_fails_closed(self):
        import subprocess
        def failing(path, paginated=False):
            if "/compare/" in path:
                raise subprocess.CalledProcessError(1, ["gh", "api", path])
            return self.fake_api(path, paginated)
        with patch("check_approval.api", side_effect=failing):
            with self.assertRaises(subprocess.CalledProcessError):
                check_approval(self.repo, 50, HEAD_SHA, self.base_images,
                               self.head_images, self.rendered_base)

class TestArguments(unittest.TestCase):
    ARGS = ["--repo", "o/r", "--pr", "1", "--head", HEAD_SHA]

    def test_base_sha_comes_from_the_environment_when_not_given(self):
        from check_approval import build_parser
        with patch.dict("os.environ", {"BASE_SHA": OLD_SHA}):
            self.assertEqual(build_parser().parse_args(self.ARGS).base_sha, OLD_SHA)
            self.assertEqual(
                build_parser().parse_args(self.ARGS + ["--base-sha", "f" * 40]).base_sha, "f" * 40)
        with patch.dict("os.environ", {"BASE_SHA": ""}):
            self.assertIsNone(build_parser().parse_args(self.ARGS).base_sha)

class TestAutomatedPRs(unittest.TestCase):
    """The App's dev image updates still pass on their own; it cannot touch the gate."""

    def setUp(self):
        self.repo = "golden-path-teambravo/golden-path-gitops"
        self.pr = {
            "commits": 1,
            "user": {"login": APP_BOT, "id": 999, "type": "Bot"},
            "base": {"sha": "c" * 40, "ref": "main"},
            "head": {"sha": HEAD_SHA, "ref": "ci/image-growth-orders",
                     "repo": {"full_name": self.repo}},
        }
        self.files = [{"filename": "services/growth/orders/values-dev.yaml", "status": "modified"}]

    def fake_api(self, path, paginated=False):
        if path.endswith("/files"):
            return self.files
        if path.endswith("/reviews"):
            return []
        if path.endswith("/commits"):
            return [{"sha": HEAD_SHA, "author": {"id": 999}, "committer": {"id": 999}}]
        if path.endswith("/permission"):
            return {"permission": "write"}
        return deepcopy(self.pr)

    def test_dev_image_update_passes_without_approval_or_rendering(self):
        with patch("check_approval.api", side_effect=self.fake_api):
            check_approval(self.repo, 60, HEAD_SHA)

    def test_dev_update_carrying_a_governance_or_prod_file_is_refused(self):
        for extra in (".github/workflows/promotion-approval.yml",
                      "argocd/applicationsets/prod-services.yaml",
                      "services/growth/orders/values-prod.yaml"):
            with self.subTest(extra=extra):
                self.files = [{"filename": "services/growth/orders/values-dev.yaml",
                               "status": "modified"},
                              {"filename": extra, "status": "modified"}]
                with patch("check_approval.api", side_effect=self.fake_api):
                    with self.assertRaisesRegex(ValueError, "one prod values file"):
                        check_approval(self.repo, 60, HEAD_SHA)

class TestProtectedPaths(unittest.TestCase):
    def test_prod_values_renamed_out_of_services_is_protected(self):
        self.assertTrue(is_prod_file({
            "status": "renamed", "filename": "docs/x.yaml",
            "previous_filename": "services/links/hello-web/values-prod.yaml",
        }))

    def test_chart_file_renamed_out_of_charts_is_protected(self):
        self.assertTrue(is_chart_file({
            "status": "renamed", "filename": "docs/deployment.yaml",
            "previous_filename": "charts/service/templates/deployment.yaml",
        }))

    def test_file_renamed_into_a_protected_path_is_protected(self):
        self.assertTrue(is_prod_file({
            "status": "renamed",
            "filename": "services/links/hello-web/values-prod.yaml",
            "previous_filename": "docs/x.yaml",
        }))

    def test_unrelated_file_is_not_protected(self):
        file = {"status": "modified", "filename": "docs/readme.md"}
        self.assertFalse(is_prod_file(file) or is_chart_file(file) or is_governance_file(file))

    def test_governance_paths_are_protected(self):
        for path in (".github/workflows/x.yml", ".github/CODEOWNERS", "CODEOWNERS",
                     "docs/CODEOWNERS", "tools/service-validator/validate_services.py",
                     "argocd/applicationsets/prod-services.yaml"):
            with self.subTest(path=path):
                self.assertTrue(is_governance_file({"status": "modified", "filename": path}))
        self.assertTrue(is_governance_file({
            "status": "renamed", "filename": "docs/x.yml",
            "previous_filename": ".github/workflows/promotion-approval.yml"}))
        for path in ("docs/github.md", "services/growth/orders/values-dev.yaml", "argocd.md"):
            with self.subTest(path=path):
                self.assertFalse(is_governance_file({"status": "modified", "filename": path}))

class TestRenderedImages(unittest.TestCase):
    BASE = {"links/hello-web": [PROD_IMAGE]}

    def test_unchanged_images_pass(self):
        check_rendered_images(self.BASE, deepcopy(self.BASE))

    def test_changed_image_is_refused(self):
        with self.assertRaises(ValueError):
            check_rendered_images(self.BASE, {"links/hello-web": [OTHER_IMAGE]})

    def test_removed_service_is_allowed(self):
        check_rendered_images(self.BASE, {})

    def test_new_service_is_refused(self):
        with self.assertRaises(ValueError):
            check_rendered_images(self.BASE, {**self.BASE, "links/new": [PROD_IMAGE]})

# The capabilities pinned in the prod ApplicationSet (TEAMBRAVO-119). Argo CD
# renders prod with these instead of asking the cluster, and so does
# render_prod_images.py.
KUBE_VERSION = "1.36.0"
API_VERSIONS = ["v1", "apps/v1", "apps/v1/Deployment", "networking.k8s.io/v1/Ingress"]


def write_applicationset(path, helm):
    """A prod ApplicationSet whose chart source has the given helm settings."""
    path.write_text(yaml.safe_dump({"spec": {"template": {"spec": {"sources": [
        {"path": "charts/service", "helm": helm},
        {"ref": "values"},
    ]}}}}))
    return path


class TestRenderCapabilities(unittest.TestCase):
    """Review on #46: render with the same capabilities as Argo CD, or not at all."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "prod-services.yaml"

    def read(self, helm):
        from render_prod_images import capabilities
        return capabilities(write_applicationset(self.path, helm))

    def test_pinned_capabilities_are_read(self):
        self.assertEqual(
            self.read({"kubeVersion": KUBE_VERSION, "apiVersions": API_VERSIONS}),
            (KUBE_VERSION, API_VERSIONS),
        )

    def test_missing_kube_version_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "kubeVersion must be pinned"):
            self.read({"apiVersions": API_VERSIONS})

    def test_missing_api_versions_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "apiVersions must be pinned"):
            self.read({"kubeVersion": KUBE_VERSION})

    def test_empty_api_versions_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "apiVersions must be pinned"):
            self.read({"kubeVersion": KUBE_VERSION, "apiVersions": []})

    def test_templated_or_flag_like_values_are_refused(self):
        for helm in (
            {"kubeVersion": "{{ .cluster.version }}", "apiVersions": API_VERSIONS},
            {"kubeVersion": KUBE_VERSION, "apiVersions": ["--set=image.digest=x"]},
            {"kubeVersion": KUBE_VERSION, "apiVersions": ["apps/v1 Deployment"]},
        ):
            with self.subTest(helm=helm), self.assertRaises(ValueError):
                self.read(helm)

    def test_current_prod_applicationset_shape_is_understood(self):
        # The real file's chart source is found; it fails only because the
        # capabilities are not pinned yet (they arrive with #44).
        from render_prod_images import capabilities
        real = ROOT / "argocd" / "applicationsets" / "prod-services.yaml"
        try:
            capabilities(real)
        except ValueError as error:
            self.assertIn("must be pinned", str(error))

    def test_helm_gets_the_pinned_capabilities(self):
        from render_prod_images import render
        services = Path(self.tmp.name) / "services" / "links" / "hello-web"
        services.mkdir(parents=True)
        (services / "values-prod.yaml").write_text("{}\n")

        with patch("render_prod_images.subprocess.run") as run:
            run.return_value.stdout = ""
            render(self.tmp.name, KUBE_VERSION, API_VERSIONS)

        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--kube-version") + 1], KUBE_VERSION)
        passed = [command[i + 1] for i, arg in enumerate(command) if arg == "--api-versions"]
        self.assertEqual(passed, API_VERSIONS)


class TestRenderRefusesSymlinks(unittest.TestCase):
    """A link in the chart or services could make prod render an unprotected file."""

    def tree(self, tmp):
        root = Path(tmp)
        shutil.copytree(ROOT / "charts", root / "charts")
        shutil.copytree(ROOT / "services", root / "services")
        (root / "docs").mkdir()
        (root / "docs" / "notes.yaml").write_text("image:\n  digest: x\n")
        return root

    def test_symlinks_are_refused(self):
        from render_prod_images import render
        links = {
            "charts/service/notes.txt": "../../docs/notes.yaml",
            "charts/service/templates/extra.yaml": "../../../docs/notes.yaml",
            "services/links/hello-web/values-prod.yaml": "../../../docs/notes.yaml",
            "services/links/linked": "../../docs",
        }
        for link, target in links.items():
            with self.subTest(link=link), tempfile.TemporaryDirectory() as tmp:
                root = self.tree(tmp)
                path = root / link
                # The test must also work after example services are removed.
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists():
                    path.unlink()
                path.symlink_to(target)
                with patch("render_prod_images.subprocess.run") as run:
                    # Helm is never reached; an empty render keeps a mutant that
                    # skips the check failing here instead of hanging.
                    run.return_value.stdout = ""
                    with self.assertRaisesRegex(ValueError, "symlinks are not allowed"):
                        render(root, KUBE_VERSION, API_VERSIONS)
                    run.assert_not_called()

    def test_symlinked_chart_folder_is_refused(self):
        from render_prod_images import render
        with tempfile.TemporaryDirectory() as tmp:
            root = self.tree(tmp)
            shutil.move(root / "charts" / "service", root / "docs" / "service")
            (root / "charts" / "service").symlink_to("../docs/service")
            with self.assertRaisesRegex(ValueError, "symlinks are not allowed"):
                render(root, KUBE_VERSION, API_VERSIONS)

    def test_repository_has_no_symlinks_to_refuse(self):
        from render_prod_images import refuse_symlinks
        refuse_symlinks(ROOT)

@unittest.skipUnless(shutil.which("helm"), "helm is not installed")
class TestChartOnlyImageChangeRendered(unittest.TestCase):
    """Regressions for the reviews: chart edits that change a prod image are caught."""

    def render_head(self, change_image_line):
        """Render the real repo, then a copy whose chart image line is changed."""
        from render_prod_images import render

        base = render(ROOT, KUBE_VERSION, API_VERSIONS)
        self.assertTrue(base, "expected at least one prod service to render")

        with tempfile.TemporaryDirectory() as tmp:
            head = Path(tmp)
            shutil.copytree(ROOT / "charts", head / "charts")
            shutil.copytree(ROOT / "services", head / "services")

            template = head / "charts" / "service" / "templates" / "deployment.yaml"
            lines = template.read_text().splitlines()
            index = next(i for i, line in enumerate(lines)
                         if line.strip().startswith("image:"))
            indent, value = lines[index].split("image:", 1)
            lines[index] = f"{indent}image: {change_image_line(value.strip())}"
            template.write_text("\n".join(lines) + "\n")

            return base, render(head, KUBE_VERSION, API_VERSIONS)

    def test_hard_coded_chart_image_is_caught(self):
        base, head = self.render_head(lambda original: f'"{OTHER_IMAGE}"')
        with self.assertRaisesRegex(ValueError, "rendered prod images change"):
            check_rendered_images(base, head)

    def test_capability_dependent_chart_image_is_caught(self):
        # Imad's example on #46: false with Helm's offline defaults, true with
        # the API versions Argo CD passes. The render uses Argo CD's pinned
        # list, so it sees the image prod would get.
        base, head = self.render_head(lambda original: (
            '{{ if .Capabilities.APIVersions.Has "apps/v1/Deployment" }}'
            f'"{OTHER_IMAGE}"{{{{ else }}}}{original}{{{{ end }}}}'
        ))
        with self.assertRaisesRegex(ValueError, "rendered prod images change"):
            check_rendered_images(base, head)

    def test_unchanged_chart_renders_the_same(self):
        base, head = self.render_head(lambda original: original)
        check_rendered_images(base, head)

WORKFLOW = ROOT / ".github" / "workflows" / "promotion-approval.yml"
PROD_APPLICATIONSET = ROOT / "argocd" / "applicationsets" / "prod-services.yaml"


class TestApprovalWorkflowRunsForEveryPR(unittest.TestCase):
    """TEAMBRAVO-119: prod syncs after merge, so every PR goes through the check."""

    def setUp(self):
        self.steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["approval"]["steps"]

    def step(self, name):
        return next(step for step in self.steps if step.get("name") == name)

    def test_no_step_is_skipped_for_people(self):
        for step in self.steps:
            self.assertNotIn("if", step, step.get("name"))
        self.assertNotIn("Standard Pull Request", [step.get("name") for step in self.steps])

    def test_tooling_comes_from_the_base_commit(self):
        checkout = self.step("Checkout Trusted Approval Tooling")
        self.assertEqual(checkout["with"]["ref"], "${{ github.event.pull_request.base.sha }}")
        self.assertNotIn("path", checkout["with"])

    def test_pr_files_are_checked_out_aside_without_credentials(self):
        checkout = self.step("Checkout Pull Request Files")
        self.assertEqual(checkout["with"]["path"], "pr-head")
        self.assertIs(checkout["with"]["persist-credentials"], False)

    def test_render_step_has_no_token(self):
        self.assertNotIn("env", self.step("Render Prod Images"))

    def test_both_renders_use_the_base_capabilities(self):
        script = self.step("Render Prod Images")["run"]
        self.assertIn("capabilities=argocd/applicationsets/prod-services.yaml", script)
        self.assertEqual(script.count('--capabilities "$capabilities"'), 2)
        self.assertNotIn("pr-head/argocd", script)

    def test_helm_is_pinned_and_checked(self):
        env = yaml.safe_load(WORKFLOW.read_text())["env"]
        self.assertRegex(env["HELM_VERSION"], r"^v\d+\.\d+\.\d+$")
        self.assertRegex(env["HELM_SHA256"], r"^[0-9a-f]{64}$")
        self.assertIn("sha256sum --check --strict", self.step("Install Helm")["run"])

    def test_same_helm_as_the_service_validator(self):
        validator = yaml.safe_load((WORKFLOW.parent / "service-values.yml").read_text())["env"]
        env = yaml.safe_load(WORKFLOW.read_text())["env"]
        self.assertEqual(
            (env["HELM_VERSION"], env["HELM_SHA256"]),
            (validator["HELM_VERSION"], validator["HELM_SHA256"]),
        )

    def test_check_gets_both_rendered_image_files(self):
        script = self.step("Verify Independent Approval")["run"]
        self.assertIn('--base-images "$RUNNER_TEMP/base-images.json"', script)
        self.assertIn('--head-images "$RUNNER_TEMP/head-images.json"', script)

    def test_check_gets_the_base_commit_the_images_were_rendered_at(self):
        # The base images come from the trusted checkout of base.sha; the check
        # reads that SHA from BASE_SHA to confirm it is main's latest commit.
        env = self.step("Verify Independent Approval")["env"]
        self.assertEqual(env["BASE_SHA"], "${{ github.event.pull_request.base.sha }}")
        self.assertEqual(env["BASE_SHA"], self.step("Checkout Trusted Approval Tooling")["with"]["ref"])
        self.assertNotIn("env", self.step("Render Prod Images"))


class TestProdApplicationSet(unittest.TestCase):
    """TEAMBRAVO-119: automatic prod sync, rendered with pinned capabilities."""

    def setUp(self):
        self.spec = yaml.safe_load(PROD_APPLICATIONSET.read_text())["spec"]["template"]["spec"]

    def test_prod_syncs_automatically_without_self_heal_or_prune(self):
        self.assertEqual(
            self.spec["syncPolicy"]["automated"],
            {"enabled": True, "selfHeal": False, "prune": False},
        )

    def test_capabilities_are_pinned_for_argo_cd_and_the_check(self):
        from render_prod_images import capabilities
        kube_version, api_versions = capabilities(PROD_APPLICATIONSET)
        self.assertEqual(kube_version, "1.36.0")
        for needed in ("v1/Service", "v1/ServiceAccount", "apps/v1/Deployment",
                       "networking.k8s.io/v1/Ingress"):
            self.assertIn(needed, api_versions)


class TestApprovalWorkflowConcurrency(unittest.TestCase):
    def test_review_event_cannot_cancel_required_pull_request_check(self):
        path = Path(__file__).resolve().parents[2] / ".github/workflows/promotion-approval.yml"
        workflow = yaml.safe_load(path.read_text())
        self.assertNotIn("concurrency", workflow)
        self.assertNotIn("concurrency", workflow["jobs"]["approval"])
        self.assertEqual(workflow["jobs"]["approval"]["name"], "Independent promotion approval")
        self.assertEqual(workflow["permissions"], {"contents": "read", "pull-requests": "read"})


class TestApprovedRollback(unittest.TestCase):
    def setUp(self):
        self.fixture = TestHumanProdChange()
        self.fixture.setUp()
        f = self.fixture
        f.pr['head']['ref'] = 'fix/rollback-orders-prod'
        f.digests[HEAD_SHA] = f.NEW_DIGEST
        f.digests[OLD_SHA] = f.NEW_DIGEST
        f.head_images = {'growth/orders': ['example@' + f.NEW_DIGEST]}
        original = f.fake_api
        self.history = [{'sha': f.BASE_SHA}, {'sha': OLD_SHA}]
        def api(path, paginated=False):
            if '/commits?sha=' in path:
                return self.history
            return original(path, paginated)
        f.fake_api = api

    def test_previous_prod_image_with_independent_approval_passes(self):
        self.fixture.run_check()

    def test_missing_self_and_stale_approval_refused(self):
        f = self.fixture
        for reviews in ([], [review(user_id=f.AUTHOR_ID)], [review(commit_id=OLD_SHA)]):
            f.reviews = reviews
            with self.assertRaisesRegex(ValueError, 'reviewer must approve'):
                f.run_check()

    def test_arbitrary_image_refused(self):
        self.fixture.digests[OLD_SHA] = 'sha256:' + '3' * 64
        with self.assertRaisesRegex(ValueError, 'previous prod digest'):
            self.fixture.run_check()

    def test_no_previous_release_refused(self):
        self.history = []
        with self.assertRaisesRegex(ValueError, 'previous prod digest'):
            self.fixture.run_check()

    def test_extra_file_refused(self):
        self.fixture.files.append({'filename': 'README.md', 'status': 'modified'})
        with self.assertRaisesRegex(ValueError, 'only one'):
            self.fixture.run_check()

    def test_hidden_rendered_image_change_refused(self):
        self.fixture.head_images['growth/other'] = ['evil@sha256:' + 'f' * 64]
        with self.assertRaisesRegex(ValueError, 'rendered image'):
            self.fixture.run_check()

    def test_stale_branch_refused(self):
        self.fixture.comparison['behind_by'] = 1
        with self.assertRaisesRegex(ValueError, 'behind'):
            self.fixture.run_check()

    def test_extra_setting_change_refused(self):
        f = self.fixture
        original = f.values
        def values(ref):
            import base64
            result = original(ref)
            if ref == HEAD_SHA:
                result['content'] = base64.b64encode(base64.b64decode(result['content']).replace(b'replicaCount: 2', b'replicaCount: 3')).decode()
            return result
        f.values = values
        with self.assertRaisesRegex(ValueError, 'only image.digest'):
            f.run_check()


if __name__ == "__main__":
    unittest.main()
