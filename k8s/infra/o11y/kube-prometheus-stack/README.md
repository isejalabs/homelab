# kube-prometheus-stack

A proof of concept of [kube-prometheus-stack](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack), measured against the Checkmk site of the same cluster. It is not a production monitoring system: nobody is notified.

## At a glance

| | |
| --- | --- |
| Namespace | `o11y` |
| Runs in | `qa` (no Flux set, registered in `k8s/bootstrap/cluster/flux/envs/qa/kustomization.yaml`) |
| Installed via | HelmRelease `kube-prometheus-stack` |
| Flux Kustomization | `kube-prometheus-stack`, no `dependsOn` |

## Purpose

Measured numbers on cluster and Proxmox load before deciding whether Prometheus replaces the `*_k8s` Checkmk sites ([#711](https://github.com/isejalabs/homelab/issues/711)). One Prometheus, Alertmanager without a receiver, Grafana without persistence, kube-state-metrics and node-exporter; 60 s scrape and rule evaluation; 15 days or 15 GB of metrics on a 20 GiB `proxmox-csi` volume. Scraping of etcd, scheduler, controller-manager and kube-proxy is off.

## Where it is used

- **Used by**: the PoC only.
- **Depends on**: `proxmox-csi` (the Prometheus volume) and the CRDs, which the bootstrap `crds` helmfile installs from the same chart pin and the values of `base/helmrelease.yaml`. The central pods run on the worker on `pve6` (`topology.kubernetes.io/zone`); node-exporter runs on every node.

## Access

Not exposed. Port-forward, for example to Grafana (`admin`, password in the `Secret` `kube-prometheus-stack-grafana`):

```bash
kubectl --context admin@qa-homelab -n o11y port-forward svc/kube-prometheus-stack-grafana 3000:80
```

## Updates

The chart is pinned in `base/ocirepository.yaml` (tag and digest); see [`update-handling.md`](../../../../docs/operations/update-handling.md). It stays on one version during the measurement windows. The values in `profiles/trimmed/` repeat default lists of that chart, compare them again on an update.

## Operations

**Profiles.** `base/` is the full profile. The trimmed profile is [`profiles/trimmed/`](profiles/trimmed/kustomization.yaml): uncomment its line in `envs/<env>/kustomization.yaml`. It drops the apiserver and etcd histogram buckets (and the rule groups built on them) and every cAdvisor metric that the chart's rules and dashboards do not query. **The list is provisional**, the final one comes from measurement window B1.

**Removal.** Flux prunes the release when the unit leaves the Flux composition, but the namespace (`prune: disabled`), the volume (the StorageClass retains it) and the operator-created objects stay. Do it in this order:

```bash
kubectl -n o11y get pvc
kubectl -n o11y delete pvc --all
kubectl get pv | grep o11y/
kubectl delete pv <name>
```

Note the volume handle (`kubectl get pv <name> -o jsonpath='{.spec.csi.volumeHandle}'`) before deleting the `PersistentVolume`: the disk behind it stays on the Proxmox host and is deleted there by hand. Then remove what Helm does not own:

```bash
kubectl -n kube-system delete service,endpoints -l app.kubernetes.io/name=kubelet
kubectl delete namespace o11y
```

## Cheat sheet

```bash
flux --context admin@qa-homelab get kustomization kube-prometheus-stack
kubectl --context admin@qa-homelab -n o11y get pods -o wide
kubectl --context admin@qa-homelab -n o11y port-forward svc/kube-prometheus-stack-prometheus 9090
```

Targets: <http://localhost:9090/targets>; series count: query `prometheus_tsdb_head_series`.

## Upstream

- [Chart](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack)
- [Prometheus Operator](https://prometheus-operator.dev/)
