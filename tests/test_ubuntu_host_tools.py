import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("ubuntu_vm", Path(__file__).parents[1] / "scripts/ubuntu_vm.py")
ubuntu_vm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ubuntu_vm)


class RepositoryTransferTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "source"

    def tearDown(self):
        self.tmp.cleanup()

    def test_retry_never_overwrites_existing_guest_checkout(self):
        with patch.object(ubuntu_vm, "ssh_args", return_value=["ssh", "guest"]), \
             patch.object(ubuntu_vm, "output", return_value="yes"):
            ubuntu_vm.copy_checkout({}, self.repo, "/home/user/config")

    def test_partial_unknown_destination_is_rejected(self):
        with patch.object(ubuntu_vm, "ssh_args", return_value=["ssh", "guest"]), \
             patch.object(ubuntu_vm, "output", return_value=""), \
             patch.object(ubuntu_vm, "remote", side_effect=RuntimeError("exists")):
            with self.assertRaises(RuntimeError):
                ubuntu_vm.copy_checkout({}, self.repo, "/home/user/config")


class HostTests(unittest.TestCase):
    def test_guest_host_ca_sync_removes_stale_files_with_rsync(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(ubuntu_vm, "host_ca_cache_dir", return_value=Path(directory)), \
             patch.object(ubuntu_vm, "remote") as remote, \
             patch.object(ubuntu_vm, "ssh_args", return_value=["ssh", "guest"]), \
             patch.object(ubuntu_vm, "run") as run:
            ubuntu_vm.copy_host_cas_to_guest({})
        self.assertIn("mkdir -p /tmp/ubuntu-vm-cas", remote.call_args.args[1])
        self.assertIn("--delete", run.call_args.args[0])
        self.assertEqual(run.call_args.args[0][-1], "guest:/tmp/ubuntu-vm-cas/")

    def test_host_ca_source_directories_follow_distribution(self):
        expected = {
            "debian": "/usr/local/share/ca-certificates",
            "fedora": "/etc/pki/ca-trust/source/anchors",
            "arch": "/etc/ca-certificates/trust-source/anchors",
            "opensuse-tumbleweed": "/etc/pki/trust/anchors",
        }
        for distro, directory in expected.items():
            with self.subTest(distro=distro):
                paths = ubuntu_vm.host_ca_source_directories(
                    {"ID": distro, "ID_LIKE": ""}
                )
                self.assertIn(Path(directory), paths)

    def test_host_ca_source_directories_accept_custom_paths(self):
        with patch.dict(os.environ, {"UBUNTUVM_HOST_CA_DIRS": "/custom/one:/custom/two"}):
            paths = ubuntu_vm.host_ca_source_directories({"ID": "ubuntu", "ID_LIKE": "debian"})
        self.assertEqual(paths[-2:], [Path("/custom/one"), Path("/custom/two")])

    def test_ca_parser_ignores_non_certificate_content(self):
        self.assertEqual(ubuntu_vm.certificate_pem_blocks(b"private key or text", ".pem"), [])

    def test_ufw_rule_reconciliation_keeps_exact_matches(self):
        status = "\n".join([
            "Status: active",
            "[ 1] 192.168.124.1 53/udp ALLOW IN 192.168.124.0/24 # ubuntu-vm-ubuntu-vm",
            "[ 2] 192.168.124.1 53/tcp ALLOW IN 192.168.124.0/24 # ubuntu-vm-ubuntu-vm",
            "[ 3] 192.168.124.1 8080/tcp ALLOW IN 192.168.124.0/24 # ubuntu-vm-ubuntu-vm",
            "[ 4] 192.168.124.1 2049/tcp ALLOW IN 192.168.124.0/24 # ubuntu-vm-ubuntu-vm",
            "[ 5] 192.168.124.1 9999/tcp ALLOW IN 192.168.124.0/24 # ubuntu-vm-ubuntu-vm",
            "[ 6] 192.168.124.1 80/tcp ALLOW IN 192.168.124.0/24 # other-rule",
        ])
        existing = ubuntu_vm.parse_ufw_managed_rules(status, "ubuntu-vm-ubuntu-vm")
        desired = [
            ("192.168.124.0/24", "192.168.124.1", 53, "udp"),
            ("192.168.124.0/24", "192.168.124.1", 53, "tcp"),
            ("192.168.124.0/24", "192.168.124.1", 8080, "tcp"),
            ("192.168.124.0/24", "192.168.124.1", 2049, "tcp"),
            ("192.168.124.0/24", "192.168.124.1", 443, "tcp"),
        ]
        remove, add = ubuntu_vm.reconcile_ufw_rules(existing, desired)
        self.assertEqual(remove, [5])
        self.assertEqual(add, [("192.168.124.0/24", "192.168.124.1", 443, "tcp")])

    def test_ufw_rules_are_not_touched_when_already_current(self):
        status = "[ 8] 192.168.124.1 53/udp ALLOW IN 192.168.124.0/24 # ubuntu-vm-ubuntu-vm"
        existing = ubuntu_vm.parse_ufw_managed_rules(status, "ubuntu-vm-ubuntu-vm")
        desired = [("192.168.124.0/24", "192.168.124.1", 53, "udp")]
        self.assertEqual(ubuntu_vm.reconcile_ufw_rules(existing, desired), ([], []))

    def test_guest_access_waits_up_to_two_minutes_for_dhcp_and_ssh(self):
        events = []
        with patch.object(ubuntu_vm, "wait_guest_ip",
                          side_effect=lambda _c, timeout: events.append(("ip", timeout))), \
             patch.object(ubuntu_vm, "wait_ssh",
                          side_effect=lambda _c, timeout: events.append(("ssh", timeout))):
            ubuntu_vm.wait_for_guest_access({})
        self.assertEqual(events, [("ip", 120), ("ssh", 120)])

    def test_mitmproxy_domain_allowlist_overrides_blocklist_with_glob_and_regex(self):
        with tempfile.TemporaryDirectory() as directory:
            policy_file = Path(directory) / "policy.json"
            policy_file.write_text(json.dumps({
                "blocked_domains": ["glob:*.example.com", "regex:telemetry[0-9]+\\.example\\.net"],
                "allowed_domains": [
                    "regex:api[0-9]+\\.example\\.com", "trusted.example.net", "git.example.com",
                ],
                "deny_cidrs": ["192.168.0.0/16"],
                "allowed_internal_hosts": [{
                    "hostname": "git.example.com",
                    "ips": ["192.168.50.10"],
                    "ports": [443],
                }, {
                    "hostname": "192.168.124.1",
                    "ips": ["192.168.124.1"],
                    "ports": [9999],
                }],
            }), encoding="utf-8")
            mitmproxy_stub = types.ModuleType("mitmproxy")
            mitmproxy_stub.ctx = types.SimpleNamespace(
                log=types.SimpleNamespace(warn=lambda _message: None)
            )
            mitmproxy_stub.http = types.SimpleNamespace(
                HTTPFlow=object,
                Response=types.SimpleNamespace(
                    make=lambda status, content, _headers: types.SimpleNamespace(
                        status_code=status, content=content
                    )
                ),
            )
            addon_path = Path(__file__).parents[1] / "scripts" / "mitmproxy_policy.py"
            spec = importlib.util.spec_from_file_location("ubuntu-vm_test_mitmproxy_policy", addon_path)
            addon = importlib.util.module_from_spec(spec)
            with patch.dict(sys.modules, {"mitmproxy": mitmproxy_stub}), \
                 patch.dict(os.environ, {"UBUNTUVM_MITMPROXY_POLICY": str(policy_file)}):
                spec.loader.exec_module(addon)
                policy = addon.UbuntuVMPolicy()
        self.assertTrue(policy.domain_is_blocked("img.example.com"))
        self.assertFalse(policy.domain_is_blocked("api42.example.com"))
        self.assertTrue(policy.domain_is_blocked("telemetry9.example.net"))
        self.assertFalse(policy.domain_is_blocked("cdn.trusted.example.net"))
        with patch.object(
            policy, "host_interface_addresses",
            return_value=({"192.168.124.1"}, None),
        ):
            host_endpoint, error = policy.resolve_and_pin("192.168.124.1", 9999)
            self.assertEqual(host_endpoint, "192.168.124.1")
            self.assertIsNone(error)
            blocked_host_port, error = policy.resolve_and_pin("192.168.124.1", 8080)
            self.assertIsNone(blocked_host_port)
            self.assertIn("not allowed", error)
        with patch.object(
            policy, "host_global_ipv6_networks",
            return_value=({ipaddress.ip_network("2a02:2f04:9406:d900::/64")}, None),
        ):
            self.assertTrue(policy.address_is_denied("2a02:2f04:9406:d900::1234"))
            self.assertFalse(policy.address_is_denied("2606:4700:4700::1111"))
        with patch.object(policy, "host_global_ipv6_networks", return_value=(None, "unavailable")):
            self.assertTrue(policy.address_is_denied("2606:4700:4700::1111"))
        flow_data = types.SimpleNamespace(server=types.SimpleNamespace(
            id="git-server", address=("git.example.com", 443), tls=True, sni=None, error=None,
        ))
        with patch("socket.getaddrinfo", return_value=[
            (2, 1, 6, "", ("192.168.50.10", 443)),
        ]):
            policy.server_connect(flow_data)
        self.assertEqual(flow_data.server.address, ("192.168.50.10", 443))
        self.assertEqual(flow_data.server.sni, "git.example.com")

        wrong_port, error = policy.resolve_and_pin("git.example.com", 8443)
        self.assertIsNone(wrong_port)
        self.assertIn("not allowed", error)
        # Test the allowlist even when the runner owns the simulated DNS answer.
        with patch.object(policy, "host_interface_addresses", return_value=(set(), None)), \
             patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("192.168.50.11", 443))]):
            wrong_address, error = policy.resolve_and_pin("git.example.com", 443)
        self.assertIsNone(wrong_address)
        self.assertIn("not allowed", error)
        with patch("socket.getaddrinfo", return_value=[
            (2, 1, 6, "", ("192.168.50.10", 443)),
        ]):
            child_host, error = policy.resolve_and_pin("child.git.example.com", 443)
        self.assertIsNone(child_host)
        self.assertIn("denied internal address", error)

        allowed_tls = types.SimpleNamespace(
            client_hello=types.SimpleNamespace(sni="git.example.com"),
            context=types.SimpleNamespace(
                client=types.SimpleNamespace(error=None),
                server=types.SimpleNamespace(id="git-server", address=("192.168.50.10", 443)),
            ),
        )
        denied_tls = types.SimpleNamespace(
            client_hello=types.SimpleNamespace(sni="console.internal"),
            context=types.SimpleNamespace(
                client=types.SimpleNamespace(error=None),
                server=types.SimpleNamespace(id="console-server", address=("192.168.50.10", 443)),
            ),
        )
        with patch("socket.getaddrinfo", return_value=[
            (2, 1, 6, "", ("192.168.50.10", 443)),
        ]):
            policy.tls_clienthello(allowed_tls)
            policy.tls_clienthello(denied_tls)
        self.assertIsNone(allowed_tls.context.client.error)
        self.assertIn("denied internal address", denied_tls.context.client.error)

        allowed_request = types.SimpleNamespace(
            request=types.SimpleNamespace(host="git.example.com", port=443),
            client_conn=types.SimpleNamespace(sni="git.example.com"),
            server_conn=types.SimpleNamespace(
                id="git-server", address=("192.168.50.10", 443)
            ),
            response=None,
        )
        policy.request(allowed_request)
        self.assertIsNone(allowed_request.response)

        pinned_ip_request = types.SimpleNamespace(
            request=types.SimpleNamespace(host="192.168.50.10", port=443),
            client_conn=types.SimpleNamespace(sni="git.example.com"),
            server_conn=types.SimpleNamespace(
                id="git-server", address=("192.168.50.10", 443)
            ),
            response=None,
        )
        policy.request(pinned_ip_request)
        self.assertIsNone(pinned_ip_request.response)

        no_sni_request = types.SimpleNamespace(
            request=types.SimpleNamespace(host="192.168.50.10", port=443),
            client_conn=types.SimpleNamespace(sni=None),
            server_conn=types.SimpleNamespace(
                id="git-server", address=("192.168.50.10", 443)
            ),
            response=None,
        )
        policy.request(no_sni_request)
        self.assertEqual(no_sni_request.response.status_code, 403)

        spoofed_request = types.SimpleNamespace(
            request=types.SimpleNamespace(host="console.internal", port=443),
            client_conn=types.SimpleNamespace(sni="console.internal"),
            server_conn=types.SimpleNamespace(id="console-server", address=("192.168.50.10", 443)),
            response=None,
        )
        with patch("socket.getaddrinfo", return_value=[
            (2, 1, 6, "", ("192.168.50.10", 443)),
        ]):
            policy.request(spoofed_request)
        self.assertEqual(spoofed_request.response.status_code, 403)

    def test_inspection_hosts_accept_glob_and_regex_patterns(self):
        patterns = ubuntu_vm.mitmproxy_allow_hosts([
            "glob:*.inspect.example.net",
            r"regex:api[0-9]+\.example\.com",
        ])
        self.assertRegex("img.inspect.example.net:443", patterns)
        self.assertRegex("api23.example.com:443", patterns)
        self.assertNotRegex("other.example.org:443", patterns)

    def test_mitmproxy_ca_is_initialized_in_the_persistent_shared_volume(self):
        with patch.object(ubuntu_vm, "run") as run:
            ubuntu_vm.initialize_mitmproxy_ca("docker.io/mitmproxy/mitmproxy:latest")
        run.assert_called_once_with([
            "podman", "run", "--rm", "--volume",
            "ubuntu-vm-shared-mitmproxy-data:/home/mitmproxy/.mitmproxy",
            "--entrypoint", "mitmdump", "docker.io/mitmproxy/mitmproxy:latest",
            "--set", "confdir=/home/mitmproxy/.mitmproxy",
            "--no-server", "--rfile", "/dev/null",
        ])

    def test_flow_history_keeps_active_intercepted_and_newest_completed(self):
        spec = importlib.util.spec_from_file_location("policy", ubuntu_vm.mitmproxy_addon_policy_source())
        addon = importlib.util.module_from_spec(spec)
        with tempfile.TemporaryDirectory() as directory:
            policy = Path(directory) / "policy.json"
            policy.write_text("{}")
            with patch.dict(sys.modules, {"mitmproxy": unittest.mock.Mock()}), \
                 patch.dict(os.environ, {"UBUNTUVM_MITMPROXY_POLICY": str(policy), "UBUNTUVM_MITMPROXY_FLOW_LIMIT": "2"}):
                spec.loader.exec_module(addon)
        flows = [types.SimpleNamespace(live=False, intercepted=False) for _ in range(5)]
        flows[0].live = True
        flows[2].intercepted = True
        view = unittest.mock.Mock()
        view.resolve.return_value = flows
        addon.addons[1].prune(view)
        view.resolve.assert_called_once_with("@all")
        view.remove.assert_called_once()
        self.assertIs(view.remove.call_args.args[0][0], flows[1])

    def test_mitmproxy_service_limits_memory_and_swap(self):
        config = {"image": "mitmproxy", "inspect_domains": [], "port": 8080, "web_port": 8081,
                  "flow_limit": 250, "memory_limit_mib": 1536, "swap_limit_mib": 512}
        quadlet = ubuntu_vm.mitmproxy_quadlet(config, "/policy", "password")
        self.assertIn("Environment=UBUNTUVM_MITMPROXY_FLOW_LIMIT=250\n", quadlet)
        service = quadlet.split("[Service]\n")[1].split("[Install]")[0].splitlines()
        for setting in ("MemoryMax=1536M", "MemorySwapMax=512M", "OOMPolicy=kill", "Restart=always"):
            self.assertIn(setting, service)
        config["swap_limit_mib"] = 0
        self.assertIn("MemorySwapMax=0M\n", ubuntu_vm.mitmproxy_quadlet(config, "/policy", "password"))

    def test_mitmproxy_quadlet_labels_policy_for_selinux(self):
        with tempfile.TemporaryDirectory() as directory:
            policy_dir = Path(directory) / "shared policy"
            config = {"image": "mitmproxy", "inspect_domains": [], "port": 18080, "web_port": 18081,
                      "flow_limit": 1000, "memory_limit_mib": 2048, "swap_limit_mib": 0}
            quadlet = ubuntu_vm.mitmproxy_quadlet(config, policy_dir, "password")
            self.assertIn(
                f"Volume={ubuntu_vm.systemd_unit_value(policy_dir)}:/etc/mitmproxy/ubuntu-vm:ro,z\n",
                quadlet,
            )

    def test_hosts_file_is_unchanged_when_hostname_already_has_current_ip(self):
        hosts = "192.168.124.13 ubuntu-vm developer-alias # maintained by user\n"
        updated, changed = ubuntu_vm.hosts_text_with_vm_name(
            hosts, "192.168.124.13", "ubuntu-vm"
        )
        self.assertEqual(updated, hosts)
        self.assertFalse(changed)

    def test_remove_managed_hostname_preserves_unmanaged_mappings(self):
        hosts = (
            "127.0.0.1 localhost\n"
            "192.168.124.13 ubuntu-vm # Managed by ubuntu-vm\n"
            "192.0.2.5 ubuntu-vm manual-alias\n"
            "198.51.100.7 ubuntu-vm extra # Managed by ubuntu-vm\n"
        )
        updated, changed = ubuntu_vm.remove_vm_hosts_entry(hosts, "ubuntu-vm")
        self.assertTrue(changed)
        self.assertEqual(updated, (
            "127.0.0.1 localhost\n"
            "192.0.2.5 ubuntu-vm manual-alias\n"
            "198.51.100.7 extra\n"
        ))

    def test_remove_managed_hostname_is_idempotent(self):
        hosts = "127.0.0.1 localhost\n"
        updated, changed = ubuntu_vm.remove_vm_hosts_entry(hosts, "ubuntu-vm")
        self.assertEqual(updated, hosts)
        self.assertFalse(changed)

    def test_lease_lookup_matches_ipv4(self):
        with patch.object(ubuntu_vm, "virsh", return_value="52:54:00:dc:10:01 ipv4 192.168.122.42/24 ubuntu-vm -"):
            self.assertEqual(ubuntu_vm.guest_ip({"network": "default", "mac": "52:54:00:dc:10:01"}), "192.168.122.42")

    def test_no_lease_is_retryable(self):
        with patch.object(ubuntu_vm, "virsh", return_value="Expiry Time MAC Protocol IP Hostname"):
            with self.assertRaises(RuntimeError):
                ubuntu_vm.guest_ip({"network": "default", "mac": "52:54:00:dc:10:01"})

    def test_start_is_idempotent_when_already_running(self):
        with patch.object(ubuntu_vm, "domain_state", return_value="running"), \
             patch.object(ubuntu_vm, "virsh") as virsh:
            ubuntu_vm.start_vm({"name": "ubuntu-vm"})
        virsh.assert_not_called()

    def test_start_starts_a_stopped_vm_and_waits_for_running(self):
        events = []
        with patch.object(ubuntu_vm, "domain_state", side_effect=["shut off", "running"]), \
             patch.object(ubuntu_vm, "virsh", side_effect=lambda _c, *args: events.append(args)), \
             patch.object(ubuntu_vm.time, "monotonic", return_value=0):
            ubuntu_vm.start_vm({"name": "ubuntu-vm"})
        self.assertEqual(events, [("start", "ubuntu-vm")])

    def test_stop_requests_graceful_shutdown_and_waits(self):
        events = []
        with patch.object(ubuntu_vm, "domain_state", side_effect=["running", "shut off"]), \
             patch.object(ubuntu_vm, "virsh", side_effect=lambda _c, *args: events.append(args)), \
             patch.object(ubuntu_vm.time, "monotonic", return_value=0):
            ubuntu_vm.stop_vm({"name": "ubuntu-vm"})
        self.assertEqual(events, [("shutdown", "ubuntu-vm")])

    def test_graceful_stop_timeout_does_not_force_destroy(self):
        with patch.object(ubuntu_vm, "domain_state", return_value="running"), \
             patch.object(ubuntu_vm, "virsh") as virsh, \
             patch.object(ubuntu_vm, "wait_domain_state", side_effect=RuntimeError("timeout")):
            with self.assertRaisesRegex(RuntimeError, "stop --force"):
                ubuntu_vm.stop_vm({"name": "ubuntu-vm"})
        virsh.assert_called_once_with({"name": "ubuntu-vm"}, "shutdown", "ubuntu-vm")

    def test_force_stop_is_explicit(self):
        events = []
        with patch.object(ubuntu_vm, "domain_state", return_value="running"), \
             patch.object(ubuntu_vm, "virsh", side_effect=lambda _c, *args: events.append(args)), \
             patch.object(ubuntu_vm, "wait_domain_state") as wait:
            ubuntu_vm.stop_vm({"name": "ubuntu-vm"}, force=True)
        self.assertEqual(events, [("destroy", "ubuntu-vm")])
        wait.assert_called_once_with({"name": "ubuntu-vm"}, "shut off", 30)

    def test_ssh_identity_environment_override(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(ubuntu_vm, "ROOT", Path(tmp)), \
             patch.object(ubuntu_vm, "guest_ip", return_value="192.0.2.12"), \
             patch.dict(os.environ, {"UBUNTUVM_SSH_IDENTITY": "/repo/ubuntu-vm_test_ed25519"}):
            args = ubuntu_vm.ssh_args({"name": "ubuntu-vm", "username": "test", "identity": ""})
        self.assertIn("/repo/ubuntu-vm_test_ed25519", args)
        self.assertIn("IdentitiesOnly=yes", args)

    def test_bootstrap_resets_only_guest_runtime_host_key(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(ubuntu_vm, "ROOT", Path(tmp)), \
             patch.object(ubuntu_vm, "guest_ip", return_value="192.0.2.12"), \
             patch.object(ubuntu_vm, "run") as run:
            ubuntu_vm.reset_guest_host_key({"name": "ubuntu-vm"})
        run.assert_called_once_with([
            "ssh-keygen", "-R", "192.0.2.12", "-f", Path(tmp) / ".runtime/ubuntu-vm/known_hosts"
        ], capture=True)

    def test_reboot_guest_waits_for_disconnect_reconnect_and_gnome(self):
        errors = [subprocess.CalledProcessError(255, ["ssh"])]
        with patch.object(ubuntu_vm, "remote", side_effect=[None, *errors, None, None]) as remote, \
             patch.object(ubuntu_vm, "wait_ssh") as wait_ssh, \
             patch.object(ubuntu_vm.time, "monotonic", side_effect=[0, 1, 2]), \
             patch.object(ubuntu_vm.time, "sleep"):
            ubuntu_vm.reboot_guest({"name": "ubuntu-vm"}, timeout=20)
        self.assertEqual(remote.call_args_list[0].args[1],
                         "sudo systemd-run --quiet --on-active=2s --collect "
                         "/usr/bin/systemctl reboot")
        wait_ssh.assert_called_once_with({"name": "ubuntu-vm"}, 18)
        self.assertEqual(remote.call_args_list[-1].args[1],
                         "systemctl is-active graphical.target && "
                         "systemctl is-active display-manager.service")

    def test_usb_detach_returns_key_before_ssh_authentication(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            saved = root / ".runtime/ubuntu-vm/yubikey.xml"
            saved.parent.mkdir(parents=True)
            saved.write_text('<hostdev type="usb"><source><address bus="1" device="3"/></source></hostdev>')
            events = []

            def virsh(_connection, *args):
                events.append(args[0])
                if args[0] == "dumpxml":
                    return '<domain><devices>' + saved.read_text() + '</devices></domain>'
                return ""

            with patch.object(ubuntu_vm, "ROOT", root), patch.object(ubuntu_vm, "virsh", side_effect=virsh), \
                 patch.object(ubuntu_vm, "remote", side_effect=lambda *_: events.append("ssh")):
                ubuntu_vm.usb({"name": "ubuntu-vm"}, False)
            self.assertEqual(events, ["dumpxml", "detach-device", "ssh"])
            self.assertFalse(saved.exists())

    def test_update_dotfiles_syncs_host_directory_to_guest(self):
        with tempfile.TemporaryDirectory() as tmp:
            dotfiles = Path(tmp) / "dotfiles"
            dotfiles.mkdir()
            conn = {"name": "ubuntu-vm", "username": "user"}
            settings = {"dotfilesPath": "/home/user/.dotfiles"}
            with patch.object(ubuntu_vm, "connection", return_value=conn), \
                 patch.object(ubuntu_vm, "wait_for_guest_access") as wait_access, \
                 patch.object(ubuntu_vm, "tofu_guest_config", return_value=settings), \
                 patch.object(ubuntu_vm, "tofu_dotfiles_path", return_value=str(dotfiles)), \
                 patch.object(ubuntu_vm, "remote") as remote, \
                 patch.object(ubuntu_vm, "ssh_args", return_value=["ssh", "-i", "/id", "user@192.0.2.10"]), \
                 patch.object(ubuntu_vm, "run") as run:
                ubuntu_vm.update_dotfiles(["-var=name=ubuntu-vm"])
            wait_access.assert_called_once_with(conn)
            remote.assert_called_once_with(conn, "mkdir -p /home/user/.dotfiles")
            run.assert_called_once_with([
                "rsync", "-a", "--delete", "--protect-args", "-e", "ssh -i /id",
                f"{dotfiles}/", "user@192.0.2.10:/home/user/.dotfiles/",
            ])

    def test_update_dotfiles_raises_when_source_directory_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing"
            with patch.object(ubuntu_vm, "connection", return_value={"name": "ubuntu-vm"}), \
                 patch.object(ubuntu_vm, "wait_for_guest_access"), \
                 patch.object(ubuntu_vm, "tofu_guest_config", return_value={"dotfilesPath": "/home/user/.dotfiles"}), \
                 patch.object(ubuntu_vm, "tofu_dotfiles_path", return_value=str(missing)):
                with self.assertRaises(RuntimeError):
                    ubuntu_vm.update_dotfiles()

    def test_build_image_skips_qcow2_copy_and_resize_for_lvm(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build = root / "build"
            cache = root / "shared"
            build.mkdir()
            cache.mkdir()
            base = cache / "ubuntu-26.04-server-cloudimg-amd64.qcow2"
            base.write_bytes(b"qcow2-base")
            stale = build / "ubuntu-root.qcow2"
            stale.write_bytes(b"stale-resized")
            config = {
                "hostname": "lvmvm",
                "username": "user",
                "uid": 1000,
                "gid": 1000,
                "ubuntuRelease": "26.04",
                "sshPublicKeys": ["ssh-ed25519 AAAATest key"],
            }
            env = {
                "UBUNTUVM_CONFIG": json.dumps(config),
                "UBUNTUVM_BUILD": str(build),
                "UBUNTUVM_IMAGE_CACHE": str(cache),
                "UBUNTUVM_DISK_GIB": "400",
                "UBUNTUVM_STORAGE_POOL_TYPE": "lvm",
            }
            with patch.dict(os.environ, env, clear=False), \
                 patch.object(ubuntu_vm, "guest_password_hash", return_value="$6$test"), \
                 patch.object(ubuntu_vm, "run") as run:
                ubuntu_vm.build_image()
            self.assertFalse(stale.exists())
            self.assertEqual(len(run.call_args_list), 1)
            self.assertEqual(run.call_args_list[0].args[0][0], "cloud-localds")

    def test_build_image_copies_and_resizes_qcow2_for_dir_pool(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build = root / "build"
            cache = root / "shared"
            build.mkdir()
            cache.mkdir()
            base = cache / "ubuntu-26.04-server-cloudimg-amd64.qcow2"
            base.write_bytes(b"qcow2-base")
            config = {
                "hostname": "dirvm",
                "username": "user",
                "uid": 1000,
                "gid": 1000,
                "ubuntuRelease": "26.04",
                "sshPublicKeys": ["ssh-ed25519 AAAATest key"],
            }
            env = {
                "UBUNTUVM_CONFIG": json.dumps(config),
                "UBUNTUVM_BUILD": str(build),
                "UBUNTUVM_IMAGE_CACHE": str(cache),
                "UBUNTUVM_DISK_GIB": "400",
                "UBUNTUVM_STORAGE_POOL_TYPE": "dir",
            }
            with patch.dict(os.environ, env, clear=False), \
                 patch.object(ubuntu_vm, "guest_password_hash", return_value="$6$test"), \
                 patch.object(ubuntu_vm, "run") as run:
                ubuntu_vm.build_image()
            self.assertEqual((build / "ubuntu-root.qcow2").read_bytes(), b"qcow2-base")
            self.assertEqual(run.call_args_list[0].args[0], [
                "qemu-img", "resize", build / "ubuntu-root.qcow2", "400G",
            ])
            self.assertEqual(run.call_args_list[1].args[0][0], "cloud-localds")

    def test_validate_host_nfs_path_accepts_inaccessible_active_mountpoint(self):
        with patch.object(os, "lstat", side_effect=PermissionError("Permission denied")), \
             patch.object(ubuntu_vm, "is_active_mountpoint", return_value=True):
            self.assertEqual(ubuntu_vm.validate_host_nfs_path("/srv/build_cache"), "/srv/build_cache")

    def test_validate_host_nfs_path_rejects_inaccessible_non_mountpoint(self):
        with patch.object(os, "lstat", side_effect=PermissionError("Permission denied")), \
             patch.object(ubuntu_vm, "is_active_mountpoint", return_value=False):
            with self.assertRaises(ValueError):
                ubuntu_vm.validate_host_nfs_path("/srv/build_cache")

    def test_nfs_order_override_breaks_cycle_for_reexported_nfs_mount(self):
        fstab_mounts = [
            ("/srv/build_cache", True),
            ("/mnt/other-nfs", False),
        ]
        override = ubuntu_vm.nfs_order_override_text(
            ["/home/gigid/dev", "/srv/build_cache", "/home/gigid/dev"],
            fstab_mounts,
        )
        self.assertIsNotNone(override)
        self.assertIn("RequiresMountsFor=/home/gigid/dev\n", override)
        self.assertIn("Wants=srv-build_cache.mount\n", override)
        self.assertIn("After=srv-build_cache.mount\n", override)
        self.assertNotIn("Before=srv-build_cache.mount", override)
        self.assertIn("Before=mnt-other\\x2dnfs.mount\n", override)

    def test_nfs_order_override_none_when_no_conflict(self):
        override = ubuntu_vm.nfs_order_override_text(
            ["/home/gigid/dev"],
            [("/mnt/other-nfs", True)],
        )
        self.assertIsNone(override)

    def test_nfs_order_override_required_without_nofail(self):
        override = ubuntu_vm.nfs_order_override_text(
            ["/srv/build_cache"],
            [("/srv/build_cache", False)],
        )
        self.assertIn("RequiresMountsFor=/srv/build_cache\n", override)
        self.assertNotIn("Before=srv-build_cache.mount", override)

    def test_parse_fstab_and_export_paths(self):
        fstab = """
# comment
LABEL=root / ext4 defaults 0 1
ipa.gigi.lan:/srv/build_cache /srv/build_cache nfs4 rw,vers=4.2,nofail 0 0
nas:/share /mnt/share nfs rw,hard 0 0
"""
        exports = """
# comment
/home/gigid/dev 192.168.125.0/24(rw,sync)
/srv/build_cache 192.168.125.0/24(rw,async)
"""
        self.assertEqual(
            ubuntu_vm.parse_fstab_nfs_mounts(fstab),
            [("/srv/build_cache", True), ("/mnt/share", False)],
        )
        self.assertEqual(
            ubuntu_vm.parse_export_paths(exports),
            ["/home/gigid/dev", "/srv/build_cache"],
        )


if __name__ == "__main__":
    unittest.main()
