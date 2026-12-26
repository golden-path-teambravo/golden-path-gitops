#!/usr/bin/env python3
"""Render every prod service with the shared chart and print its images as JSON.

Renders the same way as Argo CD's prod-services ApplicationSet: the Helm
release name is the service folder and the values file is values-prod.yaml.
Needs no token: it only reads files and runs `helm template`.

Usage: render_prod_images.py <gitops checkout> > images.json
Output: {"<squad>/<service>": ["<image>", ...], ...}
"""

import json
import pathlib
import subprocess
import sys

import yaml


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


def render(root):
    root = pathlib.Path(root)
    result = {}

    for values in sorted(root.glob("services/*/*/values-prod.yaml")):
        squad, service = values.parts[-3], values.parts[-2]
        rendered = subprocess.run(
            [
                "helm", "template", service, str(root / "charts" / "service"),
                "--namespace", f"{squad}-prod",
                "-f", str(values),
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
    if len(sys.argv) != 2:
        sys.exit("Usage: render_prod_images.py <gitops checkout>")
    json.dump(render(sys.argv[1]), sys.stdout, indent=2, sort_keys=True)
    print()
