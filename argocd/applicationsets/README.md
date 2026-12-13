# Argo CD ApplicationSets (admin-approved)

The ApplicationSets in this folder decide which Applications Argo CD creates.
They are kept here with the rest of the GitOps configuration, but Argo CD does
**not** watch this folder. The trusted platform bootstrap in `golden-path`
(`scripts/bootstrap-argocd.sh`) applies them, together with
`platform/namespaces/`, from one reviewed commit of this repository that is
pinned in `golden-path` (`kubernetes/argocd/gitops-revision`), together with
the approved list of file paths and hashes (`kubernetes/argocd/gitops-admin-manifests`).

| Change | How it reaches the cluster |
|---|---|
| A service's values or the shared chart (`services/`, `charts/`) | Automatically. Argo CD reads `main` and syncs the Application. |
| A new `services/<squad>/<service>/values-dev.yaml` | Automatically. The `dev-services` ApplicationSet creates its Application. |
| A file in `argocd/applicationsets/` or `platform/namespaces/` | Only after a platform admin pins the reviewed merge commit in `golden-path` and runs the bootstrap. |

## Rules the bootstrap enforces

The bootstrap refuses the whole set if any of these is broken:

- Every file in this folder and in `platform/namespaces/` must be exactly the content of a pull request merged into `main` with an approval of its final commit from someone other than its author. A direct push, or a merge that changes the approved content, is refused.
- The files and their hashes must match the list approved in `golden-path`.
- Only `ApplicationSet` objects, in namespace `argocd`, one per file name `<name>.yaml`.
- Only the Git generator, reading this repository at `main`, with file paths under `services/`.
- `syncPolicy` is exactly `applicationsSync: create-update` and `preserveResourcesOnDeletion: true`.
- The template uses the fixed project `dev`, this repository at `main`, `charts/service`, value files under `services/`, the in-cluster server and a `-dev` namespace.
- Automatic sync and self-heal are on; automatic pruning is off.
- No finalizers, `templatePatch`, inline Helm values, other repositories or other generators.

## Changing an ApplicationSet

1. Open a pull request here. It needs an approval from someone other than its author, on its final commit.
2. Merge it into `main` with a merge commit or a squash merge (a multi-commit rebase merge is refused). Note the merge commit shown on the pull request.
3. A platform admin opens a `golden-path` pull request that sets `kubernetes/argocd/gitops-revision` to that merge commit and updates `kubernetes/argocd/gitops-admin-manifests`. Its reviewer checks the complete change to both admin folders since the previous pin.
4. After that pull request is reviewed and merged, the admin runs the bootstrap. See `kubernetes/argocd/README.md` in `golden-path`.
