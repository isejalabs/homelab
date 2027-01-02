---
id: ADR 0021
status: planning
---

# Container image cache: zot on the NAS, used through Talos registry mirrors

## Context

Every node pulls every image from the internet again when a pod first lands on it: after a drain, a reschedule, a node rebuild or a Talos upgrade ([#1907](https://github.com/isejalabs/homelab/issues/1907)). Pulls were slow in a `qa` drain drill, and registry rate limits and outages add risk. The environments are to share the cache: an image one cluster has pulled should be available to the others, `prod` included.

The environments overlap heavily. On 2026-12-07, 65 of the 81 images listed on `prod` nodes (6.5 of 8.2 GB compressed) were also on `dev` or `qa` nodes. `dev`, `qa` and `prod` together listed about 12 GB of distinct images. Kubernetes lists at most 50 images per node, so these are approximate figures.

## Options considered

- **[Spegel](https://github.com/spegel-org/spegel)** (peer-to-peer mirror between the nodes of a cluster). No extra storage service, but it does not share across clusters: the chart (v0.8.2) fixes peer discovery to its own cluster and peers advertise pod addresses, which other clusters cannot reach. The program has static and HTTP discovery, so peering could be built with host networking and a patched chart (read from the source, not tested), and every environment could then serve images to `prod`. It also needs containerd to keep the compressed layers that Talos discards, roughly 4 to 7 GB per worker.
- **[kube-image-keeper](https://github.com/enix/kube-image-keeper)** (rewrites pod image references and copies images to a registry). It needs a registry of its own anyway. It copies only the images its own cluster uses, by default one per source registry every 5 minutes (15 for Docker Hub), does not cover what Talos itself pulls and needs a running cluster. v3.0.0 is announced as generally available while the documentation of the same release calls it beta; v2 gets bug fixes only.
- **Pull-through cache inside the `prod` cluster.** Managed by Flux and Renovate like any app. But it is not running while `prod` is rebuilt or starts cold, every other environment depends on `prod`, and the 30 GB Longhorn disks of the `prod` workers are shared with application volumes.
- **Pull-through cache outside the clusters (chosen).** Available to every node from its first boot, shared by all environments, no node disk space. It is a service that Flux does not manage.

For the cache software: [zot](https://zotregistry.dev/) serves all upstream registries from one instance and has retention rules. [CNCF Distribution](https://distribution.github.io/distribution/) proxies one upstream per instance. Harbor is much larger than this job needs.

### Charts and other OCI artifacts that Flux fetches

Talos mirrors apply to containerd only. Flux's source-controller downloads OCI charts and artifacts itself, and no mirror setting was found in it (v1.10.2). On 2026-12-07 `prod` had 17 `OCIRepository` sources (`ghcr.io`, `quay.io`, Docker Hub), 4 `HelmRepository` sources over HTTPS and the Git repository on GitHub.

- **Sources stay on the original registries (chosen).** Nothing new to run or to break, and charts are not cached.
- **Rewrite the source URLs to zot.** Cached chart versions survive an outage of the original registry. But there is no fallback: while `fiona` is down, Flux cannot fetch what it does not already hold, during a cluster rebuild too. The HTTPS chart repositories cannot go through zot; [`home-operations/charts-mirror`](https://github.com/home-operations/charts-mirror), already used for `metrics-server`, publishes `external-dns` and `longhorn` as OCI.
- **[Flux Mirror](https://fluxcd.io/blog/2026/08/flux-mirror/)** (scheduled copies into a registry). The same URL rewrite without fallback, and zot would need push access.
- **Persistent storage for source-controller.** Fetched artifacts would survive a pod restart (today they are on temporary storage). It does not fit: Flux installs the storage drivers, so a new cluster could not start it.
- **HTTP proxy or DNS redirect.** The connections are TLS, so neither caches without intercepting them.

## Decision

- One **zot** instance on the NAS `fiona`, installed as a TrueNAS custom app from [`misc/truenas/zot/`](../../misc/truenas/zot/README.md). The catalog of TrueNAS apps showed no zot app.
- It is a pull-through cache: it fetches on demand, serves TLS with the certificate of the NAS, and allows anonymous pull only.
- The nodes of all environments use it through **Talos `RegistryMirrorConfig`** documents, one per upstream registry. The [fallback to the original registry](https://docs.siderolabs.com/talos/v1.14/configure-your-talos-cluster/images-container-runtime/pull-through-cache) stays on, so the cache is never required for a pull. `dev` comes first.
- **Flux sources stay on the original registries.** Charts are small, Flux cannot pick up changes while GitHub is down anyway, and a rewrite would replace an occasional registry outage by a dependency on one NAS. Revisit if registry outages or rate limits on charts start to hurt, and try the rewrite in `dev` first, as a per-environment build step so that `base/` keeps the original addresses for Renovate.
- Spegel is not added. It could later sit in front of zot inside a cluster, at the disk cost above.

## Consequences

- Updates of zot are applied by hand ([ADR 0013](0013-repository-and-tool-boundaries.md): manual, documented settings for appliances). Git can be ahead of what runs.
- TrueNAS lets only root read the private key of its certificate. zot runs as the `apps` user, so a script that runs as root copies the certificate and key to a folder zot can read, at boot and daily. Running zot as root and changing the owner of the TrueNAS files were rejected: the first gives the service more than it needs, the second is undone when TrueNAS writes the files again.
- The cache is trusted for pulls by tag: whoever controls it controls what the nodes run. Images pinned by digest are verified by containerd.
- If `fiona` is down, pulls go to the original registries, but slowly: when the connection gets no answer, containerd waits 30 seconds on each request before it moves on, so even a very small image took [about 2 minutes](#cache-host-unreachable). The [`RegistryMirrorConfig` reference](https://docs.siderolabs.com/talos/v1.14/reference/configuration/cri/registrymirrorconfig) lists no timeout setting. Removing the mirror entries (no reboot) ends the delay during a longer outage.
- Pulls that do not go through containerd are not covered, for example the Helm charts and OCI artifacts that Flux fetches (see above).
- A LAN cache shortens the download, not the unpacking of an image on the node.

## Open before this becomes current

- Talos mirror configuration in the other environments.

Done in `dev` (2026-12-29 and 30): zot passes its checks on `fiona`, the Talos mirror configuration [applies without a reboot](../../misc/truenas/zot/README.md#nodes), a digest-pinned pull of an image in Docker format works through the cache, and the [measurements](#measured-in-dev) below.

## Measured in `dev`

Image `quay.io/keycloak/keycloak:26.7.0` (267 MB), removed from the node between runs, direct and through the cache alternating on the same node. Runs on 2026-12-30, after the backup jobs that use `fiona` had finished:

| Node | Direct | Through zot (image already cached) |
| --- | --- | --- |
| `dev-work-02` | 37 s, 96 s, 126 s | 148 s, 34 s, 57 s |
| `dev-work-01` | 43 s | 25 s |

A test pod downloaded the largest layer (176 MB) at 18 to 83 MB/s from zot and at 21 to 34 MB/s from `quay.io`.

The runs do not show that the cache makes a pull faster or slower. The times of one node vary by a factor of four in both cases, and the download of the whole image from the internet takes only about 10 s: most of a pull is spent on the node. A pull of an image that zot does not hold yet was not measured without other load on `fiona`. What the cache does give here is independence from the registry for images it holds, including rate limits.

### Cache host unreachable

Tested on one worker with an extra, temporary mirror entry for the alias `quay.io:443`, so that `fiona` and the real entries stayed as they were. Pull of a 0.8 MB image, two runs each:

| Mirror endpoint | Pull time |
| --- | --- |
| none | 2 s |
| an address that never answers (`192.0.2.1`) | 122 s |
| a port of `fiona` that the firewall does not open | 123 s, 124 s |

Every pull succeeded from the original registry. The containerd log shows `i/o timeout` and `trying next host` for the mirror. Not tested: zot stopped while `fiona` is up. The port is then reachable and the connection should be refused at once instead of timing out.
