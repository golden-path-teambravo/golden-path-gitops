#!/usr/bin/env python3

import argparse
import base64
import json
import os
import re
import subprocess
from urllib.parse import quote

import yaml

APP_BOT = "teambravo-gitops[bot]"

REVIEW_STATES = {
    "APPROVED",
    "CHANGES_REQUESTED",
    "DISMISSED",
}

def require(condition, message):
    if not condition:
        raise ValueError(message)

def file_paths(file):
    """The new path, plus the old one for renames.

    GitHub reports a rename as filename (new path) and previous_filename (old
    path). Checking both means a protected file moved out of its folder is
    still treated as a protected change.
    """
    return [
        path for path in (file.get("filename"), file.get("previous_filename"))
        if path
    ]

def is_prod_file(file):
    return any(
        path.startswith("services/") and path.endswith("/values-prod.yaml")
        for path in file_paths(file)
    )

def is_chart_file(file):
    return any(path.startswith("charts/") for path in file_paths(file))

# Files that decide how prod is deployed or how this check runs: the
# workflows, this tooling, the Argo CD ApplicationSets and projects, and the
# code owners. Changing them can weaken the gate itself, so a PR that touches
# them needs the same independent approval as a prod values change.
GOVERNANCE_PREFIXES = (".github/", "tools/", "argocd/")
GOVERNANCE_FILES = {"CODEOWNERS", "docs/CODEOWNERS"}

def is_governance_file(file):
    return any(
        path.startswith(GOVERNANCE_PREFIXES) or path in GOVERNANCE_FILES
        for path in file_paths(file)
    )

def check_rendered_images(base_images, head_images):
    """A person's PR must not change any rendered prod image.

    The images come from rendering the shared chart for every prod service at
    the base and at the PR head (render_prod_images.py), so an image change is
    caught whether it comes from a values file or from the chart itself.
    Removing a prod service is allowed; adding one is not.
    """
    require(
        isinstance(base_images, dict) and isinstance(head_images, dict),
        "Rendered prod images are required",
    )

    for service, images in head_images.items():
        require(
            service in base_images,
            f"{service}: new prod services come only from the platform's registration",
        )
        require(
            images == base_images[service],
            f"{service}: rendered prod images change from {base_images[service]} to {images}; "
            "prod images change only through the promotion workflow",
        )

def api(path, paginated=False):
    command = ["gh", "api", path]

    if paginated:
        command.extend(["--paginate", "--slurp"])

    result = json.loads(
        subprocess.check_output(command, text=True)
    )

    if paginated:
        return [item for page in result for item in page]

    return result

def read_requester(commit):
    signature = commit.get("signature") or {}
    author = commit.get("author") or {}
    user = author.get("user") or {}

    require(
        signature.get("isValid")
        and signature.get("wasSignedByGitHub")
        and user.get("login") == APP_BOT,
        "Promotion commit must have a verified GitHub App signature",
    )

    matches = re.findall(
        r"^Promotion-Requester-ID: ([1-9][0-9]*)$",
        commit["message"],
        re.MULTILINE,
    )

    require(
        len(matches) == 1,
        "Expected exactly one promotion requester ID",
    )

    return int(matches[0])

def independent_approval(reviews, requester_id, head_sha, permission, excluded=()):
    """An authorised approval of head_sha from someone other than the requester.

    excluded holds everyone else who wrote or committed the PR's commits: their
    approval would be a self-approval of their own change too.
    """
    latest = {}

    for review in sorted(reviews, key=lambda item: item["id"]):
        user = review.get("user") or {}

        if (
            user.get("type") == "User"
            and user.get("id")
            and review.get("state") in REVIEW_STATES
        ):
            latest[user["id"]] = review

    for user_id, review in latest.items():
        if user_id == requester_id or user_id in excluded:
            continue

        if review["state"] != "APPROVED":
            continue

        if review["commit_id"] != head_sha:
            continue

        if permission(review["user"]["login"]) in {
            "write", "maintain", "admin"
        }:
            return True

    return False

