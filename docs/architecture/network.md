---
status: current
---

# Networking

A request from a LAN client to a pod crosses pieces this repo manages and pieces it doesn't. In-cluster: **Cilium** hands out and BGP-advertises Service/Gateway IPs, **Gateway API** (implemented by Cilium) terminates TLS and routes by hostname, **AdGuard + Unbound** resolve DNS, and **unifi-controller** is only the management UI for the WiFi access points and switches. Outside the cluster and outside this repo entirely: an **OPNsense** HA firewall/router pair is what Cilium's BGP sessions actually peer with, a redundant pair of **UCS (Univention Corporate Server)** machines provide DHCP (reached via DHCP relay on the OPNsense boxes), identity services (Kerberos, LDAP, Active Directory), and DNS for a couple of subdomains, and a separate pair of small Debian LXCs are the actual root nameservers for the whole `iseja.net` zone. None of this is documented as one story anywhere else in the repo — each unit's own README states its addresses, ports and commands (those with real operational depth, like PowerDNS's and Cilium's, are linked from the relevant section below rather than repeated here), and the physical-network side isn't in Git at all.

## End-to-end flow

The flow has three strands that meet at the Gateway's LoadBalancer IP: the DNS lookup that turns a hostname into that IP, the control-plane work that makes the IP reachable, and the request itself. The addresses are the `prod` examples used throughout this page.

```mermaid
flowchart TD
    accTitle: DNS and traffic path from a LAN client to a pod
    accDescr: A LAN client asks AdGuard for a name. AdGuard forwards the internal domain and reverse lookups to Unbound, and in parallel to the OPNsense resolver, and everything else to Quad9 over DoH. Unbound resolves the internal domain through a stub zone to the root nameservers and the answer is the Gateway's LoadBalancer IP. Separately, Cilium LB-IPAM assigns that IP and the Cilium BGP control plane advertises it as a host route from the worker nodes to the OPNsense pair. The client then sends its HTTPS request to the IP; OPNsense routes it to a worker node, the Cilium-implemented Gateway terminates TLS with a cert-manager certificate and matches the HTTPRoute hostname, and the Kubernetes Service forwards to a pod.

    client["LAN client"]

    subgraph dns["1 - DNS: name to Gateway IP"]
        adguard["AdGuard<br/>LoadBalancer 10.8.8.53<br/>filtering, then forward by domain"]
        unbound["Unbound<br/>LoadBalancer 10.8.8.8 and 10.8.8.11<br/>validating recursive resolver"]
        opnresolver["OPNsense resolver<br/>VIP 10.9.9.9<br/>asked in parallel for the same domains"]
        quad9["Quad9<br/>public DoH"]
        roots["root nameservers<br/>10.7.2.10 and 10.7.2.12"]
        adguard -->|"iseja.net and 10.in-addr.arpa"| unbound
        adguard -->|"same queries, in parallel"| opnresolver
        adguard -->|"everything else"| quad9
        unbound -->|"stub zone iseja.net"| roots
    end

    subgraph control["2 - Control plane: make the IP reachable"]
        ipam["Cilium LB-IPAM<br/>bgp-pool assigns the Gateway IP"]
        bgp["Cilium BGP control plane<br/>worker nodes advertise the /32"]
        opnsense["OPNsense HA pair<br/>10.7.8.2 and 10.7.8.3"]
        ipam --> bgp -->|"BGP session"| opnsense
    end

    subgraph request["3 - The request"]
        gateway["Cilium Gateway API Gateway<br/>internal 10.8.8.80 or external 10.8.8.83<br/>TLS terminated, HTTPRoute hostname match"]
        service["Kubernetes Service"]
        pod["Pod"]
        gateway --> service --> pod
    end

    client -->|"1. DNS query, e.g. adguard.prod.iseja.net"| adguard
    roots -->|"answer: the Gateway LB IP, passed back via Unbound and AdGuard"| client
    client -->|"2. HTTPS to the Gateway IP"| opnsense
    opnsense -->|"routes to a worker node"| gateway
```

