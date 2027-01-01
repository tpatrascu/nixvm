import importlib.util
from pathlib import Path
import tempfile
import unittest


spec = importlib.util.spec_from_file_location(
    "ubuntu_guest", Path(__file__).parents[1] / "scripts/ubuntu_guest.py"
)
ubuntu_guest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ubuntu_guest)


class SshKnownHostsTests(unittest.TestCase):
    def test_writes_managed_known_hosts_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "ssh_known_hosts"
            entries = [
                "git.example.lan ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIexample",
            ]
            ubuntu_guest.configure_ssh_known_hosts({"sshKnownHosts": entries}, target)
            text = target.read_text(encoding="utf-8")
            self.assertTrue(text.startswith(ubuntu_guest.SSH_KNOWN_HOSTS_HEADER))
            self.assertIn(entries[0] + "\n", text)
            self.assertEqual(target.stat().st_mode & 0o777, 0o644)

    def test_removes_managed_file_when_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "ssh_known_hosts"
            target.write_text(ubuntu_guest.SSH_KNOWN_HOSTS_HEADER + "\nold\n", encoding="utf-8")
            ubuntu_guest.configure_ssh_known_hosts({"sshKnownHosts": []}, target)
            self.assertFalse(target.exists())

    def test_preserves_unmanaged_file_when_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "ssh_known_hosts"
            target.write_text("manual.example.lan ssh-ed25519 AAAATest\n", encoding="utf-8")
            ubuntu_guest.configure_ssh_known_hosts({"sshKnownHosts": []}, target)
            self.assertTrue(target.exists())
            self.assertIn("manual.example.lan", target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
