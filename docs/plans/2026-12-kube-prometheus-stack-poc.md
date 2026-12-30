---
date: 2026-12-30
status: Approved by the owner on 2026-12-30 with one amendment (Immich load moves to pve5 instead of being frozen, see "Immich during the PoC"); work package 1 starting
scope: a measured proof of concept of kube-prometheus-stack in `qa`, compared with the Checkmk site `qa_k8s` at the same interval, to decide whether Prometheus replaces the `*_k8s` Checkmk sites. Not in scope — the `prod` rollout, logs, SSO for Grafana
origin: Claude (Claude Code); read-only readings of 2026-12-30 from the clusters, the Proxmox hosts and the Checkmk containers
builds-on: 2026-11-observability.md (decision D4 and open question 3)
tracking: https://github.com/isejalabs/homelab/issues/711
---

# Proof of concept: kube-prometheus-stack against Checkmk

## Recommendation

Run the PoC in **`qa`**, with Prometheus, Grafana and the other central pods pinned to **`qa-work-04` on `pve6`**, for three one-week windows (Checkmk only, full Prometheus, trimmed Prometheus) plus two days with `qa_k8s` stopped. `prod` is not touched. The result decides whether the observability plan and its decisions are revised.

The memory concern may turn out the other way round: `qa_k8s` alone holds 3.0 GiB today. CPU and SSD writes are the open questions.

## Starting point (2026-12-30)

Single readings (50 seconds for the Checkmk sites, 40 seconds for the disks) unless stated. They size the PoC; they are not its baseline.

| Checkmk site | Services (limit 750) | Memory (PSS) | CPU |
| --- | --- | --- | --- |
| `dev_k8s` (pve5) | 670 | 2.9 GiB | about 0.09 cores |
| `qa_k8s` (pve5) | 641 | 3.0 GiB | about 0.13 cores |
| `prod_k8s` (pve4), including Smart Ping | 675, the WARN level | 3.0 GiB | about 0.24 cores |

