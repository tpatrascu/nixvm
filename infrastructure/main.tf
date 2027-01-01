locals {
  root            = abspath("${path.module}/..")
  guest_hostname  = var.domain != null ? "${var.name}.${var.domain}" : var.name
  build_dir       = "${local.root}/.build/${var.name}"
  image_cache_dir = "${local.root}/.build/shared"
  network_index   = var.name == "uvm" ? 125 : 16 + parseint(substr(md5(var.name), 0, 2), 16) % 200
  vm_network_cidr = coalesce(var.vm_network_cidr, "192.168.${local.network_index}.0/24")
  firewall_test_network_cidr = coalesce(var.firewall_test_network_cidr,
  var.name == "uvm" ? "192.168.126.0/24" : "10.254.${local.network_index}.0/24")
  guest_apps = {
    editors = merge(var.apps.editors, {
      zed    = var.apps.editors.zed || var.default_editor == "zed"
      vscode = var.apps.editors.vscode || var.default_editor == "vscode"
    })
    terminals = merge(var.apps.terminals, {
      kitty   = var.apps.terminals.kitty || var.default_terminal == "kitty"
      ghostty = var.apps.terminals.ghostty || var.default_terminal == "ghostty"
    })
    browsers = merge(var.apps.browsers, {
      firefox  = var.apps.browsers.firefox || var.default_browser == "firefox"
      chromium = var.apps.browsers.chromium || var.default_browser == "chromium"
    })
    coding_agents = merge(var.apps.coding_agents, {
      omp         = var.apps.coding_agents.omp
      codex       = var.apps.coding_agents.codex
      chatgpt     = var.apps.coding_agents.chatgpt
      claudeCode  = var.apps.coding_agents.claudeCode
      opencode    = var.apps.coding_agents.opencode
      antigravity = var.apps.coding_agents.antigravity
    })
  }
  guest_config = merge(var.guest, {
    hostname            = local.guest_hostname
    domain              = var.domain
    sshPublicKeys       = var.ssh_public_keys
    sshKnownHosts       = var.ssh_known_hosts
    repoPath            = "/home/${var.guest.username}/${var.name}"
    dotfilesPath        = "/home/${var.guest.username}/.dotfiles"
    dotfilesLinks       = var.dotfiles_links
    apps                = local.guest_apps
    defaultEditor       = var.default_editor
    defaultTerminal     = var.default_terminal
    defaultShell        = var.default_shell
    defaultBrowser      = var.default_browser
    additionalPackages  = var.additional_packages
    defaultCodingAgents = var.default_coding_agents
    ubuntuRelease       = var.ubuntu_release
    toolchains          = var.toolchains
    nfsMounts           = var.nfs_mounts
    hostNfsExports      = var.host_nfs_exports
    hostAddress         = coalesce(var.streaming.host_address, local.vm_network.gateway)
    mitmproxy = {
      enabled  = var.mitmproxy_enabled
      proxyUrl = "http://${local.vm_network.gateway}:${var.mitmproxy_port}"
    }
    gpu = var.gpu
    streaming = merge(var.streaming, {
      enabled      = var.gpu.enabled && var.streaming.enabled
      host_address = coalesce(var.streaming.host_address, local.vm_network.gateway)
    })
  })
  connection = {
    name         = var.name
    uri          = var.libvirt_uri
    mac          = local.mac_address
    network      = local.vm_network_name
    username     = var.guest.username
    uid          = var.guest.uid
    identity     = pathexpand(var.ssh_identity_file)
    guest_config = local.guest_config
  }
  host_nfs_config = {
    name         = var.name
    uri          = var.libvirt_uri
    network      = local.vm_network_name
    network_cidr = local.vm_network.cidr
    exports      = var.host_nfs_exports
  }
  vm_pool_name    = coalesce(var.vm_storage_pool_name, "${var.name}-user")
  vm_pool_path    = coalesce(var.vm_storage_pool_path, "/var/lib/libvirt/images/${local.vm_pool_name}")
  lvm_pool        = var.vm_storage_pool_type == "lvm"
  seed_pool_name  = local.lvm_pool ? (var.use_existing_storage_pool ? coalesce(var.existing_seed_pool_name, "${local.vm_pool_name}-seed") : libvirt_pool.seed[0].name) : local.vm_pool_name
  vm_network_name = "ubuntu-vm-${var.name}-nat"
  mac_address = var.mac_address != null ? var.mac_address : (
    var.name == "uvm" ? "52:54:00:dc:11:01" :
    "52:54:00:${substr(md5(var.name), 0, 2)}:${substr(md5(var.name), 2, 2)}:${substr(md5(var.name), 4, 2)}"
  )
  # Bind the DHCP reservation and anti-spoofing rules before the first packet.
  vm_ipv4 = cidrhost(local.vm_network_cidr, 2)
  vm_network = {
    cidr    = local.vm_network_cidr
    gateway = cidrhost(local.vm_network_cidr, 1)
    prefix  = tonumber(split("/", local.vm_network_cidr)[1])
  }
  network_filter_name        = "${var.name}-access"
  firewall_test_network_name = "${var.name}-firewall-test-subnet"
  firewall_test_network = {
    cidr            = local.firewall_test_network_cidr
    gateway         = cidrhost(local.firewall_test_network_cidr, 1)
    prefix          = tonumber(split("/", local.firewall_test_network_cidr)[1])
    allow_test_port = 49231
    deny_test_port  = 49232
  }
  network_filter_access = {
    host = {
      dhcp_server = local.vm_network.gateway
      ips = distinct(concat([local.vm_network.gateway], var.host_access.ips,
      length(var.host_nfs_exports) > 0 ? [local.guest_config.hostAddress] : []))
      tcp_ports = var.host_access.all_ports ? [] : distinct(concat(var.host_access.tcp_ports,
      length(var.host_nfs_exports) > 0 ? [2049] : []))
      udp_ports = var.host_access.all_ports ? [] : var.host_access.udp_ports
      all_ports = var.host_access.all_ports
    }
    internal = {
      deny_cidrs    = var.internal_network_deny
      blocked_ports = var.mitmproxy_enabled ? var.mitm_proxy_blocked_http_ports : []
      # A short-lived host listener on the firewall test subnet gives the
      # guest connectivity probes one narrowly-scoped expected success case.
      # NFSv4 uses TCP/2049; allow each configured IP-literal remote NFS
      # server regardless of deny CIDRs. Libvirt filters match IPs, not names.
      allow = concat(
        var.internal_network_allow,
        [
          for ip in distinct([for mount in var.nfs_mounts : mount.server if(
            can(cidrhost("${mount.server}/32", 0)) || can(cidrhost("${mount.server}/128", 0))
            )]) : {
            ip            = ip
            tcp_ports     = [2049]
            udp_ports     = []
            all_ports     = false
            managed_allow = true
          }
        ],
        [{
          ip            = local.vm_network.gateway
          tcp_ports     = [53]
          udp_ports     = [53]
          all_ports     = false
          managed_allow = true
        }],
        var.mitmproxy_enabled ? [{
          ip            = local.vm_network.gateway
          tcp_ports     = [var.mitmproxy_port]
          udp_ports     = []
          all_ports     = false
          managed_allow = true
        }] : [],
        length(var.host_nfs_exports) > 0 ? [{
          ip            = local.guest_config.hostAddress
          tcp_ports     = [2049]
          udp_ports     = []
          all_ports     = false
          managed_allow = true
        }] : [],
        [{
          ip        = local.firewall_test_network.gateway
          tcp_ports = [local.firewall_test_network.allow_test_port]
          udp_ports = [local.firewall_test_network.allow_test_port]
          all_ports = false
        }]
      )
    }
  }
  mitmproxy_config = {
    enabled                = var.mitmproxy_enabled
    port                   = var.mitmproxy_port
    flow_limit             = var.mitmproxy_flow_limit
    memory_limit_mib       = var.mitmproxy_memory_limit_mib
    swap_limit_mib         = var.mitmproxy_swap_limit_mib
    web_port               = var.mitmproxy_web_port
    name                   = var.name
    uri                    = var.libvirt_uri
    network                = local.vm_network_name
    gateway                = local.vm_network.gateway
    image                  = var.mitmproxy_policy.image
    inspect_domains        = var.mitmproxy_policy.inspect_domains
    blocked_domains        = var.mitmproxy_policy.blocked_domains
    allowed_domains        = var.mitmproxy_policy.allowed_domains
    allowed_internal_hosts = var.mitmproxy_policy.allowed_internal_hosts
    deny_cidrs             = var.internal_network_deny
  }
  host_firewall_config = {
    name              = var.name
    method            = var.host_firewall
    network_cidr      = local.vm_network.cidr
    gateway           = local.vm_network.gateway
    nfs_enabled       = length(var.host_nfs_exports) > 0
    nfs_host          = local.guest_config.hostAddress
    mitmproxy_enabled = var.mitmproxy_enabled
    mitmproxy_port    = var.mitmproxy_port
    ssh_expose_port   = var.ssh_expose_port
    connection = {
      name    = var.name
      uri     = var.libvirt_uri
      mac     = local.mac_address
      network = local.vm_network_name
    }
  }
}

