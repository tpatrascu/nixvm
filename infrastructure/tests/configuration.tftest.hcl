mock_provider "libvirt" {}

run "lvm_pool" {
  command = plan
  variables {
    ssh_public_keys         = ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestOnlyNotARealKey validation"]
    disk_gib                = 400
    vm_storage_pool_type    = "lvm"
    vm_storage_volume_group = "vg_vms"
  }
  assert {
    condition     = libvirt_pool.vm[0].type == "logical" && libvirt_pool.vm[0].source.name == "vg_vms" && libvirt_pool.vm[0].target.path == "/dev/vg_vms"
    error_message = "The logical pool must use the existing volume group."
  }
  assert {
    condition     = libvirt_volume.user_root.name == "uvm-root" && libvirt_volume.user_root.capacity == 400 * 1024 * 1024 * 1024 && libvirt_domain.vm.devices.disks[0].driver.type == "raw" && libvirt_domain.vm.devices.disks[0].source.block.dev == libvirt_volume.user_root.path
    error_message = "The root disk must use a full-capacity raw block device."
  }
  assert {
    condition     = length(terraform_data.raw_image) == 1 && libvirt_volume.cloud_init.pool == libvirt_pool.seed[0].name && libvirt_pool.seed[0].type == "dir"
    error_message = "LVM pools must convert the unresized raw image and keep the cloud-init ISO in a directory pool."
  }
}

run "reject_lvm_pool_without_vg" {
  command = plan
  variables {
    ssh_public_keys      = ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestOnlyNotARealKey validation"]
    vm_storage_pool_type = "lvm"
  }
  expect_failures = [var.vm_storage_volume_group]
}

variables {
  ssh_public_keys = ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestOnlyNotARealKey validation"]
}

run "default_vm" {
  assert {
    condition     = local.mitmproxy_config.swap_limit_mib == 0
    error_message = "The shared proxy must default to no swap."
  }
  command = plan
  assert {
    condition     = libvirt_pool.vm[0].target.path == "/var/lib/libvirt/images/uvm-user" && libvirt_pool.vm[0].target.permissions.owner == "1000" && libvirt_pool.vm[0].target.permissions.group == "64055" && libvirt_pool.vm[0].target.permissions.mode == "0770"
    error_message = "The dedicated pool must be user-owned and accessible to the host QEMU group."
  }
  assert {
    condition     = libvirt_volume.user_root.pool == "uvm-user" && libvirt_volume.user_root.target.permissions.owner == "1000" && libvirt_volume.user_root.target.permissions.group == "64055" && libvirt_volume.user_root.target.permissions.mode == "0660" && libvirt_domain.vm.devices.disks[0].source.file.file == libvirt_volume.user_root.path
    error_message = "The VM disk must use the dedicated pool, be accessible to QEMU, and appear as a file path for AppArmor."
  }
  assert {
    condition     = libvirt_domain.vm.os.loader == "/usr/share/OVMF/OVMF_CODE_4M.fd" && libvirt_domain.vm.os.loader_type == "pflash" && libvirt_domain.vm.os.nv_ram.template == "/usr/share/OVMF/OVMF_VARS_4M.fd" && libvirt_domain.vm.os.firmware == null
    error_message = "Use explicit standard pflash firmware, not automatic SEV/TDX firmware selection."
  }
  assert {
    condition     = libvirt_domain.vm.memory == 8192 && libvirt_domain.vm.vcpu == 4
    error_message = "The default VM must have 8 GiB RAM and four vCPUs."
  }
  assert {
    condition     = libvirt_domain.vm.running && libvirt_domain.vm.devices.serials == null && libvirt_domain.vm.devices.consoles == null
    error_message = "Run the VM directly without PTY devices; SSH is its recovery path."
  }
  assert {
    condition     = length(libvirt_domain.vm.devices.hostdevs) == 0 && !output.guest_configuration.streaming.enabled
    error_message = "GPU/streaming must be inactive without an explicit GPU configuration."
  }
  assert {
    condition     = terraform_data.bootstrap.triggers_replace[0] == libvirt_domain.vm.uuid
    error_message = "VM start/stop cycles must not retrigger bootstrap; key it on the stable domain UUID."
  }
  assert {
    condition     = output.guest_configuration.repoPath == "/home/gigid/uvm"
    error_message = "The editable guest checkout must be on the guest disk."
  }
  assert {
    condition     = output.connection.mac == "52:54:00:dc:11:01"
    error_message = "The default Ubuntu profile must use its dedicated MAC address."
  }
}

