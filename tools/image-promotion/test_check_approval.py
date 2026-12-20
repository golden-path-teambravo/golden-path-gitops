import unittest

from check_approval import independent_approval, read_requester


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


if __name__ == "__main__":
    unittest.main()