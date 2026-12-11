# ---------------------------------------------------------------------------------------------------------------------
# COMMON TERRAGRUNT CONFIGURATION
# This is the common component configuration. The common variables for each environment to deploy the component
# are defined here. This configuration will be merged into the environment configuration via an include block.
# ---------------------------------------------------------------------------------------------------------------------

locals {
  ### The following is duplicate code from the `root.hcl` configuration b/c TerraGrunt does not allow
  ### including `root.hcl` here again (no 2-level includes).

  # Automatically load global-, account-, region-, environment- and local secrets
  # The files are SOPS encrypted, and a value in a lower placed dir. is overwriting its parent
  global_secret_vars      = try(yamldecode(sops_decrypt_file(find_in_parent_folders("global-secrets.sops.yaml"))), {})
  account_secret_vars     = try(yamldecode(sops_decrypt_file(find_in_parent_folders("account-secrets.sops.yaml"))), {})
  region_secret_vars      = try(yamldecode(sops_decrypt_file(find_in_parent_folders("region-secrets.sops.yaml"))), {})
  environment_secret_vars = try(yamldecode(sops_decrypt_file(find_in_parent_folders("env-secrets.sops.yaml"))), {})
  local_secret_vars       = try(yamldecode(sops_decrypt_file("local-secrets.sops.yaml")), {})

  # Only used when decryption fails outright (e.g. CI has no SOPS AGE key) - lets `validate` still
  # type-check without real secrets, since any real value at any level overrides this (lowest priority
  # in the merge below). Shape matches the `proxmox`/`proxmox_api_token` variables of
  # isejalabs/terraform-proxmox-talos (base_source_url above).
  secret_defaults = {
    proxmox = {
      cluster_name = "ci-placeholder"
      endpoint     = "https://ci-placeholder:8006"
      insecure     = true
      username     = "ci-placeholder"
    }
    proxmox_api_token = "ci-placeholder"
  }

  # Merge all secret variables into a single map
  # Lower level variables will override higher level variables due to the merge function
  secret_vars = merge(
    local.secret_defaults,
    local.global_secret_vars,
    local.account_secret_vars,
    local.region_secret_vars,
    local.environment_secret_vars,
    local.local_secret_vars,
  )

  ### Common variables for the component across all environments

  # Expose the base source URL so different versions of the module can be deployed in different environments.
  base_source_url = "git::https://github.com/isejalabs/terraform-proxmox-talos.git"

  # Set some values common accross all environments
  cilium_path           = "k8s/infra/kube-system/cilium"
  cpu_type              = "host" # all Proxmox hosts have the same CPU (#2580)
  ctrl_cpu              = 2
  ctrl_disk_size        = 10
  ctrl_ram              = 4096
  ctrl_datastore        = "local-enc" # block size of the zvol is fixed at creation, see #1615
  datastore             = "local-enc"
  dns                   = ["10.8.8.8", "10.9.9.9"]
  domain                = "test.iseja.net"
  vlan_id               = 108
  work_cpu              = 2
  work_disk_size-small  = 6
  work_disk_size-medium = 24
  work_disk_size-big    = 32
  work_ram-small        = 2048
  work_ram-medium       = 4096
  work_ram-big          = 6144

  # Proxmox startup/shutdown of the VMs: a lower order starts first and stops last, so workers stop before control
  # planes. down_delay is the shutdown timeout in seconds before Proxmox kills the VM (Talos drains the node first).
  ctrl_startup = { order = 1, down_delay = 600 }
  work_startup = { order = 2, down_delay = 600 }

  gateway_api_version = "v1.4.1" # renovate: github-releases=kubernetes-sigs/gateway-api

  # disks
  disk_longhorn-small  = 10
  disk_longhorn-medium = 20
  disk_longhorn-big    = 30
  disk_longhorn-large  = 40
}

# ---------------------------------------------------------------------------------------------------------------------
# MODULE PARAMETERS
# These are the variables we have to pass in to use the module. This defines the parameters that are common across all
# environments.
# ---------------------------------------------------------------------------------------------------------------------
inputs = {
  # Set some secure values that are not inherited as implicit variables from the root config.
  proxmox           = local.secret_vars.proxmox
  proxmox_api_token = local.secret_vars.proxmox_api_token
}