run "tfvars_named_profile" {
  command = plan
  variables {
    name = "workvm"
  }
  assert {
    condition     = output.connection.name == "workvm" && output.guest_configuration.hostname == "workvm" && output.guest_configuration.domain == null
    error_message = "The selected VM name must become the VM name and guest hostname."
  }
  assert {
    condition     = output.guest_configuration.repoPath == "/home/gigid/workvm" && libvirt_volume.user_root.name == "workvm.qcow2"
    error_message = "The guest checkout and disk names must be scoped to the VM profile."
  }
  assert {
    condition     = output.vm_network.name == "ubuntu-vm-workvm-nat" && output.firewall_test_network.name == "workvm-firewall-test-subnet"
    error_message = "Both VM networks must be scoped to the VM profile."
  }
  assert {
    condition     = output.connection.mac != "52:54:00:dc:11:01" && startswith(output.connection.mac, "52:54:00:")
    error_message = "Named profiles must receive a stable profile-specific QEMU MAC address."
  }
}

run "multiple_ssh_keys" {
  command = plan
  variables {
    ssh_public_keys = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFirstTestKey test-one",
      "ecdsa-sha2-nistp384 AAAAE2VjZHNhLXNoYTItbmlzdHAzODQAAABhSecondTestKey test-two",
    ]
  }
  assert {
    condition     = length(output.guest_configuration.sshPublicKeys) == 2 && output.guest_configuration.sshPublicKeys[0] == var.ssh_public_keys[0] && output.guest_configuration.sshPublicKeys[1] == var.ssh_public_keys[1]
    error_message = "All supplied public keys must reach the Ubuntu guest configuration."
  }
}

run "custom_mitmproxy_port" {
  command = plan
  variables {
    mitmproxy_enabled          = true
    mitmproxy_port             = 18080
    mitmproxy_web_port         = 18081
    mitmproxy_flow_limit       = 250
    mitmproxy_memory_limit_mib = 1536
    mitmproxy_swap_limit_mib   = 512
  }
  assert {
    condition     = local.mitmproxy_config.flow_limit == 250 && local.mitmproxy_config.memory_limit_mib == 1536 && local.mitmproxy_config.swap_limit_mib == 512
    error_message = "All three limits must reach the shared proxy configuration."
  }
  assert {
    condition     = local.guest_config.mitmproxy.proxyUrl == "http://${local.vm_network.gateway}:18080" && local.mitmproxy_config.port == 18080 && local.host_firewall_config.mitmproxy_port == 18080
    error_message = "The configured proxy port must reach the guest and host services."
  }
  assert {
    condition     = local.mitmproxy_config.web_port == 18081
    error_message = "The configured web port must reach the host service."
  }
}

run "custom_direct_http_blocked_ports" {
  command = plan
  variables {
    mitmproxy_enabled             = true
    mitm_proxy_blocked_http_ports = [80, 443, 9443]
  }
  assert {
    condition     = length(local.network_filter_access.internal.blocked_ports) == 3 && contains(local.network_filter_access.internal.blocked_ports, 80) && contains(local.network_filter_access.internal.blocked_ports, 443) && contains(local.network_filter_access.internal.blocked_ports, 9443)
    error_message = "The internal firewall must use the configured direct HTTP blocked-port list."
  }
}

run "proxy_disabled_has_no_direct_http_port_blocks" {
  command = plan
  variables {
    mitmproxy_enabled             = false
    mitm_proxy_blocked_http_ports = [80, 443]
  }
  assert {
    condition     = length(local.network_filter_access.internal.blocked_ports) == 0
    error_message = "Direct HTTP port blocking must be disabled when mitmproxy is disabled."
  }
}

