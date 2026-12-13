#!/usr/bin/env python3
"""Idempotently configure the Ubuntu guest from the public profile settings."""
from __future__ import annotations

import base64
import configparser
import hashlib
import json
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys
import io
import tarfile
import tempfile
import urllib.request
import zipfile


AGENT_LAUNCHERS = {
    "omp": ("ubuntu-vm-agent-omp.desktop", "Oh My Pi", "omp", True),
    "codex": ("ubuntu-vm-agent-codex.desktop", "Codex CLI", "codex", True),
    "chatgpt": ("ubuntu-vm-chatgpt.desktop", "ChatGPT", "firefox --new-window https://chatgpt.com", False),
    "claudeCode": ("ubuntu-vm-agent-claude-code.desktop", "Claude Code", "claude", True),
    "opencode": ("ubuntu-vm-agent-opencode.desktop", "OpenCode", "opencode", True),
    "antigravity": ("antigravity.desktop", "Antigravity", "antigravity %F", False),
}
PANEL_AGENT_ORDER = ("chatgpt", "antigravity", "claudeCode")
GNOME_EXTENSION_RELEASES = {
    "dash-to-panel@jderose9.github.com": (74, 75054),
    "system-monitor-panel@naimur": (9, 78624),
}


def enabled_agent_keys(settings):
    agents = settings.get("apps", {}).get("coding_agents", {})
    return [key for key in AGENT_LAUNCHERS if agents.get(key)]


def run(args, *, check=True, **kwargs):
    return subprocess.run([str(x) for x in args], check=check, **kwargs)


def write(path, content, mode=0o644):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(mode)


def apt_install(packages):
    packages = sorted(set(packages))
    if packages:
        env = os.environ.copy()
        env["DEBIAN_FRONTEND"] = "noninteractive"
        # The bootstrap ends with a controlled reboot. Keep apt from
        # restarting network services halfway through its remote session.
        env["NEEDRESTART_MODE"] = "l"
        try:
            run(["apt-get", "install", "-y", "--no-install-recommends", *packages], env=env)
        finally:
            # Keep installed software, but discard downloaded .deb files even
            # when a package transaction fails.
            run(["apt-get", "clean"])


def apt_full_upgrade():
    """Update installed software inside the guest and clear downloaded packages."""
    env = os.environ.copy()
    env["DEBIAN_FRONTEND"] = "noninteractive"
    env["NEEDRESTART_MODE"] = "l"
    try:
        run(["apt-get", "full-upgrade", "-y"], env=env)
    finally:
        run(["apt-get", "clean"])


def configure_flatpak_remote(settings):
    remote_url = "https://dl.flathub.org/repo/flathub.flatpakrepo"
    run(["flatpak", "remote-add", "--if-not-exists", "--system", "flathub", remote_url])
    repo_config = Path("/var/lib/flatpak/repo/config")
    parser = configparser.RawConfigParser(interpolation=None)
    parser.optionxform = str
    with repo_config.open() as source:
        parser.read_file(source)
    section = 'remote "flathub"'
    proxy = settings.get("mitmproxy", {})
    if proxy.get("enabled"):
        parser.set(section, "proxy", proxy["proxyUrl"])
    elif parser.has_option(section, "proxy"):
        parser.remove_option(section, "proxy")
    contents = io.StringIO()
    parser.write(contents)
    with tempfile.NamedTemporaryFile("w", dir=repo_config.parent, delete=False) as target:
        target.write(contents.getvalue())
        temporary = Path(target.name)
    temporary.chmod(repo_config.stat().st_mode & 0o777)
    temporary.replace(repo_config)


