#!/usr/bin/env python3
"""Checks .github/workflows/service-values.yml keeps its safety rules (TEAMBRAVO-115).

Usage: test_workflow.py [GITOPS_ROOT]   (default: this repository)

The workflow is the required check on main, so these rules matter: the
validator must come from the PR's base commit (main), the files it checks must
come from the PR's exact head commit, the token can only read, and Helm is
pinned to a version and checksum.
"""
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", ".."))
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "service-values.yml")
CODEOWNERS = os.path.join(ROOT, ".github", "CODEOWNERS")
# A pull request runs its own copy of the workflow, so these paths need an
# owner's review before a change to them can merge.
GUARDED = ("/.github/", "/tools/")
PINNED_ACTION = re.compile(r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")
results = []


def check(ok, message):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {message}")


def load(path):
    with open(path) as fh:
        data = yaml.safe_load(fh)
    # PyYAML reads the bare key `on` as True.
    if True in data:
        data["on"] = data.pop(True)
    return data


def rules(wf):
    """Return the workflow's safety checks as (ok, message) pairs."""
    out = []
    jobs = wf.get("jobs", {})
    validate = jobs.get("validate", {})
    steps = validate.get("steps", [])
    all_steps = [s for job in jobs.values() for s in job.get("steps", [])]

    pr = (wf.get("on") or {}).get("pull_request") or {}
    out.append((pr.get("branches") == ["main"] and "synchronize" in (pr.get("types") or []),
                "runs on every pull request to main, including new commits"))
    out.append((wf.get("permissions") == {"contents": "read"},
                "the token can only read repository contents"))
    out.append((all("permissions" not in job for job in jobs.values()),
                "no job widens the token's permissions"))
    out.append((validate.get("name") == "Validate service values",
                "the required check keeps its name 'Validate service values'"))

    checkouts = [s for s in all_steps if str(s.get("uses", "")).startswith("actions/checkout@")]
    out.append((checkouts and all(PINNED_ACTION.match(s["uses"]) for s in checkouts),
                "every action is pinned to a full commit SHA"))
    out.append((checkouts and all(s.get("with", {}).get("persist-credentials") is False for s in checkouts),
                "no checkout keeps the token on disk"))

    trusted = [s for s in steps if s.get("with", {}).get("path") == "trusted"]
    proposed = [s for s in steps if s.get("with", {}).get("path") == "proposed"]
    out.append((len(trusted) == 1 and "pull_request.base.sha" in str(trusted[0]["with"].get("ref")),
                "the validator is checked out from the PR's base commit (main)"))
    out.append((len(proposed) == 1 and "pull_request.head.sha" in str(proposed[0]["with"].get("ref")),
                "the files checked come from the PR's exact head commit"))

    runs = [str(s.get("run", "")) for s in steps]
    validator_runs = [r for r in runs if "validate_services.py" in r]
    out.append((len(validator_runs) == 1
                and "trusted/tools/service-validator/validate_services.py proposed" in validator_runs[0],
                "the trusted validator checks the proposed files"))
    out.append((validator_runs and "--no-render" not in validator_runs[0],
                "the render checks are not skipped"))
    out.append((all(not s.get("continue-on-error") and "if" not in s for s in steps),
                "no validation step can be skipped or allowed to fail"))
    out.append((all("${{" not in str(s.get("run", "")) for s in all_steps),
                "no run script expands workflow values directly (values go through env)"))

    env = wf.get("env", {})
    out.append((env.get("HELM_VERSION") == "v4.3.3",
                "Helm is pinned to v4.3.3, the version Argo CD v3.6.6 uses"))
    out.append((re.fullmatch(r"[0-9a-f]{64}", str(env.get("HELM_SHA256", ""))) is not None,
                "the Helm download is pinned to a sha256 checksum"))
    helm_installs = [str(s.get("run", "")) for s in all_steps if "get.helm.sh" in str(s.get("run", ""))]
    out.append((helm_installs and all("sha256sum --check --strict" in r for r in helm_installs),
                "every Helm download is checked against the checksum before use"))
    return out


def weaken(wf, change):
    """Return a copy of the workflow with one change applied."""
    import copy
    wf = copy.deepcopy(wf)
    change(wf)
    return wf


def validate_steps(wf):
    return wf["jobs"]["validate"]["steps"]


if not os.path.exists(WORKFLOW):
    print(f"error: {WORKFLOW} not found", file=sys.stderr)
    sys.exit(2)

wf = load(WORKFLOW)

print("== the committed workflow")
for ok, message in rules(wf):
    check(ok, message)

print("== weaker versions are caught")


def set_trusted_ref(w):
    for s in validate_steps(w):
        if s.get("with", {}).get("path") == "trusted":
            s["with"]["ref"] = "${{ github.event.pull_request.head.sha }}"


def run_pr_validator(w):
    for s in validate_steps(w):
        if "validate_services.py" in str(s.get("run", "")):
            s["run"] = "python3 proposed/tools/service-validator/validate_services.py proposed"


def skip_render(w):
    for s in validate_steps(w):
        if "validate_services.py" in str(s.get("run", "")):
            s["run"] += " --no-render"


def allow_failure(w):
    validate_steps(w)[-1]["continue-on-error"] = True


def write_permission(w):
    w["permissions"] = {"contents": "write"}


def keep_token(w):
    validate_steps(w)[0]["with"]["persist-credentials"] = True


def tag_action(w):
    validate_steps(w)[0]["uses"] = "actions/checkout@v4"


def no_checksum(w):
    for s in validate_steps(w):
        if "get.helm.sh" in str(s.get("run", "")):
            s["run"] = s["run"].replace("sha256sum --check --strict", "true")


def inline_expression(w):
    validate_steps(w)[-1]["run"] += " ${{ github.event.pull_request.title }}"


def rename_check(w):
    w["jobs"]["validate"]["name"] = "validate"


cases = [
    (set_trusted_ref, "the validator taken from the PR instead of main"),
    (run_pr_validator, "the PR's own copy of the validator run"),
    (skip_render, "the render checks skipped"),
    (allow_failure, "a failing validation allowed to pass"),
    (write_permission, "a token that can write"),
    (keep_token, "a checkout that keeps the token"),
    (tag_action, "an action pinned to a tag instead of a SHA"),
    (no_checksum, "Helm downloaded without checking the checksum"),
    (inline_expression, "a PR title expanded inside a run script"),
    (rename_check, "the required check renamed"),
]
for change, description in cases:
    weaker = weaken(wf, change)
    check(not all(ok for ok, _ in rules(weaker)), f"fails for {description}")

print("== the workflow and its tests need an owner's review to change")


def owned_paths(text):
    """Map each CODEOWNERS pattern to its owners (last matching rule wins in GitHub)."""
    rules = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            pattern, *owners = line.split()
            rules[pattern] = owners
    return rules


def guarded(text):
    rules = owned_paths(text)
    return all(rules.get(path) and all(o.startswith("@") for o in rules[path]) for path in GUARDED)


codeowners = open(CODEOWNERS).read() if os.path.exists(CODEOWNERS) else ""
check(guarded(codeowners), "CODEOWNERS gives /.github/ and /tools/ an owner")
for path in GUARDED:
    weaker = "\n".join(l for l in codeowners.splitlines() if not l.startswith(path))
    check(not guarded(weaker), f"fails if {path} has no owner")
check(not guarded(codeowners + "\n/.github/\n"), "fails if a later rule removes the owner")

print(f"\n{sum(results)} passed, {len(results) - sum(results)} failed")
sys.exit(0 if all(results) else 1)
