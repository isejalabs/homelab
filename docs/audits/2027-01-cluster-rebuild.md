---
date: 2027-01-02
status: One from-scratch rebuild of rebuild; apps checked by HTTP status, DNS query and restore status only, and the Checkmk token refresh of the runbook was not done
scope: a from-scratch create of the rebuild cluster (Terragrunt apply, bootstrap, Flux) following the disaster-recovery runbook. It does not cover app logins or app content, a database restore, monitoring of the new cluster or any other environment beyond the ExternalSecret status of dev, qa and prod
origin: Claude (Claude Code), run from the owner's Mac with kubectl, terragrunt, just and the 1Password CLI, with the owner approving the 1Password sign-in
tracking: https://github.com/isejalabs/homelab/issues/2772, related https://github.com/isejalabs/homelab/issues/2195
---

# From-scratch cluster rebuild of `rebuild` — 2027-01-02

## Result

- **The cluster could not be bootstrapped from `main`.** The 1Password item of the Connect credentials had been renamed, and the repo still used the old name. The same break had stopped the two `onepassword-connect` `ExternalSecret`s in `prod`, `qa` and `dev` on 2026-11-08, 55 days earlier.
- **With the fix, everything converged without manual changes to the cluster**, except `immichframe`, which `rebuild` suspends on purpose.
- **It took 77 minutes** from the start of the apply to the last `Ready`, including about 9 minutes for the failed bootstrap and the fix. Flux alone took about 52 minutes, more than in the [2026-11-07 run](../backup/disaster-recovery.md#recorded-rebuild-exercises) (32 minutes).

## Starting point

`rebuild` had no VMs and an empty Terraform state, so nothing was destroyed. The checkout was `main` at `f110e879`. A 50 MB test download from the Mac ran at 32 MB/s, measured from the Mac only, not from a node. Module `terraform-proxmox-talos` v7.8.0, Talos v1.14.7, Kubernetes v1.35.9.

## Timeline

Times are UTC.

| Phase | Start | Duration | Notes |
| --- | --- | --- | --- |
| `terragrunt apply` (36 resources) | 05:57:33 | 5 min 19 s | one run; the Talos image download took up to 76 s per host |
| Wait for all four nodes `Ready` | 05:57:33 | 6 min 23 s | workers waited for the module's Cilium images |
| `initial` snapshot | 06:03:57 | 13 s | |
| `just bootstrap::cluster`, from `main` | 06:09:26 | 4 s | failed, finding 1 |
| `just bootstrap::cluster`, from the fix branch | 06:12:50 | 9 min 29 s | one run |
| Flux until every unit is `Ready` | 06:22:19 | about 52 min | `actualbudget` was last, finding 4 |

## Restored data

The volumes of `actualbudget`, `powerdns`, `unifi-controller` and `unifi-mongodb` were populated from kopiur snapshots dated 2026-11-22, when `rebuild` had last run. `immich-ml-cache` found no snapshot, as expected for a cache. `keycloak-db` and `immich-db` were created empty (`initdb`); restoring them is a manual procedure that was not run. "Restored" here means the `Restore` reports a snapshot, not that the app's content was looked at.

## Findings

### 1. Bootstrap used a 1Password item name that no longer exists

`just bootstrap::cluster` stopped at the personal credentials step with `could not find item 1password`. The item is now `1password Connect Token` and has the same two fields. The owner decided to keep the new name; the references were changed and tested in this run ([#2772](https://github.com/isejalabs/homelab/issues/2772)). This would have blocked a disaster recovery of any environment.

### 2. A broken secret sync went unnoticed for 55 days

In `prod`, `qa` and `dev` both `ExternalSecret`s showed `SecretSyncedError` with a last successful refresh on 2026-11-08. A search of `k8s/` found no alert rule for `ExternalSecret` status. Whether Checkmk could or should report it was not examined.

### 3. A fresh checkout cannot plan the cluster

The plan fails until `assets/sealed-secrets/certificate/` of the environment's `vehagn-k8s` unit holds the sealed-secrets keypair, which is gitignored. [`terragrunt/README.md`](../../terragrunt/README.md#sealed-secrets-key-files-in-a-fresh-checkout) says so, the [rebuild runbook](../backup/disaster-recovery.md#full-cluster-rebuild) does not, and neither names a backup of the files. In this run they were copied from another checkout on the same machine. If that machine were lost, this session found nothing in the repo that says how to get them back.

### 4. `actualbudget` is killed by its liveness probe during startup

The container has a liveness probe (3 failures, 10 s apart, no initial delay) and no startup probe. In `rebuild` the server needed more than 28 s in at least one attempt and 25 s in the one that survived, and was restarted 13 times before that. `qa` needs about 7 s and `prod` about 14 s, and `prod` also showed 12 restarts, whose cause was not examined. The Helm release stayed failed until the pod was up.

### 5. Slow convergence through one dependency chain

`powerdns` is an example. Its volume restore needs the `ClusterRepository`, which comes after `onepassword-connect`, which comes after `external-secrets`.

| Time | What `powerdns` waited for |
| --- | --- |
| 06:22 to 06:35 | the `ClusterRepository` |
| about 06:30 | the `longhorn-ha` StorageClass |
| 06:38 to 06:44 | the kopiur restore |
| 06:44 to 06:48 | the Longhorn CSI plugin on its node, finding 6 |
| from 06:48 | the image pull |

`external-secrets` was applied at 06:30:54 although its only dependency, `infra-ns`, was ready at 06:22:20. A likely reason is that all five workers of the kustomize-controller (`--concurrent=5`) were occupied by health checks of other units. This was not verified.

### 6. Longhorn trouble during bring-up

The `longhorn-csi-plugin` pod on `rebuild-work-01` failed its liveness probe and was restarted six times, and mounts on that node failed meanwhile. Replicas faulted and rebuilds failed between 06:35 and 06:43. All seven volumes were healthy at the end. The cause was not determined.

### 7. `unbound` does not answer on one of its two addresses

`10.8.7.8` answers, `10.8.7.11` times out on UDP and TCP from the Mac. The cluster has both as backends of the same pod and advertises both by BGP from the same node to both peers, so the cause looks to be outside the cluster. It was not determined, and it was not checked whether it existed before this rebuild.

### 8. Cilium is still installed twice

Module and base install different minor versions, as tracked in [#2044](https://github.com/isejalabs/homelab/issues/2044).

## Not done

- The Checkmk token of the new cluster was not refreshed ([runbook step 6](../backup/disaster-recovery.md#6-final-end-to-end-check)).
- No login into any app. Web apps were checked by HTTP status and certificate, DNS by query.
- No database restore.
