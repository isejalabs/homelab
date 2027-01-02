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
| State | Installed on `fiona`. The nodes of `dev` use it ([Nodes](#nodes)); the other environments do not yet |
| Last exercised | 2026-12-30: tag and digest pulls from `dev` through the cache. Not exercised: a certificate renewal, update and removal; anything marked *verify* is still to be confirmed |

## Files

| File | Holds |
| --- | --- |
| [`compose.yaml`](compose.yaml) | The container, with the pinned image |
| [`config.json`](config.json) | zot: the cached registries, access, cleanup |
| [`sync-cert.sh`](sync-cert.sh) | Copies the certificate and key to where zot can read them |

Git holds the wanted state. TrueNAS does not read it from here: every change is copied to `fiona` by hand.

## What the configuration does

- **Registries**: `docker.io`, `factory.talos.dev`, `ghcr.io`, `lscr.io`, `public.ecr.aws`, `quay.io` and `registry.k8s.io`. Each is stored below its own name, so `ghcr.io/org/app` is `/ghcr.io/org/app` in zot. Add a registry here and in the Talos mirror configuration together.
- **Access**: anyone who can reach the port can pull. Nobody can push or delete over the network, because there is no user and the anonymous policy is `read` only. Do not add `create`: whoever can push can change what every cluster runs.
- **Digests**: `compat: docker2s2` stores Docker manifests unchanged, so images pinned by digest still match.
- **Tags**: zot asks the original registry on each pull of a tag. If that registry does not answer within 10 seconds, the stored copy is served.
- **Cleanup**: an image is kept if it was pushed or pulled in the last 90 days, or is one of the 3 most recently pulled of its repository. Nodes pull only images they do not have, so a long-running image can age out and is then fetched again.

## Users and file permissions

zot runs as **UID `568`, GID `568`** (`apps`, `user: "568:568"` in [`compose.yaml`](compose.yaml)), with all Linux capabilities dropped and no way to gain new privileges.

It cannot read the certificate of TrueNAS directly: `/etc/certificates/fiona_prod.key` has mode `0400` and owner `root`, and TrueNAS writes the files again when the certificates change ([middleware source](https://github.com/truenas/middleware/blob/master/src/middlewared/middlewared/etc_files/generate_ssl_certs.py)), which would undo a changed owner. So [`sync-cert.sh`](sync-cert.sh) runs as `root`, at boot and daily, and copies both files into the dataset for the group `568`. The files of TrueNAS stay as they are. zot notices the new copy and serves it without a restart ([zot source](https://github.com/project-zot/zot/blob/v2.1.24/pkg/api/tls_config_watcher.go)).

Every TrueNAS app that runs as `568` shares this identity, but sees the copy only if the folder is mounted into it.

| Path | Owner (UID:GID) | Mode | Access in the container |
| --- | --- | --- | --- |
| `/mnt/natascha1/gamma/srv/zot` | `0:0` | `0755` | not mounted |
| `/mnt/natascha1/gamma/srv/zot/bin/sync-cert.sh` | `0:0` | `0755` | not mounted |
| `/mnt/natascha1/gamma/srv/zot/config` | `0:0` | `0755` | not mounted |
| `/mnt/natascha1/gamma/srv/zot/config/config.json` | `0:0` | `0644` | read-only mount |
| `/mnt/natascha1/gamma/srv/zot/tls` | `0:568` | `0750` | read-only mount |
| `/mnt/natascha1/gamma/srv/zot/tls/tls.crt`, `tls.key` | `0:568` | `0440` | read-only mount |
| `/mnt/natascha1/gamma/srv/zot/cache` | `568:568` | `0750` | read-write mount |

The script and the folders above it must stay writable by `root` only, because the script runs as `root`.

## Install

1. Create the dataset `natascha1/gamma/srv/zot` with the share type **Generic** and a `refquota` of 50 GiB.
2. In a shell on `fiona`, create the folders:

   ```bash
   mkdir -p /mnt/natascha1/gamma/srv/zot/bin /mnt/natascha1/gamma/srv/zot/config /mnt/natascha1/gamma/srv/zot/cache
   ```

3. Copy [`config.json`](config.json) to `/mnt/natascha1/gamma/srv/zot/config/config.json` and [`sync-cert.sh`](sync-cert.sh) to `/mnt/natascha1/gamma/srv/zot/bin/sync-cert.sh`.
4. Set owner and mode:

   ```bash
   chown -R 0:0 /mnt/natascha1/gamma/srv/zot
   ```

   ```bash
   chmod 0755 /mnt/natascha1/gamma/srv/zot /mnt/natascha1/gamma/srv/zot/bin /mnt/natascha1/gamma/srv/zot/bin/sync-cert.sh /mnt/natascha1/gamma/srv/zot/config
   ```

   ```bash
   chmod 0644 /mnt/natascha1/gamma/srv/zot/config/config.json
   ```

   ```bash
   chown 568:568 /mnt/natascha1/gamma/srv/zot/cache
   ```

   ```bash
   chmod 0750 /mnt/natascha1/gamma/srv/zot/cache
   ```

5. Make the first copy of the certificate and check it against the [table above](#users-and-file-permissions):

   ```bash
   sh /mnt/natascha1/gamma/srv/zot/bin/sync-cert.sh
   ```

   ```bash
   ls -ln /mnt/natascha1/gamma/srv/zot/tls
   ```

6. In the TrueNAS UI open **System**, **Advanced Settings** and add both, running `sh /mnt/natascha1/gamma/srv/zot/bin/sync-cert.sh` as `root`:
   - an **Init/Shutdown Script** of type command, run at **Post Init**;
   - a **Cron Job**, daily.
7. Open **Apps**, **Discover Apps**, the ⋮ menu next to **Custom App**, then **Install via YAML** ([TrueNAS documentation](https://www.truenas.com/docs/scale/25.10/scaleuireference/apps/installcustomappscreens/)). Name the app `zot` and paste [`compose.yaml`](compose.yaml).
8. Allow the node VLAN to reach `fiona` on TCP port 5000 in the firewall.

*Verify* after the first renewal of the certificate that port 5000 serves the new one, and restart the app if it does not.

## Nodes

The nodes use the cache through the Talos patch [`registry-mirrors-1.14.yaml`](../../../terragrunt/_envcommon/vehagn-k8s/talos-patches/registry-mirrors-1.14.yaml): one [`RegistryMirrorConfig`](https://docs.siderolabs.com/talos/v1.14/reference/configuration/cri/registrymirrorconfig) per registry of [`config.json`](config.json), with the fallback to the original registry on. The endpoint of a registry is `https://fiona.home.iseja.net:5000/v2/<registry>` with `overridePath: true`, so that containerd does not put its own `/v2` in front of the registry name.

To add an environment (Talos 1.14 or later), add the patch to `talos_config_patches` of its `vehagn-k8s` unit, for all nodes:

```hcl
{
  path         = "${local.root_path}/_envcommon/vehagn-k8s/talos-patches/registry-mirrors-1.14.yaml"
  machine_type = "all"
}
```

Then plan and apply the unit. Talos applies the change without a reboot.

While `fiona` does not answer, every pull still succeeds but takes [about 2 minutes longer](../../../docs/decisions/0021-container-image-cache.md#cache-host-unreachable). For a longer outage, take the patch out of the unit and apply again. To check a node, this lists one folder per mirrored registry:

```bash
talosctl -n <node-ip> ls /etc/cri/conf.d/hosts
```

## Backup and snapshots

The cache holds only copies of public images and needs neither. [`borgmatic`](../../../docs/operations/immich-media-storage.md#borgbackup) does not mount `natascha1/gamma`, so nothing there is backed up. Do not add a snapshot task for the dataset: it would keep deleted images, and copies of the private key. *Verify* that no recursive task of a parent dataset includes it.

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
2. In the TrueNAS UI edit the `zot` app and paste the new `image:` line. For a changed `config.json` or `sync-cert.sh`, copy the file again; restart the app after a changed `config.json`.
3. Run [Verify](#verify).

## Remove

Delete the app in the TrueNAS UI, the Init/Shutdown Script and the Cron Job, and the dataset `natascha1/gamma/srv/zot`. Nodes with a mirror entry fall back to the original registry; remove the entries as well.
