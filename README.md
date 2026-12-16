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
