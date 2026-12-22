#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

helm template monitoring kube-prometheus-stack \
  --repo https://prometheus-community.github.io/helm-charts \
  --version 96.9.1 \
  --namespace monitoring \
  --kube-version 1.36.0 \
  -f "$ROOT/platform/monitoring/values.yaml" \
  > "$WORK/rendered.yaml"

python3 - "$WORK" <<'PY'
import base64
import pathlib
import sys
import yaml

work = pathlib.Path(sys.argv[1])

with open(work / "rendered.yaml") as f:
    secret = next(
        d for d in yaml.safe_load_all(f)
        if d
        and d.get("kind") == "Secret"
        and "alertmanager.yaml" in d.get("data", {})
    )

(work / "alertmanager.yaml").write_bytes(
    base64.b64decode(secret["data"]["alertmanager.yaml"])
)
PY

amtool() {
  docker run --rm \
    --network none \
    -v "$WORK/alertmanager.yaml:/work/alertmanager.yaml:ro" \
    --entrypoint /bin/amtool \
    quay.io/prometheus/alertmanager:v0.35.1-distroless \
    "$@"
}

passed=0

test_route() {
  local expected="$1"
  shift

  amtool config routes test \
    --config.file=/work/alertmanager.yaml \
    --verify.receivers="$expected" \
    "$@"

  passed=$((passed + 1))
  echo "PASS: $expected ($*)"
}

amtool check-config /work/alertmanager.yaml

for team in links analytics accounts growth integrations mobile; do
  test_route "slack-$team" \
    alertname=LinklyServiceUnavailable \
    team="$team" \
    service=test-service \
    environment=dev \
    severity=critical
done

test_route slack-platform \
  alertname=LinklyServiceUnavailable \
  team=unknown \
  severity=critical

test_route slack-platform \
  alertname=KubeNodeNotReady \
  severity=critical

test_route null alertname=Watchdog
test_route null alertname=InfoInhibitor

echo "$passed/10 routing tests passed"