resource "terraform_data" "preflight" {
  triggers_replace = [var.libvirt_uri, local.vm_network_name, jsonencode(var.gpu)]
  provisioner "local-exec" {
    command = "python3 \"$UBUNTUVM_ROOT/scripts/ubuntu_vm.py\" preflight"
    environment = {
      UBUNTUVM_ROOT       = local.root
      UBUNTUVM_CONNECTION = jsonencode(local.connection)
    }
  }
}

# Use a dedicated NAT network for this VM. The default libvirt network is
# intentionally left untouched because this VM has a custom filter and test NIC.
resource "libvirt_network" "vm_nat" {
  name      = local.vm_network_name
  autostart = true
  forward   = { mode = "nat" }
  ips = [
    {
      address = local.vm_network.gateway
      prefix  = local.vm_network.prefix
      dhcp = {
        # Keep DHCP working when dnsmasq cannot read libvirt’s static hosts file.
        ranges = [{ start = local.vm_ipv4, end = local.vm_ipv4 }]
        hosts = [{
          mac = local.mac_address
          ip  = local.vm_ipv4
        }]
      }
    },
    # Keep the firewall probe subnet on the same bridge as the primary NIC.
    # This lets SSH probes reach the host-side test endpoint without a second
    # TAP device whose link state is unreliable on some libvirt hosts.
    {
      address = local.firewall_test_network.gateway
      prefix  = local.firewall_test_network.prefix
    },
  ]
  depends_on = [terraform_data.preflight]

  lifecycle {
    precondition {
      condition = (
        !cidrcontains(local.firewall_test_network_cidr, cidrhost(local.vm_network_cidr, 0)) &&
        !cidrcontains(local.vm_network_cidr, cidrhost(local.firewall_test_network_cidr, 0))
      )
      error_message = "vm_network_cidr and firewall_test_network_cidr must not overlap."
    }
    precondition {
      condition = anytrue([
        for cidr in var.internal_network_deny : !strcontains(cidr, ":") &&
        cidrcontains(cidr, local.firewall_test_network.gateway)
      ]) && !contains([for rule in var.internal_network_allow : rule.ip], local.firewall_test_network.gateway)
      error_message = "The firewall test gateway must be covered by internal_network_deny and must not appear in internal_network_allow."
    }
  }
}

