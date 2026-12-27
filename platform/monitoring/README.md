# Platform Monitoring

Shared Kubernetes monitoring stack for the Linkly Golden Path platform.

Implements the monitoring requirements for [TEAMBRAVO-87](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-87/) and [TEAMBRAVO-88](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-88/).

## Components

| Component | Purpose |
|---|---|
| Prometheus | Collects, stores and evaluates metrics |
| Grafana | Visualises metrics through dashboards |
| Alertmanager | Groups, deduplicates and routes alerts |
| Prometheus Operator | Manages monitoring resources |
| kube-state-metrics | Exposes Kubernetes object state |
| Node Exporter | Exposes worker node operating system metrics |

## Configuration

| Property | Value |
|---|---|
| Helm repository | `prometheus-community` |
| Helm chart | `kube-prometheus-stack` |
| Chart version | `96.9.1` |
| Prometheus Operator version | `v0.96.0` |
| Release name | `monitoring` |
| Namespace | `monitoring` |
| Target Kubernetes version | `1.36.7` |
| Prometheus retention | `24h` |
| Prometheus retention size | `1GB` |
| Scrape interval | `30s` |
| Storage | Ephemeral |

The `values.yaml` file contains project-specific overrides for the upstream Helm chart.

The Argo CD Application enforces the selected chart version and references monitoring values from an approved, pinned GitOps revision.

## Resource Allocation

Resource requests are based on the worker capacity assessment completed under TEAMBRAVO-29.

| Component | Pods | CPU | Memory |
|---|---:|---:|---:|
| Prometheus | 1 | 300m | 768Mi |
| Alertmanager | 1 | 50m | 128Mi |
| Grafana, including sidecars | 1 | 150m | 384Mi |
| Prometheus Operator | 1 | 100m | 128Mi |
| kube-state-metrics | 1 | 50m | 128Mi |
| Node Exporter | 3 | 75m | 192Mi |
| **Subtotal** | **8** | **725m** | **1,728Mi** |
| Configuration reloader containers | — | 50m | 64Mi |
| **Total** | **8** | **775m** | **1,792Mi** |

Temporary admission webhook Jobs each request 25m CPU and 32Mi memory.

These allocations are scheduling requests, not measured resource consumption. Live validation confirmed that all eight long-running monitoring pods were scheduled successfully across the existing three `t3.medium` worker nodes.

## Storage

Ephemeral storage was agreed for the simulation to avoid introducing additional EBS CSI infrastructure, IAM permissions and persistent storage expenditure.

Historical Prometheus metrics are lost when the Prometheus pod is replaced. Other non-persisted runtime state may also be lost following pod replacement.

Dashboards and alert configuration are maintained in Git so they can be restored automatically.

## Security

- Administrative Services use `ClusterIP`.
- Public ingress is disabled.
- Grafana anonymous access and self-registration are disabled.
- Grafana administrator credentials are referenced from the bootstrap-managed `grafana-admin` Kubernetes Secret.
- Credentials are not maintained in the Git repository.
- Grafana sidecar dashboard and datasource discovery is restricted to the monitoring namespace.
- Grafana uses namespace-scoped, read-only ConfigMap permissions.
- Manual updates to provisioned dashboards are disabled.
- Prometheus uses projected ServiceAccount token authentication for supported control plane scrape targets rather than a long-lived token Secret.
- Admission webhooks remain enabled.
- Node Exporter requires host-level access to collect worker node metrics.

Monitoring is shared platform infrastructure and must be deployed through a dedicated, platform-controlled Argo CD AppProject.

## EKS Configuration

The default controller manager, scheduler, etcd and kube-proxy monitoring targets and their associated alert rule groups are disabled for this simulation.

API server, kubelet, CoreDNS and worker node monitoring remain enabled.

Additional EKS control plane metrics and kube-proxy endpoint monitoring are outside the initial implementation scope.

## Dynamic Service Dashboard

The Linkly Service Overview dashboard is provisioned automatically through the monitoring Helm values.

| Property | Value |
|---|---|
| Dashboard UID | `linkly-service-overview` |
| Grafana folder | `Linkly` |
| Datasource | Prometheus |
| Refresh interval | 30 seconds |

The dashboard provides dynamic team, environment, namespace and service selection using Kubernetes metadata exposed by kube-state-metrics. Services are identified by the `app.kubernetes.io/instance` label, which the shared Helm chart derives from the release name.

### Panels