def configure(settings):
    username = settings["username"]
    home = Path(f"/home/{username}")
    apps = settings.get("apps", {})
    editors = apps.get("editors", {})
    terminals = apps.get("terminals", {})
    browsers = apps.get("browsers", {})
    agents = apps.get("coding_agents", {})
    toolchains = settings.get("toolchains", {})
    nfs = settings.get("nfsMounts", []) + [
        {"server": settings["hostAddress"], "export": item["host_path"],
         "mountpoint": item["guest_path"], "options": item.get("options", ["rw", "hard", "timeo=50", "retrans=2"])}
        for item in settings.get("hostNfsExports", [])
    ]
    proxy = settings.get("mitmproxy", {})
    proxy_enabled = bool(proxy.get("enabled"))
    proxy_url = proxy.get("proxyUrl", "")
    if proxy_enabled:
        write("/etc/apt/apt.conf.d/90ubuntu-vm-proxy", f'Acquire::http::Proxy "{proxy_url}";\nAcquire::https::Proxy "{proxy_url}";\n')
        os.environ.update({name: proxy_url for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY")})
        os.environ.update({"no_proxy": "localhost,127.0.0.1,::1", "NO_PROXY": "localhost,127.0.0.1,::1"})
    else:
        Path("/etc/apt/apt.conf.d/90ubuntu-vm-proxy").unlink(missing_ok=True)
    custom_ca = Path("/tmp/ubuntu-vm-cas")
    target_ca = Path("/usr/local/share/ca-certificates/ubuntu-vm")
    shutil.rmtree(target_ca, ignore_errors=True)
    target_ca.mkdir(parents=True, exist_ok=True)
    if custom_ca.exists():
        for cert in custom_ca.glob("host-ca-*.pem"):
            (target_ca / (cert.stem + ".crt")).write_bytes(cert.read_bytes())
    proxy_ca = Path("/tmp/ubuntu-vm-mitmproxy-ca.crt")
    if proxy_enabled and proxy_ca.is_file():
        (target_ca / "mitmproxy-ca.crt").write_bytes(proxy_ca.read_bytes())
    run(["update-ca-certificates"])
    os.environ.update({"SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt", "REQUESTS_CA_BUNDLE": "/etc/ssl/certs/ca-certificates.crt", "CURL_CA_BUNDLE": "/etc/ssl/certs/ca-certificates.crt", "GIT_SSL_CAINFO": "/etc/ssl/certs/ca-certificates.crt"})
    needs_node = bool(toolchains.get("node") or agents.get("codex") or agents.get("claudeCode") or agents.get("opencode"))
    firefox_enabled = browsers.get("firefox", True) or settings.get("defaultBrowser") == "firefox"
    if firefox_enabled:
        install_mozilla_firefox_repository()
    # Cloud images start without populated apt indexes. Refresh them before
    # resolving release-specific package names such as Rust Analyzer.
    run(["apt-get", "update"])
    package_list = [
        "ubuntu-desktop-minimal", "gnome-tweaks", "gnome-shell-extension-appindicator",
        "gnome-shell-extension-ubuntu-tiling-assistant", "gnome-shell-extension-ubuntu-dock", "spice-vdagent", "pipewire-audio",
        "git", "rsync", "vim", "neovim", "curl", "patchelf", "htop", "atop",
        "btop", "sysstat", "iotop", "iptraf-ng", "net-tools", "podman", "docker.io",
        "docker-compose-v2", "zsh", "opensc", "pcscd", "pcsc-tools", "yubikey-manager",
        "gnupg", "libfido2-1", "nfs-common", "ca-certificates", "qemu-guest-agent", "dconf-cli", "jq", "ripgrep",
        "fd-find", "make", "direnv", "fonts-ubuntu", "fonts-dejavu-core", "ufw", "snapd", "flatpak",
        "build-essential", "procps", "file",
    ]
    if settings.get("default_shell", "zsh") == "zsh":
        package_list += ["zsh"]
    package_list.extend(settings.get("additionalPackages", []))
    package_list.extend(["kitty"] if terminals.get("kitty") or settings.get("defaultTerminal") == "kitty" else [])
    if firefox_enabled:
        package_list.append("firefox")
    apt_full_upgrade()
    apt_install(package_list)
    if proxy_enabled:
        proxy_url = proxy["proxyUrl"]
        run(["snap", "set", "system", f"proxy.http={proxy_url}", f"proxy.https={proxy_url}"])
    else:
        run(["snap", "unset", "system", "proxy.http", "proxy.https"], check=False)
    run(["snap", "install", "kubectl", "--classic"])
    if browsers.get("chromium") or settings.get("defaultBrowser") == "chromium":
        run(["snap", "install", "chromium"])
    if settings.get("defaultTerminal") == "ghostty" or terminals.get("ghostty"):
        run(["snap", "install", "ghostty", "--classic"])
    if editors.get("vscode") or settings.get("defaultEditor") == "vscode":
        install_vscode()

    run(["timedatectl", "set-timezone", settings.get("timezone", "UTC")])
    locale = settings.get("locale", "en_US.UTF-8")
    run(["locale-gen", locale])
    run(["update-locale", f"LANG={locale}"])
    # This Ubuntu cloud image has no virtual console keymap implementation;
    # the configured layout is applied to the desktop session through dconf.
    run(["groupmod", "--gid", str(settings["gid"]), username], check=False)
    run(["usermod", "-g", str(settings["gid"]), "-s",
         "/usr/bin/zsh" if settings.get("defaultShell", "zsh") == "zsh" else "/bin/bash", username])
    groups = ["sudo", "adm", "video", "render", "docker"]
    if settings.get("streaming", {}).get("enabled"):
        run(["groupadd", "--force", "uinput"])
        groups.append("uinput")
    run(["usermod", "-aG", ",".join(groups), username])
    dev_dir = home / "dev"
    if not dev_dir.is_mount():
        run(["install", "-d", "-o", username, "-g", str(settings["gid"]), "-m", "0755", dev_dir])
    run(["install", "-d", "-o", username, "-g", str(settings["gid"]), "-m", "0700", home / ".gnupg"])
    run(["install", "-d", "-o", username, "-g", str(settings["gid"]), "-m", "0755", home / ".local/bin"])
    run(["install", "-d", "-o", username, "-g", str(settings["gid"]), "-m", "0755", home / ".config/environment.d"])
    run(["chown", "-R", f"{username}:{settings['gid']}", home / ".local", home / ".config"])
    Path("/usr/local/bin/fd").unlink(missing_ok=True)
    Path("/usr/local/bin/fd").symlink_to("/usr/bin/fdfind")

    if settings.get("defaultShell", "zsh") == "zsh":
        omz = home / ".oh-my-zsh"
        if not omz.is_dir():
            run(["git", "clone", "--depth", "1", "https://github.com/ohmyzsh/ohmyzsh.git", omz])
        p10k = home / ".oh-my-zsh/custom/themes/powerlevel10k"
        if not p10k.is_dir():
            run(["git", "clone", "--depth", "1", "https://github.com/romkatv/powerlevel10k.git", p10k])
        write(home / ".zshrc", f'''export ZSH="$HOME/.oh-my-zsh"
ZSH_THEME="powerlevel10k/powerlevel10k"
plugins=(git kubectl)
source "$ZSH/oh-my-zsh.sh"
eval "$(direnv hook zsh)"
[[ ! -r {shlex.quote(settings['dotfilesPath'] + '/.zshrc')} ]] || source {shlex.quote(settings['dotfilesPath'] + '/.zshrc')}
''', 0o644)
        run(["chown", "-R", f"{username}:{settings['gid']}", omz])

    environment = {
        "EDITOR": ("zed --wait" if settings.get("defaultEditor") == "zed" else
                   "code --wait" if settings.get("defaultEditor") == "vscode" else "nvim"),
        "TERMINAL": settings.get("defaultTerminal", "kitty"),
        "BROWSER": "chromium" if settings.get("defaultBrowser") == "chromium" else "firefox",
        "UBUNTUVM_REPOSITORY": settings["repoPath"],
        "PKCS11_MODULE": "/usr/lib/x86_64-linux-gnu/opensc-pkcs11.so",
        "PCSCLITE_CSOCK_NAME": f"/run/user/{settings['uid']}/ubuntu-vm/pcsc.sock",
        "SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt",
        "REQUESTS_CA_BUNDLE": "/etc/ssl/certs/ca-certificates.crt",
        "CURL_CA_BUNDLE": "/etc/ssl/certs/ca-certificates.crt",
        "NODE_EXTRA_CA_CERTS": "/etc/ssl/certs/ca-certificates.crt",
        "GIT_SSL_CAINFO": "/etc/ssl/certs/ca-certificates.crt",
        "GRPC_DEFAULT_SSL_ROOTS_FILE_PATH": "/etc/ssl/certs/ca-certificates.crt",
    }
    if proxy_enabled:
        url = proxy["proxyUrl"]
        environment.update({k: url for k in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")})
        environment.update({"no_proxy": "localhost,127.0.0.1,::1", "NO_PROXY": "localhost,127.0.0.1,::1"})
    lines = "".join(f"{key}={shlex.quote(str(value))}\n" for key, value in environment.items())
    profile_lines = "".join(f"export {key}={shlex.quote(str(value))}\n" for key, value in environment.items())
    write("/etc/profile.d/ubuntu-vm.sh", profile_lines)
    write(home / ".config/environment.d/ubuntu-vm.conf", lines)
    install_homebrew_toolchains(username, home, toolchains, needs_node)

    # Chromium and Firefox managed policies preserve the search/proxy defaults.
    write("/etc/chromium/policies/managed/ubuntu-vm.json", json.dumps({
        "DefaultSearchProviderEnabled": True,
        "DefaultSearchProviderName": "DuckDuckGo",
        "DefaultSearchProviderKeyword": "duckduckgo.com",
        "DefaultSearchProviderSearchURL": "https://duckduckgo.com/?q={searchTerms}",
        **({"Proxy": {"Mode": "fixed_servers", "Server": proxy["proxyUrl"], "BypassList": "localhost,127.0.0.1,::1"}} if proxy_enabled else {}),
    }, indent=2))
    firefox_extensions = {
        "chrome-gnome-shell@gnome.org": "gnome-shell-integration",
        "addon@darkreader.org": "darkreader",
        "uBlock0@raymondhill.net": "ublock-origin",
        "simple-translate@sienori": "simple-translate",
        "{252ee273-8c8d-4609-b54d-62ae345be0a1}": "indicatetls",
        "gdpr@cavi.au.dk": "consent-o-matic",
    }
    write("/etc/firefox/policies/policies.json", json.dumps({"policies": {
        "Certificates": {"ImportEnterpriseRoots": True},
        "SecurityDevices": {"Add": {"OpenSC PIV": "/usr/lib/x86_64-linux-gnu/opensc-pkcs11.so"}},
        "SearchEngines": {"Default": "DuckDuckGo"},
        "ExtensionSettings": {extension_id: {"installation_mode": "force_installed", "install_url": f"https://addons.mozilla.org/firefox/downloads/latest/{slug}/latest.xpi"} for extension_id, slug in firefox_extensions.items()},
        **({"Proxy": {"Mode": "manual", "Locked": True, "HTTPProxy": proxy["proxyUrl"].removeprefix("http://"),
                       "SSLProxy": proxy["proxyUrl"].removeprefix("http://"), "UseHTTPProxyForAllProtocols": True,
                       "Passthrough": "localhost,127.0.0.1,::1"}} if proxy_enabled else {}),
    }}, indent=2))

    fstab = Path("/etc/fstab")
    text = fstab.read_text()
    text = "\n".join(line for line in text.splitlines() if "# managed by ubuntu-vm" not in line)
    for mount in nfs:
        options = ",".join(mount.get("options", []))
        entry = f"{mount['server']}:{mount['export']} {mount['mountpoint']} nfs4 {options},_netdev,nofail,x-systemd.automount,x-systemd.idle-timeout=600,x-systemd.mount-timeout=15s 0 0 # managed by ubuntu-vm"
        Path(mount["mountpoint"]).mkdir(parents=True, exist_ok=True)
        text += "\n" + entry
    fstab.write_text(text.rstrip() + "\n")
    run(["systemctl", "daemon-reload"])

    if settings.get("streaming", {}).get("enabled"):
        write("/etc/modules-load.d/ubuntu-vm-uinput.conf", "uinput\n")
    run(["systemctl", "enable", "--now", "pcscd.socket", "docker.service"])
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", "--now", "gdm.service"])
    if settings.get("streaming", {}).get("autologin"):
        write("/etc/gdm3/custom.conf", f"[daemon]\nAutomaticLoginEnable=True\nAutomaticLogin={username}\n")
    for destination, source in settings.get("dotfilesLinks", {}).items():
        target = home / destination
        target.parent.mkdir(parents=True, exist_ok=True)
        link = Path(settings["dotfilesPath"]) / source
        if target.is_symlink() and target.resolve() == link.resolve():
            continue
        if target.exists() or target.is_symlink():
            if target.is_dir() and not target.is_symlink():
                continue
            target.unlink()
        target.symlink_to(link)
    install_yubikey_tools(username, home)
    install_selected_apps(settings, home)
    if settings.get("gpu", {}).get("enabled"):
        apt_install(["ubuntu-drivers-common", "vulkan-tools", "mesa-utils", "pciutils", "ffmpeg"])
        driver_series = "560" if settings.get("gpu", {}).get("driver_package") == "beta" else "550"
        driver = f"nvidia-driver-{driver_series}-open" if settings.get("gpu", {}).get("open_driver", True) else f"nvidia-driver-{driver_series}"
        apt_install([driver])
        install_gpu_check(settings.get("streaming", {}).get("encoder", "nvenc"))
    if settings.get("streaming", {}).get("enabled"):
        configure_flatpak_remote(settings)
        run(["flatpak", "install", "--system", "--noninteractive", "-y", "flathub", "dev.lizardbyte.app.Sunshine"])
        desktop = home / ".config/autostart/ubuntu-vm-sunshine.desktop"
        write(desktop, "[Desktop Entry]\nType=Application\nName=Sunshine\nExec=flatpak run dev.lizardbyte.app.Sunshine\nX-GNOME-Autostart-enabled=true\n")
        run(["chown", f"{username}:{username}", desktop])
    run(["ufw", "--force", "reset"])
    run(["ufw", "default", "deny", "incoming"])
    run(["ufw", "default", "allow", "outgoing"])
    host_ip = settings.get("hostAddress", "")
    if host_ip:
        run(["ufw", "allow", "from", host_ip, "to", "any", "port", "22", "proto", "tcp"])
        if settings.get("streaming", {}).get("enabled"):
            run(["ufw", "allow", "from", host_ip, "to", "any"])
    run(["ufw", "--force", "enable"])
    configure_gnome_defaults(settings, username, home)
    run(["systemctl", "restart", "ssh.service"])
    print("Ubuntu guest configuration applied.")


def install_vscode():
    Path("/etc/apt/keyrings").mkdir(parents=True, exist_ok=True)
    run(["bash", "-o", "pipefail", "-lc",
         "curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | "
         "gpg --batch --yes --dearmor --output /etc/apt/keyrings/microsoft.gpg"])
    write("/etc/apt/sources.list.d/vscode.sources", "Types: deb\nURIs: https://packages.microsoft.com/repos/code\nSuites: stable\nComponents: main\nArchitectures: amd64,arm64\nSigned-By: /etc/apt/keyrings/microsoft.gpg\n")
    run(["apt-get", "update"])
    apt_install(["code"])


def install_yubikey_tools(username, home):
    tools = {
        "ubuntu-vm-token-mode": '''#!/bin/sh
set -eu
mode="${1:-shared}"
case "$mode" in shared|usb) ;; *) echo 'Use shared or usb' >&2; exit 2 ;; esac
mkdir -p "$HOME/.local/state/ubuntu-vm" "$XDG_RUNTIME_DIR/ubuntu-vm"
chmod 700 "$HOME/.local/state/ubuntu-vm" "$XDG_RUNTIME_DIR/ubuntu-vm"
if pgrep -u "$(id -u)" -x firefox >/dev/null 2>&1; then echo 'Close Firefox before changing token mode.' >&2; exit 1; fi
gpgconf --homedir "$HOME/.local/state/ubuntu-vm/gnupg-usb" --kill all 2>/dev/null || true
printf '%s\n' "$mode" > "$HOME/.local/state/ubuntu-vm/token-mode"
[ "$mode" != shared ] || rm -f "$XDG_RUNTIME_DIR/ubuntu-vm/pcsc.sock"
''',
        "ubuntu-vm-gpg": '''#!/bin/sh
mode=$(cat "$HOME/.local/state/ubuntu-vm/token-mode" 2>/dev/null || echo shared)
if [ "$mode" = usb ]; then
  export PCSCLITE_CSOCK_NAME=/run/pcscd/pcscd.comm
  home="$HOME/.local/state/ubuntu-vm/gnupg-usb"; mkdir -p "$home"; chmod 700 "$home"
  printf '%s\n' disable-ccid pcsc-shared > "$home/scdaemon.conf"
  gpg --no-autostart --export | gpg --homedir "$home" --import >/dev/null 2>&1
  gpg --homedir "$home" --card-status >/dev/null
  exec gpg --homedir "$home" "$@"
fi
exec gpg --no-autostart "$@"
''',
        "ubuntu-vm-piv": '''#!/bin/sh
mode=$(cat "$HOME/.local/state/ubuntu-vm/token-mode" 2>/dev/null || echo shared)
if [ "$mode" = usb ]; then export PCSCLITE_CSOCK_NAME=/run/pcscd/pcscd.comm; else export PCSCLITE_CSOCK_NAME="$XDG_RUNTIME_DIR/ubuntu-vm/pcsc.sock"; fi
exec pkcs11-tool --module /usr/lib/x86_64-linux-gnu/opensc-pkcs11.so "$@"
''',
        "ubuntu-vm-piv-ssh": '''#!/bin/sh
mode=$(cat "$HOME/.local/state/ubuntu-vm/token-mode" 2>/dev/null || echo shared)
if [ "$mode" = usb ]; then export PCSCLITE_CSOCK_NAME=/run/pcscd/pcscd.comm; else export PCSCLITE_CSOCK_NAME="$XDG_RUNTIME_DIR/ubuntu-vm/pcsc.sock"; fi
exec ssh -I /usr/lib/x86_64-linux-gnu/opensc-pkcs11.so "$@"
''',
        "ubuntu-vm-firefox": '''#!/bin/sh
mode=$(cat "$HOME/.local/state/ubuntu-vm/token-mode" 2>/dev/null || echo shared)
if [ "$mode" = usb ]; then export PCSCLITE_CSOCK_NAME=/run/pcscd/pcscd.comm; else export PCSCLITE_CSOCK_NAME="$XDG_RUNTIME_DIR/ubuntu-vm/pcsc.sock"; fi
exec firefox "$@"
''',
    }
    for name, content in tools.items():
        path = home / ".local/bin" / name
        write(path, content, 0o755)
        run(["chown", f"{username}:{username}", path])
    run(["runuser", "-u", username, "--", "git", "config", "--global", "gpg.program", "ubuntu-vm-gpg"])
    uid = os.stat(home).st_uid
    write("/etc/tmpfiles.d/ubuntu-vm-pcsc.conf", f"d /run/user/{uid}/ubuntu-vm 0700 {username} {username} -\n")


def install_mozilla_firefox_repository():
    """Use Mozilla's deb build so Firefox can access the host's PC/SC socket."""
    key_path = Path("/etc/apt/keyrings/packages.mozilla.org.asc")
    key_path.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen("https://packages.mozilla.org/apt/repo-signing-key.gpg", timeout=30) as response:
        key_path.write_bytes(response.read())
    result = subprocess.run(
        ["gpg", "--show-keys", "--with-colons", str(key_path)],
        text=True, capture_output=True, check=True,
    )
    fingerprints = [line.split(":")[9] for line in result.stdout.splitlines()
                    if line.startswith("fpr:") and len(line.split(":")) > 9]
    if "35BAA0B33E9EB396F59CA838C0BA5CE6DC6315A3" not in fingerprints:
        raise RuntimeError("Mozilla APT signing key fingerprint did not match the published key.")
    write("/etc/apt/sources.list.d/mozilla.sources",
          "Types: deb\nURIs: https://packages.mozilla.org/apt\nSuites: mozilla\nComponents: main\nArchitectures: amd64,arm64\nSigned-By: /etc/apt/keyrings/packages.mozilla.org.asc\n")
    write("/etc/apt/preferences.d/mozilla", "Package: *\nPin: origin packages.mozilla.org\nPin-Priority: 1000\n\nPackage: firefox*\nPin: release o=Ubuntu\nPin-Priority: -1\n")


def configure_gnome_defaults(settings, username, home):
    dash_to_panel_uuid = "dash-to-panel@jderose9.github.com"
    for extension_uuid in GNOME_EXTENSION_RELEASES:
        install_gnome_extension(username, home, extension_uuid)
    browser = "chromium-browser.desktop" if settings.get("defaultBrowser") == "chromium" else "firefox.desktop"
    terminal = "ghostty_ghostty.desktop" if settings.get("defaultTerminal") == "ghostty" else "kitty.desktop"
    editor = {"zed": "dev.zed.Zed.desktop", "vscode": "code.desktop"}.get(settings.get("defaultEditor"))
    favorites = [browser, terminal] + ([editor] if editor else []) + ["org.gnome.Nautilus.desktop"]
    configured_agents = settings.get("apps", {}).get("coding_agents", {})
    agent_favorites = [AGENT_LAUNCHERS[key][0] for key in PANEL_AGENT_ORDER if configured_agents.get(key)]
    favorites += agent_favorites
    keys = {
        "org/gnome/desktop/interface": {
            "color-scheme": "'prefer-dark'", "enable-animations": "true", "text-scaling-factor": "1.22",
            "gtk-enable-primary-paste": "false", "gtk-theme": "'Adwaita-dark'", "icon-theme": "'Adwaita'",
            "cursor-theme": "'DMZ-White'",
        },
        "org/gnome/desktop/input-sources": {
            "sources": f"[('xkb', '{settings.get('keyboard', 'us')}')]", "xkb-options": "['caps:swapescape']",
        },
        "org/gnome/desktop/session": {"idle-delay": "uint32 0"},
        "org/gnome/shell": {
            "favorite-apps": "[" + ", ".join(repr(x) for x in favorites) + "]",
            "enabled-extensions": "['ubuntu-appindicators@ubuntu.com', '" + dash_to_panel_uuid + "', 'system-monitor-panel@naimur', 'tiling-assistant@ubuntu.com']",
            "disabled-extensions": "['ubuntu-dock@ubuntu.com']",
        },
        "org/gnome/shell/extensions/dash-to-panel": {
            "animate-appicon-hover-animation-extent": "{'PLANK': 4, 'RIPPLE': 4, 'SIMPLE': 1}",
            "appicon-margin": "4",
            "dot-position": "'BOTTOM'",
            "group-apps": "true",
            "intellihide": "false",
            "intellihide-animation-time": "10",
            "intellihide-close-delay": "50",
            "intellihide-revealed-hover-limit-size": "true",
            "intellihide-use-pointer-limit-size": "true",
            "intellihide-use-pressure": "true",
            "hotkeys-overlay-combo": "'TEMPORARILY'",
            "panel-element-positions-monitors-sync": "true",
            "show-tooltip": "false",
            "show-window-previews": "false",
            "window-preview-title-position": "'TOP'",
            "panel-size": "32",
        },
        "org/gnome/desktop/peripherals/mouse": {"speed": "-0.5726495726495726"},
        "org/gnome/desktop/peripherals/touchpad": {
            "send-events": "'enabled'", "speed": "0.0", "two-finger-scrolling-enabled": "true",
        },
        "org/gnome/desktop/privacy": {"report-technical-problems": "false"},
        "org/gnome/desktop/screensaver": {"lock-enabled": "false"},
        "org/gnome/settings-daemon/plugins/color": {
            "night-light-enabled": "true", "night-light-schedule-automatic": "false",
            "night-light-schedule-from": "6.0", "night-light-temperature": "uint32 3022",
        },
        "org/gnome/settings-daemon/plugins/power": {
            "sleep-inactive-ac-type": "'nothing'", "sleep-inactive-battery-type": "'nothing'",
        },
        "org/gnome/mutter": {"edge-tiling": "false"},
    }
    profile = "user-db:user\nsystem-db:local\n"
    write("/etc/dconf/profile/user", profile)
    lines = []
    for section, values in keys.items():
        lines.append(f"[{section}]")
        lines.extend(f"{key}={value}" for key, value in values.items())
    write("/etc/dconf/db/local.d/00-ubuntu-vm", "\n".join(lines) + "\n")
    locks = [
        "/org/gnome/shell/favorite-apps",
        "/org/gnome/shell/enabled-extensions",
        "/org/gnome/shell/disabled-extensions",
        *[f"/org/gnome/shell/extensions/dash-to-panel/{key}" for key in keys["org/gnome/shell/extensions/dash-to-panel"]],
    ]
    write("/etc/dconf/db/local.d/locks/00-ubuntu-vm", "\n".join(locks) + "\n")
    run(["dconf", "update"])


def install_gnome_extension(username, home, uuid):
    """Install a GNOME Extensions release into the guest user's profile."""
    version_tag, archive_id = GNOME_EXTENSION_RELEASES[uuid]
    extension_dir = home / ".local/share/gnome-shell/extensions" / uuid
    metadata_path = extension_dir / "metadata.json"
    if metadata_path.is_file():
        metadata = json.loads(metadata_path.read_text())
        if metadata.get("uuid") == uuid and metadata.get("version") == version_tag:
            return

    # Pin each official GNOME Extensions review archive. The download-extension
    # endpoint expects an internal version ID, not the displayed release number.
    url = f"https://extensions.gnome.org/review/download/{archive_id}.shell-extension.zip"
    with urllib.request.urlopen(url, timeout=60) as response:
        archive_bytes = response.read()

    with tempfile.TemporaryDirectory(prefix="ubuntu-vm-gnome-extension-") as temp_dir:
        archive_path = Path(temp_dir) / "extension.zip"
        archive_path.write_bytes(archive_bytes)
        extracted = Path(temp_dir) / "extension"
        extracted.mkdir()
        with zipfile.ZipFile(archive_path) as archive:
            for entry in archive.infolist():
                member = Path(entry.filename)
                if member.is_absolute() or ".." in member.parts:
                    raise RuntimeError(f"Unsafe path in GNOME extension archive: {entry.filename}")
            archive.extractall(extracted)

        metadata_path = extracted / "metadata.json"
        if not metadata_path.is_file():
            raise RuntimeError(f"GNOME extension archive for {uuid} has no metadata.json")
        metadata = json.loads(metadata_path.read_text())
        if metadata.get("uuid") != uuid or metadata.get("version") != version_tag:
            raise RuntimeError(f"GNOME extension archive did not match {uuid} version {version_tag}")
        shell_version = subprocess.run(
            ["gnome-shell", "--version"], check=True, text=True, capture_output=True,
        ).stdout.strip().rsplit(" ", 1)[-1].split(".", 1)[0]
        if shell_version not in metadata.get("shell-version", []):
            raise RuntimeError(f"GNOME extension {uuid} version {version_tag} does not support GNOME {shell_version}")

        staging = extension_dir.with_name(extension_dir.name + ".new")
        shutil.rmtree(staging, ignore_errors=True)
        shutil.copytree(extracted, staging)
        schemas = staging / "schemas"
        if schemas.is_dir():
            run(["glib-compile-schemas", schemas])
        shutil.rmtree(extension_dir, ignore_errors=True)
        staging.rename(extension_dir)
        run(["chown", "-R", f"{username}:{username}", extension_dir])


def install_homebrew_toolchains(username, home, toolchains, needs_node):
    """Install current SDK/toolchain formulae in the guest user's Homebrew."""
    prefix = Path("/home/linuxbrew/.linuxbrew")
    brew = prefix / "bin/brew"
    group = subprocess.run(["id", "-gn", username], check=True, text=True, capture_output=True).stdout.strip()
    run(["install", "-d", "-o", username, "-g", group, "-m", "0755", "/home/linuxbrew", prefix])
    if not brew.exists():
        with urllib.request.urlopen("https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh", timeout=60) as response:
            installer = response.read()
        installer_path = Path("/tmp/ubuntu-vm-homebrew-install.sh")
        installer_path.write_bytes(installer)
        installer_path.chmod(0o755)
        brew_env = os.environ.copy()
        brew_env.update({"HOME": str(home), "USER": username, "LOGNAME": username,
                         "NONINTERACTIVE": "1", "HOMEBREW_PREFIX": str(prefix)})
        run(["runuser", "--preserve-environment", "-u", username, "--", "bash", str(installer_path)], env=brew_env)
        installer_path.unlink(missing_ok=True)

    formulas = ["tokei"]
    if toolchains.get("python"):
        formulas += ["python", "pipx"]
    if needs_node:
        formulas.append("node")
    if toolchains.get("llvm"):
        formulas += ["llvm", "lld", "lldb", "cmake", "ninja", "pkgconf"]
    if toolchains.get("rust"):
        formulas += ["rust", "rust-analyzer"]
    if toolchains.get("jdk") or toolchains.get("garmin"):
        formulas.append("openjdk")
    formulas = sorted(set(formulas))

    brew_env = os.environ.copy()
    brew_env.update({"HOME": str(home), "USER": username, "LOGNAME": username,
                     "HOMEBREW_PREFIX": str(prefix), "HOMEBREW_NO_AUTO_UPDATE": "1"})
    brew_env["PATH"] = f"{prefix}/bin:{prefix}/sbin:" + brew_env.get("PATH", "")
    run(["runuser", "--preserve-environment", "-u", username, "--", brew, "update"], env=brew_env)
    run(["runuser", "--preserve-environment", "-u", username, "--", brew, "install", "--formula", *formulas], env=brew_env)
    run(["runuser", "--preserve-environment", "-u", username, "--", brew, "upgrade", "--formula", *formulas], env=brew_env)

    # Prefer Homebrew toolchains consistently in login shells and provisioning.
    brew_paths = [prefix / "bin", prefix / "sbin"]
    if toolchains.get("llvm"):
        brew_paths += [prefix / "opt/llvm/bin", prefix / "opt/lld/bin", prefix / "opt/lldb/bin"]
    if toolchains.get("jdk") or toolchains.get("garmin"):
        brew_paths.append(prefix / "opt/openjdk/bin")
    brew_path = ":".join(map(str, brew_paths))
    os.environ["PATH"] = f"{brew_path}:" + os.environ.get("PATH", "")
    profile_path = Path("/etc/profile.d/ubuntu-vm.sh")
    existing = profile_path.read_text() if profile_path.exists() else ""
    write(profile_path, f'export PATH="{brew_path}:$PATH"\n' + existing)
    zshrc = home / ".zshrc"
    zsh_text = zshrc.read_text() if zshrc.exists() else ""
    shellenv = f'eval "$({brew} shellenv)"'
    if shellenv not in zsh_text:
        write(zshrc, shellenv + "\n" + zsh_text)
    zsh_text = zshrc.read_text()
    profile_source = "source /etc/profile.d/ubuntu-vm.sh"
    if profile_source not in zsh_text:
        zshrc.write_text(zsh_text + "\n" + profile_source + "\n")
    run(["chown", f"{username}:{group}", zshrc])
    if toolchains.get("jdk") or toolchains.get("garmin"):
        Path("/etc/profile.d/ubuntu-vm.sh").write_text(
            f'export JAVA_HOME="{prefix}/opt/openjdk"\n' +
            Path("/etc/profile.d/ubuntu-vm.sh").read_text())
    desktop_path = home / ".config/environment.d/ubuntu-vm.conf"
    desktop_env = desktop_path.read_text() if desktop_path.exists() else ""
    desktop_path.write_text(f"PATH={brew_path}:{home}/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin\n" + desktop_env)
    run(["chown", f"{username}:{group}", desktop_path])

    # Remove APT copies of the SDKs managed above, keeping Ubuntu's system
    # Python in place for OS tools.
    apt_remove = []
    if needs_node:
        apt_remove.append("nodejs")
    if toolchains.get("python"):
        apt_remove.append("pipx")
    if toolchains.get("llvm"):
        apt_remove += ["clang", "clang-tools", "lldb", "cmake", "ninja-build", "pkg-config"]
    if toolchains.get("rust"):
        apt_remove += ["rustc", "cargo", "rustfmt", "rust-clippy"]
        analyzer_packages = subprocess.run(
            ["dpkg-query", "-W", "-f=${binary:Package}\n", "rust-*-analyzer"],
            check=False, text=True, capture_output=True,
        ).stdout.splitlines()
        apt_remove.extend(analyzer_packages)
    if toolchains.get("jdk") or toolchains.get("garmin"):
        apt_remove.append("default-jdk")
    apt_remove.append("tcc")
    if apt_remove:
        run(["apt-get", "purge", "-y", *apt_remove], check=False)
    Path("/etc/apt/sources.list.d/nodesource.sources").unlink(missing_ok=True)
    Path("/etc/apt/keyrings/nodesource.gpg").unlink(missing_ok=True)
    run(["apt-get", "update"])


def install_selected_apps(settings, home):
    apps = settings.get("apps", {})
    agents = apps.get("coding_agents", {})
    install = []
    if agents.get("codex"):
        install.append("@openai/codex")
    if agents.get("claudeCode"):
        install.append("@anthropic-ai/claude-code")
    if agents.get("opencode"):
        install.append("opencode-ai")
    if install:
        npm_env = os.environ.copy()
        npm_env.update({"HOME": str(home), "USER": settings["username"], "LOGNAME": settings["username"]})
        allowed_scripts = [package for package in ("@anthropic-ai/claude-code", "opencode-ai")
                           if package in install]
        npm_args = ["npm", "install", "--global"]
        if allowed_scripts:
            npm_args.append("--allow-scripts=" + ",".join(allowed_scripts))
        run(["runuser", "--preserve-environment", "-u", settings["username"], "--",
             *npm_args, *install], env=npm_env)
    if agents.get("omp"):
        install_downloaded_binary("https://github.com/can1357/oh-my-pi/releases/download/v19.4.5/omp-linux-x64", home / ".local/bin/omp", "LEPGwxs2NGK9AxJ/KamuaoVdnrtnhoDwdrNN/SU7t/A=")
    if settings.get("defaultEditor") == "zed" or apps.get("editors", {}).get("zed"):
        zed = home / ".local/bin/zed"
        if not zed.exists():
            run(["runuser", "-u", settings["username"], "--", "bash", "-lc", "curl -f https://zed.dev/install.sh | sh"])
    icon_dir = home / ".local/share/icons/ubuntu-vm"
    if agents.get("chatgpt"):
        download_agent_icon(
            "https://chatgpt.com/cdn/assets/startup-v2/optimized/assets/favicon-180x180.9e0103ce69.png",
            icon_dir / "chatgpt.png", b"\x89PNG\r\n\x1a\n",
        )
    if agents.get("claudeCode"):
        write(icon_dir / "claude-code.svg", settings["agentIcons"]["claudeCode"])
    if agents.get("antigravity"):
        install_antigravity(settings["username"], home)

    enabled_agents = set(enabled_agent_keys(settings))
    for agent, (desktop_id, _name, _command, _terminal) in AGENT_LAUNCHERS.items():
        if agent not in enabled_agents:
            (home / ".local/share/applications" / desktop_id).unlink(missing_ok=True)

    for agent in enabled_agent_keys(settings):
        desktop_id, name, command, terminal = AGENT_LAUNCHERS[agent]
        if agent == "antigravity":
            continue  # install_antigravity creates its app entry and icon.
        if agent == "chatgpt":
            browser = "chromium" if settings.get("defaultBrowser") == "chromium" else "firefox"
            command = f"{browser} --new-window https://chatgpt.com"
            icon = icon_dir / "chatgpt.png"
        elif agent == "claudeCode":
            icon = icon_dir / "claude-code.svg"
        else:
            icon = None
        entry = (f"[Desktop Entry]\nName={name}\nExec={command}\n"
                 f"Terminal={'true' if terminal else 'false'}\nType=Application\n"
                 f"Categories={'Network' if agent == 'chatgpt' else 'Development'};\n"
                 + (f"Icon={icon}\n" if icon else ""))
        write(home / ".local/share/applications" / desktop_id, entry)
    if settings.get("defaultTerminal") == "kitty" or apps.get("terminals", {}).get("kitty"):
        write(home / ".config/kitty/kitty.conf", "font_family 0xProto Nerd Font\nfont_size 12.0\nconfirm_os_window_close 0\nenable_audio_bell no\n")


def download_agent_icon(url, destination, signature):
    destination = Path(destination)
    if destination.is_file() and destination.read_bytes().startswith(signature):
        return
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    if not data.startswith(signature):
        raise RuntimeError(f"Downloaded icon from {url} is not a supported image")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)


def install_downloaded_binary(url, destination, expected_base64):
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    expected = base64.b64decode(expected_base64).hex()
    if hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError(f"Checksum mismatch while installing {url}")
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)
    destination.chmod(0o755)


def install_antigravity(username, home):
    url = "https://storage.googleapis.com/antigravity-public/antigravity-hub/2.40.0-5902526466359296/linux-x64/Antigravity.tar.gz"
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != base64.b64decode("iCzApTnHA6fFaK99V5dctm5Jd98ZhDqQsAWIKf62hmo=").hex():
        raise RuntimeError("Google Antigravity archive failed its SHA256 check")
    apt_install(["libgtk-3-0", "libnss3", "libasound2t64", "libgbm1", "libxkbcommon0", "libsecret-1-0", "libcups2t64", "libatk-bridge2.0-0", "libx11-6", "libxcomposite1", "libxdamage1", "libxrandr2", "libxfixes3", "libxcb1", "libxext6", "libcairo2", "libpango-1.0-0", "libfontconfig1", "libkrb5-3", "libunwind8", "libuuid1", "liblttng-ust1"])
    destination = home / ".local/share/antigravity"
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        root = destination.resolve()
        for member in archive.getmembers():
            target = (destination / member.name).resolve()
            if root not in target.parents and target != root:
                raise RuntimeError("Unsafe path in Antigravity archive")
        archive.extractall(destination)
    binary = destination / "Antigravity-x64/antigravity"
    if binary.exists():
        binary.rename(destination / "antigravity")
    sandbox = destination / "Antigravity-x64/chrome-sandbox"
    if sandbox.is_file():
        run(["install", "-o", "root", "-g", "root", "-m", "4755", sandbox, "/usr/local/bin/antigravity-chrome-sandbox"])
    write(home / ".local/bin/antigravity", "#!/bin/sh\nexport CHROME_DEVEL_SANDBOX=/usr/local/bin/antigravity-chrome-sandbox\nexec \"$HOME/.local/share/antigravity/antigravity\" \"$@\"\n", 0o755)
    run(["chown", "-R", f"{username}:{username}", destination, home / ".local/bin/antigravity"])
    icon = destination / "Antigravity-x64/resources/app.asar.unpacked/icon.ico"
    write(home / ".local/share/applications/antigravity.desktop",
          f"[Desktop Entry]\nName=Antigravity\nExec=antigravity %F\nIcon={icon}\nStartupWMClass=antigravity\nType=Application\nCategories=Development;IDE;\n")


def install_gpu_check(encoder):
    encode = "ffmpeg -hide_banner -loglevel error -f lavfi -i color=size=1920x1080:rate=60 -t 1 -c:v h264_nvenc -f null -\n" if encoder == "nvenc" else "echo 'software encoder selected'\n"
    write("/usr/local/bin/ubuntu-vm-gpu-check", "#!/bin/sh\nset -eu\nnvidia-smi\nvulkaninfo --summary\n" + encode, 0o755)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: ubuntu_guest.py SETTINGS.json")
    if os.geteuid() != 0:
        raise SystemExit("ubuntu_guest.py must run as root")
    configure(json.loads(Path(sys.argv[1]).read_text()))
