# Keycloak

[Keycloak](https://www.keycloak.org/) is the identity provider for web single sign-on: users sign in with their UCS accounts and apps trust the tokens it issues. One replica, with its own [CloudNativePG](../../../infra/cnpg-system/cloudnative-pg/README.md) database.

## At a glance

| | |
| --- | --- |
| Namespace | `keycloak` |
| Runs in | `dev`, `qa`, `prod`, `rebuild` (Flux set `standing`) |
| Installed via | Custom resources `Keycloak` and `Cluster` (CloudNativePG), an `HTTPRoute`, a `CronJob` for the database dump; the servers are created by the [Keycloak operator](../../../infra/keycloak/keycloak-operator/README.md) and the [CloudNativePG operator](../../../infra/cnpg-system/cloudnative-pg/README.md) |
| Flux Kustomization | `keycloak`, depends on `cloudnative-pg`, `gateway-api`, `keycloak-operator`, `longhorn` |

## Purpose

One place that knows who may sign in to what. UCS stays the authoritative directory (Keycloak federates it read-only over LDAPS), Keycloak adds OIDC/SAML for the apps, MFA and separate everyday and admin accounts. Why Keycloak and why in the cluster: [ADR 0016](../../../../docs/decisions/0016-identity-and-web-sso.md); tracking issue [#1826](https://github.com/isejalabs/homelab/issues/1826).

## Where it is used

- **Used by**: the Terragrunt unit `keycloak-realm` (`dev`, `qa`, `prod`) logs in with the bootstrap admin and manages the realms `iseja` (everyday accounts) and `admin` (`*-adm` accounts), see [`keycloak-realms.md`](../../../../docs/identity/keycloak-realms.md). No application is an OIDC client yet; the clients come with [#1827](https://github.com/isejalabs/homelab/issues/1827) and the per-service integrations.
- **Depends on**:
  - the `keycloak-db` PostgreSQL cluster in the same namespace (CloudNativePG, volume on `longhorn-ha`);
  - the `internal` Gateway in `gateway-api` (TLS ends there, Keycloak speaks plain HTTP on 8080);
  - the UCS domain controllers on LDAPS `7636` and the UCS CA, mounted from the Secret `keycloak-ucs-ca`;
  - External Secrets and 1Password for the bootstrap admin, the database dump credentials, the dump heartbeat URL (`qa`, `prod`) and the CA;
  - RustFS on `fiona` (the S3-compatible NAS) for the daily dump, bucket `<env>-keycloak-db`.
- **Network policy**: [`networkpolicy.yaml`](base/networkpolicy.yaml) lists every connection of the server, `keycloak-db` and the dump and restore jobs (model: [ADR 0022](../../../../docs/decisions/0022-network-policy-model.md)). The operator's own `NetworkPolicy` is switched off in the `Keycloak` CR because it opened 8080 and 9000 to every pod. The namespace is default-deny ([`_ns/base`](../../../infra/keycloak/_ns/base/kustomization.yaml)), so a new destination (another domain controller, a different bucket host, a new download in the dump job) then needs an entry here, or it times out.

## Access

The subdomain is `auth`, not `keycloak`. The general scheme is in [`reference/environments.md`](../../../../docs/reference/environments.md#domain-and-naming).

| env | Base URL | Admin console of the `master` realm |
| --- | --- | --- |
| `dev` | [https://dev-auth.dev.iseja.net](https://dev-auth.dev.iseja.net) | [https://dev-auth.dev.iseja.net/admin/master/console/](https://dev-auth.dev.iseja.net/admin/master/console/) |
| `qa` | [https://qa-auth.qa.iseja.net](https://qa-auth.qa.iseja.net) | [https://qa-auth.qa.iseja.net/admin/master/console/](https://qa-auth.qa.iseja.net/admin/master/console/) |
| `rebuild` | [https://rebuild-auth.rebuild.iseja.net](https://rebuild-auth.rebuild.iseja.net) | [https://rebuild-auth.rebuild.iseja.net/admin/master/console/](https://rebuild-auth.rebuild.iseja.net/admin/master/console/) |
| `prod` | [https://auth.iseja.net](https://auth.iseja.net) | [https://auth.iseja.net/admin/master/console/](https://auth.iseja.net/admin/master/console/) |
| `dbg`, `head`, `poc`, `src` | not deployed: Keycloak runs only in the standing environments ([ADR 0016](../../../../docs/decisions/0016-identity-and-web-sso.md), point 2) | |

- **Prod is the exception to the scheme**: it does not get the environment prefix and, unlike every other app, is not under `prod.iseja.net`. The hostname is overridden in [`envs/prod`](envs/prod/kustomization.yaml) for both the `Keycloak` resource and the `HTTPRoute`; the Terragrunt `keycloak_url` must equal it (checked by `kustomize-build`).
- **Reachability**: the `HTTPRoute` is attached to the `internal` Gateway only (LB address `10.8.<env-id>.80`, e.g. `10.8.3.80` in `dev`), so it answers from the LAN, not from the internet. What that exposes: [`keycloak-exposure.md`](../../../../docs/identity/keycloak-exposure.md).
- **Login**: the `master` realm has a local bootstrap admin; username and password are in 1Password, vault `K8S`, item `keycloak-bootstrap-admin#<env>`. The realms `iseja` and `admin` sign in through UCS. When UCS or a realm is down: [`keycloak-break-glass.md`](../../../../docs/identity/keycloak-break-glass.md).

### Realm URLs

The base URL above lands in the `master` realm. Every realm has its own address under the same host, and its own login session: signing in or out of one realm does not touch the others.

| env | Realm `iseja` (everyday accounts), account console | Realm `admin` (`*-adm` accounts), account console |
| --- | --- | --- |
| `dev` | [https://dev-auth.dev.iseja.net/realms/iseja/account/](https://dev-auth.dev.iseja.net/realms/iseja/account/) | [https://dev-auth.dev.iseja.net/realms/admin/account/](https://dev-auth.dev.iseja.net/realms/admin/account/) |
| `qa` | [https://qa-auth.qa.iseja.net/realms/iseja/account/](https://qa-auth.qa.iseja.net/realms/iseja/account/) | [https://qa-auth.qa.iseja.net/realms/admin/account/](https://qa-auth.qa.iseja.net/realms/admin/account/) |
| `rebuild` | [https://rebuild-auth.rebuild.iseja.net/realms/iseja/account/](https://rebuild-auth.rebuild.iseja.net/realms/iseja/account/) | [https://rebuild-auth.rebuild.iseja.net/realms/admin/account/](https://rebuild-auth.rebuild.iseja.net/realms/admin/account/) |
| `prod` | [https://auth.iseja.net/realms/iseja/account/](https://auth.iseja.net/realms/iseja/account/) | [https://auth.iseja.net/realms/admin/account/](https://auth.iseja.net/realms/admin/account/) |

Paths below the base URL, for any realm `<realm>` (`master`, `iseja`, `admin`):

| Path | What it is |
| --- | --- |
| `/realms/<realm>/account/` | Account console: sign in as a user of that realm, see and end own sessions ("Device activity") |
| `/realms/<realm>/protocol/openid-connect/logout` | Ends the browser's SSO session in that realm (asks for confirmation) |
| `/admin/master/console/#/<realm>` | Manage that realm; the console itself is signed in to `master` |
| `/realms/<realm>/.well-known/openid-configuration` | OIDC discovery (issuer, endpoints) of that realm |

### Signing out and ending sessions

An application keeps its own session next to Keycloak's SSO session, so signing out of one does not sign out of the other. To sign in as a different user of an application, end both, in this order:

1. **Sign out of the application** (for example Checkmk's user menu). Otherwise its own session survives and the next page load is still the old user.
2. **End the Keycloak SSO session of the realm** the old user came from, by opening `/realms/<realm>/protocol/openid-connect/logout` of that realm and confirming. Without this the application's *Login with SSO* signs the old user straight in again, without a prompt.
3. **Sign in again**; the login form now asks for credentials, and the new user must be in the realm the application trusts.

To end sessions for a user from the server side instead of from their browser (the user is not at hand, or the browser's cookie is gone): open the admin console of `master`, switch to the realm, then *Users* → the user → *Sessions* and sign out the sessions, or *Sessions* in the realm menu to sign out all of them. The user's tokens stay valid until they expire (minutes), the application sessions as well.

A private window, or a second browser profile, avoids all of this for a one-off test: it carries no cookies.

## Updates

- **Keycloak version**: the `Keycloak` resource sets no `spec.image`, so the version is the one the operator ships. It follows the release of the [Keycloak operator](../../../infra/keycloak/keycloak-operator/README.md) (vendored under its `base/vendor/`).
- **PostgreSQL version**: pinned with tag and digest in `spec.imageName` of [`base/cluster.yaml`](base/cluster.yaml); a kustomize replacement copies it into the dump job. Every update is a manual PR, a major one runs `pg_upgrade`: [Upgrading PostgreSQL](../../../../docs/identity/keycloak-backup-restore.md#upgrading-postgresql).
- **Per environment**: `dev`, `qa` and `rebuild` follow `base/`. `prod` pins its own versions under `envs/prod/` and takes an update only after a 7-day age gate and a manual merge: [Staged rollout: Keycloak and CloudNativePG](../../../../docs/operations/update-handling.md#staged-rollout-keycloak-and-cloudnativepg). Besides the pins, `envs/prod/` carries the hostname, dump bucket and 1Password key overrides.

## Operations

| Task | Doc |
| --- | --- |
| Sign in when UCS or a realm is down; rotate the admin credential | [`keycloak-break-glass.md`](../../../../docs/identity/keycloak-break-glass.md) |
| Back up, restore and drill the database; upgrade PostgreSQL | [`keycloak-backup-restore.md`](../../../../docs/identity/keycloak-backup-restore.md) |
| Realms, LDAP federation, UCS groups (Terragrunt) | [`keycloak-realms.md`](../../../../docs/identity/keycloak-realms.md) |
| What can reach Keycloak, trusted proxy headers, network policy | [`keycloak-exposure.md`](../../../../docs/identity/keycloak-exposure.md) |
| Flux unit stuck or failing | [`troubleshooting-flux.md`](../../../../docs/troubleshooting/troubleshooting-flux.md) |

## Cheat sheet

Replace `<env>` with `dev`, `qa` or `rebuild`. A cold start takes up to about 15 minutes (image pull, `initdb`, Keycloak's first start), so `Ready` can lag; the Flux Kustomization has a 20-minute timeout for that reason.

```sh
# state of the three Flux units and of the workload
flux get ks cloudnative-pg keycloak-operator keycloak --context admin@<env>-homelab
kubectl get keycloak,cluster,httproute,externalsecret -n keycloak --context admin@<env>-homelab
kubectl get pods -n keycloak --context admin@<env>-homelab

# logs (the pod is keycloak-0; the database primary is keycloak-db-1)
kubectl logs -n keycloak keycloak-0 -f --context admin@<env>-homelab
kubectl logs -n keycloak keycloak-db-1 --context admin@<env>-homelab

# is the issuer what it should be? (must equal the hostname in the table above)
curl -s https://<hostname>/realms/master/.well-known/openid-configuration | jq -r .issuer

# bootstrap admin from 1Password (revealed on screen only)
op item get 'keycloak-bootstrap-admin#<env>' --vault K8S --fields label=username,label=password --reveal

# database dumps: list, take one now, restore (see keycloak-backup-restore.md before restoring)
just backup::keycloak::list -e <env>
kubectl create job --from=cronjob/keycloak-db-dump manual-$(date +%Y%m%d-%H%M) -n keycloak --context admin@<env>-homelab
just backup::keycloak::restore -e <env> --identity <age private key file>

# reach the pod without the Gateway (API and discovery only; the console does not work this way)
kubectl port-forward -n keycloak svc/keycloak-service 18080:8080 --context admin@<env>-homelab

# force a reconcile
flux reconcile ks keycloak --with-source --context admin@<env>-homelab
```

## Upstream

- Homepage and docs: <https://www.keycloak.org/>, operator guide <https://www.keycloak.org/operator/installation>, reverse proxy guide <https://www.keycloak.org/server/reverseproxy>
- Source: <https://github.com/keycloak/keycloak>, operator manifests <https://github.com/keycloak/keycloak-k8s-resources>
- Releases: <https://github.com/keycloak/keycloak/releases>

## Installation

Done once per environment, **before the Flux units `cloudnative-pg`, `keycloak-operator` and `keycloak` are reconciled there** (the pull request that adds the environment to the Flux set `standing`, see [`environments.md`](../../../../docs/architecture/environments.md)). Flux creates the workload; the items below are the things it cannot create itself. Without them the `ExternalSecret`s stay `SecretSyncedError`, the database dump fails and Keycloak does not get its bootstrap admin; the units recover on their own once the items exist (refresh interval 1 h, or force it, see the cheat sheet), but the first start then takes longer.

| # | What | How | Per environment? |
| --- | --- | --- | --- |
| 1 | RustFS bucket `<env>-keycloak-db`, its scoped user and the 1Password item `keycloak-db#<env>` | Apply the Terragrunt unit `rustfs-keycloak-db` (step 1 below) | yes |
| 2 | 1Password item `keycloak-bootstrap-admin#<env>` | Create it by hand (step 2 below) | yes |
| 3 | 1Password item `ucs-ca` with the property `ca.pem` | Exists once for all environments (step 3 below) | no, shared |
| 4 | DNS name of the Keycloak URL | `dev`, `qa`, `rebuild`: created by `external-dns`. `prod` only: `auth.iseja.net` is outside the zone `external-dns` manages and is created by hand (step 4 below) | `prod` only |
| 5 | 1Password item `keycloak-ldap-bind#<env>` | Needed only by the Terragrunt unit `keycloak-realm`, not by the workload: [`keycloak-realms.md`](../../../../docs/identity/keycloak-realms.md#prerequisites) | yes |
| 6 | healthchecks.io check and the 1Password item `keycloak-db-heartbeat#<env>` | Only for an environment whose overlay registers the heartbeat (`qa`, `prod`; `dev` and `rebuild` have none on purpose). Without it the dump still runs, but nothing alerts when it fails: [`keycloak-backup-restore.md`](../../../../docs/identity/keycloak-backup-restore.md#alerting), steps 1 and 2 | yes, where registered |

### 1. Bucket, user and database-dump credentials

From a checkout of `main` (`qa` and `prod` are applied from `main` only, see [`terragrunt/README.md`](../../../../terragrunt/README.md#plan-and-apply-a-unit)):

```sh
cd terragrunt/<non-prod|prod>/eu-central-1/<env>/rustfs-keycloak-db
source ../.envrc
terragrunt plan     # a fresh environment: 7 to add, 0 to change, 0 to destroy
terragrunt apply
```

The apply creates the bucket `<env>-keycloak-db` (10 GiB quota), the user `<env>-keycloak-db` with a policy limited to that bucket, and the 1Password item `keycloak-db#<env>` (fields `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`; `KOPIA_PASSWORD` is unused). Check with `op item get 'keycloak-db#<env>' --vault K8S`.

### 2. Bootstrap admin

The break-glass administrator of the `master` realm. Keycloak creates it only on its first start against an empty database, from the Secret `keycloak-bootstrap-admin` that External Secrets fills from this item ([`keycloak-break-glass.md`](../../../../docs/identity/keycloak-break-glass.md#where-the-credential-lives)). Create the item with a generated password, so the password is never typed or shown (the generator is 1Password's; run it on a machine where `op` is signed in):

```sh
op item create --category login --vault K8S --title 'keycloak-bootstrap-admin#<env>' --generate-password='32,letters,digits' username=admin
```

- **Vault `K8S`, title exactly `keycloak-bootstrap-admin#<env>`:** External Secrets looks the item up by that title, set per environment in `envs/<env>/kustomization.yaml`.
- **Fields `username` and `password`:** the `username` is `admin` in `dev` and `qa`, use the same elsewhere. `op item create --category login` creates both; do not rename them.
- **Letters and digits only:** the password goes into a Kubernetes Secret and an environment variable; avoiding punctuation avoids quoting accidents, and 32 characters are plenty.
- **Without a terminal:** create a *Login* item with that title in the vault `K8S` in the 1Password app, username `admin`, and let the app generate the password.

Check that the item exists and has both fields, without printing the password: `op item get 'keycloak-bootstrap-admin#<env>' --vault K8S --fields label=username`. Reading it later: see the cheat sheet. Changing it after the first start does not change Keycloak's password, see [Rotate the credential](../../../../docs/identity/keycloak-break-glass.md#rotate-the-credential).

### 3. UCS CA

The 1Password item `ucs-ca` (vault `K8S`, property `ca.pem`) holds the public certificate of the UCS CA, shared by all environments; External Secrets copies it into the Secret `keycloak-ucs-ca`, which Keycloak trusts for LDAPS. It already exists. How it was created is in [`keycloak-realms.md`](../../../../docs/identity/keycloak-realms.md#prerequisites). It must be readable from the environment, i.e. in a vault the environment's 1Password Connect token can read (`K8S` for every environment); check with `kubectl get clustersecretstore onepassword-connect --context admin@<env>-homelab -o jsonpath='{.spec.provider.onepassword.vaults}'`.

### 4. DNS for `prod`

`external-dns` in `prod` manages only `prod.iseja.net`, but Keycloak's stable hostname is `auth.iseja.net` ([`envs/prod`](envs/prod/kustomization.yaml)). Create the record by hand in the `iseja.net` zone, pointing at the address of the `internal` Gateway of `prod` (`10.8.8.80`). Today it is a CNAME `auth.iseja.net` → `gw-internal.prod.iseja.net.` (note the trailing dot: without it the target is read as a top-level domain and the name answers NXDOMAIN), the same approach as `dev` and `qa`. That is enough until Kerberos browser SSO: Kerberos clients canonicalize names, and a CNAME makes browsers ask for a ticket for the wrong service principal ([identity plan](../../../../docs/plans/2026-10-identity-claude.md)), so the name has to become an A record for the SPN in [#1827](https://github.com/isejalabs/homelab/issues/1827). Check with `dig +short auth.iseja.net`: it must end in `10.8.8.80`.

### After the units are reconciled

Check the workload with the cheat sheet below, then apply the Terragrunt units `keycloak-automation` and `keycloak-realm` from `main`, in that order ([`keycloak-realms.md`](../../../../docs/identity/keycloak-realms.md#apply-and-verify)).
