# Platform Monitoring

Shared Kubernetes monitoring stack for the Linkly Golden Path platform.

Implements the monitoring configuration for [TEAMBRAVO-87](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-87/).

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

The Argo CD Application will enforce the selected chart version.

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
| **Total** | **8** | **725m** | **1,728Mi** |

Two additional configuration reloader containers are expected to increase the steady-state resource requests to 775m CPU and 1,792Mi memory.

Temporary admission webhook Jobs each request 25m CPU and 32Mi memory.

These allocations are scheduling requests, not measured resource consumption. Actual consumption and scheduling behaviour require live validation.

## Storage

Ephemeral storage was agreed for the simulation to avoid introducing additional EBS CSI infrastructure, IAM permissions and persistent storage expenditure.

Historical Prometheus metrics and other non-persisted runtime state are lost when pods are replaced.

Dashboards and alert configuration are maintained in Git so they can be restored automatically.

## Security

- Administrative Services use `ClusterIP`.
- Public ingress is disabled.
- Grafana anonymous access and self-registration are disabled.
- Grafana administrator credentials are referenced from the externally managed `grafana-admin` Kubernetes Secret.
- Credentials are not maintained in the Git repository.
- Grafana dashboard and datasource discovery is restricted to the monitoring namespace.
- Grafana uses namespace-scoped, read-only ConfigMap permissions.
- Prometheus uses projected ServiceAccount token authentication for supported control plane scrape targets rather than a long-lived token Secret.
- Admission webhooks remain enabled.
- Node Exporter requires host-level access to collect worker node metrics.

Monitoring is shared platform infrastructure and must be deployed through a dedicated, platform-controlled Argo CD AppProject.

## EKS Configuration

The default controller manager, scheduler, etcd and kube-proxy monitoring targets and their associated alert rule groups are disabled for this simulation.

API server, kubelet, CoreDNS and worker node monitoring remain enabled.

Additional EKS control plane metrics and kube-proxy endpoint monitoring are outside the initial implementation scope.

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
- Helm lint passed with zero chart failures.
- 118 Kubernetes resources rendered, including installation and test hooks.
- Monitoring resource requests match the capacity assessment.
- Grafana references the intended administrator Secret.
- Grafana uses namespace-scoped ConfigMap permissions.
- Long-lived Prometheus service account token Secret is not rendered.
- No public Ingress, LoadBalancer or NodePort resources are rendered.
- Prometheus and Alertmanager persistent storage specifications are absent.

## Deployment Status

This configuration does not independently deploy the monitoring stack.

The monitoring AppProject, Application, namespace and administrative Secret must be integrated through the trusted platform bootstrap in `golden-path`.

Live scheduling, metric collection, administrative access and recovery after pod replacement remain outstanding until that integration is completed.

## Related Tickets

- [TEAMBRAVO-29](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-29/): Worker capacity assessment.
- [TEAMBRAVO-41](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-41/): Argo CD installation.
- [TEAMBRAVO-87](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-87/): Monitoring stack.
- [TEAMBRAVO-88](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-88/): Dynamic service dashboards.
- [TEAMBRAVO-89](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-89/): Default alerting rules.
- [TEAMBRAVO-90](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-90/): Slack alert routing.
- [TEAMBRAVO-96](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-96/): SQS monitoring.
