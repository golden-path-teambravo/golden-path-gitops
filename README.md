# golden-path-gitops
Argo CD ApplicationSets and per-service deployment values for dev and prod.

| Folder | Contents |
|---|---|
| `services/<squad>/<service>/` | `values-dev.yaml` and `values-prod.yaml` for one service. Dev syncs automatically; prod is synced manually by a platform admin. |
| `charts/service/` | The shared Helm chart every service uses |
| `argocd/applicationsets/` | The dev and prod ApplicationSets (admin-approved, applied by the bootstrap in golden-path) |
| `platform/namespaces/` | Squad namespaces and RBAC (admin-approved, applied by the bootstrap) |
| `tools/service-validator/` | Checks the `services/` layout before it reaches Argo CD |
| `examples/` | Example values, not deployed |

## Production approval

First-time service registration may add exactly one dev/prod values pair in one
commit, from the approved GitHub App on `feat/initial-values-<squad>-<service>`.
It still needs an authorised human approval on the current commit. This is a
normal App PR review; it does not prove the human service requester and reviewer
are different people. Production sync remains a manual platform-admin action.

Updates to existing prod values retain the promotion requirements: one modified
prod values file, one verified App-signed commit, and approval by someone other
than the signed promotion requester. Extra files, mixed additions/modifications,
and renamed or deleted values cannot use the registration path.
