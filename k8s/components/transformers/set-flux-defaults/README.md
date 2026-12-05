## Purpose

Gives every Flux `Kustomization` and `HelmRelease` the reconciliation settings of the environment instead of a value hardcoded in each unit's `flux/ks.yaml` or `HelmRelease`:

- `spec.interval` of both kinds comes from `FLUX_RECONCILIATION_INTERVAL` in the environment's `cluster-param` ConfigMap (`10m` in `dbg`, `dev`, `poc`, `rebuild`, `src`; `1h` in `head`, `prod`, `qa`, see [`reference/environments.md`](../../../../docs/reference/environments.md#flux-reconciliation-interval)).
- `spec.retryInterval: 1m` on every `Kustomization`, so a unit that fails during a cold bring-up is retried after a minute and not after a whole `spec.interval` (`10m` or `1h`).
- `spec.driftDetection.mode` of every `HelmRelease` comes from `FLUX_DRIFT_DETECTION_MODE` in `cluster-param` (`warn` in all environments for now). Why, and how an environment moves to `enabled`: [ADR 0021](../../../../docs/decisions/0021-helmrelease-drift-detection.md).

The retry interval is the repo's answer to ordering races that cannot be expressed as a `dependsOn`: for example an app's kopiur `SnapshotPolicy` is rejected until the `kopiur-repository` unit has created the `ClusterRepository` that kopiur's admission webhook reads. A `dependsOn` is still the tool for an ordering that must hold at all times, see [`docs/architecture/kustomize.md`](../../../../docs/architecture/kustomize.md#transformers-and-replacements).

## How it works

Two `replacements` files in [`repl/`](repl) copy `data.FLUX_RECONCILIATION_INTERVAL` from `cluster-param` into `spec.interval`, one for `kustomize.toolkit.fluxcd.io/v1` `Kustomization`s and one for `helm.toolkit.fluxcd.io/v2` `HelmRelease`s. The value is copied whole, so it needs no delimiter.

A third file, [`repl/flux-helmrelease-drift-detection.yaml`](repl/flux-helmrelease-drift-detection.yaml), copies `data.FLUX_DRIFT_DETECTION_MODE` into `spec.driftDetection.mode` of every `HelmRelease` (`options.create: true`, the field does not exist in the units). It sets only the mode, so a unit's own `spec.driftDetection.ignore` list is kept.

The retry interval is a JSON6902 patch in [`kustomization.yaml`](kustomization.yaml), selected by kind and group (`Kustomization`, `kustomize.toolkit.fluxcd.io`):

```yaml
- op: add
  path: /spec/retryInterval
  value: 1m
```

## Where it's included

Through [`components/envs/base`](../../envs/base/kustomization.yaml), so all 8 environments get it. Each kind is changed where it is part of the build: a unit's `HelmRelease` in the unit's own `envs/<env>` overlay, a Flux `Kustomization` in the aggregated build under `k8s/bootstrap/cluster/flux/envs/<env>` (see [`replace-path`](../replace-path/README.md#where-its-included)). Elsewhere a `select` matches nothing and does nothing.

## Drift detection in a unit

- **A false positive** (a field the chart renders and another controller rewrites) gets an entry in the unit's own `HelmRelease`, with the narrowest `target` that covers it and a comment naming the controller:

  ```yaml
  spec:
    driftDetection:
      ignore:
        - paths: ["/spec/replicas"] # scaled by the HorizontalPodAutoscaler of the chart
          target:
            kind: Deployment
            name: example
  ```

- **A different mode** for one `HelmRelease`: set `spec.driftDetection.mode` in it and add the label `homelab.iseja.net/self-managed-drift-detection` to its `metadata.labels`, which the replacement rejects. Without the label the replacement overwrites the mode silently, and the `kustomize-build` check ([`kustomize-build-all.sh`](../../../../scripts/ci/kustomize-build-all.sh)) fails. A patch in the unit's `envs/<env>` overlay needs no label: it is applied after this component.
