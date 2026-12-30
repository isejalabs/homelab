---
id: ADR 0022
status: current
accepted: 2026-12-05
---

# Network policy model: default deny per namespace, opted in one namespace at a time

## Context

Until this decision every pod accepted connections from every other pod. Cilium was chosen as the CNI partly for its policy support ([ADR 0008](0008-cilium-bgp.md)), but the repository used it in two narrow places only: the `CiliumNetworkPolicy` objects that admit only an oauth2-proxy to a UI without a login of its own ([ADR 0016](0016-identity-and-web-sso.md), point 8; Longhorn and Zigbee2MQTT). Two charts also ship their own `NetworkPolicy` (Longhorn's manager, and the Keycloak operator's for the Keycloak pods). The Keycloak review ([#1945](https://github.com/isejalabs/homelab/issues/1945)) found the Keycloak server, and its database with every password hash and MFA secret, open to any pod. Settled in [#1995](https://github.com/isejalabs/homelab/issues/1995).

Facts that bound the choice, read from the clusters (Cilium 1.19.11 in `dev`, `qa` and `prod`) or checked in `dev`:

- **Kubernetes `NetworkPolicy` and Cilium's own policies are both enforced** (`enable-k8s-networkpolicy`), and policies **only add up**: an allow in one policy cannot be taken back by another. A chart's policy that opens a port to every pod therefore cancels any tighter policy for that port.
- **Non-default-deny policies are enabled** (`enable-non-default-deny-policies`): a policy with `enableDefaultDeny: false` adds allows without switching its pods to default deny. If several policies select a pod, it is default-deny when one of them asks for it. But Cilium honours a policy's `enableDefaultDeny.ingress` only if that policy has ingress rules: a namespace-wide deny with egress rules alone left ingress open (Cilium added `allow-any-ingress`), so the deny carries an empty ingress rule.
- **Gateway traffic arrives as the Cilium entity `ingress`** (`reserved:ingress`), checked on the Keycloak endpoint behind the `internal` Gateway. All Gateways run in the same Cilium Envoy, so `internal` and `external` cannot be told apart by a policy. Which hostnames are reachable from outside is decided by which Gateway a route attaches to, not by policy. In-cluster OIDC clients such as the oauth2-proxies call Keycloak by its public hostname and so also arrive through the Gateway (checked from a pod in `dev`).
- **Host traffic is not policy-checked**: kubelet probes, `kubectl exec`, `logs` and `port-forward` (the break-glass paths) keep working under default deny.
- **Hubble was off** when this was decided: diagnosis meant `cilium-dbg monitor --type drop` and `cilium-dbg bpf policy get <endpoint>` in the Cilium agent of the pod's node. Since [#2583](https://github.com/isejalabs/homelab/issues/2583) the agents also record dropped flows, see [`network.md`](../architecture/network.md#network-policies).

## Options considered

- **No policies beyond the oauth2-proxy ones (status quo).** Nothing to maintain, but any compromised pod reaches every database and admin port in the cluster.
- **Allow-list per workload.** One policy per workload that turns default deny on for exactly the pods it selects. Easy to add, nothing else changes, but every pod without its own policy stays open, including the ones nobody thought of: a new job, an operator's helper pod, a database instance's init pod. Egress usually stays open.
- **Default deny per namespace, opted in one namespace at a time.** Chosen. One policy selects every pod of a namespace and denies both directions; the workloads' allows sit next to them in their units. A pod added later is closed until someone allows its traffic, which is the point.
- **Cluster-wide default deny** (`CiliumClusterwideNetworkPolicy`). The strongest, but every system namespace (Cilium, CoreDNS, Flux, cert-manager, External Secrets, Longhorn, CloudNativePG, the CSI drivers) would need a complete inventory first, and a mistake there takes the cluster down, not one app. Not now.

## Decision

1. **Namespaces opt in to default deny**, for ingress and egress, by including the component [`network-default-deny`](../../k8s/components/apps/network-default-deny/README.md) where they are created (`_ns/base` for infra namespaces, the unit with the `ns.yaml` for app namespaces). Besides denying, it allows only DNS to CoreDNS, through Cilium's DNS proxy, so that allows by host name work.
2. **Which namespaces:** the ones that hold credentials or personal data, one at a time, starting with `keycloak`. System namespaces (`kube-system`, `flux-system`, `cert-manager`, `external-secrets`, `longhorn-system`, `cnpg-system` and the like) are not opted in by this decision.
3. **Allows live next to the workload**: one file `base/networkpolicy.yaml` per unit, `CiliumNetworkPolicy` objects only (they are needed anyway for entities and host names, and one kind keeps them readable). Every allow sets `enableDefaultDeny: false` for both directions, so it changes nothing until its namespace opts in. Selectors use the pod labels the workload already has, or a label added for the purpose; ports are always given.
4. **Selectors for common peers:** the Gateways by `fromEntities: [ingress]`; the Kubernetes API by `toEntities: [kube-apiserver]`; pods of another namespace by `k8s:io.kubernetes.pod.namespace` plus their labels; destinations outside the cluster by name (`toFQDNs`), never by address, with a comment naming the file where the same host is configured.
5. **Policies shipped by a chart or operator** that open a port to every pod are switched off in an opted-in namespace and replaced by the unit's own policy (Keycloak: `spec.networkPolicy.enabled: false`). Narrower ones (Longhorn's manager policy) can stay.
6. **The oauth2-proxy policies of ADR 0016 point 8 stay as they are**: single-purpose allow-lists that switch their own pods to default deny for ingress. When their namespace opts in, they need no change.
7. **Rollout of an opt-in:** first merge the allows (inert), let them reach every environment, then merge the opt-in of the namespace. Flux reconciles the namespace unit and the workload units independently: when both changed at once in `dev`, the deny arrived about 100 s before the allows, and Keycloak lost its database and the operator the Kubernetes API for that time. Test in `dev` with `track-branch` before merging: a pod in another namespace must be refused, every real path (Gateway, in-cluster clients, jobs, operators) must work, and the logs must stay clean. Then `qa`, then `prod`.

## Consequences

- A pod that reaches an opted-in namespace's database or admin port now has to be one the unit names. The Keycloak database is reachable only from Keycloak, the dump and restore jobs, its own instances and the CloudNativePG operator.
- **Every new destination needs a policy change**, also outgoing ones: a new domain controller, a new bucket host, a webhook, an image download in a job. The symptom is a timeout, not a refusal (`policy-deny-response=none`). Host names appear twice (the configuration and the policy), linked by a comment.
- `toFQDNs` makes the opted-in pods' DNS go through the Cilium agent's DNS proxy. While the agent restarts, new lookups from those pods wait for it.
- The model is Cilium-specific (`CiliumNetworkPolicy`, entities, `enableDefaultDeny`). Changing the CNI means rewriting the policies.
- Follow-ups per namespace are tracked as issues; the procedure and the checks are in [`network.md`](../architecture/network.md#network-policies).
