---
status: planning
---

# zot image cache on `fiona`

A pull-through cache for container images, shared by the Kubernetes clusters of all environments. A node asks [zot](https://zotregistry.dev/) first; zot fetches an image it does not have from the original registry and keeps it. Why zot, and why on the NAS: [ADR 0021](../../../docs/decisions/0021-container-image-cache.md).

| | |
| --- | --- |
| When to use | Installing, updating or removing the image cache |
| Prerequisites | Admin access to the TrueNAS UI and shell on `fiona`; the TrueNAS certificate `fiona_prod`, which covers the host name of `fiona` |
| Steps | [Install](#install), [update](#update) |
| Verify | [Verify](#verify) |
| Rollback | [Remove](#remove) |
| State | Not installed yet. No node uses the cache yet |
| Last exercised | Not exercised yet. The configuration was written from the zot documentation and source and has never been started; anything marked *verify* has to be confirmed on `fiona` |

## Files

| File | Holds |
| --- | --- |
| [`compose.yaml`](compose.yaml) | The container, with the pinned image |
| [`config.json`](config.json) | zot: the cached registries, access, cleanup |

Git holds the wanted state. TrueNAS does not read it from here: every change is copied to `fiona` by hand.

## What the configuration does

- **Registries**: `docker.io`, `factory.talos.dev`, `ghcr.io`, `lscr.io`, `public.ecr.aws`, `quay.io` and `registry.k8s.io`. Each is stored below its own name, so `ghcr.io/org/app` is `/ghcr.io/org/app` in zot. Add a registry here and in the Talos mirror configuration together.
- **Access**: anyone who can reach the port can pull. Nobody can push or delete over the network, because there is no user and the anonymous policy is `read` only. Do not add `create`: whoever can push can change what every cluster runs.
- **Digests**: `compat: docker2s2` stores Docker manifests unchanged, so images pinned by digest still match.
- **Tags**: zot asks the original registry on each pull of a tag. If that registry does not answer within 10 seconds, the stored copy is served.
- **Cleanup**: an image is kept if it was pushed or pulled in the last 90 days, or is one of the 3 most recently pulled of its repository. Nodes pull only images they do not have, so a long-running image can age out and is then fetched again.

## Users and file permissions

zot runs as **UID `0`, GID `0`** (`user: "0:0"` in [`compose.yaml`](compose.yaml)). The reason is the private key: TrueNAS writes `/etc/certificates/fiona_prod.key` with mode `0400` and owner `root` ([middleware source](https://github.com/truenas/middleware/blob/master/src/middlewared/middlewared/etc_files/generate_ssl_certs.py)), and writes it again when the certificates change, so another user such as `apps` (`568`) cannot read it and a changed mode does not last. To make up for it, the container has all Linux capabilities dropped and cannot gain new privileges. *Verify* that zot starts like this.

| Path | Owner (UID:GID) | Mode | Access in the container |
| --- | --- | --- | --- |
| `/etc/certificates/fiona_prod.crt` | `0:0`, set by TrueNAS | set by TrueNAS | read-only mount |
| `/etc/certificates/fiona_prod.key` | `0:0`, set by TrueNAS | `0400`, set by TrueNAS | read-only mount |
| `/mnt/natascha1/data/srv/zot` | `0:0` | `0755` | not mounted |
| `/mnt/natascha1/data/srv/zot/config` | `0:0` | `0755` | not mounted |
| `/mnt/natascha1/data/srv/zot/config/config.json` | `0:0` | `0644` | read-only mount |
| `/mnt/natascha1/data/srv/zot/cache` | `0:0` | `0750` | read-write mount |

## Install

1. Create the dataset `natascha1/data/srv/zot` with a `refquota` of 50 GiB. Use `refquota`, not `quota`: the dataset lies inside `natascha1/data`, whose snapshot tasks are recursive, and the snapshots must not use up the space of the cache.
2. In a shell on `fiona`, create the two folders:

   ```bash
   mkdir -p /mnt/natascha1/data/srv/zot/config /mnt/natascha1/data/srv/zot/cache
   ```

3. Copy [`config.json`](config.json) to `/mnt/natascha1/data/srv/zot/config/config.json`.
4. Set owner and mode:

   ```bash
   chown -R 0:0 /mnt/natascha1/data/srv/zot
   ```

   ```bash
   chmod 0755 /mnt/natascha1/data/srv/zot /mnt/natascha1/data/srv/zot/config
   ```

   ```bash
   chmod 0644 /mnt/natascha1/data/srv/zot/config/config.json
   ```

   ```bash
   chmod 0750 /mnt/natascha1/data/srv/zot/cache
   ```

5. Check that the certificate files are there, with the owner and mode of the [table above](#users-and-file-permissions):

   ```bash
   ls -ln /etc/certificates/fiona_prod.crt /etc/certificates/fiona_prod.key
   ```

6. In the TrueNAS UI open **Apps**, **Discover Apps**, the ⋮ menu next to **Custom App**, then **Install via YAML** ([TrueNAS documentation](https://www.truenas.com/docs/scale/25.10/scaleuireference/apps/installcustomappscreens/)). Name the app `zot` and paste [`compose.yaml`](compose.yaml).
7. Allow the node VLAN to reach `fiona` on TCP port 5000 in the firewall.

zot reads the certificate at startup. *Verify* after the first renewal that the new certificate is served; restart the app if it is not.

## Backup and snapshots

The cache holds only copies of public images and needs neither. The dataset is inside `natascha1/data`, which [`borgmatic` backs up](../../../docs/operations/immich-media-storage.md#borgbackup): the image folder is named `cache` so that the shared exclude `**/cache/` leaves it out. *Verify* after the next restart of the `borgmatic` app that the folder is not in a new archive. The recursive snapshot tasks of `natascha1/data` do include the dataset, so images that zot deletes keep their space until the snapshots expire.

## Verify

Run these from a machine that can reach `fiona`.

The API answers over TLS with `200`:

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://fiona.home.iseja.net:5000/v2/
```

A first pull through the cache returns `200` and a digest:

```bash
curl -sI -H 'Accept: application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.list.v2+json' https://fiona.home.iseja.net:5000/v2/docker.io/library/busybox/manifests/stable
```

An upload is refused with `401` or `403`:

```bash
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://fiona.home.iseja.net:5000/v2/docker.io/library/busybox/blobs/uploads/
```

## Update

1. Merge the Renovate pull request (it is not merged automatically).
2. In the TrueNAS UI edit the `zot` app and paste the new `image:` line. For a changed `config.json`, copy the file again and restart the app.
3. Run [Verify](#verify).

## Remove

Delete the app in the TrueNAS UI and the dataset `natascha1/data/srv/zot`. Nodes with a mirror entry fall back to the original registry; remove the entries as well.
