# Deploy and rollback

Every deployment is a git SHA. The Docker image is tagged with the SHA
(ECR tags are immutable), and the infrastructure code comes from the same
commit, so redeploying an older tag restores exactly that version.

| Trigger | Result |
| --- | --- |
| Merge a PR to `main` | Image `ledgerax:<sha>` is built and pushed, then deployed to **staging** |
| Publish a GitHub Release (tag `vYYYY.MM.N`) | The tag's image is deployed to **production** after approval |
| Actions → Deploy → *Run workflow* (environment + tag/SHA) | That version is deployed: **rollback** |

Each deploy waits until `/healthz` reports the new SHA (read through the App
stack's `AppUrl` output). A staging deploy first wakes staging if it is asleep
(see [Staging sleeps when idle](staging-sleep.md)).

## Automatic rollback

The ECS service uses the deployment circuit breaker: if new tasks fail their
health checks (or the `migrate` container fails), ECS returns to the previous
task definition by itself.

## Manual rollback

1. Actions → **Deploy** → *Run workflow*.
2. Choose the environment and enter the previous release tag, e.g. `v2026.12.1`.
3. Approve (production), then wait for the job to confirm the version on `/healthz`.

## Migrations and rollback

Migrations run before the web container starts, in a `migrate` container
that holds a PostgreSQL advisory lock. A rollback does **not** reverse
migrations, so every migration must be *expand/contract*:

* add columns and tables first (nullable or with defaults), so the previous
  release still runs against the new schema;
* remove or rename only in a later release, once no running version uses them.

RDS point-in-time restore (35 days in production) is the last resort.

## Rollback drill (sprint 1 gate)

Release `v1`, then `v2`, then redeploy `v1` from the workflow and check that
`/healthz` shows `v1`'s SHA.
