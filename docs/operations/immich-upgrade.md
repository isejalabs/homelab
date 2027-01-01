---
status: planning
---

# Immich upgrade and rollback

How a new [Immich](../../k8s/apps/media/immich/README.md) version gets to `prod`: it runs in `qa` first, and `prod` can go back to the dump taken before the upgrade. Tracked in [#2149](https://github.com/isejalabs/homelab/issues/2149). The status is `planning` until one full upgrade cycle and one rollback rehearsal have been done along this page.

## At a glance

| Row | Content |
| --- | --- |
| When to use | A new Immich, chart, PostgreSQL, VectorChord or Valkey version. Also a failed upgrade that has to go back |
| Prerequisites | `kubectl`, `flux`, `just`, `jq` and `gum`, the kube contexts `admin@qa-homelab` and `admin@prod-homelab`, the age private key of the dumps ([encryption key](../backup/immich-database.md#encryption-key-age)), the administrator login of both instances |
| Steps | [Upgrade](#upgrade): release notes, dump, `qa`, checks, dump, `prod`. [Rollback](#rollback): stop, revert the pins, restore the dump, start |
| Verify | [Checks](#checks) |
| Rollback | [Rollback](#rollback). Database migrations are one-way, so going back always means restoring the dump from before the upgrade; what was uploaded since is not in that database |
| Last exercised | Not yet |

## Where the versions are

| What | `dev`, `qa`, `rebuild` (`base/`) | `prod` (`envs/prod/`) |
| --- | --- | --- |
| Immich server and machine learning images | [`immich/base/helmrelease.yaml`](../../k8s/apps/media/immich/base/helmrelease.yaml) | [`immich/envs/prod/helm-images.yaml`](../../k8s/apps/media/immich/envs/prod/helm-images.yaml) |
| Chart | [`immich/base/ocirepository.yaml`](../../k8s/apps/media/immich/base/ocirepository.yaml) | [`immich/envs/prod/ocirepository.yaml`](../../k8s/apps/media/immich/envs/prod/ocirepository.yaml) |
| PostgreSQL with VectorChord | [`immich-db/base/cluster.yaml`](../../k8s/apps/media/immich-db/base/cluster.yaml) | [`immich-db/envs/prod/cluster.yaml`](../../k8s/apps/media/immich-db/envs/prod/cluster.yaml) and the `dump` image in [`cronjob-dump.yaml`](../../k8s/apps/media/immich-db/envs/prod/cronjob-dump.yaml) |
| Valkey | [`immich-db/base/valkey.yaml`](../../k8s/apps/media/immich-db/base/valkey.yaml) | [`immich-db/envs/prod/valkey.yaml`](../../k8s/apps/media/immich-db/envs/prod/valkey.yaml) |

Renovate opens the `base/` pull requests as usual (never automerged for Immich and the database image). A `prod` pull request is never automerged either and is held until the release is 7 days old. **It does not open by itself in every case:** where the registry gives no release timestamp (`ghcr.io`), Renovate cannot tell the age and lists the update in the [Dependency Dashboard](https://github.com/isejalabs/homelab/issues/3) under *Pending Status Checks*. Tick its checkbox there once `qa` has run the version for 7 days; that creates the pull request. See [update handling](update-handling.md#staged-rollout-immich).

## Before the upgrade

1. **Read the release notes** of every version between the running one and the target ([releases](https://github.com/immich-app/immich/releases)), and the chart's if the chart moves. Look for breaking changes, database migrations, the [supported VectorChord and PostgreSQL range](../backup/immich-database.md#upgrading), new settings for the file in the `HelmRelease`, and a new minimum mobile app version. A major version also has a migration guide (for v4: [blog](https://immich.app/blog/v4-migration)).
2. **Plan the duration.** A large migration can take long: the upgrade to v4 took about 20 minutes in `qa`. The server does not answer during it, and the startup probe allows 60 minutes before a restart interrupts it.
3. **Mobile apps**: check that the installed app versions work with the target. Do not let the app update on the phones ahead of the server for a major version.

## Upgrade

Do `qa` completely before `prod`. `base/` also moves `dev` and `rebuild`.

### 1. Take a dump and keep it

Run the dump job and wait for it ([daily tasks](../backup/immich-database.md#daily-tasks)):

```sh
kubectl --context admin@qa-homelab -n immich create job --from=cronjob/immich-db-dump pre-upgrade-$(date +%Y%m%d-%H%M)
```

The job keeps only the newest 14 dumps named `immich-*`, so a pre-upgrade dump is gone after two weeks. Copy the new object to a name that does not start with `immich-`, with the credentials of the 1Password item `immich-db#<env>` (endpoint and region as in [daily tasks](../backup/immich-database.md#daily-tasks)):

```sh
aws --endpoint-url https://fiona.home.iseja.net:9000 s3 cp s3://<env>-immich-db/<dump> s3://<env>-immich-db/preupgrade-<version>-<dump>
```

The copy counts against the bucket quota of 30 GiB. Delete it once the upgrade has proven itself. Note the exact name: the rollback needs it. In `prod`, also check that Immich's own dump of the day exists in *Administration > Maintenance*.

### 2. Upgrade `qa`

1. Merge the `base/` pull request (chart, images, database image: one change at a time).
2. Watch it: `flux --context admin@qa-homelab get ks immich`, `kubectl --context admin@qa-homelab -n immich get pods,helmrelease` and the server log.
3. Helm waits at most 20 minutes (`timeout` of the `HelmRelease`). A longer migration marks the release as failed although the server is still migrating. Nothing is rolled back (the release sets no remediation), so **let the server finish**; do not delete the pod. Once it is `Ready`, run `flux --context admin@qa-homelab reconcile helmrelease immich -n immich --force`.
4. Run the [checks](#checks).

### 3. Upgrade `prod`

Only after `qa` has run the version for 7 days without a finding.

1. Repeat [step 1](#1-take-a-dump-and-keep-it) for `prod`.
2. Create (Dependency Dashboard) and merge the `prod` pull request. Images and chart may be separate pull requests; merge them together if the release notes tie them.
3. Watch and check as in `qa`.

## Checks

| Check | How |
| --- | --- |
| Version | *Administration > Server stats* (or `/api/server/version`) shows the target |
| Login | Sign in with Keycloak, and with the local administrator |
| Upload | Upload one photo and one video from the web and from the mobile app; both get a thumbnail |
| Timeline | Scroll to old and new months; open an original |
| Search | A smart search (text) returns results; a person opens |
| Faces | *People* lists the known persons |
| External library | *Administration > External libraries > Scan*; the asset count does not drop |
| Jobs | *Administration > Jobs*: no failed jobs; start the **Missing** jobs if Valkey was restarted |
| Dump | The next `immich-db-dump` run succeeds |

## Rollback

> [!WARNING]
> Immich is down until the last step. Assets uploaded after the dump are no longer known to the database; their files stay under `upload/` on `fiona` and have to be uploaded again.

Do **not** only revert the pull request: the old server would start against the migrated database. The order matters:

1. Stop Flux from changing anything, and stop Immich:

   ```sh
   flux --context admin@<env>-homelab suspend kustomization immich
   flux --context admin@<env>-homelab suspend helmrelease immich -n immich
   kubectl --context admin@<env>-homelab -n immich scale deploy/immich-server deploy/immich-machine-learning --replicas=0
   ```

2. Revert the version pins in Git and merge (in `prod` the `envs/prod/` files; in `qa` the `base/` files). Nothing happens in the cluster yet.
3. Restore the pre-upgrade dump. Name it with `--dump`: the copy is newer than the dumps taken since, so `latest` is not reliable.

   ```sh
   just backup::immich::restore -e <env> --identity <key file> --dump preupgrade-<version>-<dump>
   ```

   The script leaves a Flux `Kustomization` that was already suspended as it is, and does not start workloads that were already at 0. If the database image was upgraded as well, revert it first and check that the instance is healthy (a downgrade of PostgreSQL or VectorChord is not covered by this page).
4. Start the old version:

   ```sh
   flux --context admin@<env>-homelab resume kustomization immich
   flux --context admin@<env>-homelab resume helmrelease immich -n immich
   kubectl --context admin@<env>-homelab -n immich get deploy
   ```

   If a Deployment stays at 0 replicas, scale it to 1.
5. Run the [checks](#checks), then drop the database `immich_before_<timestamp>` the script kept.

If the dump is not usable, Immich's own dump of the same day (`upload/backups/` on `fiona`, restorable in *Administration > Maintenance*) is the second copy.

### Rehearsal

The rollback is rehearsed once in `qa` (or `rebuild`) before it is needed: upgrade, upload a marker photo, roll back along the steps above, and check that the old version runs, the marker is gone and everything before it is there. Record the date and the times in the table.

| Date | Environment | Versions | Result |
| --- | --- | --- | --- |
| Not yet | | | |