How to read it: the three numbered strands are explained in the sections below. [Cilium: LB IPAM and BGP route advertisement](#cilium-lb-ipam-and-bgp-route-advertisement) covers strand 2, [Gateway API](#gateway-api-cilium-as-the-implementation) the Gateway and its TLS certificate, and [DNS: AdGuard + Unbound](#dns-adguard--unbound) strand 1, including why the OPNsense resolver is only a fallback. The resolver and root-nameserver hops are physical infrastructure outside this repo, see [Physical network](#physical-network-opnsense-ucs-and-the-root-nameservers).

## Cilium: LB IPAM and BGP route advertisement

[`k8s/infra/kube-system/cilium/base/values.yaml`](../../k8s/infra/kube-system/cilium/base/values.yaml) turns on the two Cilium features everything else here depends on:

```yaml
ipam:
  mode: kubernetes   # pod IPAM — separate from LB-IPAM below
gatewayAPI:
  enabled: true
bgpControlPlane:
  enabled: true
```

**LB IPAM** — each environment gets its own `/24`-ish block via a [`CiliumLoadBalancerIPPool`](../../k8s/infra/kube-system/cilium/envs/) named `bgp-pool`, e.g. [`envs/prod/ip-pool-bgp.yaml`](../../k8s/infra/kube-system/cilium/envs/prod/ip-pool-bgp.yaml):

```yaml
apiVersion: cilium.io/v2alpha1
kind: CiliumLoadBalancerIPPool
metadata:
  name: bgp-pool
spec:
  blocks:
    - start: 10.8.8.8
      stop: 10.8.8.250
```

Every `LoadBalancer` Service or Gateway requests a specific address from that pool with the `io.cilium/lb-ipam-ips` annotation — see [`kustomize.md`](kustomize.md) for how a `base/` placeholder IP (e.g. `192.168.1.253`) gets patched to the real per-env address (e.g. `10.8.8.53`) via `envs/<env>/` overlays. Offsets are kept stable across environments so the same app always lands on the same last octet (e.g. `.8`/`.11` = unbound, `.53` = adguard, `.80` = internal gateway, `.83` = external gateway) — only the `10.8.<N>` block changes per environment, and `<N>` is exactly the environment's single-digit [environment ID](../reference/environments.md#environment-id) (`prod`'s pool is `10.8.8.0/24` because `prod`'s ID is `8`, same `<id>` used for its Proxmox VM IDs and BGP ASN; e.g. `poc`'s, `id=6`, is `10.8.6.0/24`). See [`docs/reference/environments.md#environment-id`](../reference/environments.md#environment-id) for the full per-environment pool table ([`k8s/infra/kube-system/cilium/envs/<env>/ip-pool-bgp.yaml`](../../k8s/infra/kube-system/cilium/envs/) is the source) — each pool's actual `CiliumLoadBalancerIPPool` block only spans `.8`–`.250` of its `/24`, leaving the low and high ends free for infrastructure/reservations.

**BGP** — not L2 announcements — is how those LB IPs actually become reachable from the rest of the network, and the choice matters here for a specific reason: the `10.8.0.0/16` range those pools carve `/24`s out of (informally "the Kubernetes BGP net") is a completely different subnet from `10.7.8.0/24`, the one the Talos nodes' own network interfaces actually sit in — a VLAN dedicated solely to cluster nodes, isolated from every other VLAN/net on the network (DMZ, LAN, other servers, ...). No node has an interface anywhere in `10.8.0.0/16` at all. L2 announcement (Cilium's other LB-IP mechanism, gratuitous-ARP-based) requires the advertised IP to sit in the *same* L2 segment as the node advertising it — it couldn't work across that subnet boundary. BGP has no such requirement: it's a routing-layer (L3) protocol, so any node can advertise a route for any `10.8.x.x/32` IP regardless of what subnet its own interface lives in, and the router (OPNsense, below) just adds that route to its table like any other. That's what makes the LB-IP address space fully independent of node placement — an IP can be reassigned to any node, or advertised redundantly from several, without needing any node to actually hold it as a local address.

Every environment's [`CiliumBGPClusterConfig`](../../k8s/infra/kube-system/cilium/envs/prod/bgp-cluster-config.yaml) peers from the worker nodes (control-plane nodes are explicitly excluded) to two fixed router addresses:

```yaml
apiVersion: cilium.io/v2
kind: CiliumBGPClusterConfig
metadata:
  name: cilium-bgp
spec:
  nodeSelector:
    matchExpressions:
      - key: node-role.kubernetes.io/control-plane
        operator: DoesNotExist
  bgpInstances:
    - name: "instance-64528"
      localASN: 64528
      peers:
        - peerASN: 64520
          peerAddress: 10.7.8.2
        - peerASN: 64520
          peerAddress: 10.7.8.3
```

`10.7.8.2`/`10.7.8.3` sit on the same subnet (VLAN, `10.7.8.0/24`) the Talos nodes themselves live on (confirmed per-environment in `terragrunt/<tier>/eu-central-1/<env>/vehagn-k8s/terragrunt.hcl`, e.g. `gateway = "10.7.8.1"`). These two addresses are **not** documented in this repo — they're a pair of [OPNsense](https://opnsense.org/) firewalls/routers running in an HA setup (physical infrastructure entirely outside Git); `10.7.8.1` is the standard/virtual gateway IP that VMs and nodes actually route through day-to-day, while `.2`/`.3` are the individual OPNsense boxes' own addresses, each peering BGP independently so a route stays advertised even if one box is down. [`bgp-advertisement.yaml`](../../k8s/infra/kube-system/cilium/base/bgp-advertisement.yaml) advertises every `LoadBalancerIP` (Service and Gateway alike) into that BGP session, and [`k8s/infra/kube-system/cilium/README.md`](../../k8s/infra/kube-system/cilium/README.md) has captured `cilium bgp peers`/`cilium bgp routes` output confirming this is live in practice — nodes peer successfully and advertise routes like `10.8.8.80/32`.