def get_commit(repo, head_sha):
    owner, name = repo.split("/", 1)

    query = """
    query($owner: String!, $name: String!, $oid: GitObjectID!) {
      repository(owner: $owner, name: $name) {
        object(oid: $oid) {
          ... on Commit {
            oid
            message
            author {
              user {
                login
              }
            }
            signature {
              isValid
              wasSignedByGitHub
            }
          }
        }
      }
    }
    """

    result = json.loads(
        subprocess.check_output(
            [
                "gh", "api", "graphql",
                "-f", f"query={query}",
                "-f", f"owner={owner}",
                "-f", f"name={name}",
                "-f", f"oid={head_sha}",
            ],
            text=True,
        )
    )

    return result["data"]["repository"]["object"]

def is_initial_registration(pr, files):
    """Only the App's single-service, added-only dev/prod pair qualifies."""
    if pr["head"]["ref"].startswith("ci/promote/"):
        return False
    if pr["commits"] != 1 or len(files) != 2:
        return False
    paths = {file["filename"] for file in files}
    prod = next((path for path in paths if re.fullmatch(
        r"services/[a-z0-9-]+/[a-z0-9-]+/values-prod\.yaml", path
    )), None)
    if not prod or paths != {prod, prod.replace("values-prod.yaml", "values-dev.yaml")}:
        return False
    _, squad, service, _ = prod.split("/")
    return (
        pr["head"]["ref"] == f"feat/initial-values-{squad}-{service}"
        and all(file["status"] == "added" for file in files)
    )

def prod_digest(repo, path, ref):
    """image.digest in one prod values file at a commit."""
    result = api(f"repos/{repo}/contents/{quote(path)}?ref={ref}")
    values = yaml.safe_load(base64.b64decode(result["content"]).decode("utf-8"))
    image = (values or {}).get("image") if isinstance(values, dict) else None
    return image.get("digest") if isinstance(image, dict) else None

def check_rollback(repo, pr, files, base_images, head_images):
    """Allow only the immediately previous prod image from this file's main history.

    A rollback changes exactly one digest scalar, never chart/configuration/dev.
    The caller still requires an up-to-date branch and independent head approval.
    History is anchored to the checked base SHA, not to a requester-supplied ref.
    """
    require(pr["head"]["repo"]["full_name"] == repo, "Rollback branch must belong to this repository")
    require(len(files) == 1 and files[0]["status"] == "modified"
            and re.fullmatch(r"services/[a-z0-9-]+/[a-z0-9-]+/values-prod\.yaml", files[0]["filename"]),
            "Rollback must modify only one existing prod values file")
    path = files[0]["filename"]
    def text(ref):
        result = api(f"repos/{repo}/contents/{quote(path)}?ref={ref}")
        return base64.b64decode(result["content"]).decode("utf-8")
    base, head = text(pr["base"]["sha"]), text(pr["head"]["sha"])
    # Reuse the scalar-only editor used by the promotion writer: even unrelated
    # formatting, duplicate YAML keys or additional fields cannot hide in a rollback.
    from promote_image import get_field
    def replace_digest(original, digest):
        require(not any(isinstance(token, (yaml.AnchorToken, yaml.AliasToken))
                        for token in yaml.scan(original)), "Rollback does not support YAML aliases")
        node = get_field(get_field(yaml.compose(original), "image"), "digest")
        return original[:node.start_mark.index] + chr(34) + digest + chr(34) + original[node.end_mark.index:]
    before, after = yaml.safe_load(base), yaml.safe_load(head)
    current, target = before["image"]["digest"], after["image"]["digest"]
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", target) and target != current,
            "Rollback needs a different valid image digest")
    require(head == replace_digest(base, target), "Rollback may change only image.digest")
    history = api(f"repos/{repo}/commits?sha={pr['base']['sha']}&path={quote(path)}&per_page=100")
    previous = None
    for entry in history:
        historical = yaml.safe_load(text(entry["sha"]))
        if historical["image"]["digest"] != current:
            require(historical["image"]["repository"] == before["image"]["repository"],
                    "Previous release uses a different image repository")
            previous = historical["image"]["digest"]
            break
    require(previous == target, "Rollback target must be the immediately previous prod digest on main")
    require(isinstance(base_images, dict) and isinstance(head_images, dict), "Rendered prod images are required")
    service = "/".join(path.split("/")[1:3])
    image = before["image"]["repository"]
    expected = {key: list(value) for key, value in base_images.items()}
    require(service in expected and image + "@" + current in expected[service],
            "Current prod image must appear in the trusted base render")
    expected[service] = [image + "@" + target if value == image + "@" + current else value
                         for value in expected[service]]
    require(head_images == expected, "Rollback must change only the selected service's rendered image")


