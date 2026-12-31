# Ubuntu development VM

This project creates Ubuntu GNOME development workstations on local libvirt. OpenTofu manages each VM in its own workspace, disk, NAT network, firewall, SSH runtime directory, and SPICE launcher.

## Host requirements

Use an x86-64 Linux host with local `qemu:///system`, KVM, libvirt, OpenTofu 1.9 or newer (below 2.0), and these packages:

```sh
sudo apt install qemu-system-x86 libvirt-daemon-system libvirt-clients qemu-utils \
  ovmf virt-viewer git rsync python3 openssh-client pcscd opensc \
  yubikey-manager cloud-image-utils podman
sudo usermod -aG libvirt,kvm "$USER"
```

`uvm up`, `uvm preflight`, and `uvm reprovision` also check these packages and install any missing ones on Ubuntu or Debian. They use `sudo` for APT and may prompt for your password. OpenTofu must already be installed separately.

Log out and back in after changing groups. Ensure the libvirt default NAT network is active and inspect the available pools:

```sh
virsh -c qemu:///system net-list --all
virsh -c qemu:///system pool-list --all
test -r /dev/kvm && test -w /dev/kvm
```

By default the VM disk uses a dedicated directory pool below `/var/lib/libvirt/images`. The OpenTofu user owns the directory, and the QEMU runtime group has access. Set `storage_owner_uid` and `disk_permissions.gid` to the host's numeric IDs when they differ from the example. The UEFI inputs default to Ubuntu's OVMF paths.

For an existing LVM volume group, set these values in the VM's tfvars file.

```hcl
vm_storage_pool_type    = "lvm"
vm_storage_volume_group = "vg_vms"
```

The logical pool creates a raw logical volume of `disk_gib` capacity. Ensure the VG has sufficient free extents and is not already managed by another libvirt pool. The system leaves VG and physical device creation to the administrator. The cloud-init ISO remains in a separate directory pool named `<pool name>-seed`, using `vm_storage_pool_path` or its usual default. Set the same UID and GID inputs for the volume and seed directory, and ensure libvirt can access the block device under the host's security policy.

The build converts the unresized base qcow2 image to a raw staging file (~3.5 GiB) before uploading it to the full-capacity logical volume; Ubuntu `cloud-init` expands the root partition and filesystem to `disk_gib` on first boot. Allow space for that staging file in `.build/<VM name>` and for the full logical volume in the VG. Changing an existing VM's pool type can replace its storage and destroy guest data. Back up the VM and review the OpenTofu plan before switching.

## Create the Ubuntu VM

```sh
cp -n infrastructure/uvm.tfvars.example infrastructure/uvm.tfvars
# Edit repository, dotfiles, SSH key, and feature settings.
./uvm init
./uvm preflight
./uvm plan
./uvm up
./uvm password
```

The default profile is `uvm`. It uses workspace `uvm`, domain `uvm`, its own disk and network (`192.168.125.0/24` by default), and its own SSH/runtime files. A separate firewall-test subnet is also created. The name selector and per-profile variable files support additional Ubuntu VMs, for example `./uvm -n workvm up`.

`up` creates/reuses an Ed25519 host SSH key, validates host settings, prepares requested host NFS and proxy services, builds a new Ubuntu cloud-image disk, creates the VM, waits for SSH, copies the repository and dotfiles, applies Ubuntu settings, and checks the managed network filter. The Ubuntu 26.04 LTS base image is downloaded from Canonical's released cloud-image channel and checked against its published SHA256 list. First provisioning updates all installed packages inside the VM before installing the configured software.

## Guest settings

Settings are in the selected `infrastructure/<profile>.tfvars` file. The example covers:

- Guest username, UID/GID, timezone, locale, keyboard, login shell, SSH keys, and dotfiles links.
- GNOME desktop, default editor, terminal, browser, and coding-agent selection.
- Optional Python, Node.js, LLVM, Rust, JDK, Garmin JDK, and Tiny C toolchains.
- Additional Ubuntu APT packages using `additional_packages`.
- Remote NFS mounts and host-exported directories.
- Proxy use, certificate trust, guest network policy, and host UFW integration.
- Optional PCI GPU passthrough, NVIDIA driver, and Sunshine streaming.

APT package installation and guest configuration are idempotent. `./uvm update-config` reapplies the current settings to an existing Ubuntu guest; `./uvm rebuild` is an alias for that operation. `rollback` is not available. Back up the guest disk before making changes that need snapshot rollback.