- Ready pods
- Desired replicas
- Container restarts
- CPU usage (millicores)
- Memory usage (MiB)
- CPU throttling (%)

New services deployed through the shared chart become selectable once Prometheus collects their pod label metrics. No manual dashboard creation is required.

Service discovery relies on pod metadata. Services scaled to zero may not appear in the dashboard selector until pods become available.

The dashboard is centrally managed through GitOps, preserving existing project and namespace security restrictions.

Application-specific HTTP metrics require additional instrumentation. SQS-specific metrics are tracked separately under TEAMBRAVO-96.

## Local Validation

Add the upstream Helm repository:

```bash
helm repo add prometheus-community \
    https://prometheus-community.github.io/helm-charts

helm repo update prometheus-community
```

Render the monitoring stack from the repository root:

```bash
helm template monitoring \
    prometheus-community/kube-prometheus-stack \
    --version 96.9.1 \
    --namespace monitoring \
    --kube-version 1.36.7 \
    --include-crds \
    --values platform/monitoring/values.yaml \
    > /tmp/monitoring-rendered.yaml
```

Download and lint the pinned chart:

```bash
helm pull prometheus-community/kube-prometheus-stack \
    --version 96.9.1 \
    --destination /tmp

helm lint /tmp/kube-prometheus-stack-96.9.1.tgz \
    --values platform/monitoring/values.yaml \
    --kube-version 1.36.7
```

### Validation Results

- Helm template rendering passed.
- Baseline monitoring Helm lint passed with zero chart failures.
- Monitoring resource requests match the capacity assessment.
- Grafana references the intended administrator Secret.
- Grafana uses namespace-scoped ConfigMap permissions.
- Long-lived Prometheus ServiceAccount token Secret is not rendered.
- No public Ingress, LoadBalancer or NodePort resources are rendered.
- Prometheus and Alertmanager persistent storage specifications are absent.
- Dynamic dashboard provider, ConfigMap and volume mounts rendered successfully.
- All twelve dashboard panel query checks passed against the existing web service and worker.

## Deployment Status

The monitoring stack has been deployed to the Linkly EKS cluster through the trusted platform bootstrap in `golden-path`.

Live validation confirmed successful GitOps reconciliation, healthy monitoring workloads, metric collection, Grafana visualisation, alert reception, Grafana pod recovery and repeatable bootstrap execution.

Monitoring configuration changes require independent approval and an update to the pinned monitoring revision and manifest lock in `golden-path` before deployment.

The dynamic dashboard configuration has been validated through Helm
rendering, live Prometheus queries, Grafana provisioning and automatic
discovery of newly deployed web and worker services.

## Shared Workload Alerts

Shared Prometheus alert rules automatically cover web services and
workers deployed across all six squads in dev and prod.

| Alert | Condition | Duration | Severity |
|---|---|---|---|
| LinklyServiceUnavailable | Available replicas below desired replicas | 2m | Critical |
| LinklyServiceRestarting | At least 3 container restarts within 10m | Immediate | Warning |
| LinklyServiceHighCPU | CPU usage above 80% of container limit | 5m | Warning |
| LinklyServiceHighMemory | Memory usage above 80% of container limit | 5m | Warning |

Recording rules derive team and environment from namespace names and
service identity from the Helm release label.

All alerts include team, service, environment and severity labels.
New services require no individual alert configuration.

CPU and memory alerts require configured container resource limits.

Alert rules are managed through GitOps. Automated Prometheus unit tests
are maintained in `tests/workload-alerts.test.yaml` and cover alert
thresholds, firing delays, ownership labels and recovery.

Squad Slack routing is tracked under TEAMBRAVO-90.
SQS metrics and alerts are documented in the SQS Monitoring section
below under TEAMBRAVO-96.

## Slack Alert Routing

Alertmanager routes notifications using the team label supplied by
the shared workload alert rules.

| Team | Slack channel |
|---|---|
| links | #alerts-links |
| analytics | #alerts-analytics |
| accounts | #alerts-accounts |
| growth | #alerts-growth |
| integrations | #alerts-integrations |
| mobile | #alerts-mobile |
| Unknown or missing | #alerts-platform |

Notifications include team, service, environment, namespace, severity
and alert details. Recovery notifications are enabled for all receivers.

Watchdog and InfoInhibitor notifications are routed to the null receiver.
Existing alert inhibition rules are preserved.

### Webhook Credentials

