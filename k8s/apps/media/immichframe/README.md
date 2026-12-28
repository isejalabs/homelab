# ImmichFrame

[ImmichFrame](https://github.com/immichFrame/ImmichFrame) turns a browser, tablet or digital photo frame into a slideshow fed by [Immich](../immich/README.md). It stores nothing: it reads from Immich with API keys and serves a web frame and an API for its client apps.

## At a glance

| | |
| --- | --- |
| Namespace | `immichframe` |
| Runs in | `dev`, `qa`, `rebuild` (Flux set `qa-soaking`); suspended in `rebuild` until it has API keys ([#2489](https://github.com/isejalabs/homelab/issues/2489)), `prod` follows with the promotion ([#2490](https://github.com/isejalabs/homelab/issues/2490)) |
| Installed via | `HelmRelease` `immichframe` with the bjw-s `app-template` chart, an `ExternalSecret` for the settings and API keys, and an `HTTPRoute` |
| Flux Kustomization | `immichframe`, no `dependsOn` |

## Purpose

Show the family's recent photos and memories on frames in the house ([#2487](https://github.com/isejalabs/homelab/issues/2487)). The decisions and the options looked at are recorded in [#2488](https://github.com/isejalabs/homelab/issues/2488); no upstream or community Helm chart was found, so the unit uses `app-template`.

## Where it is used

- **Used by**: browsers and frame devices inside the LAN.
- **Depends on**: [`immich`](../immich/README.md) of the same environment, through its in-cluster service (`immich-server.immich.svc.cluster.local:2283`); the 1Password item `immichframe#<env>` through the `ClusterSecretStore` `onepassword-connect`; the `internal` Gateway.

## Access

Through the `internal` Gateway, subdomain `immichframe`; the general scheme is in [`reference/environments.md`](../../../../docs/reference/environments.md#domain-and-naming).

| env | URL |
| --- | --- |
| `dev` | [https://dev-immichframe.dev.iseja.net](https://dev-immichframe.dev.iseja.net) |
| `qa` | [https://qa-immichframe.qa.iseja.net](https://qa-immichframe.qa.iseja.net) |

## Authentication

**None.** Everyone who reaches the URL inside the LAN sees what the frame shows, including the personal memories of every configured account. Add an account only if its owner agrees. Never publish the route outside the LAN. ImmichFrame's own `AuthenticationSecret` is parked until the frame clients have been tried with it ([#2491](https://github.com/isejalabs/homelab/issues/2491)).

## Settings

[`base/config/Settings.yml`](base/config/Settings.yml) is the only source of the settings (`IMMICHFRAME_CONFIG_SOURCE=file`): no settings database, no admin UI. External Secrets renders the file as a template into the `Secret` `immichframe`, together with every field of the 1Password item, and the pod mounts that secret read-only at `/app/Config`. All keys: [configuration](https://immichframe.dev/docs/getting-started/configuration). Calendars and weather are not set up yet.

### Accounts

Each Immich account has **two entries** in `Accounts` with the same API key: one with `ShowMemories` and one with `ImagesFromDays` (the last 33 days). One entry with both would show only memories: ImmichFrame searches the library only if an entry has no memories or selects albums, people, tags or favourites, and the day limit does not apply to memories. Entries are picked in proportion to the number of photos they match.

To add an account:

1. The account's owner creates an API key in Immich with only these permissions: `album.read`, `album.statistics`, `asset.view`, `asset.read`, `asset.statistics`, `face.read`, `memory.read`, `person.read`, `person.statistics`, `tag.read`. Never use an administrator's all-permissions key.
2. Store it in the 1Password item `immichframe#<env>` as a new field `api-key-account-<n>`.
3. Add the two entries to the settings file. Use numbers, never names of people: this repository is public.

An environment that needs other accounts or settings than `base/` replaces the whole file with its own `configMapGenerator` (`behavior: replace`).

### Changing the settings

ImmichFrame reads the settings and key files only at its start. [Reloader](../../../infra/reloader/reloader/README.md) restarts the pod when the `Secret` changes. External Secrets writes the `Secret` at its next refresh (default 1h), also after a merged change of the settings file; to apply a change or a new key at once, have the `Secret` rendered again ([Cheat sheet](#cheat-sheet)). An already open frame may need a reload. A missing key file or an unknown setting stops the start: check the pod log.

## Updates

The image tag and digest are in [`base/helmrelease.yaml`](base/helmrelease.yaml), the chart in [`base/ocirepository.yaml`](base/ocirepository.yaml); Renovate tracks both ([`update-handling.md`](../../../../docs/operations/update-handling.md)). **ImmichFrame depends on the Immich version**: v1.0.40.0 needs Immich v3.3.0 or newer. Read the release notes before merging an update. Releases up to v1.0.38.0 could leak the API key on redirects ([GHSA-m92v-p4vc-5vh9](https://redirect.github.com/immichFrame/ImmichFrame/security/advisories/GHSA-m92v-p4vc-5vh9)), so never go back below v1.0.39.0. <!-- disclosure:allow, version numbers -->

## Client caching

ImmichFrame sends no `Cache-Control` header. The [`HTTPRoute`](base/http-route.yaml) sets `no-cache` on the page (`/`), so a client asks the server before reusing its copy. Without it, Fully Kiosk Browser kept the page of the previous version after an update and reloaded it over and over. A client that still holds a page cached before the header existed needs its cache cleared once: in Android, **Settings → Apps → Fully Kiosk Browser → Storage → Clear cache** (not **Clear storage**, which deletes the app's settings).

## Operations

| Task | Doc |
| --- | --- |
| Flux unit stuck or failing | [`troubleshooting-flux.md`](../../../../docs/troubleshooting/troubleshooting-flux.md) |

## Cheat sheet

Replace `<env>` with `dev`, `qa` or `rebuild`.

```sh
# state of the unit, the secret and the pod, and the log
flux get ks immichframe --context admin@<env>-homelab
kubectl get externalsecret,helmrelease,pods -n immichframe --context admin@<env>-homelab
kubectl logs -n immichframe deploy/immichframe --context admin@<env>-homelab

# apply a change of Settings.yml or of the 1Password item at once (Reloader restarts the pod)
kubectl annotate externalsecret immichframe -n immichframe force-sync="$(date +%s)" --overwrite --context admin@<env>-homelab
```

## Upstream

- ImmichFrame: <https://immichframe.dev/>, source and releases <https://github.com/immichFrame/ImmichFrame>
- Chart: <https://github.com/bjw-s-labs/helm-charts>
