# Squad namespaces and developer access

Implements [TEAMBRAVO-45](https://pilot-program.coderco.io/production-simulation/browse/TEAMBRAVO-45/), following the agreed plan in golden-path `docs/architecture/namespaces-and-isolation.md`.

## What's here

| File | Creates |
|---|---|
| `squad-developer-clusterrole.yaml` | The shared `squad-developer` permission list |
| `<squad>.yaml` (6 files) | `<squad>-dev` and `<squad>-prod` namespaces, plus a RoleBinding giving `<squad>-developers` the `squad-developer` role in `<squad>-dev` only |

Squads: links, analytics, accounts, growth, integrations, mobile.

## Rules

- Developers get `squad-developer` in their own dev namespace only. There are no developer bindings in prod.
- Every squad namespace enforces Pod Security `baseline` and warns/audits `restricted`.
- Group names (`<squad>-developers`) must match the squad EKS access entries in Terraform (follow-up ticket).

## Adding a squad

Copy an existing `<squad>.yaml`, replace the squad name everywhere, and validate:

    kubeconform -strict -summary platform/namespaces/

## Status

`kubeconform` passes (19 resources valid). Live access tests are pending until the cluster is running and the squad access entries exist.