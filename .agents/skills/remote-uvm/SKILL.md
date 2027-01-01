---
name: remote-uvm
description: >-
  Use this skill when the user asks to run `uvm ssh`, `uvm up`, `uvm update-config`,
  `uvm update-dotfiles`, or debug/provision an Ubuntu VM (such as `uvmi`) hosted on a
  remote machine over SSH (such as `gigib@ipa`).
---

# Remote `uvm` Operations

Run, sync, and troubleshoot `nixvm` Ubuntu VMs hosted on remote libvirt hosts over SSH.

## 1. Identify the remote host user and checkout

The SSH user that owns the `nixvm` repo, `known_hosts`, and SSH key may differ from your local username (for example, `uvmi` on `ipa` lives under `gigib@ipa:~/dev/nixvm`, not `gigid@ipa`).

```bash
ssh -o ConnectTimeout=5 -o BatchMode=yes <user>@<host> \
  "ls -la ~/dev/nixvm infrastructure/*.tfvars && virsh -c qemu:///system list --all"
```

If you don't know which user owns a running VM:

```bash
ssh -o ConnectTimeout=5 -o BatchMode=yes <host> \
  "ps aux | grep -iE 'ssh_forward.py|qemu.*<vm>' | grep -v grep"
```

The VM name defaults to `uvm`; pass `-n <vm>` when targeting another VM (e.g., `-n uvmi` uses `infrastructure/uvmi.tfvars`).

## 2. Run `uvm` commands remotely

Use `BatchMode=yes` and `ConnectTimeout=5` for non-interactive commands. For
host-side commands that require `sudo` (e.g., `./uvm nfs setup`, host
`systemctl`), forward the SSH agent with `-A` (and avoid `sudo -n`) so
`pam_ssh_agent_auth.so` can authenticate via your local `SSH_AUTH_SOCK`/YubiKey
against `/etc/security/sudo_authorized_keys/<user>`.

- **Open/run a command inside the guest:**
  ```bash
  ssh -o ConnectTimeout=5 -o BatchMode=yes <user>@<host> \
    "cd ~/dev/nixvm && ./uvm -n <vm> ssh -- '<guest command>'"
  ```
- **Direct guest SSH fallback (when you have the host user's key):**
  ```bash
  ssh -o ConnectTimeout=5 -o BatchMode=yes <user>@<host> \
    "ssh -o StrictHostKeyChecking=accept-new \
      -o UserKnownHostsFile=~/dev/nixvm/.runtime/<vm>/known_hosts \
      -o ConnectTimeout=5 -o BatchMode=yes \
      -i ~/.ssh/ubuntu-vm/<vm>_ed25519 -o IdentitiesOnly=yes \
      <guest_user>@<guest_ip> '<guest command>'"
  ```
- **Provision / bring up the VM:**
  ```bash
  ssh -o ConnectTimeout=5 -o BatchMode=yes <user>@<host> \
    "cd ~/dev/nixvm && ./uvm -n <vm> up"
  ```
- **Re-apply guest configuration:**
  ```bash
  ssh -o ConnectTimeout=5 -o BatchMode=yes <user>@<host> \
    "cd ~/dev/nixvm && ./uvm -n <vm> update-config"
  ```
- **Sync host dotfiles into the guest:**
  ```bash
  ssh -o ConnectTimeout=5 -o BatchMode=yes <user>@<host> \
    "cd ~/dev/nixvm && ./uvm -n <vm> update-dotfiles"
  ```
- **Reboot the guest:**
  ```bash
  ssh -o ConnectTimeout=5 -o BatchMode=yes <user>@<host> \
    "cd ~/dev/nixvm && ./uvm -n <vm> reboot"
  ```
  Note: `./uvm -n <vm> reboot` triggers a reboot and returns right away; wait for SSH and `systemctl is-active graphical.target && systemctl is-active display-manager.service` separately if verifying boot health.

## 3. Sync local script fixes to the remote host

Before copying local edits under `scripts/` to the remote checkout, diff against the remote file to avoid overwriting remote-only changes:

```bash
ssh -o ConnectTimeout=5 -o BatchMode=yes <user>@<host> \
  "cat ~/dev/nixvm/scripts/ubuntu_guest.py" | diff -u - scripts/ubuntu_guest.py
```

Copy updated scripts and verify syntax on the remote host:

```bash
scp scripts/ubuntu_guest.py scripts/ubuntu_vm.py <user>@<host>:~/dev/nixvm/scripts/
ssh -o ConnectTimeout=5 -o BatchMode=yes <user>@<host> \
  "cd ~/dev/nixvm && python3 -m py_compile scripts/ubuntu_guest.py scripts/ubuntu_vm.py"
```

## 4. Common troubleshooting checks

- **Disk space & npm failures:**
  ```bash
  df -h / /home /tmp
  tail -n 60 ~/.npm/_logs/*debug*.log | tail -n 60
  ```
  Transient download errors can abort `npm install` or binary downloads (`install_downloaded_binary`). Re-run `update-config` once verified.
- **Post-reboot graphical check (`exit 255`):**
  Verify inside the guest that both targets are active:
  ```bash
  systemctl is-active graphical.target && systemctl is-active display-manager.service
  ```
- **Broken dotfile symlinks or root-owned files:**
  - Check `dotfiles_path` in `infrastructure/<vm>.tfvars` on the remote host and verify it points to the actual repo root (not a parent wrapper directory containing a nested `dotfiles/` checkout).
  - List broken symlinks in the guest:
    ```bash
    find ~ -maxdepth 3 -xtype l 2>/dev/null
    ```
  - Check ownership of symlinks and created parent directories (e.g., `~/.zshrc`, `~/.p10k.zsh`, `~/.claude`).
