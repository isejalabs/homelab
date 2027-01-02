# ---------------------------------------------------------------------------------------------------------------------
# TERRAGRUNT CONFIGURATION
# This is the configuration for Terragrunt, a thin wrapper for Terraform and OpenTofu that helps keep your code DRY and
# maintainable: https://github.com/gruntwork-io/terragrunt
# ---------------------------------------------------------------------------------------------------------------------

# Include the root `terragrunt.hcl` configuration. The root configuration contains settings that are common across all
# components and environments, such as how to configure remote state.
include "root" {
  path = find_in_parent_folders("root.hcl")
  # We want to reference the variables from the included config in this configuration, so we expose it.
  expose = true
}

# Include the envcommon configuration for the component. The envcommon configuration contains settings that are common
# for the component across all environments.
include "envcommon" {
  path = "${dirname(find_in_parent_folders("root.hcl"))}/_envcommon/keycloak-realm.hcl"
  # We want to reference the variables from the included config in this configuration, so we expose it.
  expose = true
}

terraform {
  source = include.envcommon.locals.base_source_url
}

# ---------------------------------------------------------------------------------------------------------------------
# Only the Keycloak URL is specific to this environment. The hostname is derived per environment by the
# replace-domain/prefix-domain components (k8s/apps/identity/keycloak/envs/prod); scripts/ci/kustomize-build-all.sh fails
# when this URL differs from the rendered Keycloak and HTTPRoute hostnames, so change them together.
# ---------------------------------------------------------------------------------------------------------------------
locals {
  # The Proxmox VE cluster nodes, which each serve the web UI on their own FQDN (Let's Encrypt certificate per node).
  proxmox_nodes = ["pve1", "pve4", "pve5", "pve6"]

  # The on-demand environments run no Keycloak of their own and sign in against this instance (ADR 0016, decision 2).
  ondemand_envs = ["dbg", "head", "poc", "src"]
}

