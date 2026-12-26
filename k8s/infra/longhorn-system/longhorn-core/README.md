# Longhorn core

[Longhorn](https://longhorn.io/) is the distributed block storage of the cluster: it keeps replicas of each volume on the worker nodes and serves ordinary dynamic `PersistentVolumeClaim`s. This unit is the Longhorn engine itself; its storage classes and recurring jobs are in [`longhorn`](../longhorn/README.md).

## At a glance

| | |
| --- | --- |
| Namespace | `longhorn-system` |
| Runs in | all 8 environments (Flux set `optional`); every environment includes the full infra set |
| Installed via | HelmRelease, chart `longhorn` from the `charts.longhorn.io` Helm repository, plus an `HTTPRoute` for the UI and an `ExternalSecret` for the backup target credentials |
| Flux Kustomization | `longhorn-core`, depends on `infra-ns` |

## Purpose

Replicated volumes on the nodes' local disks (`/var/mnt/longhorn`), with snapshots and an S3 backup target, so apps do not depend on a Proxmox volume that Terragrunt has to declare. It is replacing [proxmox-csi](../../csi-proxmox/proxmox-csi/README.md) for app data. The comparison and the classes: [`storage.md`](../../../../docs/architecture/storage.md), [ADR 0014](../../../../docs/decisions/0014-longhorn-vs-proxmox-csi.md). The default replica count is 2; the classes in [`longhorn`](../longhorn/README.md) choose per app.

## Where it is used

- **Used by**: every app with a PVC on a `longhorn-*` class (through `apps/storage/pvc`, see [`app-storage.md`](../../../../docs/operations/app-storage.md)), the Keycloak database (`longhorn-ha`), and the kopiur backups, which snapshot and copy these volumes.
- **Depends on**: the worker nodes' disks, [`snapshot-controller`](../../kube-system/snapshot-controller/) for `VolumeSnapshot`s, and an S3 backup target (credentials from the 1Password item `longhorn-minio-credentials#<env>` via External Secrets; only `dev`, `prod`, `qa` and `rebuild` set a backup target, in their `envs/<env>/backup-target.yaml`).

## Access

The Longhorn UI is published through the `internal` Gateway under the subdomain `longhorn`.

| env | URL |
| --- | --- |
| `dbg` | [https://dbg-longhorn.dbg.iseja.net](https://dbg-longhorn.dbg.iseja.net) |
| `dev` | [https://dev-longhorn.dev.iseja.net](https://dev-longhorn.dev.iseja.net) |
| `head` | [https://head-longhorn.head.iseja.net](https://head-longhorn.head.iseja.net) |
| `poc` | [https://poc-longhorn.poc.iseja.net](https://poc-longhorn.poc.iseja.net) |
| `prod` | [https://longhorn.prod.iseja.net](https://longhorn.prod.iseja.net) |
| `qa` | [https://qa-longhorn.qa.iseja.net](https://qa-longhorn.qa.iseja.net) |
| `rebuild` | [https://rebuild-longhorn.rebuild.iseja.net](https://rebuild-longhorn.rebuild.iseja.net) |
| `src` | [https://src-longhorn.src.iseja.net](https://src-longhorn.src.iseja.net) |

The route is on the `internal` Gateway, so it is reachable from the LAN only. In the environments that run [`longhorn-auth`](../longhorn-auth/README.md) it ends at a login proxy instead of at the UI ([`longhorn-sso.md`](../../../../docs/identity/longhorn-sso.md)); the others still serve the UI without a login. Hostname scheme: [`reference/environments.md`](../../../../docs/reference/environments.md#domain-and-naming).

## Updates

- **Chart**: `spec.chart.spec.version` in [`base/helmrelease.yaml`](base/helmrelease.yaml). `prod` pins its own copy in [`envs/prod/helm-version.yaml`](envs/prod/helm-version.yaml), so a version PR for `prod` is separate and, being labeled `env:prod`, always waits for a manual merge: [Tracking a version separately per environment](../../../../docs/operations/update-handling.md#tracking-a-version-separately-per-environment).
- Read Longhorn's upgrade notes before a minor bump (engine and volume versions); the pre-upgrade checker job is disabled here.
- **Start the on-demand workers of `dev` and `qa` before merging any version bump of `base/`**, patch releases included: with an old manager pod on a powered-off node the update never finishes ([`node-lifecycle.md`](../../../../docs/operations/node-lifecycle.md#a-longhorn-update-while-an-on-demand-worker-is-off)). Renovate therefore does not automerge the chart ([`longhorn.json5`](../../../../.github/renovate/longhorn.json5)).
- The CSI attacher, provisioner and snapshotter run two replicas in every environment except `dbg` and `src` (one worker each, `envs/<env>/csi-replicacount.yaml`), the resizer one. Longhorn's PodDisruptionBudget for the attacher and provisioner (`minAvailable: 1`) would otherwise block `kubectl drain` of the node they run on. Only a *preferred* anti-affinity spreads the two, so check they are on different nodes before a drain ([#2544](https://github.com/isejalabs/homelab/issues/2544)).
- `dev` and `qa` create a node's default disk only from the label `node.longhorn.io/create-default-disk` (`createDefaultDiskLabeledNodes`, `envs/<env>/default-disk-labeled-nodes.yaml`): the Talos patches in [`terragrunt/_envcommon/vehagn-k8s/talos-patches`](../../../../terragrunt/_envcommon/vehagn-k8s/talos-patches) label every worker, and the large workers on `pve6` (`qa-work-04`, the temporary bulk-import worker, [#2147](https://github.com/isejalabs/homelab/issues/2147), and `dev-work-04`, [#2146](https://github.com/isejalabs/homelab/issues/2146)) get a disk without replicas ([`node-lifecycle.md`](../../../../docs/operations/node-lifecycle.md#a-large-worker-on-a-host-that-is-normally-off-qa-work-04-on-pve6)).

## Operations

| Task | Doc |
| --- | --- |
| Local snapshots, restore an app to a snapshot | [`longhorn-snapshots.md`](../../../../docs/backup/longhorn-snapshots.md) |
| Backup and restore of app data | [`kopiur-backup-restore.md`](../../../../docs/backup/kopiur-backup-restore.md) |
| PVC or volume stuck, orphaned volumes of `Retain` classes | [`troubleshooting-storage.md`](../../../../docs/troubleshooting/troubleshooting-storage.md), [`storage.md`](../../../../docs/architecture/storage.md#reclaimpolicy-retain-and-the-two-step-cleanup-gotcha) |

## Cheat sheet

Replace `<env>` with the environment.

```sh
flux get ks longhorn-core longhorn --context admin@<env>-homelab
kubectl get pods -n longhorn-system --context admin@<env>-homelab

# volumes, replicas and nodes (Longhorn custom resources)
kubectl get volumes.longhorn.io,replicas.longhorn.io -n longhorn-system --context admin@<env>-homelab
kubectl get nodes.longhorn.io -n longhorn-system --context admin@<env>-homelab

# claims and the classes they use
kubectl get pvc -A --context admin@<env>-homelab
kubectl get storageclass --context admin@<env>-homelab
```

## Upstream

- Homepage and documentation: <https://longhorn.io/>, <https://longhorn.io/docs/>
- Source and releases: <https://github.com/longhorn/longhorn>
