# Shared service chart

One Helm chart that every Golden Path service uses. Each service supplies its own values file. The chart templates are never edited per service.

Tested with **Helm v4.2.3** (chart `apiVersion: v2`, also works with Helm 3).

## What it creates 

| Resource | Purpose |
|---|---|
| Deployment | Runs the service's pods |
| Service | Stable in-cluster address that forwards to the pods' `http` port. **Not created when `service.enabled: false`**|
| ServiceAccount | Pod identity (used later by EKS Pod Identity) |
| Ingress | Public HTTPS route. **Only created when `ingress.enabled: true`** |

## Values

| Value | Default | What it does |
|---|---|---|
| `image.repository` | `nginx` | Image to run |
| `image.digest` | `""` (**required**) | Image digest (`sha256:...`). Tags are not allowed, so the same image is promoted from dev to prod. Rendering fails if it is missing. |
| `replicaCount` | `1` | Number of pods |
| `containerPort` | `8080` | Port the app listens on inside the container |
| `service.port` | `80` | Port other services in the cluster use |
| `ingress.enabled` | `false` | Public routing. Leave `false` for workers and internal services. |
| `ingress.className` | `traefik` | Ingress controller to use |
| `ingress.hosts` | `chart-example.local` | Hostname and paths for public routing |
| `resources` | requests 50m / 64Mi, limits 200m / 128Mi | CPU and memory per pod |
| `livenessProbe` / `readinessProbe` | HTTP GET `/` on `http` | Health checks: restart when broken, send traffic only when ready |
| `podLabels` | `{}` | Extra labels, e.g. `environment` and `team` for cost visibility |
| `service.enabled` | `true` | Create the in-cluster Service. Set `false` for workers. |
| `command` / `args` | `[]` | Replace the image's start command. Used by workers. |
| `env` | `[]` | Settings passed to the app, e.g. a queue URL. Never secrets. |

**Secrets never go in values files.** They are committed to Git.

## Security defaults (TEAMBRAVO-103)

Every pod runs with settings that meet the Kubernetes **restricted** Pod Security Standard:

| Value | Default | Why |
|---|---|---|
| `podSecurityContext.runAsNonRoot` | `true` | Kubernetes refuses to start a container whose image runs as root |
| `podSecurityContext.runAsUser` / `runAsGroup` / `fsGroup` | `10001` | The user the service templates build their images for |
| `podSecurityContext.seccompProfile.type` | `RuntimeDefault` | Blocks system calls an app never needs |
| `securityContext.allowPrivilegeEscalation` | `false` | A process cannot gain more rights than it started with |
| `securityContext.capabilities.drop` | `[ALL]` | No Linux capabilities (such as changing network settings) |

Because the app is not root, it must listen on a port of 1024 or above, hence `containerPort: 8080`.

An image built for a different non-root user sets only that user, for example nginx-unprivileged (user 101):

```yaml
podSecurityContext:
  runAsUser: 101
  runAsGroup: 101
  fsGroup: 101
```

The other defaults stay, because Helm merges a service's values over the chart's. The GitOps validator (`tools/service-validator`, code `security`) refuses any values that break the restricted standard: root, `runAsNonRoot: false`, privilege escalation, privileged containers, added capabilities, a seccomp profile other than `RuntimeDefault`, volume types outside the allowed list (so no `hostPath` or `nfs`), unsafe sysctls, `procMount: Unmasked`, host ports or networking, and SELinux, AppArmor or Windows options the standard forbids.

## Examples

`examples/hello-web/` has a dev and a prod values file for the same image (nginx-unprivileged, which runs as user 101 on port 8080 under the non-root defaults):

| | Dev | Prod |
|---|---|---|
| Replicas | 1 | 2 |
| Resources | chart defaults | requests 100m / 128Mi, limits 500m / 256Mi |
| `environment` label | dev | prod |

## Running a worker

A worker processes jobs in the background and has no web endpoint. In its values file:

```yaml
service:
  enabled: false     # no in-cluster Service
containerPort: null  # no port
livenessProbe: null  # no HTTP health checks
readinessProbe: null
```

Ingress is already off by default. Set `command`, `args` and `env` to run the job. See `services/links/hello-worker/values-dev.yaml`, which reads messages from an SQS queue using Pod Identity (no AWS keys in the pod).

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
| Test service running on the cluster | ✅ hello-web 1/1 Running on EKS, served the nginx page |
| Non-root defaults (TEAMBRAVO-103) | To be recorded: hello-web on nginx-unprivileged 1/1 Running, and no "restricted" warnings from a server-side dry run in links-dev |

