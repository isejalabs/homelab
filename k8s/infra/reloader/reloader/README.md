# Reloader

[Reloader](https://github.com/stakater/Reloader) restarts a workload when a `Secret` or `ConfigMap` it uses changes. It does so only for workloads that ask for it with an annotation.

## At a glance

| | |
| --- | --- |
| Namespace | `reloader` |
| Runs in | all 8 environments (Flux set `minimal`) |
| Installed via | HelmRelease `reloader` with the OCI chart `oci://ghcr.io/stakater/charts/reloader` |
| Flux Kustomization | `reloader`, depends on `infra-ns` |

## Purpose

Kubernetes does not restart a pod when a `Secret` or `ConfigMap` changes, so an app that reads them only at start keeps the old values. The options looked at and the reasons for the choice are in [#2493](https://github.com/isejalabs/homelab/issues/2493).

## Where it is used

- **Used by**, each for a `Secret` that is written outside its own chart and read only at start: [`onepassword-connect`](../../external-secrets/onepassword-connect/README.md) (credentials), [`external-dns`](../../external-dns/external-dns/README.md) and [`powerdns`](../../../apps/dns/powerdns/README.md) (TSIG keys), [`zigbee2mqtt`](../../../apps/home-automation/zigbee2mqtt/README.md) (MQTT login), [`immichframe`](../../../apps/media/immichframe/README.md) (settings and API keys), and every [`oauth2-proxy`](../../../components/apps/oauth2-proxy/README.md) instance (client and cookie secret).
- **Depends on**: the Kubernetes API only.

## Access

Not exposed. No `Service`; metrics are on port `9090` of the pod, and nothing scrapes them.

## Updates

Chart tag and digest in [`base/ocirepository.yaml`](base/ocirepository.yaml), default flow of [`update-handling.md`](../../../../docs/operations/update-handling.md). The 2.2.x chart line is pinned on purpose: the 3.0 chart (beta when this unit was added) ships the rewritten Reloader v2. Review that major update by hand: values, permissions and annotation behaviour.

## Operations

| Task | Doc |
| --- | --- |
| Flux unit stuck or failing | [`troubleshooting-flux.md`](../../../../docs/troubleshooting/troubleshooting-flux.md) |

## Cheat sheet

Replace `<env>` with the environment.

```sh
flux get ks reloader --context admin@<env>-homelab
kubectl logs -n reloader deploy/reloader --context admin@<env>-homelab

# workloads that opted in
kubectl get deploy,sts,ds -A -o json --context admin@<env>-homelab | jq -r '.items[] | select((.metadata.annotations // {}) | keys | any(contains("reloader.stakater.com"))) | "\(.kind) \(.metadata.namespace)/\(.metadata.name)"'

# what triggered the last restart of a workload
kubectl get deploy <name> -n <namespace> -o jsonpath='{.spec.template.metadata.annotations.reloader\.stakater\.com/last-reloaded-from}' --context admin@<env>-homelab
```

## Upstream

- Source and releases: <https://github.com/stakater/Reloader>
- Documentation: <https://docs.stakater.com/reloader/>

## Opting a workload in

Set this annotation on the `Deployment`, `StatefulSet` or `DaemonSet` (not on the `Secret`). With the bjw-s `app-template` chart it goes to `controllers.<name>.annotations`.

```yaml
metadata:
  annotations:
    reloader.stakater.com/auto: "true" # or secret.reloader.stakater.com/auto
```

Every `Secret` and `ConfigMap` that the pod template references (environment variables and volumes) then triggers a rolling restart when its content changes. With `secret.reloader.stakater.com/auto: "true"` only the `Secret`s do. Use this where Reloader need not act on a `ConfigMap` (none is referenced, or a hashed name or a checksum annotation restarts the pod already); all workloads above except `onepassword-connect` use it.

Opt in only a workload that cannot pick up the change by itself and that can be restarted at any time.

## Known limits

- A change made while Reloader is not running is not picked up later (`syncAfterRestart` is off, see [stakater/Reloader#1089](https://redirect.github.com/stakater/Reloader/issues/1089)). A newly created or a deleted object triggers nothing either (`reloadOnCreate`, `reloadOnDelete` off).
- `Job` and `CronJob` workloads are ignored.
- A `Secret` written by External Secrets changes only when External Secrets writes it. A change of only a `templateFrom` `ConfigMap` is not watched by External Secrets (checked in 2.15.0): it is rendered at the next `refreshInterval` (default 1h), or at once after a change of the `ExternalSecret` itself, for example `kubectl annotate externalsecret <name> -n <namespace> force-sync="$(date +%s)" --overwrite`.

## Permissions

The `ClusterRole` of the chart, bound to the `ServiceAccount` `reloader`:

| Resources | Verbs | What it allows |
| --- | --- | --- |
| `secrets`, `configmaps` | `get`, `list`, `watch` | Read **every `Secret` of the cluster**, including the 1Password Connect credentials, TLS keys and database passwords. No write. |
| `deployments`, `statefulsets`, `daemonsets` | `get`, `list`, `update`, `patch` | Change **any of these workloads**, including its image, command, service account and mounted secrets. In effect this is control over the cluster. |
| `events` | `create`, `patch` | Record events. |

In its own namespace it may also read, create and update `ConfigMap`s. Treat the namespace `reloader` and the chart as trusted as Flux itself. The restriction to annotated workloads is a setting of Reloader, not a permission: RBAC does not know about it.

Narrower alternative, not used: `reloader.namespaces` (with `watchGlobally: false`) gives namespaced `Role`s instead. Every listed namespace must then exist before the release installs, and the app namespaces differ per environment.
