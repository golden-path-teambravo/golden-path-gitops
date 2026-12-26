#!/usr/bin/env python3
"""Render every prod service with the shared chart and print its images as JSON.

Renders the same way as Argo CD's prod-services ApplicationSet: the Helm
release name is the service folder, the values file is values-prod.yaml, and
Helm gets the same Kubernetes version and API versions as Argo CD.

That last part matters because a chart can choose what to render from
.Capabilities (for example .Capabilities.APIVersions.Has "apps/v1/Deployment").
Helm's offline defaults differ from what Argo CD passes, so a chart could pick
one image here and another in prod. The prod ApplicationSet therefore pins
helm.kubeVersion and helm.apiVersions, Argo CD uses those instead of asking the
cluster, and this script passes the same pinned values to Helm.

Read the pinned values from a trusted copy of prod-services.yaml (the base
commit's), never from the pull request, so a PR cannot change the capabilities
it is checked with. Without them the script stops: it fails closed.

Needs no token: it only reads files and runs `helm template`.

Usage:
  render_prod_images.py --capabilities <trusted prod-services.yaml> <gitops checkout> > images.json
Output: {"<squad>/<service>": ["<image>", ...], ...}
"""

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys

import yaml

CHART_PATH = "charts/service"

# Values are passed to Helm unchanged, so only plain versions are accepted:
# no Go templates, no spaces, nothing Helm could read as another flag.
KUBE_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
API_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*(/[A-Za-z0-9][A-Za-z0-9.-]*){0,2}")


def capabilities(applicationset):
    """The helm kubeVersion and apiVersions pinned for the chart in the prod ApplicationSet."""
    document = yaml.safe_load(pathlib.Path(applicationset).read_text())

    try:
        sources = document["spec"]["template"]["spec"]["sources"]
    except (KeyError, TypeError):
        raise ValueError(f"{applicationset}: no spec.template.spec.sources") from None

    charts = [
        source for source in sources
        if isinstance(source, dict) and source.get("path") == CHART_PATH
    ]
    if len(charts) != 1:
        raise ValueError(f"{applicationset}: expected exactly one {CHART_PATH} source")

    helm = charts[0].get("helm") or {}
    kube_version = helm.get("kubeVersion")
    api_versions = helm.get("apiVersions")

    if not isinstance(kube_version, str) or not KUBE_VERSION.fullmatch(kube_version):
        raise ValueError(
            f"{applicationset}: helm.kubeVersion must be pinned to a version like 1.36.0, "
            "the same one Argo CD renders prod with"
        )
    if (
        not isinstance(api_versions, list)
        or not api_versions
        or not all(isinstance(item, str) and API_VERSION.fullmatch(item) for item in api_versions)
    ):
        raise ValueError(
            f"{applicationset}: helm.apiVersions must be pinned to a list like "
            "[v1, apps/v1, apps/v1/Deployment], the same one Argo CD renders prod with"
        )

    return kube_version, api_versions


def images_in(node):
    """Every string under an `image` key, wherever it appears in a rendered object."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "image" and isinstance(value, str):
                yield value
            else:
                yield from images_in(value)
    elif isinstance(node, list):
        for item in node:
            yield from images_in(item)


def refuse_symlinks(root):
    """No symlink in the chart or the services folders.

    Helm and Argo CD follow symlinks, so a link in either could make prod
    render a file elsewhere in the repository: a later PR that changes only
    that file would change prod without touching a protected path.
    """
    for top in ("charts", CHART_PATH, "services"):
        if (root / top).is_symlink():
            raise ValueError(f"{top}: symlinks are not allowed here")
    for top in (CHART_PATH, "services"):
        for folder, folders, files in os.walk(root / top, followlinks=False):
            for name in folders + files:
                path = pathlib.Path(folder) / name
                if path.is_symlink():
                    raise ValueError(
                        f"{path.relative_to(root)}: symlinks are not allowed in the chart "
                        "or the services folders"
                    )


def render(root, kube_version, api_versions):
    root = pathlib.Path(root)
    result = {}

    refuse_symlinks(root)

    capability_flags = ["--kube-version", kube_version]
    for api_version in api_versions:
        capability_flags += ["--api-versions", api_version]

    for values in sorted(root.glob("services/*/*/values-prod.yaml")):
        squad, service = values.parts[-3], values.parts[-2]
        rendered = subprocess.run(
            [
                "helm", "template", service, str(root / CHART_PATH),
                "--namespace", f"{squad}-prod",
                "-f", str(values),
                *capability_flags,
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout

        result[f"{squad}/{service}"] = sorted({
            image
            for document in yaml.safe_load_all(rendered) if document
            for image in images_in(document)
        })

    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--capabilities", required=True,
        help="trusted (base commit) argocd/applicationsets/prod-services.yaml",
    )
    parser.add_argument("checkout", help="GitOps checkout to render")
    args = parser.parse_args()

    try:
        kube_version, api_versions = capabilities(args.capabilities)
        images = render(args.checkout, kube_version, api_versions)
    except (ValueError, OSError, yaml.YAMLError, subprocess.CalledProcessError) as error:
        sys.exit(f"Error: {error}")

    json.dump(images, sys.stdout, indent=2, sort_keys=True)
    print()
