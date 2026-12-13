# Shared service chart

One Helm chart that every Golden Path service uses. Each service supplies its own values file. The chart templates are never edited per service.

Tested with **Helm v4.2.3** (chart `apiVersion: v2`, also works with Helm 3).

## What it creates 

| Resource | Purpose |
|---|---|
| Deployment | Runs the service's pods |
| Service | Stable in-cluster address that forwards to the pods' `http` port |
| ServiceAccount | Pod identity (used later by EKS Pod Identity) |
| Ingress | Public HTTPS route. **Only created when `ingress.enabled: true`** |

## Values

| Value | Default | What it does |
|---|---|---|
| `image.repository` | `nginx` | Image to run |
| `image.digest` | `""` (**required**) | Image digest (`sha256:...`). Tags are not allowed, so the same image is promoted from dev to prod. Rendering fails if it is missing. |
| `replicaCount` | `1` | Number of pods |
| `containerPort` | `80` | Port the app listens on inside the container |
| `service.port` | `80` | Port other services in the cluster use |
| `ingress.enabled` | `false` | Public routing. Leave `false` for workers and internal services. |
| `ingress.className` | `traefik` | Ingress controller to use |
| `ingress.hosts` | `chart-example.local` | Hostname and paths for public routing |
| `resources` | requests 50m / 64Mi, limits 200m / 128Mi | CPU and memory per pod |
| `livenessProbe` / `readinessProbe` | HTTP GET `/` on `http` | Health checks: restart when broken, send traffic only when ready |
| `podLabels` | `{}` | Extra labels, e.g. `environment` and `team` for cost visibility |


**Secrets never go in values files.** They are committed to Git.

## Examples

`examples/hello-web/` has a dev and a prod values file for the same image:

| | Dev | Prod |
|---|---|---|
| Replicas | 1 | 2 |
| Resources | chart defaults | requests 100m / 128Mi, limits 500m / 256Mi |
| `environment` label | dev | prod |

## Checking the chart

```bash
helm lint charts/service -f examples/hello-web/values-dev.yaml
helm template hello charts/service -f examples/hello-web/values-dev.yaml
```

## Test results

| Check | Result |
|---|---|
| `helm lint` | ✅ Passed |
| `helm template` with dev and prod values | ✅ Correct replicas, labels and the same image digest |
| Rendering without a digest | ✅ Fails as intended |
| Ingress off by default / on with `ingress.enabled=true` | ✅ Not created / created with class `traefik` |
| Test service running on the cluster | ⏳ Pending, waiting for EKS (TEAMBRAVO-21) |

