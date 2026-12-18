#!/usr/bin/env python3

import argparse
import copy
import re
from pathlib import Path

import yaml


SQUADS = {
    "accounts",
    "analytics",
    "growth",
    "integrations",
    "links",
    "mobile",
}

DIGEST_PATTERN = r"sha256:[a-f0-9]{64}"


def get_field(mapping, name):
    if not isinstance(mapping, yaml.MappingNode):
        raise ValueError(f"Expected mapping for {name}")

    matches = [
        value
        for key, value in mapping.value
        if isinstance(key, yaml.ScalarNode) and key.value == name
    ]

    if len(matches) != 1:
        raise ValueError(f"Expected exactly one {name} field")

    return matches[0]


def read_values(path):
    if not path.is_file() or path.resolve() != path:
        raise ValueError(f"Invalid values file: {path}")

    text = path.read_bytes().decode("utf-8")

    if any(
        isinstance(token, (yaml.AnchorToken, yaml.AliasToken))
        for token in yaml.scan(text)
    ):
        raise ValueError("YAML anchors and aliases are not supported")

    values = yaml.safe_load(text)
    document = yaml.compose(text, Loader=yaml.SafeLoader)

    image = get_field(document, "image")
    get_field(image, "repository")
    digest_node = get_field(image, "digest")

    repository = values["image"]["repository"]
    digest = values["image"]["digest"]

    if not isinstance(repository, str) or not repository.strip():
        raise ValueError("Invalid image repository")

    if not isinstance(digest, str) or not re.fullmatch(
        DIGEST_PATTERN, digest
    ):
        raise ValueError("Invalid image digest")

    return text, values, digest_node


def promote_image(gitops_dir, team, service, verified_digest):
    if team not in SQUADS:
        raise ValueError("Unknown squad")

    if (
        not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", service)
        or len(service) > 53
        or len(f"{team}-{service}-prod") > 63
    ):
        raise ValueError("Invalid service name")

    if not re.fullmatch(DIGEST_PATTERN, verified_digest):
        raise ValueError("Invalid verified digest")

    service_dir = (
        Path(gitops_dir).resolve() / "services" / team / service
    )

    dev_path = service_dir / "values-dev.yaml"
    prod_path = service_dir / "values-prod.yaml"

    _, dev, _ = read_values(dev_path)
    original, prod, digest_node = read_values(prod_path)

    dev_digest = dev["image"]["digest"]

    # Promote only the digest that has been verified in dev.
    if dev_digest != verified_digest:
        raise ValueError("Verified digest does not match dev")

    if dev["image"]["repository"] != prod["image"]["repository"]:
        raise ValueError("Dev and prod image repositories differ")

    if prod["image"]["digest"] == dev_digest:
        print("Production already uses the verified dev digest")
        return

    # Change only the production digest.
    updated = (
        original[:digest_node.start_mark.index]
        + f'"{dev_digest}"'
        + original[digest_node.end_mark.index:]
    )

    expected = copy.deepcopy(prod)
    expected["image"]["digest"] = dev_digest

    if yaml.safe_load(updated) != expected:
        raise ValueError("Unexpected production configuration changes")

    prod_path.write_bytes(updated.encode("utf-8"))
    print(f"Proposed promotion of {team}/{service}: {dev_digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--gitops-dir", required=True)
    parser.add_argument("--team", required=True)
    parser.add_argument("--service", required=True)
    parser.add_argument("--verified-digest", required=True)
    args = parser.parse_args()

    try:
        promote_image(
            args.gitops_dir,
            args.team,
            args.service,
            args.verified_digest,
        )
    except (ValueError, OSError, yaml.YAMLError) as error:
        parser.exit(1, f"Error: {error}\n")