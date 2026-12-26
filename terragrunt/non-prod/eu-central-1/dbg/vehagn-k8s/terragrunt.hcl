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
  path = "${dirname(find_in_parent_folders("root.hcl"))}/_envcommon/vehagn-k8s.hcl"
  # We want to reference the variables from the included config in this configuration, so we expose it.
  expose = true
}

# Configure the version of the module to use in this environment. This allows you to promote new versions one
# environment at a time (e.g., qa -> stage -> prod).
terraform {
  # using hard-coded URL instead of envcommon variable, so renovate can deal with it
  source = "git::https://github.com/isejalabs/terraform-proxmox-talos.git?ref=v7.8.0"
  # source = "${local.root_path}/../../terraform-proxmox-talos"
}

locals {
  # Reuse the common variables from the root configuration
  env         = include.root.inputs.env
  projectname = include.root.locals.project_name
  root_path   = "${dirname(find_in_parent_folders("root.hcl"))}"

  # Reuse the common variables from the envcommon configuration
  cilium_path         = include.envcommon.locals.cilium_path
  cpu_type            = include.envcommon.locals.cpu_type
  ctrl_cpu            = include.envcommon.locals.ctrl_cpu
  ctrl_datastore      = include.envcommon.locals.ctrl_datastore
  ctrl_disk_size      = include.envcommon.locals.ctrl_disk_size
  ctrl_ram            = include.envcommon.locals.ctrl_ram
  ctrl_startup        = include.envcommon.locals.ctrl_startup
  datastore           = include.envcommon.locals.datastore
  dns                 = include.envcommon.locals.dns
  domain              = include.envcommon.locals.domain
  gateway_api_version = include.envcommon.locals.gateway_api_version
  vlan_id             = include.envcommon.locals.vlan_id
  work_cpu            = include.envcommon.locals.work_cpu
  work_disk_size      = include.envcommon.locals.work_disk_size-medium
  work_ram            = include.envcommon.locals.work_ram-small
  work_startup        = include.envcommon.locals.work_startup

  # Set some values specific to this environment
  storage_vmid = 9819
  on_boot      = false
}

inputs = {

  env = local.env

  image = {
    version        = "v1.14.7"
    update_version = "v1.14.7" # renovate: github-releases=siderolabs/talos
    schematic_path = "assets/talos/schematic.yaml"
  }

  cluster = {
    api_server = <<-EOT
      certSANs:
        # Add FQDN for API server access (via VIP)
        - "${local.env}-${local.projectname}-k8s-api.${local.domain}"
    EOT
    extra_manifests = [
      "https://raw.githubusercontent.com/kubernetes-sigs/gateway-api/${local.gateway_api_version}/config/crd/experimental/gateway.networking.k8s.io_tlsroutes.yaml",
      "https://raw.githubusercontent.com/alex1989hu/kubelet-serving-cert-approver/v0.11.0/deploy/standalone-install.yaml",
    ]
    gateway                      = "10.7.8.1"
    gateway_api_version          = local.gateway_api_version
    kubernetes_version           = "v1.35.12" # renovate: github-releases=kubernetes/kubernetes
    kubelet                      = <<-EOT
      extraArgs:
        # https://www.talos.dev/v1.11/kubernetes-guides/configuration/deploy-metrics-server/
        rotate-server-certificates: true
      registerWithFQDN: true
    EOT
    machine_features             = <<-EOT
      # https://www.talos.dev/v1.8/kubernetes-guides/network/deploying-cilium/#known-issues
      hostDNS:
        forwardKubeDNSToHost: false
    EOT
    name                         = "${local.env}-${local.projectname}"
    on_boot                      = local.on_boot
    proxmox_cluster              = "iseja-lab"
    talos_machine_config_version = "v1.14.7" # renovate: github-releases=siderolabs/talos
    vip                          = "10.7.8.190"
  }

  nodes = {
    # "${local.env}-ctrl-01.${local.domain}" = {
    #   host_node     = "pve1"
    #   machine_type  = "controlplane"
    #   ip            = "10.7.8.191"
    #   vm_id         = 7008191
    #   cpu           = local.ctrl_cpu
    #   cpu_type      = local.cpu_type
    #   datastore     = local.ctrl_datastore
    #   dns           = local.dns
    #   disk_size     = local.ctrl_disk_size
    #   ram_dedicated = local.ctrl_ram
    #   startup       = local.ctrl_startup
    #   vlan_id       = local.vlan_id
    #   # update        = true
    # }
    # "${local.env}-ctrl-02.${local.domain}" = {
    #   host_node     = "pve4"
    #   machine_type  = "controlplane"
    #   ip            = "10.7.8.192"
    #   vm_id         = 7008192
    #   cpu           = local.ctrl_cpu
    #   cpu_type      = local.cpu_type
    #   datastore     = local.ctrl_datastore
    #   dns           = local.dns
    #   disk_size     = local.ctrl_disk_size
    #   ram_dedicated = local.ctrl_ram
    #   startup       = local.ctrl_startup
    #   vlan_id       = local.vlan_id
    #   # update        = true
    # }
    "${local.env}-ctrl-03.${local.domain}" = {
      host_node     = "pve6"
      machine_type  = "controlplane"
      ip            = "10.7.8.193"
      vm_id         = 7008193
      cpu           = local.ctrl_cpu
      cpu_type      = local.cpu_type
      datastore     = local.ctrl_datastore
      dns           = local.dns
      disk_size     = local.ctrl_disk_size
      ram_dedicated = local.ctrl_ram
      startup       = local.ctrl_startup
      vlan_id       = local.vlan_id
      # update        = true
    }
    # "${local.env}-work-01.${local.domain}" = {
    #   host_node     = "pve1"
    #   machine_type  = "worker"
    #   ip            = "10.7.8.194"
    #   vm_id         = 7008194
    #   cpu           = local.work_cpu
    #   cpu_type      = local.cpu_type
    #   datastore     = local.datastore
    #   dns           = local.dns
    #   disk_size     = local.work_disk_size
    #   ram_dedicated = local.work_ram
    #   startup       = local.work_startup
    #   vlan_id       = local.vlan_id
    #   # update        = true
    # }
    # "${local.env}-work-02.${local.domain}" = {
    #   host_node     = "pve4"
    #   machine_type  = "worker"
    #   ip            = "10.7.8.195"
    #   vm_id         = 7008195
    #   cpu           = local.work_cpu
    #   cpu_type      = local.cpu_type
    #   datastore     = local.datastore
    #   dns           = local.dns
    #   disk_size     = local.work_disk_size
    #   ram_dedicated = local.work_ram
    #   startup       = local.work_startup
    #   vlan_id       = local.vlan_id
    #   # update        = true
    # }
    "${local.env}-work-03.${local.domain}" = {
      host_node     = "pve6"
      machine_type  = "worker"
      ip            = "10.7.8.196"
      vm_id         = 7008196
      cpu           = local.work_cpu
      cpu_type      = local.cpu_type
      datastore     = local.datastore
      dns           = local.dns
      disk_size     = local.work_disk_size
      ram_dedicated = 10240
      startup       = local.work_startup
      vlan_id       = local.vlan_id
      # update        = true
    }
  }

  cilium_config = {
    values_file_path = "${local.root_path}/../${local.cilium_path}/base/values.yaml"
  }

  talos_config_patches = [
    {
      path         = "${local.root_path}/_envcommon/vehagn-k8s/talos-patches/leader-election-1.14.yaml"
      machine_type = "controlplane"
    },
  ]

  volumes = {
    longhorn = {
      size = include.envcommon.locals.disk_longhorn-small
      type = "disk"
    }
  }

}
