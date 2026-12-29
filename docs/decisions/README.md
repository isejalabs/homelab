# Decisions

Lightweight Architecture Decision Records (ADRs) — one file per significant, non-obvious architectural choice that's likely to be revisited later. This directory doesn't exist to record every choice made in the repo, only ones where the *why* would otherwise be lost to git-log archaeology.

Introduced by [#1378](https://github.com/isejalabs/homelab/issues/1378) (the in-cluster authoritative DNS work), itself following the recommendation in [`docs/audits/2026-09-documentation.md`](../audits/2026-09-documentation.md#f12--architecture-decisions-should-be-separated-from-current-state-documentation) — this is the first real use of that recommendation, not a separate convention invented independently.

## When to add one, and when not to

Write an ADR when a choice is both non-obvious and likely to be revisited, and nothing else already captures the *why* durably. A decision that's already explained in a dedicated, actively-maintained architecture doc (e.g. [`storage.md`](../architecture/storage.md)'s "Choosing between them" section) doesn't need a second copy here — moving it would only risk the two drifting apart, the exact duplication problem linking (below) exists to avoid. A settled choice nobody expects to revisit (an old migration, a dropped approach) belongs in the root README's history instead, not here — this directory's own `likely to be revisited` bar specifically excludes it.

## Linking conventions

An architecture/reference doc whose content depends on a decision links to that decision's ADR instead of restating the reasoning (e.g. [`network.md`](../architecture/network.md) linking to 0011/0012, [`repositories.md`](../architecture/repositories.md) linking to 0013) — the ADR is the one place the *why* lives. The reverse link (an ADR pointing back to the architecture doc with the current-state detail) is useful too where one exists, as 0011's Context section already does for `network.md`, but isn't required when there's no single obvious doc to point to.

## Format

Each ADR is `NNNN-short-title.md`, numbered sequentially, with:

```markdown
---
id: ADR NNNN
status: current | planning | superseded
---

# Title

## Context

## Options considered

## Decision

## Consequences
```

`id:` repeats the number of the file name as `ADR NNNN`; the documentation site shows it in the metadata block below the title and the sidebar entry starts with it (`ADR 0001 · Title`, see [`docs/README.md`](../README.md#documentation-site)). The `status:` label is shown as a banner on the documentation site (see [`docs/README.md`](../README.md#status-labels)). A decision whose status needs more than the label adds a front matter key for it (ADR 0016 has `accepted:` and `becomes-current:`), and later changes to the decision go in an `## Amendments` section.

## Index

| # | Title | Status |
| --- | --- | --- |
| [0001](0001-proxmox-and-talos.md) | Proxmox + Talos as the virtualization and Kubernetes-node platform | current |
| [0002](0002-opentofu-vs-terraform.md) | OpenTofu over Terraform | current |
| [0003](0003-terragrunt.md) | Terragrunt for multi-environment OpenTofu | current |
| [0004](0004-kustomize-overlays.md) | Kustomize overlays for the environment-variation axis | current |
| [0005](0005-environments.md) | Multiple environments, and why production differs from the rest | current |
| [0006](0006-helm-usage.md) | Helm usage: kept independent of kustomize, moved from tool-agnostic to Flux-native values | current |
| [0007](0007-folder-based-environments-not-branches.md) | Folder-based environment separation, not git branches | current |
| [0008](0008-cilium-bgp.md) | Cilium as the CNI, with BGP for LoadBalancer IP advertisement | current |
| [0009](0009-flux-vs-argocd.md) | Flux over ArgoCD | current |
| [0010](0010-sops-vs-sealed-secrets-vs-1password-eso.md) | SOPS vs. sealed-secrets vs. 1Password + External Secrets Operator | current |
| [0011](0011-powerdns-as-dns-server.md) | PowerDNS as the in-cluster authoritative DNS server | current |
| [0012](0012-tsig-over-ip-acl-for-axfr.md) | TSIG over IP-ACL for AXFR and dynamic-update authorization | current |
| [0013](0013-repository-and-tool-boundaries.md) | Repository and IaC tool boundaries | planning |
| [0014](0014-longhorn-vs-proxmox-csi.md) | Longhorn vs. proxmox-csi | current |
| [0015](0015-checkmk-configuration-as-code.md) | Checkmk configuration as code: Terraform provider, Ansible deferred | current |
| [0016](0016-identity-and-web-sso.md) | Identity and web SSO architecture | planning |
| [0017](0017-docs-site-generator.md) | Documentation site generator: MkDocs with the Material theme | current |
| [0018](0018-media-source-of-truth.md) | Media source of truth: Lightroom Classic and Immich | planning |
| [0019](0019-public-disclosure-policy.md) | Public disclosure of homelab details: what is public, generalized or never published | planning |
| [0020](0020-opnsense-administrator-login.md) | OPNsense administrator login through OIDC | current |
| [0021](0021-container-image-cache.md) | Container image cache: zot on the NAS, used through Talos registry mirrors | planning |
| [0022](0022-network-policy-model.md) | Network policy model: default deny per namespace, opted in one namespace at a time | current |
| [0023](0023-helmrelease-drift-detection.md) | Drift detection for Flux HelmReleases | current |