AWS Secrets Manager is the persistent source of truth for Slack
webhook credentials, stored in `linkly/monitoring/slack-webhooks`
in eu-west-2.

The persistent foundation Terraform stack in `golden-path` manages
the secret resource and dedicated IAM reader role. Administrators
populate credential values separately, keeping them outside Git
and Terraform state.

Argo CD bootstrap uses the scoped reader role to retrieve and
validate all seven required keys: platform, links, analytics,
accounts, growth, integrations and mobile.

Bootstrap reconciles `monitoring/slack-webhooks` before applying
the monitoring Application. Alertmanager reads the credentials
from mounted Secret files.

The Secrets Manager secret survives routine platform teardown.
After rebuilding the cluster, rerun Argo CD bootstrap to restore
the Kubernetes Secret.

Retrieval or credential validation failures stop bootstrap before
cluster changes. Repeated bootstrap runs safely reconcile the
Secret. Credential updates require another bootstrap run; continuous
secret synchronisation is not implemented.

See the [Slack Webhook Recovery runbook](https://github.com/golden-path-teambravo/golden-path/blob/main/docs/runbooks/slack-webhook-recovery.md)
for setup, permissions, credential updates, rebuild recovery,
rollback and recurring AWS costs.

### Webhook Recovery Validation

Live validation completed on 26–27 December 2026 under
[TEAMBRAVO-126](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-126/).

| Check | Result |
|---|---|
| Scoped reader retrieves and validates all seven values | Passed |
| Bootstrap restores a deliberately deleted Kubernetes Secret | Passed |
| Repeated bootstrap reconciles the Secret successfully | Passed |
| Replacement Alertmanager pod becomes Ready and delivers to Slack | Passed |
| Secret ARN and current credential version survive platform teardown | Passed |
| Bootstrap reconciles all seven keys on the rebuilt EKS cluster | Passed |
| Alertmanager on the rebuilt cluster reports 2/2 Running | Passed |
| Controlled FIRING and RESOLVED notifications reach #alerts-links | Passed |

The rebuilt cluster was created on 27 December 2026 at 16:09 UTC.
Its validation run reconciled an existing Kubernetes Secret.
Restoration from absence was verified separately through the
deliberate Secret deletion and bootstrap recovery test.

Controlled notifications validated Alertmanager-to-Slack delivery;
they did not exercise Prometheus rule evaluation.

Implementation:
[golden-path PR #136](https://github.com/golden-path-teambravo/golden-path/pull/136)
and
[golden-path PR #140](https://github.com/golden-path-teambravo/golden-path/pull/140).

### Routing Validation

Run the automated regression tests from the repository root:

```bash
bash platform/monitoring/tests/alertmanager-routes.sh
```

The suite validates configuration syntax, all six squad routes, fallback
routing and internal alert exclusions without sending notifications.

## SQS Monitoring

YACE v0.69.0 collects SQS metrics from CloudWatch using EKS Pod Identity.
The exporter runs in the monitoring namespace with no stored AWS
credentials or public endpoint.

### Automatic queue discovery (TEAMBRAVO-122)

YACE discovers tagged SQS queues in eu-west-2 belonging to the six
product squads in dev and prod.

Ownership is derived from the Terraform-managed team, service and
environment tags. Queue names distinguish main queues from dead-letter
queues.

The ServiceMonitor normalises discovery labels into the existing
team, service, environment and queue_type labels. Existing shared
Prometheus alert rules and Slack routing remain unchanged.

The two legacy hello-worker queues remain statically configured.
New squad queues do not require individual exporter configuration
entries.

The existing Pod Identity role requires read-only permissions for:

- cloudwatch:GetMetricStatistics
- cloudwatch:GetMetricData
- cloudwatch:ListMetrics
- tag:GetResources

Permissions remain restricted to the approved AWS region. Apply the
reviewed foundation IAM changes before activating discovery.

The aws_sqs_info metric identifies discovered queues independently
of CloudWatch metric availability. YACE runs with the
`--enable-feature=always-return-info-metrics` flag so discovery
information is retained even when ListMetrics returns no metrics
for the discovery job.

The information metric is inventory evidence, not queue depth
or proof of successful CloudWatch datapoint collection.

Inactive queues may not publish metrics, and oldest-message age may
be unavailable when a queue is empty. With `nilToZero: false`,
unavailable datapoints may appear as NaN or absent series rather
than zero.

Monitoring verification must distinguish queue discovery from
the availability of finite CloudWatch metric values.

Increment the Deployment's config-revision annotation when changing
the exporter configuration.

### Local discovery validation

Run the discovery configuration and label compatibility tests:

```bash
python3 -B -m unittest discover -s platform/monitoring/tests -p 'test_sqs_discovery.py' -v
```

Validation results:

- All 13 discovery configuration tests passed.
- Helm rendering preserved the exporter configuration and
  ServiceMonitor relabelling rules.
- Existing SQS alert regression tests passed using Prometheus v3.17.0.
- Live automatic discovery remains pending.

The previous six-queue live validation was performed using the
static configuration under TEAMBRAVO-96.

### Prometheus validation

Expose Prometheus locally in a separate terminal:

```bash
kubectl port-forward -n monitoring \
    svc/monitoring-kube-prometheus-prometheus 9090:9090
```

Query main queue depth:

```bash
curl -fsSG http://localhost:9090/api/v1/query \
    --data-urlencode 'query=aws_sqs_approximate_number_of_messages_visible_maximum{queue_type="main"}' \
    | python3 -m json.tool
```

Query oldest message age:

```bash
curl -fsSG http://localhost:9090/api/v1/query \
    --data-urlencode 'query=aws_sqs_approximate_age_of_oldest_message_maximum' \
    | python3 -m json.tool
```

Query dead-letter queue depth:

```bash
curl -fsSG http://localhost:9090/api/v1/query \
    --data-urlencode 'query=aws_sqs_approximate_number_of_messages_visible_maximum{queue_type="dlq"}' \
    | python3 -m json.tool
```

Verify exporter availability:

```bash
curl -fsSG http://localhost:9090/api/v1/query \
    --data-urlencode 'query=up{job="sqs-monitoring"}' \
    | python3 -m json.tool
```

The exporter should report `up=1`. Metric results should include
the queue identity, team, service, environment and queue type labels.

Query discovered queues independently of metric availability:

```bash
curl -fsSG http://localhost:9090/api/v1/query --data-urlencode 'query=aws_sqs_info' | python3 -m json.tool
```

Discovered queues should include team, service, environment,
dimension_QueueName and queue_type labels. Check both the main
queue and its dead-letter queue.

### Shared SQS alerts

| Alert | Condition | Duration | Severity |
|---|---|---|---|
| LinklyQueueBacklog | At least 10 visible messages | 2m | Warning |
| LinklyQueueMessageAgeHigh | Oldest message exceeds 300 seconds | 2m | Warning |
| LinklyDeadLetterQueueNotEmpty | At least one visible DLQ message | 1m | Critical |

Thresholds are initial simulation defaults. Alerts reuse the existing
squad Slack routing through their team ownership labels.

Automated tests in `tests/sqs-alerts.test.yaml` validate firing delays,
ownership labels and recovery.

During the original TEAMBRAVO-96 validation, IAM policy simulation
confirmed metric reads were allowed while the
tested CloudWatch write, SQS message consumption and S3 listing
operations are denied.

### Live validation

Live testing completed on 22 December 2026 using dedicated dev test
queues.

| Alert | Observed value | Firing | Recovery | Slack delivery |
|---|---|---|---|---|
| LinklyQueueBacklog | 12 messages | Passed | Passed | Passed |
| LinklyQueueMessageAgeHigh | 455 seconds | Passed | Passed | Passed |
| LinklyDeadLetterQueueNotEmpty | 1 message | Passed | Passed | Passed |

All notifications were routed to the Links squad with the expected
ownership labels. Test messages were removed and all three alert rules
returned to healthy, inactive states.

No production queues were modified. The DLQ test validated monitoring
and alerting, not automatic message redrive.

## Related Tickets

- [TEAMBRAVO-29](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-29/): Worker capacity assessment.
- [TEAMBRAVO-41](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-41/): Argo CD installation.
- [TEAMBRAVO-87](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-87/): Monitoring stack.
- [TEAMBRAVO-88](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-88/): Dynamic service dashboards.
- [TEAMBRAVO-89](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-89/): Add default alerts for web services and queue workers.
- [TEAMBRAVO-90](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-90/): Slack alert routing.
- [TEAMBRAVO-96](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-96/): SQS monitoring.
- [TEAMBRAVO-122](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-122/): Verify monitoring automatically for every new service.
- [TEAMBRAVO-126](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-126/): Restore Slack webhook secrets from AWS Secrets Manager.