run "reject_duplicate_ssh_keys" {
  command = plan
  variables {
    ssh_public_keys = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestOnlyNotARealKey validation",
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestOnlyNotARealKey validation",
    ]
  }
  expect_failures = [var.ssh_public_keys]
}

run "gpu_and_nfs" {
  command = plan
  variables {
    gpu = {
      enabled       = true
      pci_functions = ["0000:01:00.0", "0000:01:00.1"]
    }
    nfs_mounts = [{ server = "192.168.122.1", export = "/srv/dev", mountpoint = "/mnt/dev" }]
    toolchains = { python = false, node = false, llvm = false, rust = false }
  }
  assert {
    condition     = length(libvirt_domain.vm.devices.hostdevs) == 2 && libvirt_domain.vm.devices.hostdevs[0].subsys_pci.source.address.bus == 1
    error_message = "GPU functions must map to PCI hostdevs with hexadecimal addresses parsed correctly."
  }
  assert {
    condition     = output.guest_configuration.streaming.enabled && length(output.guest_configuration.nfsMounts) == 1 && !output.guest_configuration.toolchains.python
    error_message = "Guest settings must follow the typed OpenTofu inputs."
  }
}

run "reject_missing_gpu_addresses" {
  command = plan
  variables { gpu = { enabled = true } }
  expect_failures = [var.gpu]
}

run "reject_nfs_system_mount" {
  command = plan
  variables { nfs_mounts = [{ server = "host", export = "/srv/dev", mountpoint = "/home" }] }
  expect_failures = [var.nfs_mounts]
}

run "reuse_existing_lvm_pools" {
  command = plan
  variables {
    use_existing_storage_pool = true
    vm_storage_pool_type      = "lvm"
    vm_storage_volume_group   = "vg_vms"
    vm_storage_pool_name      = "shared-lvm"
    existing_seed_pool_name   = "default"
  }
  assert {
    condition     = length(libvirt_pool.vm) == 0 && length(libvirt_pool.seed) == 0 && libvirt_volume.user_root.pool == "shared-lvm" && libvirt_volume.cloud_init.pool == "default"
    error_message = "Existing pools must be referenced without creating managed pools."
  }
}

run "fixed_filter_address" {
  command = plan
  variables {
    name            = "uvmi"
    vm_network_cidr = "192.168.201.0/30"
  }
  assert {
    condition = (
      libvirt_network.vm_nat.ips[0].dhcp.hosts[0].mac == output.connection.mac &&
      libvirt_network.vm_nat.ips[0].dhcp.hosts[0].ip == "192.168.201.2" &&
      libvirt_network.vm_nat.ips[0].dhcp.ranges[0].start == "192.168.201.2" &&
      libvirt_network.vm_nat.ips[0].dhcp.ranges[0].end == "192.168.201.2" &&
      { for p in libvirt_domain.vm.devices.interfaces[0].filter_ref.parameters : p.name => p.value } == {
        CTRL_IP_LEARNING = "none"
        IP               = "192.168.201.2"
      }
    )
    error_message = "The DHCP pool, reservation and anti-spoofing filter must agree on one guest address."
  }
}

run "domain_hostname" {
  command = plan
  variables {
    name   = "uvmi"
    domain = "gigi.lan"
  }
  assert {
    condition     = output.connection.name == "uvmi" && output.guest_configuration.domain == "gigi.lan" && output.guest_configuration.hostname == "uvmi.gigi.lan"
    error_message = "Setting domain must set guest hostname to <name>.<domain> without renaming the VM."
  }
  assert {
    condition     = libvirt_domain.vm.name == "uvmi" && output.guest_configuration.repoPath == "/home/gigid/uvmi"
    error_message = "VM domain name and guest checkout path must remain scoped to the short VM name."
  }
}

run "reject_invalid_domain" {
  command = plan
  variables {
    domain = "INVALID DOMAIN!"
  }
  expect_failures = [var.domain]
}
