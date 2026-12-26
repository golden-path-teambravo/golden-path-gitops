# Service layout validator

`validate_services.py` checks the `services/` folder before it reaches Argo CD
(TEAMBRAVO-81). The `Service Values` workflow
(`.github/workflows/service-values.yml`, TEAMBRAVO-115) runs it on every pull
request to `main` as the check **Validate service values**. It blocks a merge
only once an organisation owner makes that check required on `main`. A
CODEOWNERS file is planned separately.

## In CI

| Rule | Why |
|---|---|
| The validator is checked out from the PR's base commit (`main`), the files it checks from the PR's exact head commit | A pull request cannot change the rules it is checked against. A change to the validator therefore takes effect after it merges, so change the validator in its own pull request first |
| The token can only read, and no checkout keeps it on disk | The job runs code from the pull request |
| Helm is pinned to v4.3.3 and its download checked against a sha256 checksum | Same Helm as Argo CD, and a changed download stops the job |
| `/.github/` and `/tools/` have a code owner (`.github/CODEOWNERS`), and branch protection requires code owner review | A pull request runs its own copy of this workflow, so without an owner's review it could replace the check with one that always passes |
| The render checks always run | They catch problems the layout checks cannot see |

The **Tool tests** job runs this folder's tests, `test_workflow.py` (which
fails if any rule above is weakened) and the promotion approval tests.

## Running

```bash
pip install pyyaml          # Python 3.9 or later
python tools/service-validator/validate_services.py .
python tools/service-validator/test_validate_services.py
python tools/service-validator/test_workflow.py
```

Helm is needed for the render checks. Argo CD v3.6.6 uses Helm 4.3.3, so use
the same version. `--no-render` skips the render checks and says so. Exit codes:
0 no findings, 1 findings, 2 the tool could not run (for example Helm missing).

## What it checks

| Check | Finding | Why it matters |
|---|---|---|
| Every file under `services/` is `services/<squad>/<service>/values-<dev or prod>.yaml` | `layout` | Anything else is either ignored by the ApplicationSets or, for nested folders under Argo CD's default file matching, turned into an Application with the same name as another one |
| The squad is one of the six squads, matching `platform/namespaces/` | `unknown-squad` | The ApplicationSets only read the six squad folders |
| No symlinks | `symlink` | A link could point outside the service folder |
| The service name is a DNS label, at most 53 characters (Helm's release limit), and the Application name is at most 63 | `name` | Invalid names fail to generate or render |
| Each values file is exactly one non-empty YAML mapping | `values` | Argo CD turns a list into several Applications with the same name, and one unparsable file stops the whole ApplicationSet |
| `image.digest` is `sha256:` and 64 hex characters | `values` | The chart only requires a non-empty value: a tag such as `1.27` would render as `nginx@1.27` |
| No `nameOverride`, `fullnameOverride` or `serviceAccount.name`, and every Deployment uses the ServiceAccount its own service creates | `unsafe-override` | These let a service take another service's resource names or ServiceAccount, and with it any Pod Identity role bound to that account |
| A `values-prod.yaml` has a `values-dev.yaml` beside it | `prod-without-dev` | Agreed team rule: prod only for services that exist in dev |
| The Application names the ApplicationSets generate are unique, simulated for Argo CD's default and stricter file matching | `duplicate-app` | Argo CD stops updating every Application in a name collision |
| Rendered Services are `ClusterIP` with no `externalIPs`, load balancer fields or `service.beta.kubernetes.io/`/`service.kubernetes.io/` annotations; rendered Ingresses use `ingressClassName: traefik`, no legacy class or external-dns annotations, no `defaultBackend`, and only hosts `<service>.<squad>.dev.project-hub.click` (dev) or `<service>.<squad>.project-hub.click` (prod) | `exposure` | The same rules as the cluster's admission policies (golden-path `kubernetes/platform/admission`), reported on the PR instead of at sync time |
| Rendered Deployments meet the **restricted** Pod Security Standard: `runAsNonRoot: true`, not user 0, seccomp `RuntimeDefault`, `allowPrivilegeEscalation: false`, capabilities drop `ALL` and add nothing (except `NET_BIND_SERVICE`), not privileged; volumes only of the allowed types (configMap, csi, downwardAPI, emptyDir, ephemeral, persistentVolumeClaim, projected, secret); only safe sysctls; `procMount` Default; no host ports, host network, PID or IPC; SELinux, AppArmor and Windows options within the standard's limits | `security` | The chart sets these by default (TEAMBRAVO-103); this stops a service's values from weakening them. The squad namespaces only warn about "restricted" today, so without this check a weakened pod would still start |
| Rendered with the real chart (`helm template <service> charts/service --namespace <squad>-<env>`): only the four approved kinds, nothing in another namespace, and no two services render the same kind and name in one namespace | `render`, `duplicate-resource` | For example, services `web` and `web-service` both render `web-service`, because the chart adds `-service` only when the release name does not already contain it |

The Application names come from a simulation of Argo CD's Git file generator,
written from the v3.6.6 source. They are not Argo CD running. The render checks
are real Helm output.

## What enforces what

| Rule | Enforced at runtime by | Without required CI |
|---|---|---|
| Deploy only to the squad's namespace for that environment | Argo CD: the `dev` and `prod` AppProjects and the pinned ApplicationSets | Enforced |
| Only Deployment, Service, ServiceAccount and Ingress | Argo CD: AppProject resource lists | Enforced |
| Only the six squad folders, one folder deep | Argo CD: ApplicationSet paths and the stricter file matching set by the bootstrap | Enforced |
| One resource managed by only one Application | Argo CD: `FailOnSharedResource=true`, but only for objects already managed by another Application, and the first to sync wins. Not an ownership boundary | Partly enforced |
| Layout, names, digest format, overrides, prod needs dev, unique names and resources | This validator, run on every PR by the `Service Values` workflow | **Reported on every PR; not enforced until it is a required check** |
| A squad's folder changed only by that squad or the platform team | Nothing yet (needs CODEOWNERS and a code-owner review rule) | **Not enforced** |
| Services ClusterIP only, Ingress hosts owned by the squad and environment | Admission policies `service-exposure` and `ingress-hostnames` (golden-path `kubernetes/platform/admission`), once applied by the platform bootstrap | Enforced at admission; this validator reports it earlier |
| An Ingress host used by only one service of a squad | Nothing yet | **Not enforced** |
| Images only from an approved registry | Nothing yet (the validator checks only the digest form) | **Not enforced** |
