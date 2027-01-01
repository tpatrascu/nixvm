variable "name" {
  description = "VM name and short hostname. Combined with domain when set to form the guest hostname (<name>.<domain>). The uvm wrapper sets this from -n/--name."
  type        = string
  default     = "uvm"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{0,30}$", var.name))
    error_message = "Use a lowercase VM name with letters, digits and hyphens."
  }
}
variable "domain" {
  description = "Optional DNS domain suffix appended to the VM name to form the guest hostname (<name>.<domain>)."
  type        = string
  default     = null
  validation {
    condition = var.domain == null || (
      length(var.domain) <= 253 &&
      can(regex("^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$", var.domain))
    )
    error_message = "domain must be a lowercase DNS domain name (for example, gigi.lan)."
  }
}
variable "libvirt_uri" {
  type    = string
  default = "qemu:///system"
  validation {
    condition     = var.libvirt_uri == "qemu:///system"
    error_message = "This bootstrap workflow currently supports local qemu:///system only."
  }
}
variable "vcpu" {
  type    = number
  default = 4
  validation {
    condition     = var.vcpu >= 1 && floor(var.vcpu) == var.vcpu
    error_message = "vcpu must be a positive integer."
  }
}
variable "vcpu_pinning" {
  description = "Host logical CPU IDs to pin guest vCPUs to, in guest vCPU order. Leave empty to disable pinning."
  type        = list(number)
  default     = []
  validation {
    condition = length(var.vcpu_pinning) == 0 || (
      length(var.vcpu_pinning) == var.vcpu &&
      alltrue([for cpu in var.vcpu_pinning : cpu >= 0 && floor(cpu) == cpu]) &&
      length(distinct(var.vcpu_pinning)) == length(var.vcpu_pinning)
    )
    error_message = "vcpu_pinning must be empty or contain one distinct nonnegative host logical CPU ID for each vCPU."
  }
}
variable "memory_mib" {
  type    = number
  default = 8192
  validation {
    condition     = var.memory_mib >= 2048 && floor(var.memory_mib) == var.memory_mib
    error_message = "Allocate at least 2048 MiB."
  }
}
variable "disk_gib" {
  type    = number
  default = 80
  validation {
    condition     = var.disk_gib >= 20 && floor(var.disk_gib) == var.disk_gib
    error_message = "Allocate at least 20 GiB."
  }
}
variable "vm_storage_pool_type" {
  description = "Storage backend for the VM root disk. LVM uses an existing volume group."
  type        = string
  default     = "dir"
  validation {
    condition     = contains(["dir", "lvm"], var.vm_storage_pool_type)
    error_message = "vm_storage_pool_type must be dir or lvm."
  }
}
variable "vm_storage_volume_group" {
  description = "Existing LVM volume group for a logical pool. No physical devices or volume groups are created."
  type        = string
  default     = null
  validation {
    condition     = var.vm_storage_volume_group == null ? var.vm_storage_pool_type != "lvm" : can(regex("^[a-zA-Z0-9_][a-zA-Z0-9_.+-]{0,126}$", var.vm_storage_volume_group))
    error_message = "Provide a valid existing vm_storage_volume_group when using an LVM pool."
  }
}
variable "use_existing_storage_pool" {
  description = "Use existing libvirt pools by name without managing their lifecycle."
  type        = bool
  default     = false
}
variable "existing_seed_pool_name" {
  description = "Existing directory pool for cloud-init when reusing an LVM pool."
  type        = string
  default     = null
  validation {
    condition     = var.existing_seed_pool_name == null || can(regex("^[a-zA-Z0-9_.-]{1,64}$", var.existing_seed_pool_name))
    error_message = "Provide a valid libvirt pool name."
  }
}
variable "vm_storage_pool_name" {
  description = "Dedicated libvirt pool name for the new VM disk. Defaults to <VM name>-user."
  type        = string
  default     = null
  validation {
    condition     = var.vm_storage_pool_name == null || can(regex("^[a-zA-Z0-9_.-]{1,64}$", var.vm_storage_pool_name))
    error_message = "vm_storage_pool_name may contain only letters, digits, underscore, dot, and hyphen."
  }
}
variable "vm_storage_pool_path" {
  description = "Directory for the dedicated pool. Keep it under /var/lib/libvirt/images for Ubuntu libvirt AppArmor access."
  type        = string
  default     = null
  validation {
    condition     = var.vm_storage_pool_path == null || (startswith(var.vm_storage_pool_path, "/var/lib/libvirt/images/") && !contains(split("/", var.vm_storage_pool_path), ".."))
    error_message = "vm_storage_pool_path must be inside /var/lib/libvirt/images and may not traverse parent directories."
  }
}
variable "storage_owner_uid" {
  description = "Host UID that owns the dedicated pool directory and VM volume, normally the user running OpenTofu."
  type        = number
  default     = 1000
  validation {
    condition     = var.storage_owner_uid >= 0 && floor(var.storage_owner_uid) == var.storage_owner_uid
    error_message = "storage_owner_uid must be a nonnegative integer."
  }
}
variable "disk_permissions" {
  description = "QEMU runtime group ID for access to the user-owned VM disk."
  type = object({
    gid = optional(number, 64055)
  })
  default = {}
  validation {
    condition     = var.disk_permissions.gid >= 0 && floor(var.disk_permissions.gid) == var.disk_permissions.gid
    error_message = "Disk GID must be a nonnegative integer for the host QEMU runtime group."
  }
}
variable "uefi" {
  description = "Host OVMF firmware paths. Explicit pflash avoids selecting SEV/TDX ROM firmware on Ubuntu."
  type = object({
    code          = optional(string, "/usr/share/OVMF/OVMF_CODE_4M.fd")
    vars_template = optional(string, "/usr/share/OVMF/OVMF_VARS_4M.fd")
    nvram_dir     = optional(string, "/var/lib/libvirt/qemu/nvram")
  })
  default = {}
  validation {
    condition     = alltrue([for path in [var.uefi.code, var.uefi.vars_template, var.uefi.nvram_dir] : startswith(path, "/")])
    error_message = "UEFI firmware and NVRAM paths must be absolute host paths."
  }
}
variable "vm_network_cidr" {
  description = "Optional IPv4 subnet for this VM's dedicated libvirt NAT network. Defaults to a stable VM-specific subnet."
  type        = string
  default     = null
  validation {
    condition = var.vm_network_cidr == null || (can(cidrnetmask(var.vm_network_cidr)) && try(
      tonumber(split("/", var.vm_network_cidr)[1]) >= 16 &&
      tonumber(split("/", var.vm_network_cidr)[1]) <= 30,
      false
    ))
    error_message = "vm_network_cidr must be a valid IPv4 CIDR with a prefix from /16 through /30."
  }
}
variable "firewall_test_network_cidr" {
  description = "Optional IPv4 firewall test subnet. Defaults to a stable VM-specific subnet."
  type        = string
  default     = null
  validation {
    condition = var.firewall_test_network_cidr == null || (can(cidrnetmask(var.firewall_test_network_cidr)) && try(
      tonumber(split("/", var.firewall_test_network_cidr)[1]) >= 16 &&
      tonumber(split("/", var.firewall_test_network_cidr)[1]) <= 30,
      false
    ))
    error_message = "firewall_test_network_cidr must be a valid IPv4 CIDR with a prefix from /16 through /30."
  }
}
variable "mac_address" {
  description = "Optional VM MAC. If unset, the wrapper derives a stable value from the VM name."
  type        = string
  default     = null
  validation {
    condition = var.mac_address == null ? true : (
      can(regex("^52:54:00(:[0-9a-fA-F]{2}){3}$", var.mac_address)) &&
      lower(var.mac_address) != "52:54:00:dc:10:fe"
    )
    error_message = "Use a unique QEMU MAC address beginning with 52:54:00, distinct from the firewall test interface MAC."
  }
}
variable "host_access" {
  description = "Guest-initiated access to host IPs, with separate TCP and UDP destination ports. The managed VM gateway proxy port is always allowed when enabled."
  type = object({
    ips       = list(string)
    tcp_ports = list(number)
    udp_ports = list(number)
    all_ports = bool
  })
  default = {
    ips       = []
    tcp_ports = [53]
    udp_ports = [53]
    all_ports = false
  }
  validation {
    condition = alltrue([
      for ip in var.host_access.ips : can(cidrhost("${ip}/32", 0)) || can(cidrhost("${ip}/128", 0))
    ])
    error_message = "host_access.ips must contain individual IPv4 or IPv6 addresses."
  }
  validation {
    condition = alltrue(concat(
      [for port in var.host_access.tcp_ports : port >= 1 && port <= 65535 && floor(port) == port],
      [for port in var.host_access.udp_ports : port >= 1 && port <= 65535 && floor(port) == port]
    ))
    error_message = "host_access TCP and UDP ports must be integers from 1 to 65535."
  }
  validation {
    condition = !var.host_access.all_ports || (
      length(var.host_access.tcp_ports) == 0 && length(var.host_access.udp_ports) == 0
    )
    error_message = "Set host_access.tcp_ports and host_access.udp_ports to empty lists when all_ports is true."
  }
  validation {
    condition = alltrue([
      for port in concat(var.host_access.tcp_ports, var.host_access.udp_ports) :
      !var.mitmproxy_enabled || !contains(var.mitm_proxy_blocked_http_ports, port)
    ])
    error_message = "host_access TCP/UDP ports cannot include ports blocked for direct HTTP access while mitmproxy is enabled."
  }
}
variable "host_firewall" {
  description = "Host firewall integration: disabled leaves host firewall rules alone; ufw configures persistent UFW rules for UbuntuVM services."
  type        = string
  default     = "disabled"
  validation {
    condition     = contains(["disabled", "ufw"], var.host_firewall)
    error_message = "host_firewall must be either \"disabled\" or \"ufw\"."
  }
}
variable "mitmproxy_enabled" {
  description = "Whether this VM uses the shared host mitmproxy and receives its proxy configuration."
  type        = bool
  default     = false
}
variable "mitmproxy_flow_limit" {
  description = "Completed flows retained by the shared mitmweb instance."
  type        = number
  default     = 1000
  nullable    = false
  validation {
    condition     = var.mitmproxy_flow_limit > 0 && floor(var.mitmproxy_flow_limit) == var.mitmproxy_flow_limit
    error_message = "mitmproxy_flow_limit must be a positive integer."
  }
}
variable "mitmproxy_memory_limit_mib" {
  description = "Memory ceiling in MiB for the shared mitmproxy service."
  type        = number
  default     = 2048
  nullable    = false
  validation {
    condition     = var.mitmproxy_memory_limit_mib > 0 && floor(var.mitmproxy_memory_limit_mib) == var.mitmproxy_memory_limit_mib
    error_message = "mitmproxy_memory_limit_mib must be a positive integer."
  }
}
variable "mitmproxy_swap_limit_mib" {
  description = "Swap ceiling in MiB for the shared mitmproxy service. Zero disables swap."
  type        = number
  default     = 0
  nullable    = false
  validation {
    condition     = var.mitmproxy_swap_limit_mib >= 0 && floor(var.mitmproxy_swap_limit_mib) == var.mitmproxy_swap_limit_mib
    error_message = "mitmproxy_swap_limit_mib must be a non-negative integer."
  }
}
variable "mitmproxy_port" {
  description = "TCP port for the shared host mitmproxy listener."
  type        = number
  default     = 8080
  validation {
    condition     = var.mitmproxy_port >= 1 && var.mitmproxy_port <= 65535 && floor(var.mitmproxy_port) == var.mitmproxy_port
    error_message = "mitmproxy_port must be an integer from 1 to 65535."
  }
}
variable "mitmproxy_web_port" {
  description = "TCP port for the mitmweb interface on host loopback."
  type        = number
  default     = 8081
  validation {
    condition     = var.mitmproxy_web_port >= 1 && var.mitmproxy_web_port <= 65535 && floor(var.mitmproxy_web_port) == var.mitmproxy_web_port && var.mitmproxy_web_port != var.mitmproxy_port
    error_message = "mitmproxy_web_port must be an integer from 1 to 65535 and differ from mitmproxy_port."
  }
}
variable "mitm_proxy_blocked_http_ports" {
  description = "Ports for direct http access to be blocked"
  type        = list(number)
  default     = [80, 443, 8443, 8080, 8081, 8082, 9000, 9001, 9090]
  validation {
    condition = alltrue([
      for port in var.mitm_proxy_blocked_http_ports :
      port >= 1 && port <= 65535 && floor(port) == port
    ])
    error_message = "mitm_proxy_blocked_http_ports must contain integer port numbers from 1 to 65535."
  }
  validation {
    condition     = length(distinct(var.mitm_proxy_blocked_http_ports)) == length(var.mitm_proxy_blocked_http_ports)
    error_message = "mitm_proxy_blocked_http_ports must not contain duplicate ports."
  }
}
variable "mitmproxy_policy" {
  description = "Host Podman mitmproxy image, HTTPS hostname policy, and exact internal host exceptions. Empty inspect_domains means TLS is passed through without decryption."
  type = object({
    image           = optional(string, "docker.io/mitmproxy/mitmproxy:latest")
    inspect_domains = optional(list(string), [])
    blocked_domains = optional(list(string), [])
    allowed_domains = optional(list(string), [])
    allowed_internal_hosts = optional(list(object({
      hostname = string
      ips      = list(string)
      ports    = optional(list(number), [443])
    })), [])
  })
  default = {}
  validation {
    condition = alltrue(concat(
      [can(regex("^[A-Za-z0-9][A-Za-z0-9._/:@-]*$", var.mitmproxy_policy.image))],
      [for domain in concat(var.mitmproxy_policy.inspect_domains, var.mitmproxy_policy.blocked_domains, var.mitmproxy_policy.allowed_domains) : (
        startswith(domain, "glob:") ? (
          length(domain) > 5 && can(regex("^glob:[A-Za-z0-9._*?\\[\\]!-]+$", domain))
          ) : startswith(domain, "regex:") ? (
          length(domain) > 6 && can(regexall(substr(domain, 6, length(domain)), "")) &&
          !strcontains(domain, " ") && !strcontains(domain, "\"")
        ) : can(regex("^([a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?\\.)*[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?$", domain))
      )]
    ))
    error_message = "mitmproxy domain entries must be hostnames, glob:<pattern>, or regex:<pattern>; regex patterns must be valid and contain no spaces or quotes."
  }
  validation {
    condition = alltrue(concat(
      [for rule in var.mitmproxy_policy.allowed_internal_hosts : (
        can(regex("^([a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?\\.)*[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?$", rule.hostname)) &&
        length(rule.ips) > 0 &&
        alltrue([for ip in rule.ips : can(cidrhost("${ip}/32", 0)) || can(cidrhost("${ip}/128", 0))]) &&
        length(rule.ports) > 0 &&
        alltrue([for port in rule.ports : port >= 1 && port <= 65535 && floor(port) == port])
      )],
      [length(distinct([
        for rule in var.mitmproxy_policy.allowed_internal_hosts : lower(trimsuffix(rule.hostname, "."))
      ])) == length(var.mitmproxy_policy.allowed_internal_hosts)]
    ))
    error_message = "Each allowed_internal_hosts entry must use a unique exact hostname, at least one IP literal, and one or more valid ports."
  }
}
variable "internal_network_deny" {
  description = "CIDR blocks denied for guest-initiated traffic unless an internal_network_allow rule permits access."
  type        = list(string)
  default = [
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
    "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
    "192.88.99.0/24", "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24",
    "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4", "255.255.255.255/32",
    "::/128", "::1/128", "::ffff:0:0/96", "64:ff9b:1::/48", "100::/64",
    "100:0:0:1::/64", "2001::/23", "2001:2::/48", "2001:10::/28", "2001:db8::/32",
    "3fff::/20", "5f00::/16", "fc00::/7", "fe80::/10", "fec0::/10", "ff00::/8",
  ]
  validation {
    condition = alltrue([
      for cidr in var.internal_network_deny : can(cidrhost(cidr, 0))
    ])
    error_message = "internal_network_deny must contain valid IPv4 or IPv6 CIDR blocks."
  }
}
variable "internal_network_allow" {
  description = "Per-IP internal network allow rules with separate TCP and UDP ports; explicit ports may override the managed web-port blocks."
  type = list(object({
    ip        = string
    tcp_ports = list(number)
    udp_ports = list(number)
    all_ports = bool
  }))
  default = []
  validation {
    condition = alltrue([
      for rule in var.internal_network_allow : can(cidrhost("${rule.ip}/32", 0)) || can(cidrhost("${rule.ip}/128", 0))
    ])
    error_message = "Each internal_network_allow rule must use an individual IPv4 or IPv6 address."
  }
  validation {
    condition = alltrue(flatten([
      for rule in var.internal_network_allow : [
        for port in concat(rule.tcp_ports, rule.udp_ports) :
        port >= 1 && port <= 65535 && floor(port) == port
      ]
    ]))
    error_message = "Each internal_network_allow rule's TCP and UDP ports must be integers from 1 to 65535."
  }
  validation {
    condition = alltrue([
      for rule in var.internal_network_allow : !rule.all_ports || (
        length(rule.tcp_ports) == 0 && length(rule.udp_ports) == 0
      )
    ])
    error_message = "Set tcp_ports and udp_ports to empty lists when an allow rule's all_ports is true."
  }
  validation {
    condition = length(distinct([
      for rule in var.internal_network_allow : rule.ip
    ])) == length(var.internal_network_allow)
    error_message = "Each IP may appear only once in internal_network_allow."
  }
}
variable "guest" {
  type = object({
    username = optional(string, "gigid")
    uid      = optional(number, 1000)
    gid      = optional(number, 1000)
    timezone = optional(string, "Europe/Bucharest")
    locale   = optional(string, "en_US.UTF-8")
    keyboard = optional(string, "us")
  })
  default = {}
  validation {
    condition = (
      can(regex("^[a-z_][a-z0-9_-]*$", var.guest.username)) &&
      var.guest.uid >= 1000 && floor(var.guest.uid) == var.guest.uid &&
      var.guest.gid >= 1000 && floor(var.guest.gid) == var.guest.gid
    )
    error_message = "Provide a valid username and integer UID/GID >= 1000."
  }
}
variable "ssh_public_keys" {
  description = "Public keys only. A matching private key stays on the host or its agent."
  type        = list(string)
  validation {
    condition     = length(var.ssh_public_keys) > 0 && length(distinct(var.ssh_public_keys)) == length(var.ssh_public_keys) && alltrue([for key in var.ssh_public_keys : can(regex("^(ssh-|ecdsa-|sk-)[^\\n]+$", key))])
    error_message = "Supply one or more unique, single-line SSH public keys."
  }
}
variable "ssh_known_hosts" {
  description = "OpenSSH known_hosts lines to install globally at /etc/ssh/ssh_known_hosts in the guest."
  type        = list(string)
  default     = []
  validation {
    condition = length(distinct(var.ssh_known_hosts)) == length(var.ssh_known_hosts) && alltrue([
      for entry in var.ssh_known_hosts :
      trimspace(entry) != "" &&
      !startswith(trimspace(entry), "#") &&
      !can(regex("[\\r\\n]", entry))
    ])
    error_message = "Supply unique, single-line OpenSSH known_hosts entries (no comments or blank lines)."
  }
}
variable "ssh_identity_file" {
  description = "Optional host private-key path; only its path is stored, never the key contents."
  type        = string
  default     = ""
}
variable "ssh_expose_port" {
  description = "Host IPv4 TCP port for external SSH access to the guest. Null disables the listener. UFW rules are managed only when host_firewall is ufw."
  type        = number
  default     = null
  validation {
    condition     = var.ssh_expose_port == null ? true : (var.ssh_expose_port >= 1 && var.ssh_expose_port <= 65535 && floor(var.ssh_expose_port) == var.ssh_expose_port)
    error_message = "ssh_expose_port must be null or an integer from 1 to 65535."
  }
}
variable "repository_path" {
  type    = string
  default = ".."
}
variable "dotfiles_path" {
  type    = string
  default = "~/.dotfiles"
}
variable "dotfiles_links" {
  description = "Home-relative destination -> dotfiles-relative source."
  type        = map(string)
  default = {
    ".zshrc"                        = ".zshrc"
    ".p10k.zsh"                     = ".p10k.zsh"
    ".config/kitty/kitty.conf"      = ".config/kitty/kitty.conf"
    ".config/shpool/config.toml"    = ".config/shpool/config.toml"
    ".config/zed/settings.json"     = ".config/zed/settings.json"
    ".config/zed/tasks.json"        = ".config/zed/tasks.json"
    ".config/zed/debug.json"        = ".config/zed/debug.json"
    ".claude/settings.json"         = ".claude/settings.json"
    ".claude/statusline-command.sh" = ".claude/statusline-command.sh"
  }
  validation {
    condition = alltrue(flatten([for dest, src in var.dotfiles_links : [
      !startswith(dest, "/") && !contains(split("/", dest), ".."),
      !startswith(src, "/") && !contains(split("/", src), ".."),
      !contains([".ssh", ".gnupg"], dest)
    ]]))
    error_message = "Use relative paths without '..'; do not replace .ssh or .gnupg."
  }
}
variable "toolchains" {
  description = "Development toolchains to install in the guest."
  type = object({
    python = optional(bool, false)
    node   = optional(bool, false)
    llvm   = optional(bool, false)
    rust   = optional(bool, false)
    jdk    = optional(bool, false)
    garmin = optional(bool, false)
  })
  default = {}
}
variable "apps" {
  description = "Guest applications grouped by editors, terminals, browsers, and coding agents."
  type = object({
    editors = optional(object({
      zed    = optional(bool, false)
      vscode = optional(bool, false)
    }), {})
    terminals = optional(object({
      kitty   = optional(bool, false)
      ghostty = optional(bool, false)
    }), {})
    browsers = optional(object({
      firefox  = optional(bool, true)
      chromium = optional(bool, false)
    }), {})
    coding_agents = optional(object({
      omp         = optional(bool, true)
      codex       = optional(bool, true)
      chatgpt     = optional(bool, true)
      claudeCode  = optional(bool, true)
      opencode    = optional(bool, true)
      antigravity = optional(bool, true)
    }), {})
  })
  default = {}
}
variable "default_coding_agents" {
  description = "Coding agent applications to pin in the desktop panel, in order."
  type        = list(string)
  default     = ["chatgpt", "antigravity"]
  validation {
    condition = length(distinct(var.default_coding_agents)) == length(var.default_coding_agents) && alltrue([
      for agent in var.default_coding_agents : contains(["omp", "codex", "chatgpt", "claudeCode", "opencode", "antigravity"], agent)
    ])
    error_message = "default_coding_agents must contain unique supported coding agent names."
  }
}
variable "default_editor" {
  description = "Default EDITOR command. Selecting zed or vscode also enables that editor."
  type        = string
  default     = "nvim"
  validation {
    condition     = contains(["nvim", "zed", "vscode"], var.default_editor)
    error_message = "default_editor must be \"nvim\", \"zed\", or \"vscode\"."
  }
}
variable "default_terminal" {
  description = "Default terminal command. Selecting a terminal also enables it in apps.terminals."
  type        = string
  default     = "kitty"
  validation {
    condition     = contains(["kitty", "ghostty"], var.default_terminal)
    error_message = "default_terminal must be either \"kitty\" or \"ghostty\"."
  }
}
variable "default_shell" {
  description = "Login shell for the guest user."
  type        = string
  default     = "zsh"
  validation {
    condition     = contains(["bash", "zsh"], var.default_shell)
    error_message = "default_shell must be either \"bash\" or \"zsh\"."
  }
}
variable "default_browser" {
  description = "Default browser. Selecting a browser also enables it in apps.browsers."
  type        = string
  default     = "firefox"
  validation {
    condition     = contains(["firefox", "chromium"], var.default_browser)
    error_message = "default_browser must be either \"firefox\" or \"chromium\"."
  }
}
variable "additional_packages" {
  description = "Additional Ubuntu APT package names to install in the guest."
  type        = list(string)
  default     = []
  validation {
    condition = length(distinct(var.additional_packages)) == length(var.additional_packages) && alltrue([
      for package in var.additional_packages : can(regex("^[a-z0-9][a-z0-9+.-]*$", package))
    ])
    error_message = "additional_packages must contain unique Ubuntu APT package names, such as ripgrep or python3-pip."
  }
}
variable "ubuntu_release" {
  description = "Ubuntu release version used to create a new guest disk."
  type        = string
  default     = "26.04"
  validation {
    condition     = contains(["26.04"], var.ubuntu_release)
    error_message = "ubuntu_release must be the supported Ubuntu LTS version \"26.04\"."
  }
}
variable "nfs_mounts" {
  description = "Manually configured NFS exports on remote servers to mount in the guest."
  type = list(object({
    server     = string
    export     = string
    mountpoint = string
    options    = optional(list(string), ["rw", "hard", "timeo=50", "retrans=2"])
  }))
  default = []
  validation {
    condition = alltrue([for m in var.nfs_mounts :
      startswith(m.export, "/") && startswith(m.mountpoint, "/mnt/") &&
      !contains(split("/", m.mountpoint), "..") && m.server != ""
    ]) && length(distinct([for m in var.nfs_mounts : m.mountpoint])) == length(var.nfs_mounts)
    error_message = "NFS exports must be absolute, with distinct mountpoints under /mnt/."
  }
}
variable "host_nfs_exports" {
  description = "Host directories to export over NFS and mount in the guest."
  type = list(object({
    host_path      = string
    guest_path     = string
    options        = optional(list(string), ["rw", "hard", "timeo=50", "retrans=2"])
    export_options = optional(list(string), ["rw", "sync", "root_squash", "no_subtree_check"])
  }))
  default = []
  validation {
    condition = alltrue([for export in var.host_nfs_exports :
      startswith(export.host_path, "/") && !contains(split("/", export.host_path), "..") &&
      startswith(export.guest_path, "/") && export.guest_path != "/" &&
      !contains(split("/", export.guest_path), "..") &&
      length(export.export_options) > 0 &&
      alltrue([for opt in export.export_options : opt != "" && can(regex("^[^\\s(),]+$", opt))])
    ]) && length(distinct([for export in var.host_nfs_exports : export.guest_path])) == length(var.host_nfs_exports)
    error_message = "Host NFS export sources and guest destinations must be absolute; guest destinations must be distinct and cannot be /; export_options must be non-empty NFS option tokens."
  }
  validation {
    condition = length(setintersection(
      toset([for export in var.host_nfs_exports : export.guest_path]),
      toset([for m in var.nfs_mounts : m.mountpoint])
    )) == 0
    error_message = "Guest mountpoints must be unique across nfs_mounts and host_nfs_exports."
  }
}
variable "gpu" {
  type = object({
    enabled        = optional(bool, false)
    pci_functions  = optional(list(string), [])
    rom_file       = optional(string)
    open_driver    = optional(bool, true)
    driver_package = optional(string, "stable")
  })
  default = {}
  validation {
    condition = (
      (!var.gpu.enabled || length(var.gpu.pci_functions) > 0) &&
      length(distinct(var.gpu.pci_functions)) == length(var.gpu.pci_functions) &&
      alltrue([for pci in var.gpu.pci_functions : can(regex("^[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\\.[0-7]$", pci))]) &&
      contains(["stable", "production", "beta"], var.gpu.driver_package)
    )
    error_message = "GPU passthrough needs unique PCI functions (0000:01:00.0) and a supported driver package."
  }
}
variable "streaming" {
  type = object({
    enabled        = optional(bool, true)
    encoder        = optional(string, "nvenc")
    autologin      = optional(bool, true)
    capture_output = optional(string, "")
    host_address   = optional(string)
  })
  default = {}
  validation {
    condition     = contains(["nvenc", "software"], var.streaming.encoder)
    error_message = "Choose nvenc or explicitly opt into software encoding."
  }
  validation {
    condition     = var.streaming.host_address == null || can(cidrnetmask("${var.streaming.host_address}/32"))
    error_message = "streaming.host_address must be the host's IPv4 address on the libvirt network."
  }
}
