---
status: current
---

# Flux Operator Web UI SSO

Browser sign-in to the Flux Operator Web UI through the identity provider of [ADR 0016](../decisions/0016-identity-and-web-sso.md). Tracking: [#1726](https://github.com/isejalabs/homelab/issues/1726); the first scenario (`bob-adm`, realm `admin`) is [#2233](https://github.com/isejalabs/homelab/issues/2233), the question of operator and read-only access is [#2234](https://github.com/isejalabs/homelab/issues/2234). Rollout rules: [#2198](https://github.com/isejalabs/homelab/issues/2198).

**Status (2026-11-28):** live in `dev`, `qa` and `prod` for the realm `admin`; the owner logged in as `bob-adm` in all three. The on-demand environments `dbg`, `head`, `poc` and `src` sign in against the `prod` Keycloak ([below](#on-demand-environments)); their clusters were not running when that was set up. Accounts of the realm `iseja` have [no access](#everyday-accounts-realm-iseja-no-access), by decision.

## How it works

The Web UI of the operator (port 9080, published by the `HTTPRoute` of [`flux-operator`](../../k8s/infra/flux-system/flux-operator/README.md#access)) has native OIDC. After the login it **impersonates** the user against the Kubernetes API with the username and groups it extracted from the ID token, so Kubernetes RBAC is the authorization and the UI adds no rules of its own. No gateway filter or proxy is involved. The login is enforced by the web server itself, so a way around the gateway does not avoid it: a request to the Service without a session answers 401 (checked in `dev`, `qa` and `prod` through a port-forward, 2026-11-28).

| Part | Where it lives |
| --- | --- |
| Keycloak client `flux-operator` in the realm `admin` | Code: entry `flux-operator-admin` in `oidc_clients` of the `keycloak-realm` unit of [`dev`](../../terragrunt/non-prod/eu-central-1/dev/keycloak-realm/terragrunt.hcl), [`qa`](../../terragrunt/non-prod/eu-central-1/qa/keycloak-realm/terragrunt.hcl) and [`prod`](../../terragrunt/prod/eu-central-1/prod/keycloak-realm/terragrunt.hcl) ([OIDC clients](keycloak-realms.md#oidc-clients)); redirect URI `https://<flux host>/oauth2/callback` |
| Client secret | 1Password item `keycloak-oidc-flux-operator-admin#<env>` (field `password`), written by the `keycloak-realm` unit and delivered by an `ExternalSecret`, rendered by the chart into the web config; never in Git |
| Web config (issuer, claim rules) | `HelmRelease` values `web.config` in the shared component [`flux-operator-sso`](../../k8s/components/apps/flux-operator-sso/README.md) (patch [`helmrelease.yaml`](../../k8s/components/apps/flux-operator-sso/helmrelease.yaml)), included by `envs/<env>` |
| Authorization | `ClusterRoleBinding` of the group `sec.app.flux-operator.admin` to the custom `ClusterRole` [`flux-operator-web-admin`](../../k8s/components/apps/flux-operator-sso/clusterrole.yaml), see [Role](#role-of-the-admin-group) |
| UCS group | `sec.app.flux-operator.admin`, member `bob-adm` ([`ucs-groups.md`](ucs-groups.md)), shared by all environments; membership changes are the owner's |

## Claim handling

The operator's service account may impersonate **any** user and group, so a claim that is forwarded unfiltered would be an escalation (the class of GO-2026-4351, an empty claim granted access before 0.40.0). The config therefore does not use the defaults (`email`, `groups`):

- **groups:** only the entries that start with `sec.app.flux-operator.` are impersonated, a leading `/` (Keycloak's full group path) is removed first. Other groups of the token, for example a `system:masters`, never reach the API server.
- **username:** `oidc:` plus `preferred_username`, so it cannot equal a service account or a `system:` user and the audit log shows where the request came from. Keep the prefix in step with the Kubernetes API OIDC work ([#1766](https://github.com/isejalabs/homelab/issues/1766)).
- **validations:** the login is refused when no `sec.app.flux-operator.*` group is left or the username is empty. A missing `groups` claim yields an empty list (`has()` guard), so it never grants anything and never errors into a default.

How this was checked: an account of the realm `admin` without a `sec.app.flux-operator.*` group was refused at the login (live, `dev`). A token without the `groups` claim was not produced live; for that case the evidence is the source of the running version: a failing or false rule ends the login ([`claims.go`](https://github.com/controlplaneio-fluxcd/flux-operator/blob/v0.64.0/internal/web/auth/claims.go)), and an empty username together with empty groups is rejected independently of the rules ([`user.go`](https://github.com/controlplaneio-fluxcd/flux-operator/blob/v0.64.0/internal/web/user/user.go)).

## Role of the admin group

The chart's predefined roles are not used. `flux-web-user` and `flux-web-admin` read `*/*`, which includes every `Secret` and `ConfigMap`, and `flux-web-admin` adds `patch` on Flux resources and workloads, job creation and pod deletion. The RBAC would then not protect secrets, and every member of the group (and any later Kubernetes API binding of it, [#1766](https://github.com/isejalabs/homelab/issues/1766)) would hold those natively. Decision, after the review of [PR #2241](https://github.com/isejalabs/homelab/pull/2241): the group `sec.app.flux-operator.admin` gets the custom role [`flux-operator-web-admin`](../../k8s/components/apps/flux-operator-sso/clusterrole.yaml), which grants:

| Area | Verbs |
| --- | --- |
| Flux resources (all Flux API groups) | `get`, `list`, `watch` and the actions `reconcile`, `suspend`, `resume`, `download` |
| `deployments`, `statefulsets`, `daemonsets`, `cronjobs`, `jobs` | `get`, `list`, `watch` and the action `restart` |
| `replicasets`, `events` | `get`, `list`, `watch` |
| `pods` | `get`, `list`, `watch`, `delete` (the delete is the pod action; the verb is native) |
| `pods/log` | `get` |

Not granted: `Secret`, `ConfigMap`, any other kind, `patch`/`create`/`update`, node and namespace listing (the dashboard gets the namespace list and the node summary from the operator itself, see the [least-privilege page](https://github.com/controlplaneio-fluxcd/flux-operator/blob/v0.64.0/docs/web/web-least-privilege-rbac.md)). The UI runs in `userActions.access: FineGrained`: it checks the action verb against the user and performs the native `patch`/`create` with the operator's own account (which is `cluster-admin` when the UI is embedded, as here). The group therefore needs no write verb for the Flux actions, so a Kubernetes API login of the same account cannot patch anything. Flux actions are still powerful (a `suspend` of the `Kustomization` of a unit stops its reconciliation); that is the purpose of the admin role and is intended.

### What this hides in the UI

For a `HelmRelease` the UI reads Helm's storage `Secret` (for the inventory of the release) and every `Secret` or `ConfigMap` named in `valuesFrom` (for the resolved values) with the identity of the logged-in user ([`inventory.go`](https://github.com/controlplaneio-fluxcd/flux-operator/blob/v0.64.0/internal/web/inventory.go), [`helm_values.go`](https://github.com/controlplaneio-fluxcd/flux-operator/blob/v0.64.0/internal/web/helm_values.go)). Without access the page says so instead of showing them. Decided (2026-11-28): that stays, also for the admin role, because granting it means `get` on every `Secret` of the cluster. Use `helm`, `kubectl` or `flux` with the admin kubeconfig for that. This is read from the source, not observed in the browser.

## Everyday accounts (realm `iseja`): no access

The rollout rules ([#2198](https://github.com/isejalabs/homelab/issues/2198)) would give `bob` an operator view and other users a read-only view. Decided by the owner (2026-11-28, [#2234](https://github.com/isejalabs/homelab/issues/2234)): **no access** to the Web UI for the realm `iseja`. Nothing is built for it: no group, no binding, no client.

Why it is not just another role binding: the Web UI accepts exactly one OIDC provider (`web.config.authentication.oauth2` is a single object with one `issuerURL`, [`webconfig_types.go`](https://github.com/controlplaneio-fluxcd/flux-operator/blob/v0.64.0/api/v1/webconfig_types.go)), and it is the realm `admin`, which admits only `sec.idm.admins`. Kubernetes RBAC could express both roles, but the accounts cannot log in.

| Option | Assessment |
| --- | --- |
| No access (chosen) | Nothing to run or maintain; only the admin account uses the UI |
| A second, standalone web server for `iseja` ([`web.serverOnly`](https://github.com/controlplaneio-fluxcd/flux-operator/blob/v0.64.0/docs/web/web-standalone.md)) | Keeps the realms apart; costs, per environment, another pod whose service account reads the cluster and impersonates users, a hostname, a client, a secret and two UCS groups |
| The realm `admin` brokers `iseja` logins | No second pod, but everyday accounts enter the administrative realm |
| Accounts of everyday users in the realm `admin` | Contradicts the split of the realms ([ADR 0016](../decisions/0016-identity-and-web-sso.md)) |
| Dex in front of both realms | A further identity component, in the admin login path as well |

To reopen this: build the second web server with its own claim rules that accept only `sec.app.flux-operator.operator` and `.readonly` (never `.admin`, so an everyday account cannot become an administrator through the weaker realm), custom roles without `Secret` and `ConfigMap`, `reconcile` as the only action of the operator role, and pod logs for the operator role only.

## Versions

Flux Operator **0.64.0** (chart and app, pinned in [`ocirepository.yaml`](../../k8s/infra/flux-system/flux-operator/base/ocirepository.yaml)), running in `dev`, `qa` and `prod` (checked 2026-11-28). The SSO was built on 0.62.1 and kept working on the updates. The minimum is 0.40.0 (GO-2026-4351).

## Rollout state

| env | Config | Applied | Verified |
| --- | --- | --- | --- |
| `dev` | yes | yes (2026-11-17) | login of the admin account, refusal of an admin-realm account without a role group, RBAC, Flux health (2026-11-21) |
| `qa` | yes | yes (2026-11-21) | login of the admin account by the owner, RBAC, redirect to the realm login, Flux health (2026-11-21) |
| `prod` | yes | yes (2026-11-21) | RBAC, redirect to the realm login, Flux health (2026-11-21); login of the admin account by the owner (confirmed 2026-11-28) |
| `dbg`, `head`, `poc`, `src` | yes | client in `prod` applied before the overlay | not yet, the clusters were not running |

### On-demand environments

`dbg`, `head`, `poc` and `src` run no Keycloak. As [ADR 0016](../decisions/0016-identity-and-web-sso.md) (decision 2) places them, they register in the `prod` instance: each has its own client `flux-operator-<env>` in the realm `admin` of the unit [`prod/keycloak-realm`](../../terragrunt/prod/eu-central-1/prod/keycloak-realm/terragrunt.hcl), with the redirect URI of its UI only and the secret in the item `keycloak-oidc-flux-operator-admin#<env>`. A test cluster therefore never holds the client secret of `prod`. The same group `sec.app.flux-operator.admin` grants the admin role there.

These clusters depend on `prod` for the browser login only. The operator looks the issuer up in the background and retries every minute ([`oidc.go`](https://github.com/controlplaneio-fluxcd/flux-operator/blob/v0.64.0/internal/web/auth/oidc.go)), so an unreachable `prod` Keycloak breaks logins, not Flux; the CLI stays the way in. Whether the pods of each environment reach `auth.iseja.net` is not checked yet, since the clusters were not running.

`rebuild` is a standing environment that runs a Keycloak of its own (ADR 0016) but has no `keycloak-realm` unit, so its UI has no login yet: published on the `internal` gateway, running with the identity of the operator's service account. Without authentication the UI offers no actions and does not resolve `valuesFrom` ([`webconfig_types.go`](https://github.com/controlplaneio-fluxcd/flux-operator/blob/v0.64.0/api/v1/webconfig_types.go), [`resource.go`](https://github.com/controlplaneio-fluxcd/flux-operator/blob/v0.64.0/internal/web/resource.go)).

## MFA

The realm `admin` requires a second factor ([`keycloak-mfa.md`](keycloak-mfa.md)). At the UI login Keycloak offers the factors the account has configured, OTP and WebAuthn, and presents the one used last. The UI itself adds nothing: the second factor is entirely the realm's.

## Break-glass

The `kubectl` and `flux` CLI with the Talos-issued admin kubeconfig do not use the Web UI or Keycloak, and Flux reconciliation does not depend on the UI login: if Keycloak is down, only the browser login fails. To go back to the open UI, remove the component `components/apps/flux-operator-sso` and its patches from `envs/<env>/kustomization.yaml` (or `helm upgrade` by hand without `web.config` and `valuesFrom`). Checked with the SSO enabled in all three environments (2026-11-21): the CLI with that kubeconfig worked and the `Kustomization`s and the `FluxInstance` stayed healthy.

## Open points

- The username prefix `oidc:` and the group names are the proposal for the Kubernetes API login of [#1766](https://github.com/isejalabs/homelab/issues/1766); decide them there once, so the two do not diverge.
