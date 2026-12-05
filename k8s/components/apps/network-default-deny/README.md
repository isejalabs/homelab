# network-default-deny

Opt-in of one namespace for default-deny network policy, the model of [ADR 0021](../../../../docs/decisions/0021-network-policy-model.md). The component adds the `CiliumNetworkPolicy` `default-deny` to the namespace: every pod of it drops any connection, incoming or outgoing, that no policy allows. The only thing it allows itself is DNS to CoreDNS, through Cilium's DNS proxy, so that the workloads' policies can allow outgoing connections by host name (`toFQDNs`).

## Usage

Include it where the namespace is created: for an infra namespace its registration `k8s/infra/<namespace>/_ns/base/kustomization.yaml`, for an app namespace the `base/kustomization.yaml` of the unit that holds its `ns.yaml`:

```yaml
components:
  - ../../../../components/apps/network-default-deny
```

**Opting out:** the namespace registration unit `ns` does not prune ([`ns`](../../../infra/common/ns/README.md)), so removing the component from an infra namespace leaves the policy in the clusters. Delete it by hand in every environment: `kubectl -n <namespace> delete ciliumnetworkpolicy default-deny`.

Before that, every workload of the namespace needs its own policy in its unit (`base/networkpolicy.yaml`), with `enableDefaultDeny` set to `false` for both directions so that it changes nothing until the namespace opts in. The procedure and the checks are in [`docs/architecture/network.md`](../../../../docs/architecture/network.md#network-policies).

## Namespaces that use it

None yet. `keycloak` is next: its allows come first, the opt-in follows once they are in every environment ([#1995](https://github.com/isejalabs/homelab/issues/1995)). The table in [`network.md`](../../../../docs/architecture/network.md#network-policies) lists the namespaces and their allows.
