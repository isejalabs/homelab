# Stand-alone tools

Scripts a human runs by hand; nothing wraps them in `just` and no workflow calls them (the one script a pre-commit hook also runs is [`check-private-terms.sh`](check-private-terms.sh), see below). Each script documents its purpose and usage in a header comment; this README is an index, not a duplicate of that. All of them except `check-private-terms.sh` (plain POSIX `sh`, so a hook can run it on any machine) source [`lib/common.sh`](../lib/common.sh) for logging.

## SOPS bulk operations

Run from the repo root. See [`docs/architecture/secrets.md`](../../docs/architecture/secrets.md) for how SOPS fits into the repo's secrets handling.

| Script | Purpose |
| --- | --- |
| [`sops-encrypt-all.sh`](sops-encrypt-all.sh) | re-encrypts every plaintext file matched by a `.sops.yaml` `path_regex` into its `*.sops.yaml` sibling |
| [`sops-decrypt-all.sh`](sops-decrypt-all.sh) | decrypts every `*.sops.yaml` into its plaintext sibling (`-f`/`--force` to overwrite local edits) |

## Terragrunt state cleanup

Run from the relevant terragrunt unit directory (not the repo root) — see [`terragrunt/README.md`](../../terragrunt/README.md) for the destroy/rebuild workflows these support.

| Script | Purpose |
| --- | --- |
| [`tg-state-rm.sh`](tg-state-rm.sh) | drops state for resources that block `terragrunt destroy` on an unreachable cluster |
| [`volume-remove-state.sh`](volume-remove-state.sh) | drops Proxmox-volume state so `terragrunt destroy` preserves the real disks for reuse |

## Checkmk checks

Run against one Checkmk site; see [`docs/identity/checkmk-sso.md`](../../docs/identity/checkmk-sso.md#regression-check-agent-registration). Needs `curl` and `gum`.

| Script | Purpose |
| --- | --- |
| [`checkmk-agent-registration-check.sh`](checkmk-agent-registration-check.sh) | non-destructive regression check that agent registration still works on a site: a wrong password is refused with 401, and the registration user is accepted for an unknown host name (404 `does not exist`), without registering anything; the secret comes from `CMK_REGISTRATION_PASSWORD` |

## RustFS monitoring identity

Needs 1Password and network access to the RustFS, so not for CI — see the "RustFS monitoring identity" section of [`terragrunt/README.md`](../../terragrunt/README.md) for what the identity is and how to read the output.

| Script | Purpose |
| --- | --- |
| [`rustfs-verify-monitoring.sh`](rustfs-verify-monitoring.sh) | verifies one environment's `<env>-checkmk-monitoring` identity reads quota of its own buckets and is denied everything else (non-mutating) |

## Disclosure guard

The local part of the guard of [ADR 0019](../../docs/decisions/0019-public-disclosure-policy.md), run as the `disclosure-private-terms` pre-commit hook; see [Disclosure guard](../../docs/architecture/ci.md#disclosure-guard) for the list format and where it lives.

| Script | Purpose |
| --- | --- |
| [`check-private-terms.sh`](check-private-terms.sh) | fails when a file contains a term (literal or regex, whole word, case-insensitive) from the private tab-separated list in `DISCLOSURE_TERMS_FILE` (default `~/.config/homelab/disclosure-terms.tsv`), printing only `file:line`; a no-op with a message when no list is configured; `--all` checks every tracked file |

## Keycloak availability drill

Disrupts the cluster, needs a kubecontext and network access to Keycloak, so not for CI — see [`docs/identity/keycloak-drain-drill.md`](../../docs/identity/keycloak-drain-drill.md) for the procedure, the probes and how to read the report.

| Script | Purpose |
| --- | --- |
| [`keycloak-drain-drill.sh`](keycloak-drain-drill.sh) | drains the node of the Keycloak database (or, with `--observe`, only measures while something else disturbs it) and reports the login outage windows, a pod-event timeline and the image pull times; checks the control plane first and refuses `prod` |

## Prometheus proof of concept measurement

Measures the windows of the [kube-prometheus-stack proof of concept](https://github.com/isejalabs/homelab/issues/2747): the edge script and the report run on a workstation, the sampler inside the container of the Checkmk sites. All of them only read. The disturbances of a window go into [`docs/audits/data/2026-12-prometheus-poc-disturbances.tsv`](../../docs/audits/data/2026-12-prometheus-poc-disturbances.tsv).

| Script | Purpose |
| --- | --- |
| [`poc-site-sampler.py`](poc-site-sampler.py) | CPU (including short-lived checks) and PSS memory per Checkmk site plus the container's cgroup, one CSV row per minute, until a fixed end time |
| [`poc-window-edge.py`](poc-window-edge.py) | counters and Proxmox RRD at a window edge: ZFS and NVMe writes, apiserver and etcd, kubelet container CPU |
| [`poc-window-report.py`](poc-window-report.py) | comparison table (mean, p95, maximum, difference) of two window directories |
| [`test-poc-window.py`](test-poc-window.py) | fixture tests of the CPU accounting and of the report |

A window directory holds the sampler CSV and the edge files, here `$HOME/prom-poc/window-a`. Window A runs from 2027-01-04 00:00 to 2027-01-11 00:00 CET.

Schedule the sampler (once, before the window; the transient timer does not survive a reboot of the container, so check it after one):

```bash
ssh root@monitoring1.home.iseja.net 'mkdir -p /root/prom-poc'
```

```bash
scp scripts/tools/poc-site-sampler.py root@monitoring1.home.iseja.net:/root/prom-poc/
```

```bash
ssh root@monitoring1.home.iseja.net "systemd-run --unit=poc-sampler-a --collect --on-calendar='2027-01-03 23:59:00 Europe/Berlin' --timer-property=AccuracySec=1s /usr/bin/python3 /root/prom-poc/poc-site-sampler.py --users qa_k8s,dev_k8s --output /root/prom-poc/window-a.csv --until 2027-01-11T00:00:00+01:00"
```

```bash
ssh root@monitoring1.home.iseja.net 'systemctl list-timers poc-sampler-a.timer'
```

Start and end of the window (by hand, on 2027-01-04 and 2027-01-11, as close to 00:00 as practical; the report divides counters by the real time between the two edges):

```bash
python3 scripts/tools/poc-window-edge.py --label start --out "$HOME/prom-poc/window-a" --talosctl "mise x talosctl@1.14.7 -- talosctl"
```

```bash
python3 scripts/tools/poc-window-edge.py --label end --out "$HOME/prom-poc/window-a" --talosctl "mise x talosctl@1.14.7 -- talosctl"
```

```bash
scp root@monitoring1.home.iseja.net:/root/prom-poc/window-a.csv "$HOME/prom-poc/window-a/"
```

Unlock the SSH agent before an edge. A locked agent takes minutes per host and leaves it out: read the `error:` lines the script prints and run the edge again if a host is missing (the report uses the last `end` edge).

An extra edge on any day in between (`--label mid`) adds finer RRD points. To stop the sampler early: `systemctl stop poc-sampler-a.timer poc-sampler-a.service` on `monitoring1`.

Compare two windows:

```bash
python3 scripts/tools/poc-window-report.py --a "$HOME/prom-poc/window-a" --label-a A --b "$HOME/prom-poc/window-b1" --label-b B1
```