# libvirt has no nwfilter resource in the pinned provider. Define the filter on
# the host with virsh; the domain attaches to this host-enforced policy below.
resource "terraform_data" "network_filter" {
  input = {
    name   = local.network_filter_name
    uri    = var.libvirt_uri
    access = local.network_filter_access
  }
  depends_on = [terraform_data.preflight]
  # Ignore the retired replacement trigger during migration from the previous
  # callback provisioner so existing instances can be updated in place.
  lifecycle {
    ignore_changes = [triggers_replace]
  }
}

# Host exports are prepared interactively with scripts/ubuntu_vm.py setup-host-nfs.
# This check keeps apply from activating guest mounts before the host export exists.
resource "terraform_data" "host_nfs" {
  input      = local.host_nfs_config
  depends_on = [terraform_data.preflight]
  lifecycle {
    ignore_changes = [triggers_replace]
  }
}

# Creation-only image. Editing the host configuration never refreshes a live disk.
resource "terraform_data" "image" {
  triggers_replace = [var.name]
  depends_on       = [terraform_data.preflight]
  provisioner "local-exec" {
    command = "python3 \"$UBUNTUVM_ROOT/scripts/ubuntu_vm.py\" build-image"
    environment = {
      UBUNTUVM_ROOT              = local.root
      UBUNTUVM_BUILD             = local.build_dir
      UBUNTUVM_IMAGE_CACHE       = local.image_cache_dir
      UBUNTUVM_CONFIG            = jsonencode(local.guest_config)
      UBUNTUVM_CONNECTION        = jsonencode(local.connection)
      UBUNTUVM_REPOSITORY        = abspath(pathexpand(var.repository_path))
      UBUNTUVM_DOTFILES          = abspath(pathexpand(var.dotfiles_path))
      UBUNTUVM_DISK_GIB          = tostring(var.disk_gib)
      UBUNTUVM_STORAGE_POOL_TYPE = var.vm_storage_pool_type
    }
  }
}