def check_human_prod_change(repo, pr, prod_files):
    """A person's PR may change prod configuration but never a prod image.

    Prod changes deploy automatically once merged (TEAMBRAVO-119), so this is
    the gate. New prod services come only from the platform's registration PR
    and new prod images only from the signed promotion workflow. A person may
    change other prod settings (replicas, resources...) or remove a prod values
    file, with an independent approval of the latest commit.
    """
    require(
        not pr["head"]["ref"].startswith("ci/promote/"),
        "Only the promotion workflow may use ci/promote/ branches",
    )
    require(
        pr["head"]["repo"]["full_name"] == repo,
        "Prod changes must come from a branch in the GitOps repository",
    )

    for file in prod_files:
        path = file["filename"]
        status = file["status"]

        if status == "removed":
            continue

        require(
            status == "modified",
            f"{path}: new or renamed prod values files come only from the platform's registration",
        )
        require(
            prod_digest(repo, path, pr["base"]["sha"])
            == prod_digest(repo, path, pr["head"]["sha"]),
            f"{path}: prod image digests change only through the promotion workflow",
        )

def commit_user_ids(commits, expected_count):
    """GitHub ids of everyone who authored or committed the PR's commits.

    A commit whose author or committer is not linked to a GitHub account adds
    no one (the App's own commits and some people's commits are like that).
    Commit identities can also be set freely, so the ruleset's "approval of the
    most recent push" is what stops someone approving a commit they pushed;
    this check catches the honest co-author case before merge.
    """
    require(
        len(commits) == expected_count,
        "Could not read every commit of the PR",
    )
    ids = set()
    for commit in commits:
        for role in ("author", "committer"):
            user_id = (commit.get(role) or {}).get("id")
            if user_id:
                ids.add(user_id)
    return ids

def check_up_to_date(repo, pr, rendered_base):
    """The PR head contains main's latest commit, and the base images were rendered there.

    Then merging changes nothing the check has not rendered: the PR head is
    exactly what main becomes. Otherwise main's newer commits and the PR's
    changes could combine into an image that neither rendering showed.
    """
    require(
        rendered_base,
        "The base commit the prod images were rendered at is required (--base-sha)",
    )
    base_ref = quote(pr["base"]["ref"], safe="")
    comparison = api(f"repos/{repo}/compare/{base_ref}...{pr['head']['sha']}")
    require(
        comparison.get("status") in {"ahead", "identical"}
        and comparison.get("behind_by") == 0,
        f"The branch is behind {pr['base']['ref']}: update it, so the prod images are "
        "compared against what merging would deploy",
    )
    require(
        (comparison.get("merge_base_commit") or {}).get("sha") == rendered_base,
        f"The prod images were rendered at {rendered_base[:12]}, not at the latest "
        f"{pr['base']['ref']} commit: re-run the check",
    )

