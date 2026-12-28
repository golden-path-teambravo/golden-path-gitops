# Approved production rollback

1. Branch from current main as `fix/rollback-<service>-prod`.
2. Change only image.digest in one existing services/<team>/<service>/values-prod.yaml to the immediately previous distinct prod digest in that file's main history. Leave dev, repository and other settings unchanged.
3. Explain the rollback and link the previous release in the PR. Verify the old image still exists in ECR.
4. Get an independent authorised approval of the current head and all required checks. Authors and committers cannot approve their own changes. Update a stale branch and obtain fresh approval as required.
5. Merge. Argo CD deploys automatically where prod auto-sync is enabled; otherwise sync the prod Application manually.
6. Check Synced/Healthy, ready replicas, running image digest and /healthz. Attach evidence to the PR and request ticket.

The gate uses base-anchored main history (up to 100 file commits), not a requester-supplied reference. Missing history, a changed repository, arbitrary digests, extra files/configuration, unexpected rendered images and missing independent approval fail closed. Historical configuration is not proof of current image availability or health.

Do not bypass checks or use an Argo CD history rollback that disagrees with Git. This restores application code, not data or infrastructure. Those need a separate reviewed recovery plan.

After this gate change merges, update draft Imad rollback PR #65 against main and obtain independent approval to test it live. No security settings need disabling.