resource "libvirt_pool" "vm" {
  count  = var.use_existing_storage_pool ? 0 : 1
  name   = local.vm_pool_name
  type   = local.lvm_pool ? "logical" : "dir"
  source = local.lvm_pool ? { name = var.vm_storage_volume_group } : null
  target = {
    path = local.lvm_pool ? "/dev/${var.vm_storage_volume_group}" : local.vm_pool_path
    # Directory permissions do not apply to the existing LVM device directory.
    permissions = local.lvm_pool ? null : {
      owner = tostring(var.storage_owner_uid)
      group = tostring(var.disk_permissions.gid)
      mode  = "0770"
    }
  }
  create = { autostart = true, start = true }
}

# An ISO is a file, so keep it in a directory pool when the root uses LVM.
resource "libvirt_pool" "seed" {
  count = local.lvm_pool && !var.use_existing_storage_pool ? 1 : 0
  name  = "${local.vm_pool_name}-seed"
  type  = "dir"
  target = {
    path = local.vm_pool_path
    permissions = {
      owner = tostring(var.storage_owner_uid)
      group = tostring(var.disk_permissions.gid)
      mode  = "0770"
    }
  }
  create = { autostart = true, start = true }
}

# Preserve the address of pools created before the optional reuse mode.
moved {
  from = libvirt_pool.vm
  to   = libvirt_pool.vm[0]
}

# LVM volumes contain raw guest sectors. Convert the unresized base qcow2 image
# rather than resizing it to disk_gib first; libvirt creates the logical volume
# at disk_gib and uploads only the unresized raw image, which cloud-init expands
# to fill the volume on first boot.
resource "terraform_data" "raw_image" {
  count            = local.lvm_pool ? 1 : 0
  triggers_replace = [terraform_data.image.id, var.ubuntu_release]
  provisioner "local-exec" {
    command = "mkdir -p \"$BUILD\" && qemu-img convert -f qcow2 -O raw \"$BASE_IMAGE\" \"$BUILD/ubuntu-root.raw.tmp\" && mv \"$BUILD/ubuntu-root.raw.tmp\" \"$BUILD/ubuntu-root.raw\""
    environment = {
      BUILD      = local.build_dir
      BASE_IMAGE = "${local.image_cache_dir}/ubuntu-${var.ubuntu_release}-server-cloudimg-amd64.qcow2"
    }
  }
}

resource "libvirt_volume" "user_root" {
  name       = local.lvm_pool ? "${var.name}-root" : "${var.name}.qcow2"
  pool       = local.vm_pool_name
  capacity   = var.disk_gib * 1024 * 1024 * 1024
  allocation = local.lvm_pool ? null : 0
  target = {
    format = local.lvm_pool ? null : { type = "qcow2" }
    permissions = {
      owner = tostring(var.storage_owner_uid)
      group = tostring(var.disk_permissions.gid)
      mode  = "0660"
    }
  }
  create     = { content = { url = local.lvm_pool ? "${local.build_dir}/ubuntu-root.raw" : "${local.build_dir}/ubuntu-root.qcow2" } }
  depends_on = [terraform_data.image, terraform_data.raw_image, libvirt_pool.vm]
  lifecycle {
    ignore_changes = [
      create, allocation, allocation_unit, capacity_unit,
      physical_unit, target, type,
    ]
  }
}

resource "libvirt_volume" "cloud_init" {
  name       = "${var.name}-cloud-init.iso"
  pool       = local.seed_pool_name
  capacity   = 16 * 1024 * 1024
  allocation = 0
  # Omit target.format so libvirt creates a raw file and is free to probe the
  # uploaded ISO9660 image back as "iso" without failing provider consistency.
  target = {
    permissions = {
      owner = tostring(var.storage_owner_uid)
      group = tostring(var.disk_permissions.gid)
      mode  = "0660"
    }
  }
  create     = { content = { url = "${local.build_dir}/cloud-init.iso" } }
  depends_on = [terraform_data.image, libvirt_pool.vm]
  lifecycle {
    ignore_changes = [create, allocation, allocation_unit, capacity_unit, physical_unit, target, type]
    precondition {
      condition     = !var.use_existing_storage_pool || !local.lvm_pool || var.existing_seed_pool_name != null
      error_message = "Set existing_seed_pool_name to an existing directory pool when reusing an LVM pool."
    }
  }
}