def check_approval(repo, number, expected_head, base_images=None, head_images=None,
                   base_sha=None):
    endpoint = f"repos/{repo}/pulls/{number}"
    pr = api(endpoint)

    head_sha = pr["head"]["sha"]
    branch = pr["head"]["ref"]

    require(
        head_sha == expected_head,
        "PR head changed; review the latest commit",
    )

    files = api(f"{endpoint}/files", paginated=True)

    # Both the new and the old path count, so a protected file renamed out of
    # services/ or charts/ is still a protected change.
    prod_files = [file for file in files if is_prod_file(file)]

    # The shared chart renders every prod service, and prod syncs
    # automatically after merge (TEAMBRAVO-119), so a chart change needs the
    # same independent approval as a prod values change.
    chart_files = [file for file in files if is_chart_file(file)]

    # The workflows, this tooling and the Argo CD config decide how prod is
    # deployed and checked, so changing them is a prod change too.
    governance_files = [file for file in files if is_governance_file(file)]

    if (
        not branch.startswith("ci/promote/")
        and not prod_files
        and not chart_files
        and not governance_files
    ):
        print("Not a production promotion")
        return

    login = pr["user"]["login"]
    human = pr["user"].get("type") != "Bot" and not login.endswith("[bot]")
    registration = False

    if human:
        rollback = branch.startswith("fix/rollback-")
        if rollback:
            check_rollback(repo, pr, files, base_images, head_images)
        else:
            check_human_prod_change(repo, pr, prod_files)
        # A chart edit can change the image prod runs without touching any
        # values file, so compare the rendered images, not just the values.
        if not rollback:
            check_rendered_images(base_images, head_images)
        check_up_to_date(repo, pr, base_sha)
        requester_id = pr["user"]["id"]
    else:
        require(
            pr["user"]["login"] == APP_BOT,
            "Promotion PR must be created by the approved GitHub App",
        )

        require(
            pr["head"]["repo"]["full_name"] == repo,
            "Promotion branch must belong to the GitOps repository",
        )

        registration = is_initial_registration(pr, files)

    if human:
        pass  # requester_id is the PR author, set above
    elif registration:
        # Initial registration uses the App's normal PR review, not the signed
        # requester trailer that only the promotion workflow produces.
        requester_id = pr["user"]["id"]
    else:
        require(
            pr["commits"] == 1
            and len(files) == 1
            and len(prod_files) == 1
            and prod_files[0]["status"] == "modified",
            "Promotion must contain one commit updating one prod values file",
        )

        commit = get_commit(repo, head_sha)

        require(
            commit["oid"] == head_sha,
            "Promotion commit does not match the PR head",
        )

        requester_id = read_requester(commit)

    # Whoever wrote or committed any of the PR's commits cannot be the
    # independent reviewer, even if they did not open the PR.
    committers = commit_user_ids(
        api(f"{endpoint}/commits", paginated=True), pr["commits"]
    )

    reviews = api(f"{endpoint}/reviews", paginated=True)

    def permission(login):
        encoded_login = quote(login, safe="")
        result = api(
            f"repos/{repo}/collaborators/{encoded_login}/permission"
        )
        return result["permission"]

    require(
        independent_approval(
            reviews, requester_id, head_sha, permission, excluded=committers
        ),
        "An independent authorised reviewer must approve the current commit",
    )

    require(
        api(endpoint)["head"]["sha"] == head_sha,
        "PR head changed during approval verification",
    )

    if human:
        print("Independent approval of the prod configuration change verified")
    else:
        print("Initial registration approval verified" if registration
              else "Independent promotion approval verified")

def build_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--head", required=True)
    # Optional so the workflow on main can keep calling this before it renders
    # images. A person's prod or chart change without them fails closed.
    parser.add_argument("--base-images",
                        help="JSON from render_prod_images.py at the base commit")
    parser.add_argument("--head-images",
                        help="JSON from render_prod_images.py at the PR head")
    # Read from BASE_SHA when not given, so the workflow can set it before
    # main's copy of this script knows the flag: the workflow runs the PR's
    # copy, but this script always comes from the base commit.
    parser.add_argument("--base-sha", default=os.environ.get("BASE_SHA") or None,
                        help="the base commit --base-images was rendered at "
                             "(default: $BASE_SHA); required for a person's prod change")
    return parser

if __name__ == "__main__":
    parser = build_parser()
    args = parser.parse_args()

    def load_images(path):
        if path is None:
            return None
        with open(path) as images:
            return json.load(images)

    try:
        base_images = load_images(args.base_images)
        head_images = load_images(args.head_images)
        check_approval(args.repo, args.pr, args.head, base_images, head_images,
                       args.base_sha)
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        subprocess.CalledProcessError,
    ) as error:
        parser.exit(1, f"Error: {error}\n")
