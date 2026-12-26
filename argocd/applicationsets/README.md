# Argo CD ApplicationSets (admin-approved)

The ApplicationSets in this folder decide which Applications Argo CD creates.
They are kept here with the rest of the GitOps configuration, but Argo CD does
**not** watch this folder. The trusted platform bootstrap in `golden-path`
(`scripts/bootstrap-argocd.sh`) applies them, together with
`platform/namespaces/`, from one reviewed commit of this repository that is
pinned in `golden-path` (`kubernetes/argocd/gitops-revision`), together with
the approved list of file paths and hashes (`kubernetes/argocd/gitops-admin-manifests`).

| ApplicationSet | Reads | Creates | Project and namespace | Sync |
|---|---|---|---|---|
| `dev-services` | `services/<squad>/<service>/values-dev.yaml` | `<squad>-<service>-dev` | `dev`, `<squad>-dev` | Automatic, with self-heal |
| `prod-services` | `services/<squad>/<service>/values-prod.yaml` | `<squad>-<service>-prod` | `prod`, `<squad>-prod` | Automatic after merge, no self-heal (TEAMBRAVO-119) |

`<squad>` is one of `links`, `analytics`, `accounts`, `growth`,
`integrations` and `mobile`. Each ApplicationSet lists the six squad folders,
so a folder for any other name is never read. The Helm release name is the
service folder name in both environments.

| Change | How it reaches the cluster |
|---|---|
| A service's dev values or the shared chart (`services/`, `charts/`) | Automatically in dev. Argo CD reads `main` and syncs the dev Application. |
| A service's prod values, or the shared chart, for prod | Automatically in prod once merged. The merge is the gate: see "Prod sync" below. |
| A new `services/<squad>/<service>/values-dev.yaml` or `values-prod.yaml` | Automatically. The ApplicationSet creates its Application and Argo CD syncs it. |
| A file in `argocd/applicationsets/` or `platform/namespaces/` | Only after a platform admin pins the reviewed merge commit in `golden-path` and runs the bootstrap. |

The chart is shared: a chart change merged to `main` reaches every dev service
at once, and every prod service at its next sync. Review chart changes with
prod in mind.

## Prod sync (TEAMBRAVO-119)

Prod used to be synced by hand, so every release waited for a platform admin
to click Sync. It now syncs automatically after merge, and the safety comes
from what can be merged:

- The required check "Independent promotion approval" runs on **every** pull
  request (`.github/workflows/promotion-approval.yml`,
  `tools/image-promotion/check_approval.py`).
- A new prod image comes only from the signed promotion workflow in
  golden-path, approved on its latest commit by someone other than the
  requester.
- A new prod service comes only from the platform's registration PR, with the
  same independent approval.
- A person's PR may change other prod settings (replicas, resources) or remove
  a prod values file, but never the image digest, and only with an independent
  approval of its latest commit.
- A change to the shared chart (`charts/`) reaches every prod service, so it
  also needs an independent approval of its latest commit. Pinning a chart
  version for prod is a possible follow-up.
- A chart edit can change the image prod runs without touching a values file,
  so the check renders every prod service at the base and at the PR head and
  refuses a person's PR if any rendered image changes. Argo CD and the check
  render with the same pinned `helm.kubeVersion` and `helm.apiVersions` from
  the base commit's `prod-services.yaml`, so a chart that chooses its image
  from `.Capabilities` cannot render one image in CI and another in prod.
  Update `kubeVersion` when EKS is upgraded.
- Argo CD never prunes, so a removed file or resource is reported as
  `OutOfSync` and removed by an admin. It does not self-heal either: a manual
  emergency fix in the cluster is reported, not overwritten.

After each prod sync, the deploy verifier in golden-path (TEAMBRAVO-116)
checks the release and reports the result as a check run on the release commit.

## Rules the bootstrap enforces

The bootstrap refuses the whole set if any of these is broken:

- Every file in this folder and in `platform/namespaces/` must be exactly the content of a pull request merged into `main` with an approval of its final commit from someone other than its author. A direct push, or a merge that changes the approved content, is refused.
- The files and their hashes must match the list approved in `golden-path`.
- Exactly two `ApplicationSet` objects, `dev-services` and `prod-services`, in namespace `argocd`, each matching the approved shape for its environment in `golden-path` (`scripts/argocd_admin_policy.py`): the fixed project, the six squad paths, the environment's values file, the `<squad>-<env>` namespace and the Application name.
- `syncPolicy` is exactly `applicationsSync: create-update` and `preserveResourcesOnDeletion: true`.
- Dev: automatic sync and self-heal on. Prod: automatic sync with self-heal off. Pruning is never automatic.
- Both: sync options `CreateNamespace=false` and `FailOnSharedResource=true`.
- No finalizers, `templatePatch`, inline Helm values, other repositories or other generators.

## Before Argo CD: the service validator

`tools/service-validator/` checks the `services/` layout, names, values and the
rendered chart. It is not a required check yet, so it only helps when someone
runs it. See its README for what Argo CD enforces and what only the validator
checks.

## Known limitations

- The service validator is not run by a required CI check, so it is not
  enforced. CODEOWNERS and required approval rules for squad folders are
  separate work; this folder changes no repository settings.
- `FailOnSharedResource=true` is partial collision protection, not an
  ownership boundary: it only refuses objects already tracked by another
  Application, and the first Application to sync wins.
- Nothing checks Ingress hostname ownership or limits images to an approved
  registry.
- TEAMBRAVO-103 (chart hardening) may change hello-web's image, port and
  security settings; its dev and prod values must then change together.
- Live acceptance testing of these ApplicationSets has not been performed.

## Removing a service

The ApplicationSets never delete Applications, and deleting an Application
leaves its workloads running. Deleting a values file therefore removes nothing
from the cluster. A platform admin removes the Application and its resources
by hand, as described in `kubernetes/argocd/README.md` in `golden-path`.

## Changing an ApplicationSet

1. Open a pull request here. It needs an approval from someone other than its author, on its final commit.
2. Merge it into `main` with a merge commit or a squash merge (a multi-commit rebase merge is refused). Note the merge commit shown on the pull request.
3. A platform admin opens a `golden-path` pull request that sets `kubernetes/argocd/gitops-revision` to that merge commit, updates `kubernetes/argocd/gitops-admin-manifests` and, if the shape changes, the policy. Its reviewer checks the complete change to both admin folders since the previous pin.
4. After that pull request is reviewed and merged, the admin runs the bootstrap. See `kubernetes/argocd/README.md` in `golden-path`.