Guest provisioning sets `kernel.perf_event_paranoid = -1` and `kernel.kptr_restrict = 0` persistently, allowing unprivileged users to use perf, including kernel profiling and reading kernel symbol addresses. This grants profiling access to all guest users. Install the appropriate Ubuntu `linux-tools` package separately if perf is not already available.

The selected dotfiles directory and repository must be Git working trees. If `~/.dotfiles` does not exist, `up` creates it as an empty Git repository. Files are staged with their `.git` directory, ignored files, and uncommitted changes. Review those directories first; secrets and caches are copied too.

## Networking and host services

Each profile reserves the second usable IPv4 address in its NAT subnet for its primary MAC. The one-address DHCP pool serves the same IP even if dnsmasq cannot read the reservation file. The filter binds that address explicitly, so anti-spoofing works without packet-based IP learning. The subnet is derived automatically unless you set `vm_network_cidr`.

For an existing VM, review `./uvm -n NAME plan` first. If it replaces the NAT network, shut down that profile before running `up` so the NIC attaches to the new bridge. The guest address may change.

OpenTofu applies a libvirt network filter to each Ubuntu VM. It blocks guest egress to private, special-use, and host addresses except for the configured allow rules and managed gateway services. DNS to the VM's gateway is allowed. A host systemd timer refreshes live host addresses and IPv6 prefixes while the VM runs. The guest also enables UFW with inbound traffic denied by default, allowing SSH from the VM gateway and configured streaming access from that host.

`host_access`, `internal_network_deny`, and `internal_network_allow` control guest-initiated access. `mitmproxy_enabled` configures the shared host proxy and guest proxy environment. The proxy CA and explicitly copied host certificates are installed into Ubuntu's trust store. `host_firewall = "ufw"` adds narrow host UFW rules for DNS, mitmproxy, and configured NFS services.

To expose guest SSH on the host, set `ssh_expose_port = 2222` in the profile's
tfvars file and run `./uvm up`. Connect with
`ssh -p 2222 <guest-user>@<host-ip>` using a key authorized in the guest.
The host listener accepts IPv4 connections on all interfaces and forwards them
to guest TCP port 22. With `host_firewall = "ufw"`, the listener also gets an
inbound UFW allow rule. The default `host_firewall = "disabled"` skips UFW
and works without it installed. Configure any other host firewall separately.
The rule permits any IPv4 source, so restrict access with your network firewall
if needed. The listener runs as a systemd user service and requires the user's
systemd session. Set the port to `null` and run `./uvm up` to remove the
listener and its rule. `./uvm destroy` also removes them. Local `./uvm ssh`
continues to work with the exposure disabled.
Choose an unused port above 1023 unless the host permits unprivileged binding
to lower ports.

NFS host exports are prepared interactively before OpenTofu applies guest mounts. Use `./uvm nfs setup` and `./uvm nfs cleanup` for host export management. `./uvm destroy` retains host exports.

Set `mitmproxy_port` and `mitmproxy_web_port` in your tfvars to change the shared proxy and mitmweb listeners (defaults 8080 and 8081). The ports must differ. Run `./uvm up` to apply the listener, firewall, and guest proxy settings. Profiles sharing the service should use the same ports.