resource "libvirt_domain" "vm" {
  depends_on  = [terraform_data.preflight, terraform_data.network_filter, terraform_data.host_nfs, libvirt_network.vm_nat]
  name        = var.name
  type        = "kvm"
  memory      = var.memory_mib
  memory_unit = "MiB"
  vcpu        = var.vcpu
  running     = true
  autostart   = false
  cpu         = { mode = "host-passthrough" }
  cpu_tune = length(var.vcpu_pinning) > 0 ? {
    vcpu_pin = [for index, cpu in var.vcpu_pinning : {
      vcpu    = index
      cpu_set = tostring(cpu)
    }]
  } : null
  features = { acpi = true, apic = {} }
  os = {
    type            = "hvm"
    type_arch       = "x86_64"
    type_machine    = "q35"
    loader          = var.uefi.code
    loader_type     = "pflash"
    loader_readonly = "yes"
    loader_secure   = "no"
    loader_format   = "raw"
    nv_ram = {
      nv_ram   = "${var.uefi.nvram_dir}/${var.name}_VARS.fd"
      template = var.uefi.vars_template
      format   = "raw"
    }
    boot_devices = [{ dev = "hd" }]
  }
  devices = {
    disks = [{
      device = "disk"
      driver = { name = "qemu", type = local.lvm_pool ? "raw" : "qcow2", cache = "none", discard = "unmap" }
      # Use the resolved file path in domain XML. Ubuntu's AppArmor helper
      # omits disk permissions for pool/volume references, so QEMU receives
      # EACCES even when the volume's Unix owner and group are correct.
      source = {
        block = local.lvm_pool ? { dev = libvirt_volume.user_root.path } : null
        file  = local.lvm_pool ? null : { file = libvirt_volume.user_root.path }
      }
      target = { dev = "vda", bus = "virtio" }
      }, {
      device   = "cdrom"
      readonly = true
      source   = { file = { file = libvirt_volume.cloud_init.path } }
      target   = { dev = "sda", bus = "sata" }
    }]
    interfaces = [
      {
        mac    = { address = local.mac_address }
        model  = { type = "virtio" }
        source = { network = { network = local.vm_network_name } }
        filter_ref = {
          filter = local.network_filter_name
          parameters = [
            { name = "CTRL_IP_LEARNING", value = "none" },
            { name = "IP", value = local.vm_ipv4 },
          ]
        }
      },
    ]
    channels = [
      { source = { unix = {} }, target = { virt_io = { name = "org.qemu.guest_agent.0" } } },
      { source = { spice_vmc = true }, target = { virt_io = { name = "com.redhat.spice.0" } } }
    ]
    serials = [{ target = { port = 0 } }]
    consoles = [{
      target = { type = "serial", port = 0 }
    }]
    controllers = [{ type = "usb", model = "qemu-xhci" }]
    # Keep a virtual display even with GPU passthrough. Laptop dGPUs often have
    # no physical display outputs wired to them, while Sunshine needs a screen
    # to capture; Vulkan applications can still use the passed-through GPU.
    # Keep 1080p available as the minimum mode; SPICE guest agent/viewer can
    # still auto-resize the guest display with the host viewer.
    videos = [{ model = { type = "virtio", resolution = { x = 1920, y = 1080 } } }]
    # Keep a host-local SPICE console available alongside Sunshine streaming,
    # using the same virtio display device.
    graphics = [{ spice = { auto_port = true, listen = "127.0.0.1" } }]
    # Provide guest audio through an emulated Intel HD Audio device and carry
    # playback over the existing SPICE connection.
    audios = [{ id = 1, spice = {} }]
    sounds = [{ model = "ich9" }]
    hostdevs = var.gpu.enabled ? [for index, pci in var.gpu.pci_functions : {
      managed = true
      subsys_pci = {
        source = { address = {
          domain   = parseint(substr(pci, 0, 4), 16)
          bus      = parseint(substr(pci, 5, 2), 16)
          slot     = parseint(substr(pci, 8, 2), 16)
          function = parseint(substr(pci, 11, 1), 16)
        } }
      }
      rom = index == 0 && var.gpu.rom_file != null ? { file = var.gpu.rom_file } : null
    }] : []
  }

}

resource "terraform_data" "bootstrap" {
  # libvirt's numeric domain ID changes after every start/stop. Use its stable
  # UUID so routine VM lifecycle commands never rerun repository bootstrap.
  triggers_replace = [libvirt_domain.vm.uuid, libvirt_volume.user_root.id]
  provisioner "local-exec" {
    command = "python3 \"$UBUNTUVM_ROOT/scripts/ubuntu_vm.py\" bootstrap"
    environment = {
      UBUNTUVM_ROOT       = local.root
      UBUNTUVM_BUILD      = local.build_dir
      UBUNTUVM_CONNECTION = jsonencode(local.connection)
      UBUNTUVM_REPOSITORY = abspath(pathexpand(var.repository_path))
      UBUNTUVM_DOTFILES   = abspath(pathexpand(var.dotfiles_path))
    }
  }
}
