---
status: current
---

# Node lifecycle: Talos/Kubernetes upgrades and node replacement

**On this page:** [Upgrade Talos](#1-talos-os-upgrade) · [Staging a multi-step upgrade on one branch](#staging-a-multi-step-upgrade-on-one-branch) · [Upgrade Kubernetes](#2-kubernetes-version-upgrade) · [Replace a node](#3-node-replacement) · [Scale node count](#4-ramping-control-planeworker-node-count-up-or-down) · [Move a node to another Proxmox host](#5-moving-a-node-to-another-proxmox-host) · [Proxmox host reset or hang](#6-proxmox-host-unplanned-reset-or-hang) · [Change the CPU type](#changing-a-vm-setting-that-reboots-the-node-cpu-type) · [Verify](#verify-the-change-actually-took)

How to move one environment from one pinned Talos/Kubernetes version to another, replace a single node, scale a node count up or down, or relocate a node to a different Proxmox host — all in an otherwise-healthy cluster. It also covers what to do after a Proxmox host reset or hung on its own. Not a full cluster rebuild — see [`disaster-recovery.md`](../backup/disaster-recovery.md) for that, and [`architecture/environments.md`](../architecture/environments.md) for what each environment is and why `prod` gets stricter rules (`main`-checkout-only applies, no `track-branch` override) than the others.

Every node is provisioned by Terragrunt/the `terraform-proxmox-talos` module (see [ADR 0001](../decisions/0001-proxmox-and-talos.md)), which has one real consequence for both procedures here: **neither Talos itself nor Kubernetes is upgraded in place the way the upstream tools' own docs describe** — `terraform-provider-talos` doesn't support in-place Talos upgrades at all ([siderolabs/terraform-provider-talos#140](https://redirect.github.com/siderolabs/terraform-provider-talos/issues/140)), and this repo hasn't adopted [tuppr](https://github.com/home-operations/tuppr) yet either (see ADR 0001's Open decisions). What follows is the module's own documented workaround — see the module's [Upgrade Methods](https://github.com/isejalabs/terraform-proxmox-talos/blob/main/docs/upgrade-methods.md) doc for the full, authoritative version (schematic upgrades, VM config changes, module version upgrades, and Cilium/Gateway API/proxmox-csi component upgrades are all covered there too, out of scope for this doc).

## At a glance

| | |
| --- | --- |
| When to use | Moving one environment to another pinned Talos or Kubernetes version, replacing a node, scaling the node count, moving a node to another Proxmox host, or changing a node's datastore, in an otherwise-healthy cluster. For a Kubernetes *minor* use [`k8s-minor-upgrade.md`](k8s-minor-upgrade.md); for a lost cluster use [`disaster-recovery.md`](../backup/disaster-recovery.md) |
| Prerequisites | Terragrunt access for the environment and, for `prod`/`qa`, a `main` checkout (see the [staged-upgrade exception](#staging-a-multi-step-upgrade-on-one-branch)); `talosctl` with a `talosconfig` for the cluster ([`terragrunt/README.md`](../../terragrunt/README.md#talosconfig)); every Longhorn volume `healthy` before a node goes down ([step 4 of the Talos upgrade](#1-talos-os-upgrade)) |
| Steps | [Talos upgrade](#1-talos-os-upgrade), [Kubernetes upgrade](#2-kubernetes-version-upgrade), [node replacement](#3-node-replacement), [scaling](#4-ramping-control-planeworker-node-count-up-or-down), [moving a node](#5-moving-a-node-to-another-proxmox-host), [Proxmox host reset or hang](#6-proxmox-host-unplanned-reset-or-hang). Expected output is recorded where a step has one, for example `0 added, 0 changed, 0 destroyed` after a stale `Node` is deleted |
| Verify | [Verify the change actually took](#verify-the-change-actually-took) |
| Rollback | None documented as a procedure. A Talos upgrade is a per-node VM replacement, and a Kubernetes downgrade is not supported ([`k8s-minor-upgrade.md`](k8s-minor-upgrade.md#4-verify)). [If the datastore was flipped in Terraform anyway](#if-the-datastore-was-flipped-in-terraform-anyway) is the one recorded repair |
| Last exercised | Dated per procedure in the sections below: the Talos rollout `v1.13.11` (2026-10-14), a control-plane move on `dbg` (2026-10-11), `rebuild` and `dev` (2026-10-13), `dev` again (2026-10-29), datastore changes (2026-10-13 to 2026-10-17), Longhorn disk re-registration (2026-10-11 to 2026-10-13). The Proxmox host panic and watchdog settings are applied (2026-11-15) and `iTCO_wdt` binding was seen on a `pve6` reboot, but the reset test failed (the chipset watchdog does not count down on `pve6`) and the watchdog setting was reverted; a deliberate panic on `pve6` (2026-11-15) rebooted the host and left the panic text in the pstore |

## 1. Talos OS upgrade

> Rolling a Talos version out to the fleet? Follow [`talos-upgrade.md`](talos-upgrade.md): it covers the compatibility checks, the Kubernetes window, the version pins and the rollout order around the steps below.

A Talos version bump isn't applied in place — each node's `terraform-proxmox-talos` module config has a per-node `update` flag (`optional(bool, false)`); flipping it to `true` and applying makes that node's VM boot from a newly-downloaded image at the new version, which **destroys and recreates the Talos VM** for that node. A separate "data VM" (holding `EPHEMERAL` and other data disks) is untouched by this, so node-local data survives — conceptually the same guarantee as `talosctl upgrade --preserve=true`, achieved a different way because the provider can't do an in-place upgrade at all.

Every environment's `vehagn-k8s/terragrunt.hcl` already has this flag present-but-commented on every node (e.g. [`terragrunt/non-prod/eu-central-1/dev/vehagn-k8s/terragrunt.hcl`](../../terragrunt/non-prod/eu-central-1/dev/vehagn-k8s/terragrunt.hcl)):

```hcl
"${local.env}-work-01.${local.domain}" = {
  ...
  # update        = true
}
```

> [!WARNING]
> **Upgrade control-plane nodes first, then workers** — this keeps the control plane on the newer, more capable version throughout. One node at a time:

1. Set `image.update_version` (in the environment's `terragrunt.hcl` `cluster`/`image` block) to the target Talos version.
2. **Taint the node before touching Terragrunt** — flipping `update = true` and applying destroys and recreates the VM via Terraform's own `stop_on_destroy`, a hard stop with no graceful Kubernetes-level awareness, the same gap documented in [Node replacement](#3-node-replacement) below. Cordon and drain first so existing pods reschedule onto other nodes cleanly (respecting PodDisruptionBudgets) instead of being killed outright when the VM disappears:

   ```sh
   kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
   ```

   `kubectl cordon` (which `drain` does first, automatically) is literally a taint under the hood (`node.kubernetes.io/unschedulable:NoSchedule`) — this is the same mechanism, not a separate step to remember.

   **`drain` still evicts immediately, leaving a brief gap** until the evicted pod's replacement is scheduled and `Ready` elsewhere — it doesn't wait for a replacement to come up first. The real way to avoid that gap for a workload that can tolerate it: cordon the node (no eviction yet), then `kubectl rollout restart deployment/<name> -n <namespace>` so the Deployment's own `maxSurge` creates a replacement pod on a schedulable node *before* the old one is touched, wait for `kubectl rollout status deployment/<name> -n <namespace>` to confirm it's `Ready`, and only then remove the old pod (`drain` at that point is a fast no-op for that workload, since it's already moved). This needs a second replica to surge to and a storage class that can be mounted from two nodes at once — **neither holds for any workload in this repo today**: every `Deployment` here runs `replicas: 1` (`whoami`, `adguard`, `unifi-controller`, `unifi-mongodb`, even Longhorn's own manager), and the default PVC access mode is `ReadWriteOnce` (see [`app-storage.md`](app-storage.md)), so a second pod couldn't mount the same volume on another node even temporarily. With exactly one instance, moving it means stopping it here and starting it there — a real, if brief, gap that can be minimized (fast image pull, quick readiness probe) but not scheduled away. Accepted as-is for this homelab; revisit only if a workload here ever genuinely needs multiple replicas.

   > [!CAUTION]
   > **This step is not optional — confirmed via real data corruption, not just a theoretical gap.** Observed 2026-10-14 during the `v1.13.11` Talos OS rollout: a node carrying `unifi/mongodb` was upgraded without draining first. The VM's hard `stop_on_destroy` killed `mongod` mid-write; it came back with `"Detected unclean shutdown - Lock file is not empty"`, then a real WiredTiger I/O error (`"Structure needs cleaning"`) and a fatal assertion — the database itself was corrupted, not just briefly unavailable. Longhorn's own volume health reported `robustness: healthy` throughout (it auto-salvaged/remounted fine); the corruption was one layer up, at the application/filesystem level, where Longhorn's health check doesn't look. Recovery needed a full restore from the app's latest kopiur backup (`just backup::kopiur::restore <app> -e <env> -n <namespace>` — see [`kopiur-backup-restore.md`](../backup/kopiur-backup-restore.md)). Skipping drain "to save time" risks exactly this for any single-replica stateful workload.

   > [!NOTE]
   > **On the Longhorn clusters `kubectl drain` can hang** on the `csi-attacher` and `csi-provisioner` pods in `longhorn-system`: their PodDisruptionBudget (`minAvailable: 1`) allows 0 disruptions when only one pod of the Deployment is running or both run on the node being drained, so the eviction is refused forever (observed on every worker of `dev` and `qa`, 2026-12-04/05). Every environment except the single-worker `dbg` and `src` runs two replicas of both ([#2544](https://github.com/isejalabs/homelab/issues/2544)), so there the hang only remains when both pods sit on that node, and in `dbg` and `src` it always applies; check with `kubectl get pdb -n longhorn-system` that `csi-attacher` and `csi-provisioner` show 1 allowed disruption before draining. If one shows 0, cordon the node, delete the pods on it (they are recreated on another node), then drain:
   >
   > ```sh
   > kubectl cordon <node>
   > kubectl -n longhorn-system get pods -o wide --field-selector spec.nodeName=<node> | grep -E 'csi-(attacher|provisioner)'
   > kubectl -n longhorn-system delete pod <csi-attacher-pod> <csi-provisioner-pod>   # the pods the line above lists
   > kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
   > ```
   >
   > Check afterwards that the recreated pods are `Running` on another node. This is not an eviction gap for the pods that matter: the Longhorn CSI sidecars only serve attach and provision calls.

   > [!NOTE]
   > **`drain` can also be refused forever on the Longhorn `instance-manager` pod** (`Cannot evict pod as it would violate the pod's disruption budget`; `prod`, 2026-12-06 and 2026-12-12). Longhorn keeps that pod's PodDisruptionBudget at `0` allowed disruptions while a volume is still attached to the node. Its `longhorn-manager` log names the engines in the way (`<volume>-e-0`):
   >
   > ```sh
   > kubectl -n longhorn-system logs -l app=longhorn-manager -c longhorn-manager --since=5m --tail=-1 | grep 'PDB is blocked'
   > kubectl -n longhorn-system get volumeattachments.longhorn.io <volume> -o jsonpath='{.spec.attachmentTickets}{"\n"}'   # who holds it
   > ```
   >
   > A workload still running on the node is one holder: wait for the drain to move it. A `snapshot-controller` ticket can stay after its pod is gone, even when the snapshot it names no longer exists (seen with `zigbee2mqtt` on 2026-12-12), so waiting may not help. You can then stop `drain` (`Ctrl-C`, the node stays cordoned) and go on with the upgrade or reboot, once all of this holds:
   >
   > - only DaemonSet pods and `instance-manager` are left on the node,
   > - every attached volume is `healthy` (`kubectl -n longhorn-system get volumes.longhorn.io`),
   > - each of them with a replica on this node also has one running on another node (`kubectl -n longhorn-system get replicas.longhorn.io`).
   >
   > A pod pinned to the node with a `nodeSelector` (`zigbee2mqtt` in `prod`) stays `Pending` until you uncordon the node, so keep that time short. The real safety check remains that the volumes return to `healthy` before the next node (step 4 below).

   For a **control-plane node in an environment with more than one control plane**, also have it leave `etcd` cleanly before its VM is destroyed:

   ```sh
   talosctl --nodes <node-ip> etcd leave
   ```

   An environment with a **single control plane** (`dev`, `qa`) has no `etcd` to leave: skip this. The API is down while that node is replaced.

   > [!WARNING]
   > **Check SSH to the Proxmox host right before every apply** (`ssh root@<pve-host> hostname`, with the host the node is on). The `bpg/proxmox` provider needs an SSH agent key for the target host as well as the API (see [Moving a node](#5-moving-a-node-to-another-proxmox-host)). If the agent lapses between the VM destroy and the create (for example a 1Password approval prompt nobody confirms), the apply leaves a **tainted VM without `scsi0`**, and on a single-control-plane environment the API stays down until it is fixed: `dev-ctrl-01` was down about 9 hours overnight (2026-12-04/05). A `hostname` that hangs means an approval prompt is pending. To recover, restore the agent and **rerun the same apply**: it destroys the tainted VM and creates it again.

   > [!CAUTION]
   > **A node with a real `usb_devices` passthrough (e.g. `prod-work-01`'s ConBee II) fails VM re-creation outright**: `error creating VM: received an HTTP 500 response - Reason: only root can set 'usb0' config for real devices` (observed `prod-work-01`, 2026-12-06). The API token this module uses can set `usb0` on an already-existing VM (so routine drift-free applies are unaffected — this is the whole reason the comment next to `usb_devices` in that node's `terragrunt.hcl` exists) but not on initial create, which a full destroy-and-recreate always does. To recover: comment out that node's `usb_devices` locally (never commit the removal — the declared block must stay so Terraform doesn't fight the manually-attached device on the next, driftless apply), re-apply to create the VM, then attach the device by hand as root on the Proxmox host (`qm set <vmid> --usb0 host=<vendor:product>`, the same command the `terragrunt.hcl` comment documents), and finally restore the local edit. Confirm with `terragrunt plan` that it comes back clean once the device is attached.
3. Uncomment `update = true` on the node's entry, run `terragrunt apply`, confirm the node rejoins healthy (`flux get ks -A`/`flux get hr -A` — see [`troubleshooting-flux.md`](../troubleshooting/troubleshooting-flux.md) if anything looks stuck) before moving on. **Uncordon the node after each apply** (`kubectl uncordon <node>`): the replacement VM comes back `Ready,SchedulingDisabled`, because the `Node` object keeps its cordon (observed on every node of `dev` and `qa`, 2026-12-04/05). The first plan in a fresh worktree needs the `-exclude` options from the [Kubernetes runbook's known issues](k8s-minor-upgrade.md#known-issues).

   > [!NOTE]
   > **The apply can end with `cluster health check failed ... context deadline exceeded` while the node is still cordoned.** The last step (`data.talos_cluster_health`) runs the equivalent of `talosctl health`, which includes "all k8s nodes report schedulable", so the cordon alone fails it. It is not a random timeout, and it happened on every replaced node of `dev` and `qa` (`qa-ctrl-02`, `qa-work-01` to `qa-work-04`). This is **not a failed upgrade**: the VM and the machine config were already created, the exit code is 1 and the state is consistent. Uncordon the node, check the cluster with `talosctl health --control-plane-nodes <ctrl-ip>,... --worker-nodes <work-ip>,...` (it passes once nothing is cordoned), then run `terragrunt plan`: it shows no VM or config changes (only the `local_file` noise of a fresh checkout). It looks like the stale-`Node` case in [Node replacement](#3-node-replacement) step 4 but has a different cause: there the departed node's `Node` object still exists, here the new node is cordoned.
4. **If that node carried any Longhorn replicas, check every affected volume's robustness before touching the next node** (`kubectl get volumes.longhorn.io -n longhorn-system`, same command as [`troubleshooting-storage.md`](../troubleshooting/troubleshooting-storage.md#2-a-longhorn-volume-degraded-or-faulted)):
   - A **single-replica** volume (`longhorn-fast`, or the cluster's implicit `longhorn` default) has no redundancy to begin with — it going briefly unavailable while that one node's VM is destroyed and recreated is expected, not a blocker.
   - A **multi-replica** volume (`longhorn-standard`/`-ext4`/`-xfs`, `longhorn-ha`) must be back to `ROBUSTNESS: Healthy` — not just `Degraded` — before taking down the *next* node. This is a hard gate, and it takes time: volumes stayed degraded for 20 to 40 minutes after each worker replacement (`dev` and `qa`, 2026-12-04/05). Moving on while still `Degraded` risks that next node holding another one of the same volume's replicas, which would drop it to zero healthy copies.
   - This isn't about Longhorn's own replica/engine *version* drifting — that's a container image pulled by the Longhorn manager, decoupled from the node's Talos/kernel version, so a Talos upgrade can't cause it to skew between replicas. The actual risk this check guards against is replica *data* going out of sync (a rebuild in progress) while another one of the volume's copies is taken down too — i.e. the ordinary meaning of "wait for `Healthy` before touching the next node," not a version-compatibility concern.
5. Repeat from step 2 for the next node — **leave the previous node(s)' `update = true` in place**, don't revert them in between.
6. Once every node in the environment is on the new version: set `image.version` to match `image.update_version`, remove `image.update_version`, and reset every node's `update` back to `false`/commented-out, then `terragrunt apply` once more. This is the step that actually makes the new version the environment's steady-state baseline rather than a lingering per-node override.

Multiple nodes *can* be flipped and applied together to go faster, but always leave at least one control-plane node and enough workers untouched to keep the cluster serving traffic during the change — per the module's own guidance, don't apply the same change to every node of a kind at once.

**A Talos OS upgrade does not upgrade Kubernetes** — the two are deliberately decoupled (see below). Don't set `cluster.kubernetes_version` as part of this step.

### Staging a multi-step upgrade on one branch

Following the step-by-step above literally (control planes first, one node at a time, finalize last) for an environment with several nodes means several sequential `terragrunt apply`s before the environment reaches its new steady state. The repo's own convention — [apply only from `main`](../../AGENTS.md) — would otherwise mean one PR+merge per node (plus one more for the prep/finalize steps): for `prod`'s 3 control planes + 3 workers, that's 8 separate PRs for what is conceptually one change (moving the environment from version A to version B). Worse, several of those PRs end up reformatting lines the step didn't conceptually touch at all — `tofu fmt`/`terragrunt hcl format` realigns every `=` in a block whenever any key in it changes length (e.g. temporarily unsetting `cluster.talos_machine_config_version`, or temporarily moving the leader-election patch to a per-node `talos_config_patches` entry so each control plane can switch independently — see the module's [Interaction with `talos_machine_config_version`](https://github.com/isejalabs/terraform-proxmox-talos/blob/main/docs/upgrade-methods.md#interaction-with-talos_machine_config_version) doc for why multi-control-plane environments need that), so the PR history fills with wide-looking diffs that are mostly whitespace.

This is sanctioned as the one standing exception to [AGENTS.md's apply-from-`main` rule](../../AGENTS.md): capture the whole upgrade on a single dedicated branch, applying each step directly from that branch, and squash-merge into `main` only once the rollout is fully done. **This is a process rule, not an agent-specific one — a human operator doing this upgrade by hand follows the identical steps**, which is why it lives here (the shared runbook) rather than only in `AGENTS.md`.

1. Branch off current `main`: `git checkout -b chore/<env>-talos-<version>-upgrade`.
2. **Prep commit**: bump `image.update_version` to the target version; if `cluster.talos_machine_config_version` is pinned, unset it for the duration (see the module doc linked above for why); if the environment has more than one control plane and a config patch that has a version-specific variant, move it from the global `talos_config_patches` to each control plane's own per-node `talos_config_patches` entry (still pointing at the pre-upgrade variant — a pure refactor at this point, verify the plan shows no resource changes). Push, open the PR now (so CI validates every commit you push from here on), but don't merge yet.
3. **One commit per node**, control planes first: set that node's `update = true` (and, for a control plane, switch its own `talos_config_patches` entry to the version-specific variant). Push, then `terragrunt apply` **directly from this branch** — the exception in question. Verify the plan is scoped to just that node (and the shared-host image artifact, see the module's `proxmox_download_file` lifecycle note) before applying, and verify cluster/pod health before the next commit. Don't skip ahead even though it's tempting since nothing is merged yet — the whole point is that each step is still independently verified, just not independently merged.
4. **Finalize commit**: converge `image.version` to match `image.update_version`, clear every node's `update` flag, re-pin `cluster.talos_machine_config_version` to the new version if you unset it in step 2, and consolidate any per-node patch back to a single global `talos_config_patches` entry now that every node agrees on the variant. Rebase the branch onto `main` first if anything else landed there while the rollout was in progress (a Renovate PR touching the same file is the likely case), and re-check the plan's scope after rebasing rather than assuming it's still fine. Apply from the branch and confirm the plan converges to a no-op (or only the usual Flux-vs-Terraform namespace drift).
5. Squash-merge the branch into `main`. Since squashing erases the per-node commits from `main`'s history, write the PR description as the step-by-step record instead (which node, in what order, any incident hit along the way) — that's the only place this detail survives once merged.

**Scope of the exception**: this covers exactly this procedure — a staged, node-by-node Talos OS or Kubernetes version rollout. It is not a general license to apply other kinds of changes to `prod`/`qa` from a branch; every other change still goes through the normal PR-before-apply flow. Keep the branch open only for the duration of the rollout itself — don't let it linger once the environment has converged.

## 2. Kubernetes version upgrade

> Moving to the next **minor** (e.g. `1.34` → `1.35`)? Follow [`k8s-minor-upgrade.md`](k8s-minor-upgrade.md) — it covers the compatibility checks, the Renovate pin and the staged rollout around the steps below.

Separate from the Talos OS version, and recommended after every Talos OS upgrade to keep the two aligned (check the [Talos/Kubernetes support matrix](https://docs.siderolabs.com/talos/v1.12/getting-started/support-matrix) first — not every Talos version supports every Kubernetes version). There's no per-node `update` flag for this one; a hybrid imperative-then-declarative approach is used instead, so the rollout is a real rolling upgrade rather than every node upgrading its Kubernetes components in parallel (which would make the control plane briefly unresponsive):

1. Get talosconfig access if you don't already have it (see [`terragrunt/README.md#talosconfig`](../../terragrunt/README.md#talosconfig)), then run the rolling upgrade itself from any control-plane node:

   ```sh
   talosctl --nodes <control-plane-ip> upgrade-k8s --to <new-k8s-version>
   ```

   This upgrades one node at a time automatically (control plane first) and pre-pulls `kubelet`/`kube-apiserver`/`kube-scheduler`/`etcd` images on each node before switching, minimizing downtime.

2. Once that completes, set `cluster.kubernetes_version` to the same version in the environment's `terragrunt.hcl` and run `terragrunt apply` — this reconciles Terraform's own state with what `talosctl` just did, so a later unrelated `terragrunt apply` doesn't try to "correct" the version back.

## 3. Node replacement

For replacing one node (hardware failure, moving to a different Proxmox host) while the rest of the cluster stays healthy — not for a full environment rebuild.

1. **Drain and gracefully remove the departing node first**, before touching Terragrunt — Terraform's own destroy is just a hard Proxmox-level VM stop (`stop_on_destroy = true` in the module, not a graceful Talos/Kubernetes shutdown), so skipping this step risks a stuck `etcd` member (control-plane node) or pods killed without a clean drain:

   ```sh
   talosctl reset --nodes <node-ip> --graceful --reboot
   ```

   A graceful reset cordons the node in Kubernetes, drains its workloads, and — for a control-plane node — leaves the `etcd` cluster cleanly, before wiping and shutting down. Same eviction-gap caveat as [Talos OS upgrade](#1-talos-os-upgrade) above applies here too — this drains immediately rather than waiting for a replacement elsewhere. Confirm a control-plane node actually left `etcd` before proceeding:

   ```sh
   talosctl --nodes <any-remaining-control-plane-ip> etcd members
   ```

2. **Edit the environment's `terragrunt.hcl`** `nodes` map: remove the departing node's entry (or update its `host_node`/`ip`/`vm_id` in place if it's staying at the same logical slot but moving to different physical hardware), then add the replacement's entry. Reuse the same map key and `vm_id` for a straight swap in the same slot; pick an unused `vm_id` from the environment's own `70081<id><n>` range (see [`reference/environments.md#environment-id`](../reference/environments.md#environment-id)) if adding a genuinely new slot instead.
3. `terragrunt apply` — this provisions the new VM, installs Talos, and the node joins the cluster automatically. No manual Cilium BGP configuration is needed: `CiliumBGPClusterConfig` selects peers by node label/role, not by a static per-node list (see [ADR 0008](../decisions/0008-cilium-bgp.md)), so a new node matching the existing `nodeSelector` peers automatically once it's up.
4. **If `terragrunt apply` errors on `cluster health check failed` / `unexpected nodes with IPs [...]` even though the destroy itself clearly succeeded** (confirmed live, 2026-10-11): the departed node's VM is gone from Proxmox, but its Kubernetes `Node` object doesn't get removed automatically just because the underlying machine did — the module's own post-apply `talos_cluster_health` check fails on that stale, unreachable peer. Confirm with `kubectl get nodes` (the departed node shows `NotReady`), delete it (`kubectl delete node <name>`), then re-run `terragrunt apply` — it converges cleanly (`0 added, 0 changed, 0 destroyed`) once the stale object is gone. This isn't a sign the node removal failed; the infrastructure change already took, this is purely the health check being pickier than a plain destroy.
5. **Clean up Longhorn's record of the departed node**, if it ran any Longhorn replicas — Longhorn doesn't always remove its own `nodes.longhorn.io` object just because the underlying Kubernetes `Node` is gone, and a replacement node comes up with a **new, empty Longhorn disk**: Longhorn then reports `DiskFilesystemChanged` for it and does not use it. Replicas that lived on the old disk are gone; Longhorn rebuilds them onto *other* nodes only while it has a schedulable node left for each. Follow [Longhorn disk of a replaced or moved worker](#longhorn-disk-of-a-replaced-or-moved-worker) below, and confirm `ROBUSTNESS: Healthy` before considering the replacement done (see [`troubleshooting-storage.md`](../troubleshooting/troubleshooting-storage.md#2-a-longhorn-volume-degraded-or-faulted) for checking replica health).

## 4. Ramping control-plane/worker node count up or down

Temporarily or permanently changing how many nodes an environment runs — e.g. adding a second control-plane node for a bit of HA headroom during other maintenance, or scaling workers up for a one-off capacity need. This is the module's general-purpose "cluster scaling" mechanism (adding/removing entries from the `nodes` map); node replacement (above) and moving a node to another host (below) both build directly on it.

- **Ramp up**: uncomment or add a node entry (any unused slot in the environment's `70081<id><n>` range) and `terragrunt apply`. For a **control-plane** node specifically, the module's own `talos_cluster_health` check gates the apply on the new node actually joining `etcd` and reporting healthy before it returns — confirmed live (`dbg`, 2026-10-11): adding a second control-plane node to an existing single-control-plane environment this way took about 40s end to end (VM creation + Talos bootstrap + join), with no manual intervention needed. Verify directly afterward anyway (`kubectl get nodes`, `talosctl etcd members`).
- **Ramp down**: follow [Node replacement](#3-node-replacement) steps 1, 2 and 4 above (drain + graceful `etcd leave` first, then remove the entry and apply) — ramping down is just a replacement with no new node added afterward. Watch for the same stale-`Node`-object gotcha (step 4 there) if `terragrunt apply` complains about cluster health after a successful-looking destroy.

## 5. Moving a node to another Proxmox host

Relocating a node's physical placement (`host_node` in its `terragrunt.hcl` entry) without changing its logical identity otherwise — distinct from [node replacement](#3-node-replacement), which swaps the node itself (new name/IP/VM ID), though the two procedures overlap heavily for a control-plane node.

This is also distinct from changing only a node's **`datastore`** (storage pool) with `host_node` left unchanged: a plain flip is an in-place move attempt that fails for the data-VM disks, see [Changing the datastore of a node](#changing-the-datastore-of-a-node) for what to do instead ([#1615](https://redirect.github.com/isejalabs/homelab/issues/1615) has the homelab context).

- **Worker node**: change `host_node` in place on the existing entry and `terragrunt apply`. This is a **destroy and recreate** (never a live migration): the Talos VM *and* its data VM, with the Longhorn disk, are created new and empty on the target host. That is no HA concern for the cluster itself, but it **is** for Longhorn: the node loses every replica it held, and its Longhorn disk needs to be re-registered, see [Longhorn disk of a replaced or moved worker](#longhorn-disk-of-a-replaced-or-moved-worker). Move one worker at a time.
- **Control-plane node in a single-control-plane environment**: changing `host_node` in place would mean destroying and recreating the *only* control-plane node directly — a full control-plane outage for the duration, and real quorum risk if anything goes wrong mid-move. The safe path, **confirmed working end to end** (`dbg`, moving its sole control-plane from `pve6` to `pve1`, 2026-10-11):
  1. Add a second, interim control-plane node on the target host (per [Ramp up](#4-ramping-control-planeworker-node-count-up-or-down) above) and confirm it's healthy and in `etcd`.
  2. Gracefully retire the original (per [Node replacement](#3-node-replacement) steps 1, 2 and 4 — drain, `etcd leave`, remove its entry, apply, clean up the stale `Node` object if needed).

  This keeps the environment on 2 control-plane nodes only for the brief overlap window, never on zero, and avoids quorum risk entirely. It does **not** need a temporary second-controlplane-node workaround for etcd bootstrapping reasons — `terraform-proxmox-talos` v6.0+ already supports upgrading/changing a single-control-plane cluster without one (see the module's [Upgrade Methods](https://github.com/isejalabs/terraform-proxmox-talos/blob/main/docs/upgrade-methods.md#steps-to-upgrade-talos-os) doc) — the interim node here is purely about avoiding a control-plane outage window, not a technical requirement of the tooling.

  **Two real blockers found while verifying this, worth knowing about rather than mistaking for a fundamental limitation**: neither was the control-plane VIP being unreachable, nor skipping the `etcd leave` step (both were suspected going in) —
  - The `bpg/proxmox` Terraform provider needs direct SSH access (not just the Proxmox API) to the *target* Proxmox host for some disk operations when creating the new VM — if the session's `ssh-agent` has no key authorized there, VM creation fails with `unable to authenticate user "root" over SSH`, even though everything else (API calls, Talos bootstrap) would have worked fine. If the key lapses *between* the destroy and the create of a replacement, the apply leaves a tainted VM and a single-control-plane environment has no API until the same apply is rerun: check `ssh root@<pve-host> hostname` before every apply (see [Talos OS upgrade](#1-talos-os-upgrade) step 2).
  - The stale-`Node`-object gotcha from [Node replacement](#3-node-replacement) step 4 applies here identically when retiring the original node.

  **Verified again on `rebuild` and `dev`** (2026-10-13), each time with an interim `ctrl-02` on `pve4` (the standard location of any `-02` node), then the original `ctrl-03` moved to `pve6` (the interim node is retired the same way; `dev` additionally got the etcd disk on another datastore this way, see [Changing the datastore of a node](#changing-the-datastore-of-a-node)):
  - The stale-`Node` gotcha is not optional: the apply that removes the retired node **always fails** the first time with `cluster health check failed`. Delete the `Node` (`kubectl delete node <name>`) and run `terragrunt plan` / `apply` again, it then converges.
  - `talosctl etcd members` before `etcd leave` and after: the retiring node must be the only entry that disappears. Run `etcd leave` on the node that leaves.
  - Re-adding a node with the *same* name, IP and VM ID after retiring it works: the destroy removes the data VM as well, so there is no leftover disk (checked on `dev`: nothing remains on the old storage).
  - Adding a control-plane node makes Talos re-apply the machine config on the workers; the CRI restarts there and Longhorn volumes on a worker can flap `attached`/`unknown` for about 5 minutes (`rebuild`, 2026-10-13). Wait until all attached volumes are `healthy` before the next step.
  - **Verified a third time on `dev`** (2026-10-29, `ctrl-03` from `pve5` to `pve1`, no interim `-02` node): the new control plane can simply be the permanent one. Add `dev-ctrl-01` (placement pattern `-01` on `pve1`), retire `dev-ctrl-03`, done in one swap, under an hour of wall time including the retries below. Things that showed up:
    - After the retire apply stopped the VM, Proxmox' `DELETE` through the API proxy `pve4` returned `EOF` (`error deleting VM`), although the VM was stopped and no destroy task had started. Plan and apply again is enough.
    - With the stale `Node` still present, even `terragrunt plan` (not only the apply) blocks for 10 minutes in `data.talos_cluster_health` and ends with `Cannot apply incomplete plan`. Delete the `Node` as soon as the VM is stopped (`kubectl delete node <name>`), then plan and apply.
    - The module picks the first control plane (by name) as the Talos endpoint, so `ctrl-01` replaces `10.7.8.133` as endpoint in `talos-config.yaml`. `talosctl config merge` does not replace an existing context but renames the incoming one (`dev-homelab-1`) and keeps the old, now dead one: switch to another context, `talosctl config remove dev-homelab`, merge again.
    - In Checkmk, node hosts live in the folders `/k8s/nodes` and `/k8s/nodes/offline`; the new control plane's host only has to be moved out of `offline` and the retired one into it (see [`reference/environments.md`](../reference/environments.md#the-prod-site-also-queries-the-clusters)). The REST user of the Terraform modules lacks the permission "Move existing hosts".
  - **Changing the storage (`datastore`) of an existing node**: not in place, see [Changing the datastore of a node](#changing-the-datastore-of-a-node).

### Changing the datastore of a node

The storage a node's disks live on is set per node by `datastore` (workers: `local.datastore`, control planes: `local.ctrl_datastore`, both defaulting to `local-enc` from `terragrunt/_envcommon/vehagn-k8s.hcl`). The block size of a zvol is fixed at creation, so a different block size means a different storage. The 4K storage `local-zfs-4k` was tried for etcd and is not used any more: the A/B test in [#1615](https://redirect.github.com/isejalabs/homelab/issues/1615) measured about 11 to 12% *more* physical write amplification than with 16K, so control planes go back to the default (`local-enc`, 16K) with this procedure.

> [!CAUTION]
> **Do not just change `datastore` on an existing node and apply.** That is planned as an in-place update. Proxmox moves the disks the Talos VM owns (OS disk, cloud-init), but refuses the EPHEMERAL/attached disks of the data VM (`Cannot move ... it is not owned by this VM!`, [isejalabs/terraform-proxmox-talos#258](https://redirect.github.com/isejalabs/terraform-proxmox-talos/pull/258), reproduced in both directions on `dbg-work-03`) and leaves a half-moved node behind. Always replace the node's disks instead; both paths below create fresh disks on the new storage and are verified.

- **Control-plane node: through an interim control-plane node** (verified on `dev`, `local-enc` to `local-zfs-4k`, 2026-10-13/14, no etcd downtime; the other direction works the same, the original node also moved from `pve5` to `pve6` on the way). Same procedure as the [control-plane move](#5-moving-a-node-to-another-proxmox-host) above, with the new storage in the entries:
  1. Add the interim node (for example `ctrl-02` on `pve4`) with `datastore = local.ctrl_datastore` set to the **new** storage. Keep the `datastore` of the original node **unchanged** while doing this, otherwise the same plan tries to move its disks and fails. Apply, check `kubectl get nodes` and `talosctl etcd members` show both.
  2. Drain the original node, `talosctl etcd leave` on it, remove or comment out its entry, apply. The first apply fails the health check because of the stale `Node` (see [Node replacement](#3-node-replacement) step 4): `kubectl delete node <name>`, run `terragrunt plan`/`apply` again.
  3. Add the original node again (same name, IP and VM ID are fine, the destroy removed its data VM) with the new storage, apply, wait for it to join `etcd`.
  4. Retire the interim node the same way as in step 2.
- **Worker node: replace both VMs** (verified on `dbg-work-03`, `local-zfs-4k` to `local-enc`, 2026-10-14). Set the new `datastore` in the entry, then plan and apply with the Talos VM and the data VM named for replacement:
  ```sh
  terragrunt plan -out=tfplan \
    -replace='module.talos.proxmox_virtual_environment_vm.this["<node-fqdn>"]' \
    -replace='module.talos.proxmox_virtual_environment_vm.data_vm["<node-fqdn>"]'
  terragrunt apply tfplan
  ```
  Check in the plan that only that node's VM, data VM and machine configuration are replaced. The node comes back **empty** (the Longhorn disk included), so treat it like a [moved worker](#longhorn-disk-of-a-replaced-or-moved-worker): evict and drain before (drain's cordon survives, `kubectl uncordon` afterwards), re-register the Longhorn disk after, one worker at a time. A cluster without Longhorn data (for example `dbg`) needs none of that.
- **If the data must survive in place** (no replacement possible): the manual, out-of-band `qm set` repoint documented in the module's [storage docs](https://github.com/isejalabs/terraform-proxmox-talos/blob/main/docs/storage.md#changing-the-datastore-of-an-existing-node--ownership-limitation-on-attached-disks). Not used so far; Terraform state and Proxmox must agree afterwards, so check with a plan.

**Check afterwards:** `pvesm list <storage>` on the Proxmox host shows the node's volumes (OS disk, cloud-init, the data VM's disk `<vmid>0`) on the new storage and nothing is left on the old one; for a block size change `zfs get volblocksize <pool>/<volume>` shows the expected value; `terragrunt plan` shows no infrastructure changes (only the usual in-place namespace updates).

#### If the datastore was flipped in Terraform anyway

A plain `datastore` flip fails at the data VM's disks (see above) and leaves a half-moved node. Observed on `rebuild-ctrl-03` (2026-10-15, `local-zfs-4k` back to `local-enc`), VM `7008173`, data VM `70081730`, both stopped:

- Talos VM: `ide2` (cloud-init) on `local-enc`, `scsi0` (OS disk) and `scsi1` (data disk) still on `local-zfs-4k`.
- Data VM: `scsi0` on `local-enc` (moved copy, created at the move), while the Talos VM's `scsi1` still points to the `local-zfs-4k` copy, which the node actually ran with. `pvesm list` shows `vm-70081730-disk-0` on both storages.
- `terragrunt plan` wants to move the OS disk (`local-zfs-4k` to `local-enc`) and start the VM.

The generic guideline, with the choice between keeping the copy on the new datastore (variant A) or the live copy (variant B), is in the module doc [Recovering a node with a flipped datastore](https://github.com/isejalabs/terraform-proxmox-talos/blob/main/docs/storage.md#recovering-a-node-with-a-flipped-datastore) (to be merged with [isejalabs/terraform-proxmox-talos#278](https://redirect.github.com/isejalabs/terraform-proxmox-talos/pull/278)). Which copy: the moved copy on `local-enc` was made at 15:41 while the node was still running, the node was shut down gracefully about 50 seconds later, so the copy lags by that last minute. `rebuild` has a single control plane, so variant B (keep the live copy) is the safe choice here. The commands with the real values, run on `pve6`:

```sh
qm config 7008173 > /root/qm-7008173.before; qm config 70081730 > /root/qm-70081730.before
# 1. drop the lagging copy on local-enc
qm set 70081730 --delete scsi0
qm unlink 70081730 --idlist unused0 --force 1
# 2. attach the live copy (local-zfs-4k) to the data VM
qm set 70081730 --scsi0 'local-zfs-4k:vm-70081730-disk-0,aio=io_uring,backup=1,cache=writethrough,discard=on,iothread=1,replicate=1,size=6G,ssd=1'
# 3. move it through its owner, source stays as unused0
qm disk move 70081730 scsi0 local-enc
# 4. point the Talos VM at the moved volume
qm set 7008173 --scsi1 'local-enc:vm-70081730-disk-0,aio=io_uring,backup=1,cache=writethrough,discard=on,iothread=1,replicate=1,size=6G,ssd=1'
```

Then `terragrunt apply` for `rebuild` (it moves the OS disk, which the Talos VM owns, and starts the VM; run `kubectl uncordon` if the node was drained), wait for `Ready`, check `pvesm list local-enc` / `local-zfs-4k` and a clean `terragrunt plan`, and only then free the old copy: `qm unlink 70081730 --idlist unused0 --force 1`.

**Verified 2026-10-17 on `pve6`:** At the start of verification, the repair commands 1–4 and the `rebuild` apply were already reflected in the live configs, so they were not replayed: VM 7008173 was running with its OS disk and data disk on `local-enc`; data VM 70081730 was stopped with `scsi0` on `local-enc` and the former `local-zfs-4k` disk as `unused0`. All four Kubernetes nodes reported `Ready`. The targeted `terragrunt plan -target='module.talos'` reported no changes; a full plan in this fresh checkout is blocked by the intentionally absent, gitignored sealed-secrets certificate/key pair (see [`terragrunt/README.md`](../../terragrunt/README.md), which documents targeted planning for this case). After those checks, `qm unlink 70081730 --idlist unused0 --force 1` removed the old copy: `pvesm list` now shows `vm-70081730-disk-0` only on `local-enc`, no entry on `local-zfs-4k`, and all four Kubernetes nodes remained `Ready`.

### A large worker on a host that is normally off (`qa-work-04` on `pve6`)

For the bulk import of the Immich size test ([#2147](https://github.com/isejalabs/homelab/issues/2147)) `qa` has a fourth worker, `qa-work-04` on `pve6` (4 vCPU and 8 GiB: the CPU is what counts for the import, and `pve6` has 8 threads and 32 GB for the VMs of a `rebuild` or `src` environment that runs next to it; 32 GB system disk, `10.7.8.127`, VM `7008127`). `pve6` is normally powered off, so the day-to-day `qa` must work without this node. Whether it stays permanently depends on the result of the size test ([#2148](https://github.com/isejalabs/homelab/issues/2148)); if not, it is ramped down (see above) when the bulk import is done.

- **Apply with `pve6` running.** The VM is created on the host, so power `pve6` on first (and check that the three voters are quorate, [Proxmox cluster quorum](proxmox-cluster-quorum.md)); `terragrunt apply` from `main`, as for every `qa` change.
- **Soft taint.** The node registers with `bulk-import=true:PreferNoSchedule` ([`talos-patches/bulk-worker-1.14.yaml`](https://github.com/isejalabs/homelab/blob/main/terragrunt/_envcommon/vehagn-k8s/talos-patches/bulk-worker-1.14.yaml)), so regular pods only land there when nothing else fits. It is soft on purpose: a hard taint would also keep Longhorn, Cilium and the CSI plugins off the node, and then it could not join. A pod that should run there (the Immich server during the bulk import) tolerates the taint and selects the node.
- **No Longhorn replicas on it, declaratively.** The module creates the Longhorn disk on every worker, and Longhorn would schedule replicas onto it, so volumes would depend on a host that is off most of the time. In `qa` Longhorn's setting `createDefaultDiskLabeledNodes` is on ([`longhorn-core`](https://github.com/isejalabs/homelab/blob/main/k8s/infra/longhorn-system/longhorn-core/envs/qa/default-disk-labeled-nodes.yaml)), which makes a node's [default disk](https://longhorn.io/docs/1.12.0/nodes-and-volumes/nodes/default-disk-and-node-config/) depend on its label. All workers carry `node.longhorn.io/create-default-disk: "true"` (a worker-wide patch, [`longhorn-default-disk-label-1.14.yaml`](https://github.com/isejalabs/homelab/blob/main/terragrunt/_envcommon/vehagn-k8s/talos-patches/longhorn-default-disk-label-1.14.yaml)), so a replaced worker still gets its disk. The new node carries `config` and an annotation with one disk that has `allowScheduling: false`: the disk exists and volumes can be attached on the node, but no replica is placed on it. Longhorn reads label and annotation only when it first registers the node. If it did not (the disk shows `Schedulable` in `kubectl -n longhorn-system get nodes.longhorn.io qa-work-04.test.iseja.net -o yaml`), switch the scheduling off by hand and report it, the `<disk-id>` is the one in that output:
  ```sh
  kubectl -n longhorn-system patch nodes.longhorn.io qa-work-04.test.iseja.net --type merge \
    -p '{"spec":{"disks":{"<disk-id>":{"allowScheduling":false}}}}'
  ```
- **Powering `pve6` off.** The VM stops with the host (`on_boot`, `down_delay` 600 s, Talos drains the node before it shuts down), and the node is `NotReady` while the host is off. Monitoring: put the node in a downtime, or it alerts every time.
- **Longhorn version updates need the node on.** See [A Longhorn update while an on-demand worker is off](#a-longhorn-update-while-an-on-demand-worker-is-off).
- **To be confirmed on first use:** that the taint, the label and the annotation are applied at registration (`kubectl get node qa-work-04.test.iseja.net -o jsonpath='{.spec.taints}{.metadata.labels}{.metadata.annotations}'`), that Longhorn created the disk without scheduling, that the module accepts the additional `KubeNodeConfig` documents next to its own (the plan renders the machine configuration), that the label on the three existing workers changes nothing there, and the drain at shutdown.

### An on-demand worker for development (`dev-work-04` on `pve6`)

`dev` has a fourth worker, `dev-work-04` on `pve6` (`10.7.8.137`, VM `7008137`; like the other `dev` workers except for 6 GiB of memory instead of 4), for application development that needs more memory than the 4 GiB workers have, currently Immich ([#2146](https://github.com/isejalabs/homelab/issues/2146): a test upload exhausted the memory of two `dev` workers). It is built like [`qa-work-04`](#a-large-worker-on-a-host-that-is-normally-off-qa-work-04-on-pve6), with these differences:

- **No autostart.** `on_boot = false` on the node (module `v7.8.0` or later; the cluster-wide `on_boot` stays `true` for the other `dev` nodes). The VM does not start when `pve6` boots; start it when needed (Proxmox UI, `qm start 7008137`, or with the whole environment with [`just proxmox::vm::start -e dev`](proxmox-vm-power.md), which includes it).
- **Soft taint** `on-demand=true:PreferNoSchedule` ([`talos-patches/on-demand-worker-1.14.yaml`](https://github.com/isejalabs/homelab/blob/main/terragrunt/_envcommon/vehagn-k8s/talos-patches/on-demand-worker-1.14.yaml)), and no Longhorn replicas: `createDefaultDiskLabeledNodes` is on in [`longhorn-core`](https://github.com/isejalabs/homelab/blob/main/k8s/infra/longhorn-system/longhorn-core/envs/dev/default-disk-labeled-nodes.yaml) and the three other workers carry the label `true`, as in `qa`. Check the disk after the first join as for `qa-work-04`.
- **A full `terragrunt plan` or `apply` of `dev` needs `pve6` on and the VM running**: the module reads every VM and its `talos_cluster_health` check expects every worker to be healthy. An apply also starts a stopped VM. Shut it down again afterwards if it is not needed.
- **Longhorn version updates need the node on**, as for `qa-work-04`: [A Longhorn update while an on-demand worker is off](#a-longhorn-update-while-an-on-demand-worker-is-off).
- **While it is off** the node is `NotReady`, pods that select it stay `Pending`, and DaemonSets report one pod unavailable. Monitoring: put the node in a downtime, or it alerts.
- **Memory of `pve6` (32 GB)** is shared with the `rebuild`, `qa-work-04`, `src`, `poc` and `dbg` VMs. `rebuild` (10 GiB), `qa-work-04` (8 GiB) and `dev-work-04` (6 GiB) already make 24 GiB, so do not run another of these clusters next to all three.
- **Confirmed on 2026-11-29** (first join): `qm config 7008137` shows `onboot: 0`, the node carries the taint, the label and the disk annotation, Longhorn created the disk with scheduling off and no replica on it, the three other workers got their label without a reboot, and a second plan of the Talos module was empty. **Not yet seen:** the behaviour of a full plan while `pve6` is off.

**First apply** (or a rebuilt node), with `pve6` on: `kubectl -n longhorn-system get settings.longhorn.io create-default-disk-labeled-nodes` has to show `true` before the node registers; it reaches `dev` through Flux once `dev` tracks a branch that contains it. Then apply, which adds the VM and adds the disk label to the machine configuration of the three other workers. On 2026-11-29 the node was applied from the not-yet-merged branch while `dev` tracked another one, so the setting was set by hand first (`kubectl -n longhorn-system patch settings.longhorn.io create-default-disk-labeled-nodes --type merge -p '{"value":"true"}'`).

### A Longhorn update while an on-demand worker is off

A Longhorn version update, a patch release included, cannot finish while a node that still runs an old `longhorn-manager` pod is off. Kubernetes cannot confirm that the pod has stopped, so it stays `Terminating`, and every new manager waits 10 minutes for it ([`upgrade.go`](https://github.com/longhorn/longhorn-manager/blob/v1.13.1/upgrade/upgrade.go#L340-L362)), then exits with `timed out while waiting for old Longhorn manager pods to be fully removed` and starts over. The CSI pods crash-loop meanwhile. It does not resolve on its own: in `dev` the 1.13.0 to 1.13.1 update of 2026-12-21 stayed like this for 5 days, until `dev-work-04` was booted ([#2716](https://github.com/isejalabs/homelab/issues/2716)).

**Before merging a Longhorn version PR** that changes [`longhorn-core/base`](../../k8s/infra/longhorn-system/longhorn-core/base/helmrelease.yaml), start the on-demand workers of `dev` and `qa` (`pve6` on first, then `qm start 7008137` and `qm start 7008127`), and wait until they are `Ready`. Keep them on until every `longhorn-manager` pod of both clusters runs the new image. Renovate does not automerge these PRs and puts this step into their description.

**Recovering a stuck update.** Find the old pod, the one on the `NotReady` node:

```sh
kubectl -n longhorn-system get pods -l app=longhorn-manager -o wide
```

1. **Boot the node** (preferred). The update then finishes by itself. Shut the node down again afterwards.
2. **Only if the node cannot be booted:** force-delete that one pod.
   ```sh
   kubectl -n longhorn-system delete pod <longhorn-manager-pod> --grace-period=0 --force
   ```
   Confirm first that the VM is stopped (`qm status <vmid>` on `pve6`, or the host is off). A force delete removes the pod object without any confirmation from the node, so on a node that is only unreachable the old manager would keep running next to the new ones. **This is not a documented Longhorn procedure, and it has not been tried here.** Longhorn's [node failure page](https://longhorn.io/docs/1.13.1/high-availability/node-failure/) covers force deletion only for StatefulSet and Deployment pods, and its [upgrade pages](https://longhorn.io/docs/1.13.1/deploy/upgrade/) do not mention this case. That it unblocks the update is read from the source: the wait looks only for `longhorn-manager` pods with another image, and the pod that the DaemonSet creates in its place already has the new one.

Then check that the managers and CSI pods are `Running` and that the `longhorn` HelmRelease is `Ready` (`flux get hr -n longhorn-system`).

### Longhorn disk of a replaced or moved worker

Observed 2026-10-11/13 when the `*-work-03` nodes of `dev`, `qa` and `prod` were moved from `pve6` to `pve5`: the data VM's zvols were created new (the Longhorn disk held 0.7 MB to 323 MB afterwards), Longhorn kept its old record of the disk, found a different disk UUID and marked the disk `Ready=False, DiskFilesystemChanged` (`kubectl get nodes.longhorn.io -n longhorn-system -o yaml`, `status.diskStatus`). Nothing recovers by itself: replicas stay at the reduced count (`ROBUSTNESS: degraded`, `numberOfReplicas` 3 for `longhorn-ha` cannot be satisfied with the node out) until the disk is re-registered. Steps, to be done for **each moved worker, one at a time**. The full procedure, including the eviction step before the move, has since been verified exhaustively by moving `rebuild`'s cluster nodes.

**Before the move**

1. All volumes `healthy`: `kubectl get volumes.longhorn.io -n longhorn-system`. Do not start while anything is degraded.
2. Check the free space of the *other* nodes (`status.diskStatus.*.storageAvailable` of `nodes.longhorn.io`) against what the leaving node holds (`scheduledReplica`); the disks are only 20-30 GB. A 3-replica volume (`longhorn-ha`) cannot place its third replica on a 3-worker cluster once one node is out, so it stays degraded for the duration; decide that consciously (these hold the important data, for example `powerdns`).
3. Stop scheduling on the node's disk and ask Longhorn to evict its replicas (Longhorn UI: Node → Edit node and disks, or `spec.disks.<id>.allowScheduling: false` and `evictionRequested: true`), wait until the evictable volumes are `healthy` again and their replicas have left the disk. Volumes with as many replicas as there are workers (for example `powerdns` with 3 on 3 workers) keep their replica on the node: there is nowhere to rebuild it, so it disappears with the move and the volume runs `degraded` until the disk is re-registered. Eviction briefly attaches detached volumes (the `kopiur-cache-*` ones); they detach again afterwards (verified on `rebuild`, 2026-10-13).
   Then drain the node (`kubectl drain <node> --ignore-daemonsets --delete-emptydir-data`).

**After the move** (the new node is `Ready` in Kubernetes)

4. A worker moved in place keeps its Kubernetes `Node` object, so the cordon of the drain survives the move: `kubectl uncordon <node>` (the node shows `Ready,SchedulingDisabled` otherwise). Do this **as soon as the node is `Ready`, while `terragrunt apply` is still waiting**, or before re-running it: the module's `talos_cluster_health` check includes "all k8s nodes to report schedulable" and otherwise fails after 10 minutes with just `cluster health check failed ... context deadline exceeded` (confirmed on `rebuild`, 2026-10-13; `talosctl health --control-plane-nodes <ip> --worker-nodes <ips>` names the failing check).
5. The Longhorn node object still exists with the old disk record. Longhorn refuses to delete a disk that is still schedulable ("Please disable the disk ... and remove all replicas and backing images first"), so disable it first, then remove the entry and add the same path again (no replicas or backing images may be on it; the eviction before the move ensured that, and on a freshly recreated node there are none):
   ```sh
   kubectl -n longhorn-system patch nodes.longhorn.io <node> --type merge \
     -p '{"spec":{"disks":{"<disk-id>":{"allowScheduling":false}}}}'     # e.g. default-disk-082000000000
   kubectl -n longhorn-system patch nodes.longhorn.io <node> --type merge \
     -p '{"spec":{"disks":{"<disk-id>":null}}}'
   until kubectl -n longhorn-system patch nodes.longhorn.io <node> --type merge \
     -p '{"spec":{"disks":{"<disk-id>":{"path":"/var/mnt/longhorn","diskType":"filesystem","allowScheduling":true,"evictionRequested":false}}}}'; do sleep 3; done
   ```
   The last command has to be retried: right after the removal Longhorn's webhook answers `spec and status of disks on node <node> are being syncing and please retry later` (confirmed on `qa`, 2026-10-13), hence the `until ... do sleep` loop.
   (the same can be done in the Longhorn UI). Check that `Ready` and `Schedulable` are `True` for the disk.
6. Longhorn rebuilds the missing replicas onto the new disk. Wait until every volume is `healthy` again (`status.rebuildStatus` of the engine shows the progress) **before moving the next node**.
7. Housekeeping that showed up: a corrupted cache volume of kopiur (`kopiur-cache-<app>`, filesystem errors at mount) keeps its backup pod in `ContainerCreating`; the cache is disposable. Delete the stuck kopiur `Snapshot` (job, pod and the temporary `<app>-<timestamp>-src` volume go with it), the cache PVC, its retained PV and the Longhorn volume; kopiur recreates the cache and runs the next backup.

## Changing a VM setting that reboots the node (CPU type)

A change of the CPU type (`cpu_type` in a node's entry), unlike a Talos upgrade, updates the VM in place: Terraform changes the setting and the `bpg/proxmox` provider reboots the VM itself. No Kubernetes drain happens first, and **a plain `terragrunt apply` does this to every changed node at the same time**.

Do not do that where the cluster matters. On `dev` (2026-12-06, all five nodes at once, [#2580](https://github.com/isejalabs/homelab/issues/2580)) the Longhorn volumes went `faulted` and were unusable for about 8 minutes, longer than the reboots, because the Longhorn manager of the last node could not start for 6 minutes (Cilium refused its pod with `429 putEndpointIdTooManyRequests`). Longhorn salvaged the replicas itself and all volumes were `healthy` 20 minutes after the apply started; the Postgres databases ran crash recovery.

Roll it out one node at a time instead:

1. For a worker, drain it (see [step 2 of the Talos upgrade](#1-talos-os-upgrade), including the notes on Longhorn's PodDisruptionBudgets).
2. Apply only that node's VM. Target the VM resource alone: `talos_machine_configuration_apply` depends on all VMs, so targeting it pulls every node into the plan. Read the plan before applying it.

   ```sh
   terragrunt plan -target='module.talos.proxmox_virtual_environment_vm.this["<node>"]' -out=<scratch>/node.tfplan
   terragrunt apply <scratch>/node.tfplan
   ```

3. Wait for the node to be `Ready`, uncordon it, and wait for all Longhorn volumes to be `healthy` again before the next node.
4. At the end a plain `terragrunt plan` shows no VM or machine config changes.

## Growing a node's system disk

[#1908](https://github.com/isejalabs/homelab/issues/1908). The system disk of a node is the data VM's first disk (`disk_size`: `ctrl_disk_size`, `work_disk_size-*` in [`terragrunt/_envcommon/vehagn-k8s.hcl`](../../terragrunt/_envcommon/vehagn-k8s.hcl)). It becomes Talos' `EPHEMERAL` partition (`/var`: containerd images, kubelet data, logs, etcd on control planes). The Longhorn disk is a separate disk with its own size (`disk_longhorn-*`) and is not touched. Growing works in place and needs no node replacement; shrinking does not exist.

1. Change the size in the module call (or `_envcommon`) and run `terragrunt plan -target='module.talos'` (see [`terragrunt/README.md`](../../terragrunt/README.md) for the targeting). Expect `size` updates on `data_vm` and `this`, plus a replacement of every `talos_machine_configuration_apply` (they are `replace_triggered_by` the VM).
2. Apply. **The first apply fails** (the same ownership limit as for the [datastore](#changing-the-datastore-of-a-node)): the data VM owns the disk and is resized (the zvol grows), but the Talos VM's update fails with `Cannot resize local-enc:vm-<id>-disk-0 in VM <id>, it is not owned by this VM!`, and the machine-config replacements are left destroyed. Nothing is lost: run `terragrunt plan` again, which now refreshes the Talos VM's disk as already grown and shows only the 4 (one per node) machine-config applies to add, and apply that.
3. The running guest still sees the old size: a `talosctl reboot` is a guest reboot and keeps the QEMU process, so it does not help (checked on `dev-work-01`: `sdb` stayed at 13 GB). Power-cycle the VM through Proxmox, **one node at a time**: `talosctl shutdown --wait` (drains the node), wait until Proxmox reports `stopped`, `just proxmox::vm::start -e <env> --vmid <id>` (see [`proxmox-vm-power.md`](proxmox-vm-power.md)). Talos then grows the `EPHEMERAL` partition by itself (`grow: true`).
   A control plane is the same procedure, but on a single control plane (`dev`) the Kubernetes API is down for the restart, and controllers that hold a leader lease (cert-manager, CloudNativePG, external-secrets, Longhorn CSI, Flux) lose it and restart with back-off; on `dev` the API answered again after about 2 minutes, while etcd reads stayed slow (`apply request took too long`, 600 to 750 ms) for 15 minutes or more on a loaded Proxmox host (`pve1` at 57 load average), and the last crash-looping pods needed about 25 minutes. `talosctl shutdown` also timed out on that node (`context deadline exceeded`); the VM was started through Proxmox anyway and etcd came back healthy. Cycle control planes one at a time and expect no API for a short while with one control plane.
4. Before the next node: the node is `Ready` and all Longhorn volumes are `healthy` again (`kubectl get volumes.longhorn.io -n longhorn-system`); replicas rebuild for several minutes after each worker returns.

**Check:** `talosctl get volumestatus EPHEMERAL` shows the new size on every node, `terragrunt plan -target='module.talos'` reports no changes.

**Back up first:** `just proxmox::snapshot::create -e <env> --name pre_<issue>_resize` snapshots the Talos VMs. The data VMs are not picked up by the `<env>` discovery, but the snapshot config of a Talos VM lists the attached EPHEMERAL and Longhorn disks (`scsi1`, `scsi2`); a rollback was not exercised, and after a grow it would reset the size too. Delete the snapshot afterwards, it holds the old blocks.

### Growing the Longhorn disk

[#2625](https://github.com/isejalabs/homelab/issues/2625), done on 2026-12-12 on the four `qa` workers (20 to 40 GiB) and the three `prod` workers (30 to 40 GiB). The size is the `disk_longhorn-*` class of the unit, and the Talos `UserVolumeConfig` selects the disk by that size (`disk.size == 40u * GiB`). The procedure above applies, with these differences. Take one worker at a time, with all attached volumes `healthy` before each one.

1. Target one node: first `data_vm["<node>"]` alone, then `data_vm`, `this` and `talos_machine_configuration_apply` of that node. The second apply fails with `not owned by this VM` as above; the plan after it shows only the machine-config apply.
2. Drain the node, then power-cycle the VM (`qm shutdown`, `qm start`). After only a `talosctl reboot` the guest keeps the old size and the volume `u-longhorn` is `failed`, because the selector no longer matches.
3. Uncordon. Talos grows the XFS filesystem itself; no manual partition or filesystem step is needed.

Two things seen on `prod`:

- A pod pinned to the node with a `nodeSelector` (here `zigbee2mqtt`) is down from the drain until the node is back. Check for such pods before the drain (`kubectl get pod <pod> -o jsonpath='{.spec.nodeSelector}'`) and keep the time between drain and power cycle short.
- The drain can be refused on the Longhorn `instance-manager` pod, see the note under [Talos OS upgrade](#1-talos-os-upgrade), step 2. On `prod-work-01` the VM was power-cycled with that pod left, after the checks listed there.

**Check:** `talosctl get volumestatus u-longhorn` shows the new size, `nodes.longhorn.io` reports the new `storageMaximum` and the disk `Schedulable`, and the volumes are `healthy` again (up to 15 minutes per worker in `qa`).

## 6. Proxmox host: unplanned reset or hang

The Proxmox hosts `pve1` to `pve6` that run the nodes are not managed from this repository but by Salt ([`sebiklamar/salt-iseja.net`](https://github.com/sebiklamar/salt-iseja.net), the `pve*` block of `base/top.sls`). One state there makes a hard hang of a host recover by itself and leave a trace, after `pve4` froze on 2026-11-14 without a single kernel message ([#2310](https://github.com/isejalabs/homelab/issues/2310), measures in [#2312](https://github.com/isejalabs/homelab/issues/2312)). It applies to every `pve*` host that is up when Salt runs; a host that was down gets it with its next state run.

| State | What it sets | When it takes effect |
| --- | --- | --- |
| `apps.proxmox.pve.panic-on-lockup` | `/etc/sysctl.d/90-panic-on-lockup.conf` with `kernel.hardlockup_panic=1`, `kernel.softlockup_panic=1` and `kernel.panic=10` | Immediately (`sysctl -p` of that file) |

What this means in practice (a hardware watchdog for HA was tried too and removed, see [Status and what was not tested](#status-and-what-was-not-tested)):

- A lockup of the kernel becomes a panic and the host reboots after 10 s, with its guests. A soft lockup that would have cleared by itself reboots the host too. That is the intended trade for a host that otherwise stays frozen until someone power-cycles it.
- The HA watchdog stays `softdog`, which is a kernel timer and dies together with the kernel, so it cannot recover a host whose kernel stopped completely. A hardware watchdog (`iTCO_wdt`) was meant to cover that, but it does not work on `pve6`, see below.
- `kernel.hung_task_panic` is deliberately not set: a hung task of several minutes was logged on `pve5` on 2026-09-03, so it needs a look at false positives first.

### After an unplanned reset

1. Find out that it happened and when: `last -x reboot | head`, and `uptime -s`. A reboot nobody planned is the signal, there is no alert for it yet ([#2312](https://github.com/isejalabs/homelab/issues/2312)).
2. Look for the panic text. After a panic the kernel's last messages are in the EFI variable store (`efi_pstore`), which `systemd-pstore` archives to `/var/lib/systemd/pstore/` at boot, or directly in `/sys/fs/pstore/`. The store is small (about 64 KiB were free on `pve4`), so check `df -h /sys/firmware/efi/efivars` now and then. No file there after a reset means the kernel did not get to write a panic, which points to a power or firmware event, or to a hang that never reached a panic (there is no working hardware watchdog to reset such a host, see below).
3. Check what the watchdog did: `cat /sys/class/watchdog/watchdog0/identity` shows which watchdog the host runs (`iTCO_wdt` or `Software Watchdog`), and `systemctl status watchdog-mux pve-ha-lrm` is healthy. A bound `iTCO_wdt` is no proof that it resets the host, see the status below.
4. Compare with the other sources, because the local journal loses about the last 50 s of a crash: the central syslog on the loghost (`/var/log/syslog.<date>`, the file dated the day after holds the previous day), the Proxmox RRD data (`pvesh get /nodes/<node>/rrddata`) and the Checkmk graphs for CPU package temperature, throttle count and load.
5. Before a host is rebooted on purpose (kernel upgrade, test): `pvecm status` must show the cluster quorate without that host. Check this at the time and not from a note, because the expected vote count changes when nodes are removed or added.

### Status and what was not tested

`panic-on-lockup` was applied on `pve1`, `pve4`, `pve5` and `pve6` on 2026-11-15.

**Panic test on `pve6` (2026-11-15): passed.** `echo c > /proc/sysrq-trigger` (sysrq bypasses the sysrq mask when written through `/proc`) panicked the host. `pve6` was unreachable after about 3 s and answered SSH again about 43 s after the trigger, so the 10 s `kernel.panic` delay plus the boot. `last -x reboot` lists the previous boot as `crash`. After the reboot `systemd-pstore` had archived the dump to `/var/lib/systemd/pstore/<timestamp>/001/`: one `dmesg.txt` (about 25 KB, the parts joined) plus the raw `dmesg-efi_pstore-*` parts, containing `Kernel panic - not syncing: sysrq triggered crash` with the call trace and the log lines before it. The local journal of the previous boot ended before the panic and contained none of it, which is why the pstore is the place to look. The EFI store went from 49 to 52 % used and `/sys/fs/pstore` was empty again after archiving.

**Hardware watchdog: tried, failed on `pve6`, removed again (2026-11-15).** A second Salt state set `WATCHDOG_MODULE=iTCO_wdt` in `/etc/default/pve-ha-manager` so that `watchdog-mux` would feed the chipset watchdog instead of `softdog`. It was reverted in [sebiklamar/salt-iseja.net#49](https://github.com/sebiklamar/salt-iseja.net/pull/49) after the reset test on `pve6`, the test node (no HA resources, 0 votes, no running guests). `pve6` rebooted with the setting and came up with `iTCO_wdt` as the HA watchdog (`dmesg`: `Found a Intel PCH TCO device (Version=6)`, `heartbeat=30 sec`), but:

1. `systemctl kill -s KILL watchdog-mux` (unclean close of `/dev/watchdog`): the kernel logs `watchdog did not stop!`, but the host kept running. The watchdog core keeps feeding a running hardware watchdog that is not opened by userspace (`watchdog.handle_boot_enabled=Y`, `watchdog.open_timeout=0`, i.e. no limit). So with `iTCO_wdt` a dead `watchdog-mux` does not fence the host, unlike with `softdog`.
2. `watchdog-mux` restarted and then frozen with `kill -STOP` (it keeps the device open but stops feeding, the case that matters for HA): no reset after more than 60 s, with a 10 s timeout. The TCO registers (read through `/dev/port`, base `0x400`) show why: `TCO1_CNT.TMR_HLT` is clear and no timeout status is set, but the timer counter (`TCO_RLD`) stays at its reload value of 16 ticks and does not count down, so the timer never expires.

So on `pve6` (BIOS 1.48.0) the driver loads and registers a watchdog that cannot reset the host. `pve1`, `pve4` and `pve5` (BIOS 1.47.0, same hardware otherwise) were not tested; the line was written there but they never rebooted with it, and it was set back to the package default (`#WATCHDOG_MODULE=ipmi_watchdog`, i.e. `softdog`) by hand. `pve6` runs `iTCO_wdt` until its next reboot. No HA resources exist in the cluster at the moment, so there is no fencing at stake today. Before a hardware watchdog is enabled again, test it on a host that can be reset the same way (freeze `watchdog-mux` with `kill -STOP`, expect a reset after the timeout): a bound driver or a `timeleft` value proves nothing.

Not exercised yet: a real lockup (as opposed to a deliberate panic) and the panic settings on `pve1`, `pve4` and `pve5`, whose reboot would take their guests down.

`netconsole` to the loghost was tried and does not work here: the Management network is a VLAN on the bridge `vmbr0`, and netpoll cannot send through a bridge whose ports include virtual Ethernet devices (the guests' interfaces). The pstore is the replacement.

Rollback of the panic settings: remove `/etc/sysctl.d/90-panic-on-lockup.conf` and run `sysctl -w kernel.hardlockup_panic=0 kernel.softlockup_panic=0 kernel.panic=0`. Do it in Salt as well (remove the state from `top.sls`), otherwise the next state run puts the file back.

## Verify the change actually took

- `kubectl get nodes` — the replaced/upgraded node shows `Ready`, running the expected Talos/Kubernetes version (`kubectl get nodes -o wide`).
- `flux get ks -A`/`flux get hr -A` — everything `READY=True`, nothing stuck on the node that changed.
- For a control-plane change: `talosctl --nodes <any-control-plane-ip> etcd members` shows exactly the expected member set, no stale entries left behind.
- For a node replacement that carried Longhorn replicas: `kubectl get volumes.longhorn.io -n longhorn-system` shows `ROBUSTNESS: Healthy` again, not just that the new node is `Ready`.
