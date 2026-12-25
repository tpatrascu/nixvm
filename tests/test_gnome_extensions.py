import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "ubuntu_guest", Path(__file__).parents[1] / "scripts/ubuntu_guest.py"
)
ubuntu_guest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ubuntu_guest)


class GnomeExtensionTests(unittest.TestCase):
    def test_claude_monitor_is_installed_and_enabled_by_default(self):
        uuid = "claude-usage@dvdstelt.github.io"
        with patch.object(ubuntu_guest, "install_gnome_extension") as install, \
             patch.object(ubuntu_guest, "write") as write, \
             patch.object(ubuntu_guest, "run"), patch.object(Path, "unlink"):
            ubuntu_guest.configure_gnome_defaults({}, "dev", Path("/home/dev"))

        install.assert_any_call("dev", Path("/home/dev"), uuid)
        dconf = next(call.args[1] for call in write.call_args_list
                     if call.args[0] == "/etc/dconf/db/local.d/00-ubuntu-vm")
        enabled = next(line for line in dconf.splitlines() if line.startswith("enabled-extensions="))
        self.assertIn(f"'{uuid}'", enabled)


if __name__ == "__main__":
    unittest.main()