inputs = {
  keycloak_url = "https://auth.iseja.net"

  # The Checkmk site prod_k8s (Ultimate, on monitoring2) signs in humans through SAML, one client per realm because a
  # Checkmk SAML connection trusts a single realm. The Checkmk side is configured by hand, see docs/identity/checkmk-sso.md.
  # include_email is on for the iseja client only: the e-mail attribute plus the contact group "all" makes the user a
  # mail recipient, and a Checkmk user without an address makes the notification fail (#2294). The admin accounts are in
  # no contact group, so that client sends none. Notifications themselves are still off on prod_k8s until #1901.
  saml_clients = {
    "prod_k8s-iseja" = {
      realm         = "iseja"
      client_id     = "https://monitoring2.home.iseja.net/prod_k8s/check_mk/saml_metadata.py"
      acs_url       = "https://monitoring2.home.iseja.net/prod_k8s/check_mk/saml_acs.py?acs"
      name          = "Checkmk prod_k8s (iseja)"
      include_email = true
    }
    "prod_k8s-admin" = {
      realm     = "admin"
      client_id = "https://monitoring2.home.iseja.net/prod_k8s/check_mk/saml_metadata.py"
      acs_url   = "https://monitoring2.home.iseja.net/prod_k8s/check_mk/saml_acs.py?acs"
      name      = "Checkmk prod_k8s (admin)"
    }
  }

  # OIDC clients. The secret of each goes to the 1Password item keycloak-oidc-<key>#prod (oidc_secret_item_title_format in
  # _envcommon/keycloak-realm.hcl).
  #
  # Proxmox VE (cluster ISEJA-Lab, four nodes) signs in humans through OpenID Connect, one client per realm because a
  # Proxmox OpenID realm trusts a single issuer. Proxmox sends the address the browser used as the redirect URI, so every
  # node FQDN is listed, with and without a trailing slash. The Proxmox side (realms, groups, ACLs) is the unit
  # proxmox-access, see docs/identity/proxmox-sso.md.
  #
  # The Community site prod (monitoring2) has neither SAML nor OIDC. The system Apache in front of it signs humans in with
  # mod_auth_openidc and hands the user name to Checkmk in a header, see docs/identity/checkmk-sso.md. One client per
  # realm and entry point, because Checkmk is reached under two host names: monitoring2.home.iseja.net (realm iseja) and
  # monitoring.home.iseja.net (realm admin, for the WebAuthn-protected administrators). Salt reads the secrets from the
  # 1Password items for the Apache.
  oidc_clients = merge({
    "proxmox-iseja" = {
      realm     = "iseja"
      client_id = "proxmox-iseja"
      name      = "Proxmox VE (iseja)"
      redirect_uris = concat(
        [for n in local.proxmox_nodes : "https://${n}.home.iseja.net:8006"],
        [for n in local.proxmox_nodes : "https://${n}.home.iseja.net:8006/"],
      )
    }
    "proxmox-admin" = {
      realm     = "admin"
      client_id = "proxmox-admin"
      name      = "Proxmox VE (admin)"
      redirect_uris = concat(
        [for n in local.proxmox_nodes : "https://${n}.home.iseja.net:8006"],
        [for n in local.proxmox_nodes : "https://${n}.home.iseja.net:8006/"],
      )
    }
    "checkmk-prod-iseja" = {
      realm                     = "iseja"
      name                      = "Checkmk prod (iseja)"
      redirect_uris             = ["https://monitoring2.home.iseja.net/prod/oidc-redirect"]
      post_logout_redirect_uris = ["https://monitoring2.home.iseja.net/*"]
    }
    "checkmk-prod-admin" = {
      realm                     = "admin"
      name                      = "Checkmk prod (admin)"
      redirect_uris             = ["https://monitoring.home.iseja.net/prod/oidc-redirect"]
      post_logout_redirect_uris = ["https://monitoring.home.iseja.net/*"]
    }

    # The Longhorn dashboard has no login of its own: the oauth2-proxy of k8s/infra/longhorn-system/longhorn-auth logs in
    # with this client (realm admin, group sec.app.longhorn.admin), see docs/identity/longhorn-sso.md.
    "longhorn-admin" = {
      realm         = "admin"
      client_id     = "longhorn"
      redirect_uris = ["${format(include.envcommon.locals.app_url_format, "longhorn")}/oauth2/callback"]
      pkce          = true
    }

    # The OPNsense gateways gw2 and gw3 are configured by hand; the os-sso plugin on each box logs the administrators in
    # with this client (realm admin, group sec.app.opnsense.admin), see docs/identity/opnsense-auth.md and ADR 0020. Each
    # box is reached by its own name, so both callbacks are listed. The secret lands in the item
    # keycloak-oidc-opnsense-admin#prod, which is read by hand when the server entry is added on the box.
    "opnsense-admin" = {
      realm     = "admin"
      client_id = "opnsense"
      name      = "OPNsense (admin)"
      redirect_uris = [
        "https://gw2.home.iseja.net/api/sso/oidc/callback",
        "https://gw3.home.iseja.net/api/sso/oidc/callback",
      ]
      pkce = true
    }

    # Immich signs humans in natively (k8s/components/apps/immich-sso): realm iseja only, because Immich trusts one issuer.
    # The redirect URIs are Immich's own: web login, linking an account in the settings, and the https forwarder to the
    # mobile app's custom scheme (the module accepts https only; the Immich setting `mobileRedirectUri` points at it).
    # The secret lands in keycloak-oidc-immich-iseja#prod, read by an ExternalSecret. docs/identity/immich-sso.md
    "immich-iseja" = {
      realm     = "iseja"
      client_id = "immich"
      name      = "Immich"
      pkce      = true
      redirect_uris = [
        "${format(include.envcommon.locals.app_url_format, "immich")}/api/oauth/mobile-redirect",
        "${format(include.envcommon.locals.app_url_format, "immich")}/auth/login",
        "${format(include.envcommon.locals.app_url_format, "immich")}/user-settings",
      ]
    }

    # The Flux Operator Web UI signs in with this client (realm admin, group sec.app.flux-operator.admin); its overlay in
    # k8s/infra/flux-system/flux-operator reads the secret from the item keycloak-oidc-flux-operator-admin#prod, see
    # docs/identity/flux-operator-sso.md.
    "flux-operator-admin" = {
      realm         = "admin"
      client_id     = "flux-operator"
      redirect_uris = ["${format(include.envcommon.locals.app_url_format, "flux")}/oauth2/callback"]
    }

    # Zigbee2MQTT has no login of its own; the unit zigbee2mqtt-auth puts an oauth2-proxy (realm admin, group
    # sec.app.zigbee2mqtt.admin) in front of it, see docs/identity/zigbee2mqtt-sso.md. Zigbee2MQTT runs in prod only,
    # hence no entry in the dev and qa units. The generated secret lands in the 1Password item
    # keycloak-oidc-zigbee2mqtt-admin#prod, which an ExternalSecret hands to the proxy.
    "zigbee2mqtt-admin" = {
      realm         = "admin"
      client_id     = "zigbee2mqtt"
      name          = "Zigbee2MQTT"
      redirect_uris = ["${format(include.envcommon.locals.app_url_format, "zigbee2mqtt")}/oauth2/callback"]
      pkce          = true
    }
    }, {
    # The Flux Operator Web UI of each on-demand environment, one client per environment, so a test cluster holds only
    # its own secret and never the one of prod. The item is named after the environment that reads it.
    for env in local.ondemand_envs : "flux-operator-${env}-admin" => {
      realm             = "admin"
      client_id         = "flux-operator-${env}"
      name              = "Flux Operator (${env})"
      redirect_uris     = ["https://${env}-flux.${env}.iseja.net/oauth2/callback"]
      secret_item_title = "keycloak-oidc-flux-operator-admin#${env}"
    }
  })
}