## Gateway API: Cilium as the implementation

No `GatewayClass` resource exists in the repo — `gatewayAPI.enabled: true` makes the Cilium operator create one automatically (`gatewayClassName: cilium` on every `Gateway`). [`k8s/infra/gateway-api/gateway/base/`](../../k8s/infra/gateway-api/gateway/base/) defines three:

| Gateway | Listener | LB IP (prod) | Purpose |
| --- | --- | --- | --- |
| `internal` | HTTPS:443 | `10.8.8.80` (shared) | main entry point for every app's `HTTPRoute` |
| `internal-http` | HTTP:80 | `10.8.8.80` (shared) | HTTP→HTTPS redirect only |
| `external` | HTTPS:443 | `10.8.8.83` | reserved for public-facing routes (see [gap](#whats-not-here) below) |

`internal` and `internal-http` deliberately **share one LB IP** via `io.cilium/lb-ipam-sharing-key`, split into two separate `Gateway` objects instead of one Gateway with two listeners, to avoid a Cilium/Envoy route-leak bug that silently broke the HTTP→HTTPS redirect — see [`k8s/infra/gateway-api/gateway/README.md`](../../k8s/infra/gateway-api/gateway/README.md) for the actual mechanism and upstream bug reference, not duplicated here. The split costs `internal-http` restricting `allowedRoutes` to `from: Same`, so only its own redirect route can attach.

Apps attach an `HTTPRoute` to `internal` by `parentRefs`, e.g. [`k8s/apps/dns/adguard/base/http-route.yaml`](../../k8s/apps/dns/adguard/base/http-route.yaml) (already covered in [`kustomize.md`](kustomize.md) as the domain-templating example) — the same pattern repeats for `whoami`, `checkmk-agent`, `longhorn-core`'s UI, `flux-operator`'s UI, and `actualbudget`. No app in the repo currently attaches an `HTTPRoute` to `external`.

**TLS** is one wildcard `Certificate` per Gateway, not per app — [`k8s/infra/gateway-api/gateway/base/cert.yaml`](../../k8s/infra/gateway-api/gateway/base/cert.yaml) issues `*.example.com` (templated to the real per-env domain), referenced by both `internal` and `external`'s `tls.certificateRefs`. The `cloudflare-cluster-issuer` ([base configuration](../../k8s/infra/cert-manager/cert-manager/base/cluster-issuer.yaml)) solves ACME DNS-01 via Cloudflare. Its ACME server varies by environment:

| Environments | Let's Encrypt CA | ACME directory |
| --- | --- | --- |
| `dbg`, `head`, `poc`, `src` | Staging | `acme-staging-v02.api.letsencrypt.org` |
| `dev`, `prod`, `qa`, `rebuild` | Production | `acme-v02.api.letsencrypt.org` |

The base issuer selects staging; `dev`, `prod`, `qa`, and `rebuild` override it in their environment overlays. Certificates from staging are not trusted by real browsers/clients. The environment-specific overrides are in [`k8s/infra/cert-manager/cert-manager/envs/`](../../k8s/infra/cert-manager/cert-manager/envs/).

### Let’s Encrypt production limits and rebuild

The `rebuild` environment has one Gateway wildcard `Certificate` (`gateway-api/cert`). Its rendered identifier set is the single wildcard name `*.rebuild.iseja.net`. The production issuer makes this certificate browser-trusted, but each fresh rebuild that loses the certificate Secret can require a new production issuance.

Let’s Encrypt’s [production rate limits](https://letsencrypt.org/docs/rate-limits/) most relevant to this setup are:

| Limit | Production allowance | What it means for `rebuild` |
| --- | --- | --- |
| Certificates per exact identifier set | 5 in any rolling 7-day period, globally across accounts | This is the tight constraint: a sixth fresh issuance for `*.rebuild.iseja.net` during the window is refused. Revoking a certificate does not reset the limit. |
| Certificates per registered domain | 50 in any rolling 7-day period, globally across accounts | `iseja.net` is the registered domain, so new certificates for names under it share this limit across environments. Qualifying renewals are exempt from this limit. |
| New orders per ACME account | 300 per 3 hours | Far above the expected demand of one Gateway certificate per rebuild. |
| Failed authorizations per identifier per account | 5 per hour | Repeated DNS-01 validation failures can temporarily block attempts for the wildcard identifier. |

So the normal load is low: with only one certificate, the account and registered-domain limits are not expected to be constraints. The operational trade-off is rebuild frequency: up to five fresh production certificates for this exact wildcard set fit in a rolling week; a sixth may be rate-limited until capacity refills. The switch from staging also requires an initial production issuance. Staging has a much higher duplicate-certificate allowance (30,000 per week) and remains useful when repeated rebuilds or validation troubleshooting could exceed production limits; staging certificates are not publicly trusted.

Let’s Encrypt documents [staging limits](https://letsencrypt.org/docs/staging-environment/) separately and notes that staging and production ACME accounts are separate. The limits above were checked on 2026-10-26; see the linked pages for current values.

```yaml
spec:
  acme:
    server: https://acme-staging-v02.api.letsencrypt.org/directory  # base; some envs override
    solvers:
      - dns01:
          cloudflare:
            apiTokenSecretRef: {name: cloudflare-api-token, key: api-token}
```

The Cloudflare API token itself is a `SealedSecret` — see [`secrets.md`](secrets.md#sealed-secrets--for-secrets-committed-as-ciphertext) for how it got there. This is Cloudflare's **only** role in this architecture: issuing certificates. There is no Cloudflare Tunnel or other public-ingress path anywhere in `k8s/` — see the gap noted below.

## Network policies

The model is [ADR 0022](../decisions/0022-network-policy-model.md): a namespace opts in to **default deny** for ingress and egress, and each unit allows its own traffic in `base/networkpolicy.yaml`. Namespaces that have not opted in accept connections from every pod, as before.

| Namespace | Default deny | Allows |
| --- | --- | --- |
| `immich` | not yet ([#2553](https://github.com/isejalabs/homelab/issues/2553)), allows in place | [`immich`](../../k8s/apps/media/immich/base/networkpolicy.yaml) (server, machine learning), [`immich-db`](../../k8s/apps/media/immich-db/base/networkpolicy.yaml) (`immich-db`, Valkey, dump and restore jobs) |
| `keycloak` | yes ([#1995](https://github.com/isejalabs/homelab/issues/1995)) | [`keycloak`](../../k8s/apps/identity/keycloak/base/networkpolicy.yaml) (server, `keycloak-db`, dump and restore jobs), [`keycloak-operator`](../../k8s/infra/keycloak/keycloak-operator/base/networkpolicy.yaml) |
| `zigbee2mqtt` | allows written, opt-in follows ([#2554](https://github.com/isejalabs/homelab/issues/2554)) | [`zigbee2mqtt`](../../k8s/apps/home-automation/zigbee2mqtt/base/networkpolicy.yaml) (egress: MQTT broker, OTA firmware hosts), [`zigbee2mqtt-auth`](../../k8s/apps/home-automation/zigbee2mqtt-auth/base/networkpolicy.yaml) (oauth2-proxy: Gateway in, Keycloak and Zigbee2MQTT out; the ingress policy `zigbee2mqtt-only-from-oauth2-proxy` stays) |
| `unbound` | not yet ([#2555](https://github.com/isejalabs/homelab/issues/2555)) | [`unbound`](../../k8s/apps/dns/unbound/base/networkpolicy.yaml) (resolver pods) |

Single-purpose policies outside that model, each admitting only a login proxy to an application without a login of its own ([ADR 0016](../decisions/0016-identity-and-web-sso.md), point 8): `longhorn-ui-only-from-oauth2-proxy` in [`longhorn-auth`](../../k8s/infra/longhorn-system/longhorn-auth/base/networkpolicy.yaml) ([`longhorn-sso.md`](../identity/longhorn-sso.md)) and `zigbee2mqtt-only-from-oauth2-proxy` in [`zigbee2mqtt-auth`](../../k8s/apps/home-automation/zigbee2mqtt-auth/base/networkpolicy.yaml) ([`zigbee2mqtt-sso.md`](../identity/zigbee2mqtt-sso.md)). The Longhorn chart ships a `NetworkPolicy` for its manager.

**Peers in policy terms.** LAN clients of a `LoadBalancer` Service with `externalTrafficPolicy: Local` (the DNS Services) keep their source address and are outside the cluster, so a rule matches them by address (`fromCIDR: [10.0.0.0/8]`, the internal ranges) or, if any source may connect, as `fromEntities: [world]`; checked in `qa` with Unbound. A CIDR rule does not match pods or cluster nodes; the port in the rule is the container port behind the Service, not the Service port. Pods that query such a Service through its load balancer address arrive as their own pod identity, so they are allowed as pods. Traffic from a Gateway, `internal` or `external`, arrives as the entity `ingress` (`fromEntities: [ingress]`); a policy cannot tell the two apart. In-cluster OIDC clients reach Keycloak by its public hostname, so through a Gateway as well; their egress policy must allow the Keycloak pods (port 8080), because the Gateway's Envoy checks the client's egress against the backend pod and answers 403 "Access denied" otherwise (tested in `dev`: allowing `toEntities: [ingress]`, `toFQDNs` or `world` for the Gateway does not help). The Kubernetes API is `toEntities: [kube-apiserver]`. Destinations outside the cluster are allowed by name (`toFQDNs`), which the namespace's `default-deny` makes possible by sending DNS through Cilium's DNS proxy. kubelet probes, `kubectl exec`, `logs` and `port-forward` are host traffic and are not checked.

**Opting a namespace in:**

1. List every connection of every pod in the namespace, jobs and operator-created pods included: who connects to it, and where it connects to. Switch off a chart's or operator's policy that opens a port to every pod; policies only add up.
2. Write the allows in each unit's `base/networkpolicy.yaml` with `enableDefaultDeny: false` for both directions, so that they change nothing yet. Merge them and let them reach every environment.
3. Add the component [`network-default-deny`](../../k8s/components/apps/network-default-deny/README.md) where the namespace is created (`_ns/base` for infra, the unit with the `ns.yaml` for apps) in a second pull request. The infra registration unit `ns` does not prune: taking the component out again needs a manual `kubectl delete` of `default-deny` per environment. In one go, Flux can apply the deny before the allows: in `dev` Keycloak lost its database for about 100 s that way.
4. Test in `dev` with `track-branch`: from a pod in another namespace the protected ports must time out; every real path (Gateway, in-cluster clients, jobs, operators) must work, and the logs of the workloads and operators must stay clean. Then `qa`, then `prod`.

**When something is blocked:** the connection times out (no reject is sent). Every Cilium agent writes the flows it dropped to a file: `kubectl -n kube-system exec <cilium pod> -c cilium-agent -- cat /var/run/cilium/hubble/events.log`, one JSON object per line, `drop_reason_desc` `POLICY_DENIED` for a policy. Take the agent on the node of the pod that enforces the rule: the destination's for a refused ingress connection, the source's for refused egress. The file survives an agent restart, not a node reboot, and is rotated (10 MB, 3 backups); `UNSUPPORTED_L3_PROTOCOL` drops are left out. `hubble observe` in the same container shows all recent flows, but only the last 4,095, which in `dev` was between 50 s and 4 min. There is no Hubble Relay or UI. For drops as they happen, `cilium-dbg monitor --type drop` still works, and `cilium-dbg bpf policy get <endpoint id>` (ids from `cilium-dbg endpoint list`) what the pod may do. An `Allow Ingress ANY` line there means some policy does not switch on ingress default deny ([ADR 0022](../decisions/0022-network-policy-model.md#context)).

## DNS: AdGuard + Unbound

These are two separate apps, not a sidecar pair — [`k8s/apps/dns/adguard/`](../../k8s/apps/dns/adguard/) and [`k8s/apps/dns/unbound/`](../../k8s/apps/dns/unbound/) each have their own Deployment and `LoadBalancer` Service. AdGuard is the LAN's actual DNS server (filtering/ad-blocking); Unbound is its upstream resolver for anything under the internal domain — [`k8s/apps/dns/adguard/base/config/AdGuardHome.yaml`](../../k8s/apps/dns/adguard/base/config/AdGuardHome.yaml):

```yaml
upstream_dns:
  - https://dns10.quad9.net/dns-query
  - "[/iseja.net/]10.8.8.8 10.9.9.9"
  - "[/10.in-addr.arpa/]10.8.8.8 10.9.9.9"
```

`10.8.8.8` is Unbound's own prod LB IP; `10.9.9.9` is a virtual IP (VIP) for a DNS resolver running on the OPNsense boxes themselves (see [below](#physical-network-opnsense-ucs-and-the-root-nameservers)) — so each of these two `upstream_dns` entries names two equivalent resolvers for the same domains, and `upstream_mode: parallel` sends every such query to both at once and takes the first answer. That keeps internal names resolving, without a stall, when Unbound is down or silently dropping packets (the default `load_balance` mode tries one resolver at a time and waits up to 20 s on a dropping one, see [`troubleshooting-dns.md`](../troubleshooting/troubleshooting-dns.md#6-adguard-stalls-or-logs-operation-not-permitted-while-unbound-is-down)). AdGuard forwards `iseja.net` (and reverse-DNS) queries to that pair, and everything else to Quad9 over DoH. Unbound itself is configured as a validating recursive resolver with a stub-zone for the real domain ([`k8s/apps/dns/unbound/base/config/zones.d/unbound-iseja.conf`](../../k8s/apps/dns/unbound/base/config/zones.d/unbound-iseja.conf)):

```
stub-zone:
    name: "iseja.net."
    stub-addr: 10.7.2.10
    stub-addr: 10.7.2.12
```

`10.7.2.10`/`.12` aren't defined anywhere in `k8s/` — they're a pair of small Debian LXC containers acting as the root/authoritative nameservers for the `iseja.net` zone (see [below](#physical-network-opnsense-ucs-and-the-root-nameservers)), not UCS: UCS's own DNS role is scoped to the `dir.iseja.net`/`home.iseja.net` subdomains, not the root zone.

Both Services are `type: LoadBalancer` with `externalTrafficPolicy: Local` (preserves the client source IP — relevant for AdGuard's per-client filtering rules) and a fixed `io.cilium/lb-ipam-ips` annotation per environment. AdGuard's admin UI is a **separate** `ClusterIP` Service, reached only through the Gateway (`adguard.<domain>` → `internal`), never through the DNS-serving LoadBalancer IP. [`AdGuardHome.yaml`](../../k8s/apps/dns/adguard/base/config/AdGuardHome.yaml) has `dhcp.enabled: false` — AdGuard doesn't hand out DHCP leases itself; that's UCS's job (below). Whether DHCP actually advertises AdGuard's LB IP as clients' DNS server is a UCS-side config question, outside this repo either way.

Unbound's probes are deliberately independent of the internet: the liveness/startup probe runs the image's extended healthcheck against `localhost` (a name unbound answers from its built-in local zone), so a line outage never makes kubelet restart the pod, and `serve-expired`/`prefetch` keep external names answering from stale cache meanwhile. Background and troubleshooting: [`troubleshooting-dns.md`](../troubleshooting/troubleshooting-dns.md#4-unbound-restarts-crashloopbackoff-while-the-internet-is-down) ([#2043](https://github.com/isejalabs/homelab/issues/2043)).

DNSSEC validation is active: the mounted [`unbound.conf`](../../k8s/apps/dns/unbound/base/config/unbound.conf) points `auto-trust-anchor-file` at the root key the image ships (`/usr/local/unbound/iana.d/root.key`, refreshed by `unbound-anchor` at container start), so bogus signed answers fail with `SERVFAIL` and validated ones carry the `ad` flag. `iseja.net` is exempt via `domain-insecure` in the stub-zone file, so the internal zone is never validated. The cluster network has no IPv6 (Cilium `enable-ipv6: false`), so `do-ip6: no` keeps unbound from trying unreachable IPv6 servers. See [`troubleshooting-dns.md`](../troubleshooting/troubleshooting-dns.md#5-external-names-return-servfail-through-unbound-dnssec) for diagnosing validation failures.

## DNS: authoritative zones (PowerDNS)

This section documents a mix of live and planned zones — see the **Status** column in the table below for which row is which (this file's own frontmatter status covers the doc as a whole; per-zone status is more specific than that). Design rationale lives in [`docs/decisions/0011-powerdns-as-dns-server.md`](../decisions/0011-powerdns-as-dns-server.md) and [`0012-tsig-over-ip-acl-for-axfr.md`](../decisions/0012-tsig-over-ip-acl-for-axfr.md); this section is the current-state zone inventory, not the reasoning behind it. For the operational mechanics — per-environment TSIG key setup, configuring `10.7.2.12` as a TSIG-authenticated slave, the AXFR/`pdnsutil` cheat sheet, and quirks encountered live — see [`k8s/apps/dns/powerdns/README.md`](../../k8s/apps/dns/powerdns/README.md) rather than this doc; nothing below duplicates it.

AdGuard and Unbound above are **resolvers** — they answer queries on behalf of LAN clients but aren't authoritative for anything. [`k8s/apps/dns/powerdns/`](../../k8s/apps/dns/powerdns/) (one [`bjw-s-labs` app-template](https://github.com/bjw-s-labs/helm-charts/tree/main/charts/other/app-template) `HelmRelease` per environment) is the first **authoritative** nameserver this repo runs — until now, every authoritative record for `iseja.net` lived outside Git entirely, manually maintained on the two LXCs mentioned [below](#physical-network-opnsense-ucs-and-the-root-nameservers).

| Zone | Master | Slaves | Mechanism | Status |
| --- | --- | --- | --- | --- |
| `<env>.iseja.net` (one per environment, e.g. `prod.iseja.net`) | in-cluster PowerDNS (`gsqlite3` backend) | `10.7.2.12` (once delegated — see below) | Dynamically populated by external-dns (`gateway-httproute`+`service` sources) via RFC2136, TSIG-gated (no IP-ACL — see ADR 0012); `NOTIFY-DNSUPDATE`/`ALSO-NOTIFY` push changes to the slave promptly | in progress — PowerDNS and external-dns are both deployed and live-verified end to end on `dev` (real HTTPRoutes auto-registered, idempotent on repeat sync); PowerDNS also has a real LB IP (`10.8.<env-id>.10`) and a TSIG-signed AXFR-out relationship ready for `10.7.2.12`, but real NS delegation from the current `iseja.net` master (`10.7.2.10`) hasn't happened yet — that's the point of this phase, testing the mechanism before the actual cutover |
| `<env-id>.8.10.in-addr.arpa.` (PTR zone for that environment's own `10.8.<env-id>.0/24` LB-IP range, one per environment) | in-cluster PowerDNS (`gsqlite3` backend, same instance as the forward zone above) | `10.7.2.12` (once delegated — see below) | Dynamically populated by external-dns's `--create-ptr`, same RFC2136/TSIG mechanism as the forward zone; zone name comes from each env's own `DNS_REVERSE_ZONE` cluster-param value (see `k8s/components/transformers/reverse-zone-env`), not derived from the domain like the forward zone is | in progress — same live-verification status as the forward zone above |
| `iseja.net` (root zone) | in-cluster PowerDNS, prod only (`bind` backend, SOPS-encrypted zone file) | `10.7.2.12` | IaC/git-managed records, TSIG-signed AXFR out | planning — supersedes `10.7.2.10`, see [below](#physical-network-opnsense-ucs-and-the-root-nameservers) |
| `dir.iseja.net`, `7.10.in-addr.arpa.` | UCS (unchanged) | in-cluster PowerDNS, prod only | TSIG-signed AXFR in — PowerDNS is a secondary here, UCS stays the real source of truth | planning |

The dynamic per-environment zones have no external master to resync from, so each environment's PowerDNS data lives on a `longhorn-ha` PersistentVolumeClaim (via the `apps/storage/pvc` component, so it's also kopiur-backed) rather than being reconstructed on every restart. The (planned) root-zone and UCS-slave-zone data on the prod instance follows the same reasoning for the parts *this repo* owns, but a UCS or LXC outage simply means those specific slaved zones go stale until reachable again — normal secondary-nameserver behavior, not a design gap.

Two small deliberate app-level changes were needed to make the zone actually correct, beyond the originally-planned "no app changes" scope:

- **HTTPRoutes CNAME to their Gateway's own hostname, rather than each getting a direct A record to the LB IP.** Every Gateway (`internal`, `internal-http`, `external`) carries an `external-dns.kubernetes.io/target` annotation (e.g. `gw-internal.dev.iseja.net`) that external-dns's `gateway-httproute` source reads directly, and a matching `external-dns.kubernetes.io/hostname` under `spec.infrastructure.annotations` (propagated to Cilium's auto-created Service the same way `io.cilium/lb-ipam-ips` already is) so that hostname gets a real A record. Beyond the cleaner architecture (one A record per shared LB IP instead of one per app), this also structurally avoids a confirmed upstream external-dns bug (see below): a shared IP now only ever has one PTR target, not several.
- **Standalone LoadBalancer Services now get their own record too** (`unbound`, `adguard`'s resolver IP, `unifi-controller`, `whoami`'s raw Service) via the same `external-dns.kubernetes.io/hostname` annotation on the Service itself — closing a gap from `--source=service` being enabled since Phase 2 but never actually given a hostname to work from. `whoami`/`adguard` specifically use an `-lb` suffix (`whoami-lb.dev.iseja.net`) since their bare app name is already claimed by their own HTTPRoute's CNAME, and DNS forbids a CNAME and another record type coexisting at the same owner name. PowerDNS's own Service gets the same treatment for its `ns1.<env>.iseja.net` identity (see below).
- Otherwise unchanged from the original plan: `replace-domain`/`prefix-domain` already produce the exact hostnames (e.g. `adguard.prod.iseja.net`) that external-dns's `gateway-httproute`/`service` sources pick up automatically.

**Known upstream bug (external-dns, not PowerDNS)**: when a name has more than one target sharing the same IP, external-dns's rfc2136 provider removes and re-adds that record (and any PTR pointing at it) on every single reconcile cycle, forever — harmless (the records stay correct and resolvable at any point in time), but wasteful. Root cause confirmed in external-dns's own source: `Targets.Same()` compares FQDN-valued targets (PTR/CNAME) without normalizing the trailing dot PowerDNS's AXFR always includes. Tracked upstream at [kubernetes-sigs/external-dns#6555](https://redirect.github.com/kubernetes-sigs/external-dns/pull/6555) (open, unmerged); tracked in this repo at [#1393](https://github.com/isejalabs/homelab/issues/1393). Mitigated (not fixed) by reducing external-dns's `--interval` to each environment's own `FLUX_RECONCILIATION_INTERVAL` instead of its 1m default, and largely avoided structurally by the Gateway-CNAME change above — the one remaining case still exposed to it is a Service assigned more than one LB IP (e.g. `unbound`'s `10.8.<env-id>.{8,11}`), confirmed live to still work correctly, just with the same underlying churn.

`ns1.<env>.iseja.net` (every zone's own NS target and SOA MNAME) needed the same explicit-hostname treatment as the standalone Services above, plus a one-time fix for a PowerDNS default-seeded placeholder MNAME that nothing had previously overridden — see [`k8s/apps/dns/powerdns/README.md`](../../k8s/apps/dns/powerdns/README.md#soa-mname-and-ns1s-own-record) for the actual mechanism, not duplicated here. This is one of three per-environment naming schemes — see [`docs/reference/environments.md#domain-and-naming`](../reference/environments.md#domain-and-naming) for the other two and the full per-environment table.

## Physical network: OPNsense, UCS, and the root nameservers

Everything in this section is physical infrastructure with no representation in this repo at all — it's documented here only because Cilium's BGP config and Unbound's stub-zone both reference it by IP. Almost all of it (per its owner) is itself a future migration candidate into Kubernetes, same as everything else in this homelab.

**OPNsense** — a pair of [OPNsense](https://opnsense.org/) firewalls/routers in an HA configuration is the network's routing layer: `10.7.8.1` is the standard/virtual gateway IP everything else routes through, while `10.7.8.2`/`.3` are the two boxes' individual addresses, each independently peering BGP with the cluster's worker nodes (see [above](#cilium-lb-ipam-and-bgp-route-advertisement)) so LoadBalancer/Gateway routes stay advertised even if one box is down. The boxes also run a DNS resolver of their own, reachable at a separate virtual IP, `10.9.9.9` — AdGuard's [`upstream_dns`](#dns-adguard--unbound) config lists it as the fallback behind Unbound for the internal domain.

**UCS (Univention Corporate Server)** — a redundant pair of UCS machines (`10.7.2.10`/`.12` are *not* these — see below) provide DHCP and identity management (Kerberos, LDAP, and Active Directory — UCS bundles a Samba/AD-compatible domain controller) for the network, plus DNS scoped specifically to the `dir.iseja.net`/`home.iseja.net` subdomains (not the `iseja.net` root zone itself). Being on their own VLAN, DHCP requests from client VLANs reach UCS via the **DHCP relay** service running on the OPNsense boxes — clients broadcast on their local segment, OPNsense relays the request across to UCS's VLAN, and the response is relayed back.

**The `iseja.net` root nameservers** (`10.7.2.10`/`.12`, referenced by Unbound's stub-zone above) are a *separate* pair of machines from UCS — small Debian LXC containers, authoritative for the `iseja.net` zone itself, distinct from UCS's subdomain-scoped DNS role. `10.7.2.10` (today's master) is planned to be superseded by the in-cluster PowerDNS instance described [above](#dns-authoritative-zones-powerdns); `10.7.2.12` keeps its existing slave-only role unchanged, just re-pointed at the new master once that cutover happens.

**WireGuard VPN** — remote clients reach the homelab over the network `10.7.19.0/24`. Its server is the VPS `srv3.iseja.net` (hub address `10.7.19.229`), to which the OPNsense gateway `gw4` connects as a client, so no port has to be forwarded on the home uplink; see [`wireguard-srv3.md`](../operations/wireguard-srv3.md).

**unifi-controller** ([`k8s/apps/network/unifi-controller/`](../../k8s/apps/network/unifi-controller/), its own MongoDB via proxmox-csi — see [`storage.md`](storage.md)) is unrelated to any of the above: it's only the management/adoption UI for the physical WiFi access points and switches, not something k8s traffic flows through, and not a BGP peer, DHCP/identity provider, or nameserver. Its [README](../../k8s/apps/network/unifi-controller/README.md) lists the per-environment address and ports.

## What's not here

- **No WAN-facing ingress path.** The `external` Gateway exists (and gets its own LB IP and cert), but no `HTTPRoute` in the repo attaches to it, and there's no Cloudflare Tunnel or other public-ingress mechanism anywhere in `k8s/`. Cloudflare's only confirmed role is DNS-01 certificate issuance. Whether `external`'s LB IP is NAT'd/port-forwarded to the internet at OPNsense is a router-config question outside this repo either way.
- **ACME staging in four environments** — `dbg`, `head`, `poc`, and `src` issue untrusted staging certificates. The `dev`, `prod`, `qa`, and `rebuild` overlays use Let's Encrypt production.
- **The physical network itself (OPNsense, UCS, the root nameservers) isn't in Git** — everything in the section above is documented from IP references found in-cluster, not from any config this repo actually owns, and most of it is itself a future Kubernetes-migration candidate.