- **In-cluster agents:** the Checkmk collectors in `qa` add about 0.5 GiB and 0.05 cores.
- **Service limit:** `prod_k8s` is at its WARN level and `qa_k8s` was over the limit on 2026-12-26 ([#2708](https://github.com/isejalabs/homelab/issues/2708)). This is the condition under which D4 of the [observability plan](2026-11-observability.md) names Prometheus as the alternative.

| Proxmox host | CPU, 7-day mean | Load, 7-day mean | Memory available | SSD writes | SSD wear |
| --- | --- | --- | --- | --- | --- |
| pve1 | 61% | 10.1 | 9.2 GiB | 344 GB/day | **108%** |
| pve4 | 52% | 8.0 | 16.2 GiB | 315 GB/day | 77% |
| pve5 | 28% | 6.0 | 10.0 GiB | 205 GB/day | 10% |
| pve6 | 5% | 0.5 | 10.7 GiB | 40 GB/day | 8% |

## Why `qa`

| Environment | For | Against |
| --- | --- | --- |
| **`qa`** (chosen) | Full app set and 112 running pods, against 111 in `prod`; a running `qa_k8s` site to compare with; `qa-work-04` is already on the quiet `pve6`; no Terragrunt change | `qa-ctrl-02` is at 87% memory ([#2216](https://github.com/isejalabs/homelab/issues/2216)); only one control plane |
| `dev` | Has `dev_k8s` and a node on `pve6` | Smaller app set; the apiserver garbage-collection test runs there until 2027-01-05 and would be disturbed |
| `rebuild` | Free to break | Switched off, no Checkmk site; starting it loads pve1, whose SSD is past its rated wear; the whole cluster needs 22 GiB and does not fit on `pve6` next to the two nodes there |

`pve6` isolates the central pods, not everything: node-exporter runs on every node, and scraping loads the kubelets and the apiserver on pve1, pve4 and pve5. That share is measured separately.

## Design

- **Unit:** extend the CRD-only `k8s/infra/o11y/kube-prometheus-stack` to the normal `base/`, `envs/`, `flux/` shape and register it in `flux/envs/qa/` only. Every other environment keeps only the CRDs.
- **Chart:** the version pinned when window B1 starts, then frozen (94.7.1 today; [#2624](https://github.com/isejalabs/homelab/pull/2624) proposes v96).
- **Components:** operator, one Prometheus replica, kube-state-metrics, node-exporter, one Alertmanager without a receiver, Grafana without persistence. Alertmanager is included so that its cost is counted; it notifies nobody.
- **Placement:** all central pods select `qa-work-04` and tolerate its `bulk-import` taint.
- **Storage:** a 20 GiB `proxmox-csi` volume, local to `pve6`. Longhorn would copy every write to other hosts, pve1 among them, and hide the numbers. This is a PoC exception to [ADR 0014](../decisions/0014-longhorn-vs-proxmox-csi.md), which expects no new `proxmox-csi` volumes. No `qa` volume uses that class today, so provisioning is tested first.
- **Retention:** 15 days and a 15 GB size cap.
- **Interval:** 60 seconds for scraping and rule evaluation, set explicitly, because the default is 30 seconds. In `qa_k8s`, 469 of 641 services run at 1 minute, 86 at 5 minutes and 86 once a day.
- **Access:** `kubectl port-forward` only, so no route and no login has to be designed.
- **Control-plane targets:** etcd, scheduler, controller-manager and kube-proxy scraping is off. Enabling it on Talos needs machine-configuration changes in `qa`.
- **Repository rules:** requests and a memory limit for every container, the [network policy model](../decisions/0022-network-policy-model.md), and the privileged namespace label that node-exporter needs.

### Two profiles

The same interval is not the same amount of data: Prometheus stores far more per scrape. Two profiles show what the extra detail costs.

| Profile | Content | Expected series |
| --- | --- | --- |
| Full (B1) | Chart defaults | about 105,000 to 115,000 |
| Trimmed (B2) | Without apiserver and etcd histogram buckets and without unused cAdvisor metrics; exact list taken from B1 | about 45,000 to 60,000 |

Basis: 47,000 series counted on the `qa` kubelets, plus 59,500 on a `prod` apiserver, of which 41,500 remain after the chart's own drop rules and 11,900 without any buckets. The share of kube-state-metrics and node-exporter (15,000 to 25,000) is an estimate.

At 110,000 series and 60 seconds this is about 160 million samples a day, or 0.2 to 0.3 GB/day of finished blocks at the 1 to 2 bytes per sample of the [Prometheus documentation](https://prometheus.io/docs/prometheus/latest/storage/). The write-ahead log, compaction and ZFS come on top; [#1596](https://github.com/isejalabs/homelab/issues/1596) found a factor of 4 to 5 for ZFS. Expected memory of the Prometheus pod is 0.8 to 1.5 GiB. These are estimates for the PoC to replace.

## Measurement

| Window | Dates | State of `qa` |
| --- | --- | --- |
| A | 2027-01-04 to 01-11 | Checkmk only |
| B1 | 2027-01-12 to 01-19 | Checkmk and the full profile |
| B2 | 2027-01-20 to 01-27 | Checkmk and the trimmed profile |
| C | 2027-01-27 to 01-29 | Trimmed profile, `qa_k8s` stopped |

The day of each change is left out, and so is the day of the `dev` smoke test in window A for `pve6`, because `dev-work-04` runs there too. A against B gives the cost of Prometheus, B2 against C the cost of the Checkmk site.

| Question | Source |
| --- | --- |
| CPU and memory of nodes, containers and hosts | Proxmox RRD of the five `qa` VMs, CT 7002061 and the hosts pve1, pve4, pve5, pve6 |
| CPU and memory per Checkmk site | One-minute sampler in `monitoring1` over the processes of each site user, as a transient unit that removes itself |
| CPU and memory per pod, Checkmk agents included | Prometheus itself during B and C |
| Logical writes per volume and container | ZFS per-dataset counters at the window edges. The Proxmox RRD shows 0 writes for these containers and cannot be used |
| Physical SSD writes | NVMe counters at the window edges. Attributable on `pve6` only; elsewhere they are just a cross-check |
| Apiserver and etcd | Process CPU, memory and request rate of `qa-ctrl-02` |
| Query cost | Ten minutes with the standard dashboards open, in B1 and B2 |

**Kept constant during all windows:** no Immich load on `qa-work-04`, no Talos or Kubernetes upgrade, no apiserver garbage-collection change in `qa`, no Renovate merge that restarts `qa` workloads. `monitoring2` rose from about 0.75 to 1.66 cores during December without any Prometheus, so an unexplained change invalidates a window instead of being averaged in.

### Immich during the PoC

The Immich server is pinned to `qa-work-04` today (temporary patch for the size test, [#2147](https://github.com/isejalabs/homelab/issues/2147)), which is the node Prometheus needs to itself. It moves to `qa-work-03` on pve5 before window A and stays there until the PoC ends, so that all windows see the same placement (owner, 2026-12-30).

- **Memory:** `qa-work-03` has 5.3 GiB allocatable, 83% of it requested, and already runs the Immich database and machine learning. The server therefore goes back from its 5 GiB limit to the 3 GiB of `base`, which suits normal use.
- **Bigger loads** are allowed on pve5, not on pve6. 3 GiB may be too little for a bulk import. In that case `qa-work-03` gets 2 GiB more first, applied from `main`. pve5 has about 10 GiB available, of which 6 GiB stay reserved for `rebuild-work-02`.
- **Effect on the results:** the `pve6` and per-pod numbers stay valid. Days with a bigger load are logged and left out of the node, apiserver, pve5 and `monitoring1` comparisons, because `monitoring1` also runs on pve5. If fewer than four clean days remain, the window is extended.

## Decision gates

Proposed limits for the trimmed profile, whole stack included:

| Gate | Limit | Reason |
| --- | --- | --- |
| Memory | at most 3.5 GiB | What `qa_k8s` and its agents use today |
| CPU | at most 0.3 cores on average, including the increase on the apiserver | About 0.2 cores for Checkmk today, plus a margin for the extra detail |
| SSD writes on `pve6` | at most 10 GB/day | About 3 to 5% of what the other hosts write today |
| `qa-ctrl-02` memory | at most 200 MiB more | It has little left |
| Coverage | Every problem type `qa_k8s` reports has a Prometheus rule | Otherwise it is not a replacement |

**Stop at once** if `qa-ctrl-02` has less than 250 MiB available for 15 minutes, or if a `qa` workload is evicted or killed for lack of memory. Rollback is suspending the unit and scaling Prometheus to zero.

If only memory or writes fail, repeat B2 with VictoriaMetrics single-node, which reads the same `ServiceMonitor` objects through its operator. Published comparisons report less memory and disk, mostly from the vendor and not at this size, so it would have to be measured too.

## What replacing the `*_k8s` sites really involves

- **Smart Ping keeps `prod_k8s` alive.** Its ten fast host checks need a Checkmk edition with the CMC core, so `prod_k8s` can only shrink until they have another home. The immediate saving is `qa_k8s` and `dev_k8s`, about 6 GiB on pve5.
- **The in-cluster agents stay** as long as the central `prod` site queries the clusters (D3).
- **Notifications move too** (D2). Alertmanager would need the push and mail channels, and an external heartbeat, because a Prometheus inside the cluster goes down with it. Checkmk runs outside the clusters today.
- **`prod` placement** is a separate decision: pve1 is ruled out by its SSD, pve4 is busy, and `prod-work-03` on pve5 is at 86% memory.

## Decisions to revise afterwards

Nothing is changed before the result. If the gates pass:

| Where | Change |
| --- | --- |
| New ADR | Checkmk for hosts, network and capacity; Prometheus for Kubernetes |
| [Observability plan](2026-11-observability.md) D1, D2, D4, open question 3, stream I | Metrics and notifications of Kubernetes objects move; `rebuild_k8s` ([#2162](https://github.com/isejalabs/homelab/issues/2162)) is probably not needed |
| [#71](https://github.com/isejalabs/homelab/issues/71) | "A replacement metrics stack is not required" no longer holds |
| [#2353](https://github.com/isejalabs/homelab/issues/2353) | The unused CRD units become used, or are removed if the gates fail |
| [`monitoring.md`](../architecture/monitoring.md) | New split of responsibilities |

D3 (`prod` as the central site) and [ADR 0015](../decisions/0015-checkmk-configuration-as-code.md) stay as they are.

## Work packages

Implementation runs in separate Sonnet 5.6 sessions, one after another, each with its own sub-issue of [#711](https://github.com/isejalabs/homelab/issues/711). Design and evaluation stay with Opus 5.6.

| # | Session | Delivers | Done when |
| --- | --- | --- | --- |
| 1 | Sonnet | Immich server moved to `qa-work-03`; sampler, window-edge script and a report script under `scripts/tools/`; window A started | Immich healthy on `qa-work-03` by 2027-01-03; a one-hour trial produces every row of the measurement table available without Prometheus, and the sampler itself uses under 0.02 cores |
| 2 | Sonnet | The Flux unit with both profiles; a one-day smoke test in `dev` after 2027-01-05, then merge for `qa` on 2027-01-11 | All targets up in `qa`, central pods on `qa-work-04`, CI green, `dev` back on `main` and its test volume deleted |
| 3 | Sonnet | Switch to the trimmed profile, window C, raw data in `docs/audits/data/` | Four complete windows with a log of every disturbance |
| 4 | Opus | Result audit, coverage comparison, gate decision, draft ADR | You can decide from one page |

Clean-up is part of package 4: the unit is removed or promoted, and the `proxmox-csi` volume, which is retained by default, is deleted by hand if it is not kept.

## Decided by the owner (2026-12-30)

1. **`qa` is the environment**, without disruptive updates from 2027-01-04 to 01-29. Bigger Immich loads move to pve5 instead of being frozen.
2. **`pve6` and `qa-work-04` stay on** for that time. Both are normally off; about 25 W is roughly €6 for four weeks.
3. **Window C stops `qa_k8s` for two days.** It is the site that sends the `qa` alerts by mail and Slack, so those are silent meanwhile.
4. **The gates** above apply as written, before the first number is known.
