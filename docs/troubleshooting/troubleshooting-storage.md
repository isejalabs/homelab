---
status: current
---

# Troubleshooting: storage (PVCs, Longhorn, proxmox-csi)

For whoever's responding to a "volume won't bind" or "volume is degraded" incident — not an introduction to Longhorn vs. proxmox-csi (see [`architecture/storage.md`](../architecture/storage.md) for that) and not app-data backup/restore (see [`kopiur-backup-restore.md`](../backup/kopiur-backup-restore.md) for that).

## 1. A PVC stuck `Pending`

**Check this isn't expected behavior before treating it as stuck.** Every Longhorn `StorageClass` in this repo sets `volumeBindingMode: WaitForFirstConsumer` (see [`storage.md`](../architecture/storage.md#storageclasses--one-driver-several-tradeoff-profiles)) — a freshly created PVC legitimately stays `Pending` until a Pod that actually claims it is scheduled. Check the owning Pod first:

```sh
kubectl get pod -n <namespace> -o wide
```

If the Pod itself is `Pending` (not yet scheduled), that's the real problem to diagnose — Pod scheduling (resources, node affinity/taints), not the PVC. The PVC will bind on its own once the Pod schedules.

If a Pod **is** running/scheduled and the PVC is still `Pending`, get the actual provisioning error:

```sh
kubectl describe pvc <name> -n <namespace>
```

Read the `Events` section at the bottom — a CSI driver that isn't ready, a `storageClassName` typo, or exhausted capacity all show up there, not in the PVC's `status` fields.

### proxmox-csi specifically

Confirm the driver has capacity and is actually running (real example output from [`k8s/infra/csi-proxmox/proxmox-csi/README.md`](../../k8s/infra/csi-proxmox/proxmox-csi/README.md)):

```sh
kubectl get csistoragecapacities -ocustom-columns=CLASS:.storageClassName,AVAIL:.capacity,ZONE:.nodeTopology.matchLabels -A
kubectl get pods -n csi-proxmox
```

