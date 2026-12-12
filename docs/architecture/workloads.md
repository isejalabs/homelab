---
status: current
---

# Cluster workload

A catalog of everything actually running in the cluster — every app under [`k8s/apps/`](../../k8s/apps/) and every infra component under [`k8s/infra/`](../../k8s/infra/) — in the spirit of [billimek/k8s-gitops](https://github.com/billimek/k8s-gitops/)'s single-table workload overview. This doc only says **what** runs and **where**; for **how** the pieces work, see the other architecture docs it links out to rather than duplicates: [`kustomize.md`](kustomize.md) for the `base`/`envs/<env>`/`flux` overlay shape every entry below follows, and [`environments.md`](environments.md) for the minimal-vs-full app split referenced throughout.

## Apps (`k8s/apps/`)

Every environment gets the **minimal** apps (marked `minimal` below); only `head`, `prod`, `qa`, `rebuild` also get the **optional** ones (see [`environments.md`](environments.md#1-which-apps-run-there--the-flux-minimalfull-split)).

<!-- The runs of &nbsp; in the first two header cells set a minimum width for the App/Component and Category columns (GitHub ignores width and style on table cells), so names such as `kubelet-serving-cert-approver` and `longhorn-system` do not break across lines. Keep them when editing the header. -->

| App&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | Category&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | What it is | Flux set |
| --- | --- | --- | --- |
| <img src="../assets/icons/actual-budget.png" width="20" height="20" alt=""> [`actualbudget`](../../k8s/apps/finances/actualbudget/) | `finances` | [Actual Budget](https://github.com/actualbudget/actual) — personal finance/budgeting app | optional |
| <img src="../assets/icons/adguard-home.svg" width="20" height="20" alt=""> [`adguard`](../../k8s/apps/dns/adguard/) | `dns` | [AdGuard Home](https://github.com/AdguardTeam/AdGuardHome) — LAN DNS filtering/ad-blocking (see [`network.md`](network.md#dns-adguard--unbound)) | optional |
| <img src="../assets/icons/checkmk.svg" width="20" height="20" alt=""> [`checkmk-agent`](../../k8s/apps/monitoring/checkmk-agent/) | `monitoring` | [Checkmk](https://checkmk.com/) Kubernetes monitoring agent (cluster + node collectors) | minimal |
| 💓 [`healthchecks`](../../k8s/apps/monitoring/healthchecks/) | `monitoring` | [Healthchecks](https://healthchecks.io/) self-hosted heartbeat monitor (SQLite on a volume, login through an OAuth2 Proxy against Keycloak, `/ping/` open) — [#2275](https://github.com/isejalabs/homelab/issues/2275) | none ⁵ |
| 🖼️ [`immich`](../../k8s/apps/media/immich/) | `media` | [Immich](https://immich.app/) photo and video archive: server and machine learning from the official chart ([#2146](https://github.com/isejalabs/homelab/issues/2146)), isolated by quota, limits and a low `PriorityClass`, with its media on static NFS volumes on `fiona` ([`immich-media-storage.md`](../operations/immich-media-storage.md)) | `qa-soaking` ³ |
| 🖼️ [`immich-db`](../../k8s/apps/media/immich-db/) | `media` | Database and cache of [Immich](https://immich.app/) ([#413](https://github.com/isejalabs/homelab/issues/413)): a [CloudNativePG](https://cloudnative-pg.io/) cluster with VectorChord (1 instance, no WAL archiving; daily encrypted `pg_dump` to RustFS, see [`immich-database.md`](../backup/immich-database.md)) and Valkey without persistence | `qa-soaking` ³ |
| 📺 [`immichframe`](../../k8s/apps/media/immichframe/) | `media` | [ImmichFrame](https://github.com/immichFrame/ImmichFrame) photo frame fed by [Immich](https://immich.app/): memories and recent photos of several accounts, reachable inside the LAN without a login ([#2487](https://github.com/isejalabs/homelab/issues/2487)) | `qa-soaking` ³ |
| <img src="../assets/icons/keycloak.svg" width="20" height="20" alt=""> [`keycloak`](../../k8s/apps/identity/keycloak/) | `identity` | [Keycloak](https://www.keycloak.org/) identity provider (single replica) with its [CloudNativePG](https://cloudnative-pg.io/) database (1 instance, no WAL archiving; daily `pg_dump` to RustFS, see [`keycloak-backup-restore.md`](../identity/keycloak-backup-restore.md)) — [#1826](https://github.com/isejalabs/homelab/issues/1826) | `standing` ¹ |
| 📊 [`metrics-server`](../../k8s/apps/monitoring/metrics-server/) | `monitoring` | Kubernetes [`metrics-server`](https://github.com/kubernetes-sigs/metrics-server) (resource metrics for `kubectl top`/HPA) | minimal |
| <img src="../assets/icons/powerdns.png" width="20" height="20" alt=""> [`powerdns`](../../k8s/apps/dns/powerdns/) | `dns` | [PowerDNS](https://www.powerdns.com/) — authoritative nameserver for the environment's own `<env>.iseja.net` zone (and PTR), dynamically populated by `external-dns` below (see [`network.md`](network.md#dns-authoritative-zones-powerdns)) | minimal |
| <img src="../assets/icons/unbound.png" width="20" height="20" alt=""> [`unbound`](../../k8s/apps/dns/unbound/) | `dns` | [Unbound](https://github.com/NLnetLabs/unbound) — recursive/validating DNS resolver, AdGuard's upstream for the internal domain (see [`network.md`](network.md#dns-adguard--unbound)) | optional |
| <img src="../assets/icons/unifi.svg" width="20" height="20" alt=""> [`unifi-controller`](../../k8s/apps/network/unifi-controller/) | `network` | [UniFi Network Application](https://www.ui.com/) — management UI for the physical WiFi APs/switches (see [`network.md`](network.md#physical-network-opnsense-ucs-and-the-root-nameservers)) | optional |
| <img src="../assets/icons/mongodb.svg" width="20" height="20" alt=""> [`unifi-mongodb`](../../k8s/apps/network/unifi-mongodb/) | `network` | MongoDB backing store for `unifi-controller` above, on proxmox-csi (see [`storage.md`](storage.md)) | optional |
| 🙋 [`whoami`](../../k8s/apps/diag/whoami/) | `diag` | Traefik's [`whoami`](https://github.com/traefik/whoami) HTTP echo/debug server (`ghcr.io/traefik/whoami`) | minimal |
| <img src="../assets/icons/zigbee2mqtt.svg" width="20" height="20" alt=""> [`zigbee2mqtt`](../../k8s/apps/home-automation/zigbee2mqtt/) | `home-automation` | [Zigbee2MQTT](https://www.zigbee2mqtt.io/) — bridge between the Zigbee network (ConBee II passed through to one worker) and the MQTT broker for Home Assistant | none ² |
| <img src="../assets/icons/zigbee2mqtt.svg" width="20" height="20" alt=""> [`zigbee2mqtt-auth`](../../k8s/apps/home-automation/zigbee2mqtt-auth/) | `home-automation` | Login for the Zigbee2MQTT frontend: [OAuth2 Proxy](https://oauth2-proxy.github.io/oauth2-proxy/) against Keycloak plus a `CiliumNetworkPolicy` (see [`zigbee2mqtt-sso.md`](../identity/zigbee2mqtt-sso.md)) | none ² |

¹ `keycloak` is registered in `dev`, `qa`, `prod` and `rebuild` only, see [`sets/standing`](../../k8s/bootstrap/cluster/flux/sets/standing/kustomization.yaml).

² `zigbee2mqtt` is registered in `prod` only, because there is a single physical coordinator; `zigbee2mqtt-auth` follows it.

³ `immich`, `immich-db` and `immichframe` are registered in `dev`, `qa` and `rebuild` only (`immichframe` suspended in `rebuild` until [#2489](https://github.com/isejalabs/homelab/issues/2489)), see [`sets/qa-soaking`](../../k8s/bootstrap/cluster/flux/sets/qa-soaking/kustomization.yaml); `prod` follows with the Immich promotion ([#2149](https://github.com/isejalabs/homelab/issues/2149)).

⁵ `healthchecks` is registered per environment in `k8s/bootstrap/cluster/flux/envs/<env>/kustomization.yaml`, in `dev` only for now; `qa` and `prod` follow.

## Infra (`k8s/infra/`)

Every environment gets the **full** infra set — both `minimal` and `optional` — regardless of which app set it runs (see [`environments.md`](environments.md#1-which-apps-run-there--the-flux-minimalfull-split)). A few of these are installed live by the bootstrap `helmfile` *before* Flux exists, in the dependency order shown under [Bootstrap install order](#bootstrap-install-order) (this table is alphabetical, not in install order), then handed off to Flux for ongoing management — see [`k8s/bootstrap/README.md`](../../k8s/bootstrap/README.md) for the full bootstrap walkthrough; this table only says which ones.

<!-- The runs of &nbsp; in the first two header cells set a minimum width for the App/Component and Category columns (GitHub ignores width and style on table cells), so names such as `kubelet-serving-cert-approver` and `longhorn-system` do not break across lines. Keep them when editing the header. -->

| Component&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | Category&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | What it is | Bootstrap helmfile? | Flux set |
| --- | --- | --- | --- | --- |
| <img src="../assets/icons/cert-manager.svg" width="20" height="20" alt=""> [`cert-manager`](../../k8s/infra/cert-manager/cert-manager/) | `cert-manager` | [cert-manager](https://cert-manager.io/), Gateway API support enabled (see [`network.md`](network.md#gateway-api-cilium-as-the-implementation)) | yes | minimal |
| <img src="../assets/icons/cilium.svg" width="20" height="20" alt=""> [`cilium`](../../k8s/infra/kube-system/cilium/) | `kube-system` | [Cilium](https://cilium.io/) — CNI, kube-proxy replacement, Gateway API implementation, LB-IPAM, BGP (see [`network.md`](network.md#cilium-lb-ipam-and-bgp-route-advertisement)) | yes | minimal |
| <img src="../assets/icons/cloudnative-pg.svg" width="20" height="20" alt=""> [`cloudnative-pg`](../../k8s/infra/cnpg-system/cloudnative-pg/) | `cnpg-system` | [CloudNativePG](https://cloudnative-pg.io/) PostgreSQL operator | no | `standing` |
| <img src="../assets/icons/external-dns.png" width="20" height="20" alt=""> [`external-dns`](../../k8s/infra/external-dns/external-dns/) | `external-dns` | [external-dns](https://github.com/kubernetes-sigs/external-dns) — populates `powerdns` above via RFC2136/TSIG (see [`network.md`](network.md#dns-authoritative-zones-powerdns)) | no | minimal |
| <img src="../assets/icons/external-secrets.svg" width="20" height="20" alt=""> [`external-secrets`](../../k8s/infra/external-secrets/external-secrets/) | `external-secrets` | [External Secrets Operator](https://external-secrets.io/) (see [`secrets.md`](secrets.md)) | yes | minimal |
| <img src="../assets/icons/flux.svg" width="20" height="20" alt=""> [`flux-instance`](../../k8s/infra/flux-system/flux-instance/) | `flux-system` | The `FluxInstance` CR — the actual Flux controllers, pointed at this repo/branch. Installing this is the bootstrap → Flux handoff point | yes | minimal |
| <img src="../assets/icons/flux-operator.svg" width="20" height="20" alt=""> [`flux-operator`](../../k8s/infra/flux-system/flux-operator/) | `flux-system` | ControlPlane's [Flux Operator](https://github.com/controlplaneio-fluxcd/flux-operator) | yes | minimal |
| <img src="../assets/icons/gateway-api.svg" width="20" height="20" alt=""> [`gateway`](../../k8s/infra/gateway-api/gateway/) | `gateway-api` | The actual `Gateway`/`HTTPRoute`/`Certificate` resources (see [`network.md`](network.md#gateway-api-cilium-as-the-implementation)) | no | minimal |
| <img src="../assets/icons/gateway-api.svg" width="20" height="20" alt=""> [`gateway-api-crds`](../../k8s/infra/gateway-api/gateway-api-crds/) | `gateway-api` | Upstream Gateway API CRDs (standard + experimental `TLSRoute`), manifests from a GitHub release, vendored under `base/vendor/` | no | minimal |
| <img src="../assets/icons/keycloak.svg" width="20" height="20" alt=""> [`keycloak-operator`](../../k8s/infra/keycloak/keycloak-operator/) | `keycloak` | [Keycloak Operator](https://www.keycloak.org/operator/installation), CRDs and manifest from a GitHub release, vendored under `base/vendor/` | no | `standing` |
| <img src="../assets/icons/kopiur.svg" width="20" height="20" alt=""> [`kopiur`](../../k8s/infra/kopiur-system/kopiur/) | `kopiur-system` | [kopiur](https://github.com/home-operations/kopiur) backup/restore operator, kopia-based (see [`storage.md`](storage.md) and [`docs/backup/kopiur-backup-restore.md`](../backup/kopiur-backup-restore.md)) | no | optional |
| <img src="../assets/icons/kopiur.svg" width="20" height="20" alt=""> [`kopiur-repository`](../../k8s/infra/kopiur-system/kopiur-repository/) | `kopiur-system` | `fiona`, kopiur's `ClusterRepository` pointing at this cluster's S3-compatible NAS, one bucket per environment | no | optional |
| ✅ [`kubelet-serving-cert-approver`](../../k8s/infra/kube-system/kubelet-serving-cert-approver/) | `kube-system` | [alex1989hu/kubelet-serving-cert-approver](https://github.com/alex1989hu/kubelet-serving-cert-approver), raw manifest from a GitHub release | no | minimal |
| <img src="../assets/icons/longhorn.svg" width="20" height="20" alt=""> [`longhorn`](../../k8s/infra/longhorn-system/longhorn/) | `longhorn-system` | Longhorn's `StorageClass`es, `VolumeSnapshotClass`, and backup/trim/snapshot jobs — companion to `longhorn-core` | no | optional |
| <img src="../assets/icons/longhorn.svg" width="20" height="20" alt=""> [`longhorn-auth`](../../k8s/infra/longhorn-system/longhorn-auth/) | `longhorn-system` | Login for the Longhorn dashboard: [OAuth2 Proxy](https://oauth2-proxy.github.io/oauth2-proxy/) against Keycloak plus a `CiliumNetworkPolicy` (see [`longhorn-sso.md`](../identity/longhorn-sso.md)) | no | none ⁴ |
| <img src="../assets/icons/longhorn.svg" width="20" height="20" alt=""> [`longhorn-core`](../../k8s/infra/longhorn-system/longhorn-core/) | `longhorn-system` | [Longhorn](https://longhorn.io/) distributed block storage engine (see [`storage.md`](storage.md)) | no | optional |
| 🗂️ [`priority-classes`](../../k8s/infra/common/priority-classes/) | `common` | The `homelab-high` PriorityClass that the infra units and a short list of apps run with (see the `set-priority-class` component) | no | minimal |
| 🗂️ [`ns`](../../k8s/infra/common/ns/) | `common` | Namespace-registration aggregator — creates the namespaces every other infra unit deploys into (`_ns/` folders throughout `k8s/infra/` are inputs to this one unit, not standalone entries) | no | minimal |
| <img src="../assets/icons/1password.svg" width="20" height="20" alt=""> [`onepassword-connect`](../../k8s/infra/external-secrets/onepassword-connect/) | `external-secrets` | [1Password Connect](https://developer.1password.com/docs/connect/) server backing the `ClusterSecretStore` (see [`secrets.md`](secrets.md)) | yes | minimal |
| <img src="../assets/icons/proxmox-csi.png" width="20" height="20" alt=""> [`proxmox-csi`](../../k8s/infra/csi-proxmox/proxmox-csi/) | `csi-proxmox` | [sergelogvinov/proxmox-csi-plugin](https://github.com/sergelogvinov/proxmox-csi-plugin) (see [`storage.md`](storage.md)) | no | minimal |
| 🔄 [`reloader`](../../k8s/infra/reloader/reloader/) | `reloader` | [Reloader](https://github.com/stakater/Reloader), restarts annotated workloads when their `Secret`s or `ConfigMap`s change | no | minimal |
| <img src="../assets/icons/sealed-secrets.png" width="20" height="20" alt=""> [`sealed-secrets`](../../k8s/infra/sealed-secrets/sealed-secrets/) | `sealed-secrets` | [Bitnami Sealed Secrets](https://github.com/bitnami-labs/sealed-secrets) controller (see [`secrets.md`](secrets.md)) | yes | minimal |
| 📸 [`snapshot-controller`](../../k8s/infra/kube-system/snapshot-controller/) | `kube-system` | [`snapshot-controller`](https://github.com/kubernetes-csi/external-snapshotter) (VolumeSnapshot CRDs/controller) | CRDs only | minimal |

⁴ `longhorn-auth` is registered per environment in `k8s/bootstrap/cluster/flux/envs/<env>/kustomization.yaml`, in `dev`, `prod` and `qa`: an environment joins once its Keycloak client for the Longhorn proxy exists, see [`longhorn-sso.md`](../identity/longhorn-sso.md#rollout).

### CRDs-only, not actually deployed

[`o11y/grafana-operator`](../../k8s/infra/o11y/grafana-operator/) and [`o11y/kube-prometheus-stack`](../../k8s/infra/o11y/kube-prometheus-stack/) each contain only an `ocirepository.yaml` — no `HelmRelease`, no `flux/` folder, and neither is referenced by either Flux infra set. They exist solely so the bootstrap `crds` helmfile can extract and pre-install their CRDs (`--include-crds --no-hooks`, same mechanism `snapshot-controller`'s CRDs use above). **Neither release is actually running anywhere in this repo today** — if an observability stack (Grafana + Prometheus) gets built out, these are the CRD groundwork already laid for it, not evidence it already exists.

## Bootstrap install order

The `apps` helmfile installs the bootstrap-managed pieces above in this dependency chain, before Flux exists to do it declaratively (see [`k8s/bootstrap/helmfile/apps/helmfile.yaml.gotmpl`](../../k8s/bootstrap/helmfile/apps/helmfile.yaml.gotmpl) for the authoritative `needs:` graph):

```
cilium
  ├─▶ sealed-secrets
  │     └─▶ cert-manager ─▶ flux-operator ─▶ flux-instance  (hands off to Flux)
  └─▶ external-secrets ─▶ onepassword-connect
```

Everything else in the tables above — `proxmox-csi`, `external-dns`, `gateway-api-crds`, `gateway`, `kubelet-serving-cert-approver`, `common/ns`, `snapshot-controller`'s release itself, `longhorn-core`, `longhorn`, and every app in the first table — is purely Flux-managed from the start; the bootstrap helmfile never touches them (`snapshot-controller`, `grafana-operator`, and `kube-prometheus-stack` are pre-seeded CRDs-only, as noted above).

## Maintaining this catalog

For whoever edits the tables above, not for the reader of the catalog.

### Order and icons

Both tables are sorted alphabetically by `App`/`Component` name — not by category and not by `Flux set`, so a unit stays findable without knowing where it is wired in — and the `Category` (the folder it lives in, second column) and `Flux set` columns say where a unit lives and which environments get it. Every row carries one icon in front of its name, purely decorative and ignored by the catalog check: the project's own logo where one could be found (stored in [`assets/icons/`](../assets/icons/), with its source in the [`README.md`](../assets/icons/README.md) there, as a raw `<img>` at 20 px so it renders the same on github.com and on the docs site), and a fitting emoji only for a unit with no logo of its own (`metrics-server`, `whoami`, `kubelet-serving-cert-approver`, `ns`, `snapshot-controller`). Companion units of one project share its logo (`longhorn`/`longhorn-core`, `gateway`/`gateway-api-crds`, `kopiur`/`kopiur-repository`, `keycloak`/`keycloak-operator`).

### Table layout

GitHub ignores `width` and `style` on table cells, so the runs of `&nbsp;` in the first two header cells of each table are what keep names such as `kubelet-serving-cert-approver` and categories such as `longhorn-system` on one line: a non-breaking run has a real minimum width, and the browser gives the rest to `What it is`. Keep them when editing a header, and widen them if a longer name is added. The docs site gets a wider content column and tighter cell padding for the same reason, in [`overrides/main.html`](../../.ci/mkdocs/overrides/main.html).

### Authoritative fields, and keeping this current

`App`/`Component`/`Category` are derived directly from the directory under `k8s/apps/`/`k8s/infra/`; `Flux set` and `Bootstrap helmfile?` are derived from `k8s/bootstrap/cluster/flux/sets/*/kustomization.yaml` and the bootstrap helmfiles respectively — all three are checkable against the repo, not editorial judgment; `scripts/ci/check-workloads-catalog.sh` (run by the `docs-link-check` CI check) enforces the `App`/`Component`/`Category` and `Flux set` columns. `What it is` is the one free-text field; keep it to what the thing *is*, linking out to an architecture doc for *why*. The `App`/`Component` link opens the unit's folder, whose `README.md` (template in [`k8s/README.md`](../../k8s/README.md#readme-of-an-appinfra-unit), rollout tracked in [#2098](https://github.com/isejalabs/homelab/issues/2098)) holds what this catalog deliberately does not: how it is installed (the `Installed via` row), where to reach it per environment, where its versions are pinned, and its commands. Per the standing ownership convention ([`docs/README.md`](../README.md#ownership)), add a row here in the same PR that wires a new unit into a Flux set — this table drifting from the Flux sets it's supposed to mirror is exactly the kind of gap [#1342](https://github.com/isejalabs/homelab/issues/1342) found and fixed.
