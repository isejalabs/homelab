---
status: current
---

# Zigbee2MQTT web frontend: authentication approach

How the Zigbee2MQTT web frontend gets human authentication, what the deployed version offers, and how the decided design (oauth2-proxy as a plain reverse proxy plus a `CiliumNetworkPolicy`) behaves for a websocket-heavy single-page app. The investigation is [#2230](https://github.com/isejalabs/homelab/issues/2230), part of [#1767](https://github.com/isejalabs/homelab/issues/1767); the rules of the rollout are in [#2198](https://github.com/isejalabs/homelab/issues/2198), the design in [ADR 0016](../decisions/0016-identity-and-web-sso.md). The implementation is [#2231](https://github.com/isejalabs/homelab/issues/2231), the question who besides `bob-adm` may get in is [#2232](https://github.com/isejalabs/homelab/issues/2232).

**On this page:** [Decision](#decision) · [What Zigbee2MQTT offers](#what-zigbee2mqtt-offers) · [What is deployed, who reaches the frontend](#what-is-deployed-who-reaches-the-frontend) · [How the proxy route behaves](#how-the-proxy-route-behaves) · [Is the proxy route too complicated?](#is-the-proxy-route-too-complicated) · [Roles: everyday accounts](#roles-everyday-accounts) · [The pieces](#the-pieces) · [Break-glass](#break-glass) · [Rollout](#rollout)

## Decision

- **oauth2-proxy as a plain reverse proxy** in front of the Service, against the `admin` realm, authorized by the UCS group `sec.app.zigbee2mqtt.admin`, plus a `CiliumNetworkPolicy` that admits only the proxy to the Zigbee2MQTT pod. The shared proxy pattern is the one built for Longhorn ([#2228](https://github.com/isejalabs/homelab/issues/2228)); there is no second pattern.
- **Zigbee2MQTT's own `auth_token` stays unset.** It cannot be injected by the proxy (see below), and the network policy already closes the bypass.
- **The Gateway `ExternalAuth` route ([#1832](https://github.com/isejalabs/homelab/issues/1832)) is not needed** for this app; the reasons are in [Is the proxy route too complicated?](#is-the-proxy-route-too-complicated).
- **Everyday accounts get no access** (administrator account only), see [Roles](#roles-everyday-accounts).

## What Zigbee2MQTT offers

Read in the source of the deployed version, Zigbee2MQTT `2.14.2` ([`lib/extension/frontend.ts`](https://github.com/Koenkk/zigbee2mqtt/blob/2.14.2/lib/extension/frontend.ts), [`lib/util/settings.schema.json`](https://github.com/Koenkk/zigbee2mqtt/blob/2.14.2/lib/util/settings.schema.json)) and of the default UI package `zigbee2mqtt-windfront` `2.15.0` (the version pinned by that release).

| Topic | What the source says |
| --- | --- |
| Login methods | None besides `frontend.auth_token`, one shared string. No OIDC, no trusted-proxy or header option, no users or roles |
| What `auth_token` protects | Only the websocket. The HTTP server serves the static UI files without any check (`onRequest` has no authentication); `onUpgrade` compares the query parameter `token` of the websocket URL with `auth_token` and otherwise closes the socket with code `4401` |
| Where the token comes from in the browser | Windfront appends `?token=` to the websocket URL, taking it from the page URL's `token` parameter or from the browser's local storage (`z2m-token`). After a `4401` it shows a token form. A proxy cannot add a query parameter to the upgrade request, so it cannot supply the token for the user |
| Websocket endpoint | `<base_url>/api` (default `/api`), same host and port as the UI, plain HTTP upgrade; the UI derives the URL from `window.location`, so it works unchanged behind any proxy that keeps host and path |
| Origin check | None: `handleUpgrade` is called without a `verifyClient`, any `Origin` is accepted |
| What a websocket message can do | Every client message `{topic, payload}` is handed to the MQTT message handler as `<base_topic>/<topic>`, i.e. the same as an MQTT publish: `bridge/request/permit_join`, `bridge/request/restart`, `<device>/set` and so on. There is no read-only mode |
| Binding and TLS | `frontend.host`/`port` (here `0.0.0.0:8080` through `ZIGBEE2MQTT_CONFIG_FRONTEND_PORT`), optional `ssl_key`/`ssl_cert`, optional unix socket, `base_url` for a sub path, `disable_ui_serving` to serve the websocket only |
| Reconnect behaviour of the UI | After a dropped socket the UI retries ten times, then gives up until the page is reloaded |

## What is deployed, who reaches the frontend

- Runs in **`prod` only** ([README](../../k8s/apps/home-automation/zigbee2mqtt/README.md), [`environments.md`](../architecture/environments.md)): the ConBee II stick is attached to one worker. The dev registration was removed after the cut-over of [#1682](https://github.com/isejalabs/homelab/issues/1682), which is closed. `dev` and `qa` do not run the app, so the rollout cannot start in `dev` with the real application; the proxy was proven in `dev` against a stand-in (below), the real rollout is `prod` from `main`.
- The only way to the frontend is the `HTTPRoute` `zigbee2mqtt` on the internal Gateway, host `zigbee2mqtt.prod.iseja.net`, to port 8080 of the Service. Since 2026-11-26 the route ends at the oauth2-proxy and a `CiliumNetworkPolicy` admits only the proxy to that port ([The pieces](#the-pieces)); `frontend.auth_token` is not set.
- **Home Assistant does not use the frontend.** It discovers the devices over MQTT with its own broker credentials (`zigbee2mqtt-mqtt`); `frontend.url` is not set, so Home Assistant does not link to it. A panel in the Home Assistant UI that embeds the frontend would live outside this repository; the owner confirmed before the cut-over (2026-11-26) that none exists.
- The kubelet probes are TCP checks on port 8080 and are not affected by a network policy (host traffic is always admitted by Cilium).
- Nothing else in the repository or in the cluster uses the frontend (no Checkmk check, no scraper).

## How the proxy route behaves

Tested in `dev` (Cilium 1.19.9) on 2026-11-08 in a throwaway namespace: oauth2-proxy `v7.15.6` (generic `oidc` provider, `--allowed-group`, `--code-challenge-method=S256`, `--cookie-expire=3m`, `--cookie-refresh=60s`) behind the internal Gateway, a stand-in for Zigbee2MQTT that serves the real windfront UI and has the websocket and `auth_token` logic of `frontend.ts`, and a minimal OIDC provider with 90 s tokens and a `groups` claim. Real Zigbee2MQTT and the real Keycloak were not used (no coordinator in `dev`; the OIDC client support of [#2227](https://github.com/isejalabs/homelab/issues/2227) did not exist yet), so the results are about the proxy, the Gateway and the websocket, not about Keycloak.

| Check | Result |
| --- | --- |
| Unauthenticated page request | `302` to the provider |
| Unauthenticated websocket handshake | `302`, which a browser treats as a failed handshake: no socket, no data |
| Account outside the group | Callback answers `403`; websocket handshake rejected |
| Member of the group | Page `200`, websocket upgrade works through Gateway and proxy, messages flow both ways, client commands arrive at the upstream |
| Headers seen by the upstream | `Host` and `Origin` unchanged, `X-Forwarded-Proto: https`, `Connection: Upgrade`, `X-Forwarded-User`, `X-Forwarded-Groups` |
| Session cookie and tokens expire while a socket is open | **The open socket stays up**, e.g. for the full 5 minutes of the test with a 3 minute cookie and 90 s tokens. The session is checked only at the handshake |
| New socket or page request after the session is gone | Rejected (`302` to the provider), i.e. fail closed |
| Cookie refresh | Happens on an HTTP request (page load, assets) past the refresh age; a socket alone does not extend the session |
| Direct access to the Service from another namespace and from a non-proxy pod in the same namespace, with the `CiliumNetworkPolicy` | Times out; the proxy path keeps working |

What follows for the user and for the design:

- The cookie lifetime is an upper bound only: in `prod` on 2026-11-28, 2 h 47 min after the login, the token refresh failed (`invalid_grant`, `Token is not active`), the proxy cleared the session and answered the websocket retries with `302`. This is consistent with the Keycloak session idle timeout running out while the tab sent no HTTP request that would refresh the token (the setting was not checked in Keycloak).
- A page that stays open past the session lifetime keeps working until its socket drops. That is acceptable for this app (home network, admin realm, session length is bounded by the cookie lifetime) but is a property to know: revoking the Keycloak session does not cut an open Zigbee2MQTT page.
- When the socket drops after the session has expired, the UI retries ten times against a `302` and then stops; the user reloads the page and goes through the login again. No special handling needed.
- The proxy must be the only way in. The network policy provides that; Zigbee2MQTT's `auth_token` does not help as a second layer because the proxy cannot supply it. Making the user type it once per browser is possible (stored in local storage) but defeats the single sign-on and adds a secret to rotate, so it is not part of the design.
- Without an `Origin` check in Zigbee2MQTT, a page on another site could try to open the websocket. Browsers do not send a cookie with `SameSite=Lax` or `Strict` on a cross-site websocket handshake, so such an attempt fails at the proxy. Set `--cookie-samesite=lax` explicitly (oauth2-proxy sets no attribute by default, and not every browser defaults to `Lax`), never `none`.

## Is the proxy route too complicated?

**No.** What was checked, with the obstacles that exist and why none argues for [#1832](https://github.com/isejalabs/homelab/issues/1832):

| Possible obstacle | Finding |
| --- | --- |
| Websocket through oauth2-proxy | Works. oauth2-proxy proxies upgrades by default (`--proxy-websockets=true`), and the upgrade also works through the Cilium Gateway |
| Session expiry while a socket is open | Socket survives; new connections fail closed (above). Gateway `ExternalAuth` also decides per request, so it would behave the same |
| Zigbee2MQTT `auth_token` as a second layer injected by the proxy | Not possible with oauth2-proxy (no query rewriting). `ExternalAuth` cannot do it either: its specification lets the auth service pass headers on, and has no way to rewrite the query string. The network policy replaces it |
| `X-Forwarded-*` handling | Host, scheme and the upgrade headers arrived intact in this test, which ran with `--reverse-proxy`. The shared component has since turned it off, so the proxy believes no `X-Forwarded-*` header of a caller ([why](oauth2-proxy.md#what-the-component-fixes)) |
| No bypass | Needs the `CiliumNetworkPolicy`; verified. With `ExternalAuth` the policy would have to admit the Gateway's ingress identity, which every route shares, so it would be weaker than admitting one proxy pod |
| Cilium version | Only the proxy route works on the `1.18.14` that `prod` runs (`dev` and `qa` run 1.19.9); nothing in the design needs more |

What moving [#1832](https://github.com/isejalabs/homelab/issues/1832) forward would cost, for the record: Cilium `prod` 1.18 → 1.19 → 1.20 (two minor upgrades, each through `dev`, `qa`, `prod`), the Gateway API CRDs on the experimental channel (the `ExternalAuth` filter is experimental) with the TLSRoute version preservation described in [#1715](https://github.com/isejalabs/homelab/issues/1715), and an authentication service for the filter to call, which is oauth2-proxy again in `auth_request` mode, so no proxy is saved. It gains nothing for Zigbee2MQTT: the same checks happen at the same moment (the handshake), the bypass protection gets weaker and the app gets no extra capability. If it is wanted for other reasons (consolidating the per-app proxies of Longhorn, Zigbee2MQTT and AdGuard into one), it can follow later without redoing the Keycloak side.

## Roles: everyday accounts

Outcome of [#2232](https://github.com/isejalabs/homelab/issues/2232): **no access for the everyday accounts** (realm `iseja`), decided from the same source reading:

- There is no read-only mode: every websocket message becomes an MQTT publish (see the table above), including `bridge/request/restart`, `permit_join` and device `set` commands. A UI that "only looks" is not an enforced restriction.
- A proxy cannot filter it: oauth2-proxy authenticates the upgrade request and then relays frames without looking at them; method and path rules see `GET /api` for read and write alike. Filtering frames would need a custom websocket-aware proxy, which is a new component to maintain for a UI used by the administrator alone.
- A second realm provider on the proxy would therefore only widen access without any read-only guarantee.

Consequently only `sec.app.zigbee2mqtt.admin` exists; no `operator` or `readonly` group is created in UCS.

## The pieces

| Piece | Where |
| --- | --- |
| Proxy: `HelmRelease` `oauth2-proxy` in `zigbee2mqtt`, realm `admin`, allowed group `sec.app.zigbee2mqtt.admin`, one extra argument `cookie-samesite: lax`, no `skip-auth-route` | [`zigbee2mqtt-auth`](../../k8s/apps/home-automation/zigbee2mqtt-auth/README.md) with the [component](../../k8s/components/apps/oauth2-proxy/README.md) |
| `CiliumNetworkPolicy` `zigbee2mqtt-only-from-oauth2-proxy`: the pod accepts TCP 8080 from the proxy pods only | [`zigbee2mqtt-auth/base/networkpolicy.yaml`](../../k8s/apps/home-automation/zigbee2mqtt-auth/base/networkpolicy.yaml) |
| Route: `backendRef` `zigbee2mqtt` → `oauth2-proxy` (port 80) | `rules` in [`zigbee2mqtt/envs/prod/helmrelease.yaml`](../../k8s/apps/home-automation/zigbee2mqtt/envs/prod/helmrelease.yaml) |
| Keycloak client `zigbee2mqtt` in `admin` | `oidc_clients` entry `zigbee2mqtt-admin` of the `prod` `keycloak-realm` unit ([#2227](https://github.com/isejalabs/homelab/issues/2227)) |
| Secret `oauth2-proxy` (client ID, client secret, cookie secret) | 1Password items `keycloak-oidc-zigbee2mqtt-admin#prod` (written by Terragrunt) and `oauth2-proxy-zigbee2mqtt#prod` (field `cookie-secret`), External Secrets |
| UCS group `sec.app.zigbee2mqtt.admin` with `bob-adm` | UCS, maintained by hand; a change needs the owner's go ([`ucs-groups.md`](ucs-groups.md)) |

The namespace's default-deny model ([ADR 0022](../decisions/0022-network-policy-model.md), [`network.md`](../architecture/network.md#network-policies)) adds the proxy's allows (policy `oauth2-proxy` in the same file: Gateways in on 4180, Keycloak and Zigbee2MQTT out on 8080) and Zigbee2MQTT's egress allows (`zigbee2mqtt/base/networkpolicy.yaml`); this policy stays as it is. The policy selects the Zigbee2MQTT pod by its two labels and admits the proxy on port 8080 only. The pod makes only outgoing connections (MQTT broker, serial device), which an ingress rule does not touch. The Service is `zigbee2mqtt` on 8080 and the pod labels `app.kubernetes.io/name` and `app.kubernetes.io/instance` are `zigbee2mqtt` (rendered from the `app-template` chart 5.3.0 of the HelmRelease).

## Break-glass

The frontend without Keycloak, UCS, the proxy or the Gateway; needs only the cluster admin kubeconfig:

```sh
kubectl port-forward -n zigbee2mqtt svc/zigbee2mqtt 8080:8080 --context admin@prod-homelab
# then http://localhost:8080
```

This goes to the pod directly and is the one unauthenticated way in; it is as protected as the kubeconfig. Tested in `prod` on 2026-11-26 with the policy applied: the page answers `200` and the websocket upgrade `101`. Zigbee2MQTT does not depend on the proxy to run: pairing and the Home Assistant integration (MQTT) are unaffected when the login is down.

## Rollout

Zigbee2MQTT runs in `prod` only and `prod` applies run from `main`, so the rollout was two merges:

| Step | State |
| --- | --- |
| 1. Keycloak client `zigbee2mqtt` in `prod` | done 2026-11-25: [#2255](https://github.com/isejalabs/homelab/pull/2255) merged and `keycloak-realm` applied from `main` (3 added, a second plan shows no changes) |
| 2. 1Password item `oauth2-proxy-zigbee2mqtt#prod` (field `cookie-secret`, 32 random bytes), UCS group `sec.app.zigbee2mqtt.admin` with `bob-adm` | done: group created on the master on 2026-11-25; on 2026-11-26 the item created, the Keycloak group sync run and the user cache of realm `admin` cleared (Keycloak shows the group with one member; a new membership is not seen by a cached user, see [`longhorn-sso.md`](longhorn-sso.md#rollout)) |
| 3. Unit, policy and route switch | done 2026-11-26: [#2256](https://github.com/isejalabs/homelab/pull/2256) merged, the Flux Kustomization `zigbee2mqtt-auth` became ready, the secret synced and the route points at `oauth2-proxy` |
| 4. Live test in `prod` | without a login, passed 2026-11-26: page, other paths, `POST` and the websocket handshake on `/api` answer `302` to the `admin` realm (PKCE `S256`), also with a forged cookie; the Keycloak login page loads; pods in `default` and in `zigbee2mqtt` time out on port 8080 of the pod and of the Service while they reach the proxy; break-glass port-forward works. On 2026-11-28 both pods run without restarts and MQTT publishing continues without errors. Login test on 2026-11-28, reported by the owner as passed: `bob-adm` logs in and the device list updates live, a reload after more than 5 minutes works, an account outside the group is denied, Home Assistant devices respond. The proxy log backs the login and a websocket that stayed open for 21 minutes; it holds no callback of a denied account, so the proxy's own `403` was not exercised in `prod` (the running proxy has `--allowed-group=sec.app.zigbee2mqtt.admin`) |

Rollback: remove the `rules` entry from `envs/prod/helmrelease.yaml` of `zigbee2mqtt` **and** the unit from `flux/envs/prod`; removing only the route switch or only the unit leaves a policy or a route that cuts the frontend off. `dev` and `qa` do not run the application, so there was no environment to try the switch in before `prod`; the proxy itself was proven against a stand-in in `dev` (above).