Remember proxmox-csi volumes in this repo are **Terragrunt-pinned, not dynamically provisioned** (see [`storage.md`](../architecture/storage.md#proxmox-csi--terragrunt-pinned-volumes-that-survive-a-cluster-rebuild)) — a PVC referencing one by `volumeName` failing to bind is more likely a mismatch between what the PVC expects and what Terragrunt actually created/imported than a transient driver issue. Re-importing a volume into Terragrunt state itself (e.g. after a cluster rebuild) is a bootstrapping task, not a troubleshooting one — see [`terragrunt/README.md`](../../terragrunt/README.md#import-proxmox-volume) for those commands rather than re-deriving them here.

**A `Released` PV with a stale `claimRef` is the single most common cause for these specific volumes.** Because proxmox-csi volumes here are statically named and meant to be *reused* (e.g. `pv-unifi`, `pv-mongodb`), a PV that previously bound to a since-deleted PVC doesn't go back to `Available` on its own — its `spec.claimRef` keeps pointing at that old PVC, and a *new* PVC with a matching `volumeName:` reference can only bind to an `Available` volume, not a `Released` one. Confirm the state:

```sh
kubectl get pv
```

A `STATUS` of `Released` (not `Bound`, not `Available`) on the volume you expect to reuse is the tell. Clear the stale reference to make it `Available` again — **this is the right fix here, unlike case 3 below**: the volume and its underlying Proxmox disk are meant to be kept and reused, not torn down, so don't reach for case 3's `kubectl delete pv`/Terragrunt-state-removal flow on one of these by mistake:

```sh
kubectl patch pv <name> -p '{"spec":{"claimRef": null}}'
```

Then confirm the waiting PVC actually binds (see "Verify the fix actually took" below) before considering it resolved.

## 2. A Longhorn volume degraded or faulted

```sh
kubectl get volumes.longhorn.io -n longhorn-system
```

Check the `ROBUSTNESS` column — **Degraded** means at least one replica is unhealthy but the volume is still serving reads/writes from the remaining healthy replica(s); **Faulted** means none are, which is a real data-availability problem, not just a resilience one. List the individual replicas to see which node/disk is actually unhealthy:

```sh
kubectl get replicas.longhorn.io -n longhorn-system -l longhornvolume=<volume-name>
```

Common underlying causes, in order of likelihood: a node down or cordoned (`kubectl get nodes`), or the node's Longhorn data disk full (`defaultDataPath: /var/mnt/longhorn` per [`storage.md`](../architecture/storage.md#longhorn--ordinary-in-cluster-dynamic-storage) — check with `df -h /var/mnt/longhorn` on that node, e.g. via `talosctl` or a debug pod). Fix the underlying node/disk problem first — Longhorn rebuilds a missing/unhealthy replica automatically once the node or disk it needs is healthy again; there's normally no direct action needed on the `Volume`/`Replica` objects themselves.

## 3. `reclaimPolicy: Retain` leaks — the most common self-inflicted cause

Only `longhorn-ha` and `proxmox-csi` still use `reclaimPolicy: Retain`, deliberately (see [`storage.md`](../architecture/storage.md#reclaimpolicy-retain-and-the-two-step-cleanup-gotcha)) — deleting a PVC or its namespace on those classes never deletes the underlying volume. (A PV provisioned before its class was switched to `Delete` still carries `Retain` until it is patched.) If a volume "should" be free but a new PVC can't claim it, check for an orphaned `PersistentVolume` left behind by an earlier deleted PVC/namespace (e.g. leftover from [`track-branch`](../../.agents/skills/track-branch/SKILL.md) testing on a non-prod environment):

```sh
kubectl get pv
```

For Longhorn, cleanup is a **two-object** job — both the `PersistentVolume` and the matching `volumes.longhorn.io` object need deleting, or the disk space and the Longhorn volume record both leak:

```sh
kubectl delete pv <name>
kubectl delete volumes.longhorn.io <name> -n longhorn-system
```

For proxmox-csi, the equivalent cleanup is the Terragrunt state-removal flow in [`terragrunt/README.md`](../../terragrunt/README.md#prevent-deletion-of-proxmox-volumes), not a plain `kubectl delete` — these volumes are Terragrunt-managed, so removing just the Kubernetes object without updating Terraform state leaves it dangling there instead.

## 4. A kopiur backup stays `Running`, its mover pod in `ContainerCreating`

A `Snapshot` that never reaches `Succeeded` or `Failed` while its mover pod is stuck in `ContainerCreating` for more than a few minutes:

```sh
kubectl get snapshot -n <namespace>
kubectl describe pod -n <namespace> <mover-pod>
```

`FailedAttachVolume` events on the staging PVC (`<snapshot>-src`) naming `data locality strict-local requires the volume and replica to stay on the same node` mean the staging class is still `strict-local`: the clone's replica was placed on a different node than the one the pod was scheduled on, and the attach is denied for good. The staging classes use `dataLocality: best-effort` for exactly this reason ([#2529](https://github.com/isejalabs/homelab/issues/2529), [`app-storage.md`](../operations/app-storage.md#storage-classes)), so check that the class in the cluster has it:

```sh
kubectl get storageclass longhorn-scratch-ext4 longhorn-scratch-xfs -o custom-columns=NAME:.metadata.name,LOCALITY:.parameters.dataLocality
```

An earlier transient `volume is not ready for workloads: volume request cloning data but has not finished copying data` on the same PVC is normal while Longhorn copies the clone and clears by itself; only a persistent attach error is a problem. kopiur does not time such a run out (the mover Job's `activeDeadlineSeconds` is 48 h, and its wedged-pod detection only covers `Unschedulable` pods), so clean it up by hand. The same staging PVC can also leave the pod `Unschedulable` instead (the PV's node affinity points at the node that holds the replica); that is the same cause, because only a volume provisioned as `strict-local` carries that affinity. `just backup::kopiur::reset-staging -e <env> -A` lists every such staging PVC, and with `--apply` it deletes the stuck `Snapshot` (its finalizer removes the staging PVC and the `VolumeSnapshot`); the manual equivalent is `kubectl delete snapshot -n <namespace> <snapshot>`. Then start a fresh backup with `just backup::kopiur::create <app> -n <namespace>` (see [`kopiur-backup-restore.md`](../backup/kopiur-backup-restore.md#clear-stuck-staging-volumes) for what the recipe does and does not touch).

A whole batch of runs hanging at the same time usually has a different cause upstream: while the S3 repository is unreachable, every `Snapshot` waits in `RepositoryNotReady` and they all start at once when it returns.

## Verify the fix actually took

- PVC case: `kubectl get pvc <name> -n <namespace>` shows `Bound`, and the owning Pod actually starts (`kubectl get pod -n <namespace>` → `Running`) — a `Bound` PVC with a Pod still stuck elsewhere means the storage issue is fixed but something else isn't.
- Longhorn case: re-check `kubectl get volumes.longhorn.io -n longhorn-system` shows `ROBUSTNESS: Healthy`, not just that the node/disk problem is gone — a rebuild can take a while after the underlying cause clears.