The mitmweb interface is available on host loopback at [http://127.0.0.1:8081](http://127.0.0.1:8081) by default. Use `./uvm mitm open` to open it and log in on the active port, or `./uvm mitm password` to print its password. The Podman service is shared among profiles.

Set the shared proxy limits in your tfvars. Flow and memory limits require positive integers. The swap limit accepts whole MiB, with zero disabling swap. The defaults are shown below. Run `./uvm up` with the proxy enabled to apply changes. The last profile to configure the service sets the limits for all profiles.

```hcl
mitmproxy_flow_limit       = 1000
mitmproxy_memory_limit_mib = 2048
mitmproxy_swap_limit_mib   = 0
```

By default, the shared mitmweb addon checks history every second and keeps the newest 1,000 completed flows by arrival order. It discards older entries even when marked or hidden. Active and intercepted flows are exempt. Large flows can still exhaust the memory limit.

On cgroup v2 hosts, the shared proxy service defaults to a 2 GiB memory limit and no swap. If it runs out of memory, systemd restarts it, interrupting active connections and clearing mitmweb’s in-memory flow history. Save any flows you need before running `./uvm up`, which also restarts the proxy when enabled.

## Desktop, GPU, and YubiKey

GNOME uses the selected login shell and default applications, DuckDuckGo search, night light, dark appearance, custom keyboard options, and application favorites. All coding agents are enabled for installation by default. Configure `default_coding_agents` to choose and order panel pins; it defaults to ChatGPT and Antigravity. An agent is pinned only when it is also enabled in `apps.coding_agents`. Firefox and Chromium receive managed search/proxy settings when enabled. Optional desktop packages include Kitty, Ghostty, Zed, VS Code, and the selected coding agents. Antigravity is installed from Google's Linux x64 `.deb`, which configures its APT repository for updates through the normal system upgrade process.

Set `gpu.enabled = true` and provide every isolated PCI function in `gpu.pci_functions` to enable passthrough. When configured, Ubuntu installs an NVIDIA driver and GPU diagnostic tools. Sunshine is installed when streaming is enabled; configure its host address, encoder, and autologin options in `streaming`. See [GPU setup](docs/gpu.md).

The host PC/SC forwarding and live USB attach workflows are available through `./uvm forward`, `./uvm usb-attach`, and `./uvm usb-detach`. Guest clients are `ubuntu-vm-gpg`, `ubuntu-vm-piv`, `ubuntu-vm-piv-ssh`, and `ubuntu-vm-firefox`. See [YubiKey setup](docs/yubikey.md).

## Commands

- `./uvm plan`, `up`, `destroy`, `preflight`, and `firewall-test`
- `./uvm ssh`, `ip`, `start`, `stop`, `reboot`, `password`, and `spice`
- `./uvm update-config` or `rebuild` to apply current guest settings
- `./uvm copy-cas` to import selected host CA certificates
- `./uvm reprovision` to retry the OpenTofu guest bootstrap
- `./uvm image remove` to remove the selected profile's generated image files
- `./uvm nfs setup|cleanup` to manage host exports
- `./uvm mitm open|password|cleanup` to manage the shared proxy UI
- `./uvm default [PROFILE]` to show or set the default VM profile (stored in `.runtime/.default-profile`)
- `./uvm forward`, `usb-attach`, `usb-detach`, `token-check`, and `import-public-keys` for YubiKey operations

Use `-n PROFILE` or `--name PROFILE` to select another Ubuntu profile. Without `-n`, `uvm` uses the profile saved by `./uvm default`, or `uvm` if none is set. `-var-file=PATH` and `UBUNTUVM_VAR_FILE` select settings explicitly. The wrapper selects a matching OpenTofu workspace before normal operations. Avoid direct `tofu apply` when host setup, guest configuration, or firewall checks are required.

## Repository and validation

- `infrastructure/` defines VM resources and public guest settings.
- `scripts/ubuntu_vm.py` contains host provisioning callbacks and service helpers.
- `scripts/ubuntu_guest.py` applies settings inside Ubuntu.
- `uvm` is the user-facing command.
- `tests/` contains firewall, profile, and host-helper tests.

`./scripts/check.sh` performs Python syntax checks and OpenTofu formatting/validation. Real image boot, GNOME login, NFS, GPU/NVENC, proxy interception, and physical token workflows require a host with KVM/libvirt and the relevant hardware or services.

### Guest password

Before creating a VM, the image builder creates or reuses `.secrets/<vm-name>-guest-password` with mode `0600`. The directory is Git-ignored and excluded from guest checkout copies. Cloud-init sets the guest account password from a SHA-512 hash before provisioning. SSH continues to require keys. Edit the file before creating a new VM to choose a password. Existing guests keep their current password; use `./uvm password` to change it interactively.

### Reuse existing libvirt pools

Set `use_existing_storage_pool = true` and `vm_storage_pool_name` to the active pool name in the profile's tfvars. For LVM, also set `vm_storage_volume_group` to the matching VG and `existing_seed_pool_name` to an active directory pool for the cloud-init ISO. For directory storage, the same pool holds both volumes. The setup creates and manages VM volumes inside the selected pools, and leaves pool definitions and activation to the administrator.

If the pool is already tracked in this workspace, first inspect `tofu -chdir=infrastructure state list` in the correct workspace. Remove only the pool's state binding with `tofu -chdir=infrastructure state rm 'libvirt_pool.vm'` (or `'libvirt_pool.vm[0]'` if that is the listed address). For a tracked seed pool, similarly remove `'libvirt_pool.seed[0]'` if it is being reused. This leaves the actual pools intact. Review the plan before applying and confirm no pool or disk destruction is planned. Existing volumes with conflicting names still need separate adoption into state.
