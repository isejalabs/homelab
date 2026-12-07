---
id: ADR 0023
status: current
---

# Drift detection for Flux HelmReleases

## Context

Flux's helm-controller installs a chart and then, by default, only acts again when the `HelmRelease` or the chart changes. An object the chart created and someone changed by hand (`kubectl edit`, `kubectl scale`, a deleted Deployment) stays changed until the next upgrade. The Flux `Kustomization`s of this repository do not have that gap, kustomize-controller applies their objects again at every interval. The November 2026 implementation audit noted that no `HelmRelease` sets `driftDetection` ([finding F5](../audits/2026-11-implementation.md#f5--workload-hardening-is-thin), [#2350](https://github.com/isejalabs/homelab/issues/2350)).

How drift detection works in the version the clusters run (Flux v2.9.2, helm-controller v1.6.2, the latest `2.x` that the pinned `flux-operator-manifests` artifact offers):

- `spec.driftDetection.mode` is `disabled` (the default), `warn` or `enabled`. With `warn` or `enabled`, and only while the release is otherwise in sync, the controller applies the manifest stored in the Helm release as a server-side dry run and compares the result with the cluster.
- The comparison covers the fields helm-controller owns. A field that another controller adds and the chart does not render (a webhook `caBundle` injected at runtime, a `Secret`'s `data` filled by a certificate controller, a `Service`'s `clusterIP`) is not drift. A field the chart renders and something else changes is drift, as is a change made with `kubectl`: the dry run forces ownership of the chart's fields, so a field someone else changed comes back with the chart's value.
- `warn` records a Warning event with reason `DriftDetected` and the condition `Drifted=True`. `Ready` stays as it is. `enabled` does the same and then patches or recreates the drifted objects.
- `spec.driftDetection.ignore` lists JSON pointers to skip, optionally narrowed with a `target` selector (group, kind, name, namespace, label or annotation selector, regular expressions allowed). The annotation or label `helm.toolkit.fluxcd.io/driftDetection: disabled` on an object excludes it entirely.
- If the dry run fails and finds no change (for example an admission webhook that is down), the reconciliation fails in both modes. `warn` is therefore not free of risk.

The usual false-positive sources are `spec.replicas` under a HorizontalPodAutoscaler, a `caBundle` the chart renders as a placeholder, fields cert-manager's cainjector writes, CRD conversion settings, and non-hook Jobs removed by their TTL. All 22 charts in use were rendered with their values from `base/` in December 2026: none has an HPA, none renders a `caBundle` (cert-manager, CloudNativePG, External Secrets and kopiur inject it into webhooks the chart leaves without one), none has a CRD with a conversion webhook, their Jobs and test Pods are Helm hooks (not part of the compared manifest), and the two chart-rendered Secrets with generated content (Cilium's CA and Hubble server certificate) are not rotated by anything else. No ignore rule is needed today.

## Options considered

- **Leave it disabled.** Hand changes to Helm-managed objects stay unnoticed, unlike everything else Flux manages.
- **`enabled` everywhere at once.** The intended end state, but a false positive the static check missed would show up as a controller fighting another controller in `prod` first, and with no alerting yet ([#2353](https://github.com/isejalabs/homelab/issues/2353)) it might not be noticed.
- **`warn` everywhere for good.** Safe, but nothing reads the events without alerting, and drift is still not corrected.
- **A per-environment mode, `warn` first, then `enabled` environment by environment.** Chosen.

## Decision

1. **Every `HelmRelease` gets its mode from the environment**: `FLUX_DRIFT_DETECTION_MODE` in `k8s/components/envs/<env>/cluster-param.yaml`, copied into `spec.driftDetection.mode` by the [`set-flux-defaults`](../../k8s/components/transformers/set-flux-defaults/README.md) transformer, the same way as the reconciliation interval.
2. **The starting value is `warn` in all eight environments.**
3. **The target is `enabled` everywhere.** An environment moves to `enabled` with a one-line change of its `cluster-param` once it has run with `warn` for a week without an unexplained `DriftDetected` event, in the order `dev` (together with the other non-production environments), then `qa`, then `prod`.
4. **A false positive is fixed in the unit, not globally.** The unit's `HelmRelease` gets a `spec.driftDetection.ignore` entry with the narrowest `paths` and `target` that cover it, with a comment saying which controller writes the field. There is no shared ignore list: a global rule would hide real drift in every other release.
5. **A `HelmRelease` that needs a different mode sets it itself and carries the label `homelab.iseja.net/self-managed-drift-detection`**, which the transformer skips. A patch in a unit's `envs/<env>` overlay is applied after the transformer and wins without the label. The `kustomize-build` check fails on a `HelmRelease` that sets a mode without the label, because the transformer would overwrite it silently.

## Consequences

- Drift on a Helm-managed object shows up in `flux get helmreleases -A` (a `Drifted` condition), in `kubectl get events --field-selector reason=DriftDetected -A` and in the Flux Operator web UI. Until [#2353](https://github.com/isejalabs/homelab/issues/2353) adds alerting, nobody is told.
- Once an environment runs `enabled`, a hand change to a Helm-managed object is reverted at the next interval (`10m` or `1h`). Debugging by hand needs `flux suspend helmrelease <name> -n <namespace>` first and a `flux resume` afterwards, as for a Flux `Kustomization`.
- Every interval costs one server-side dry run per object of each release. At the size of these clusters this is small next to what kustomize-controller already does.
- A failing dry run fails the `HelmRelease` even with `warn`. A webhook that rejects dry runs or is down during a reconciliation now affects releases whose objects it intercepts.
- A chart update can introduce a field that another controller rewrites. The `warn` phase and, later, `DriftDetected` events after an upgrade are where that shows; the fix is the per-unit ignore rule of point 4.
