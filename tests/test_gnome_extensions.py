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
    def test_housekeeping_oom_notifications_are_disabled(self):
        with patch.object(ubuntu_guest, "install_gnome_extension"), \
             patch.object(ubuntu_guest, "write") as write, \
             patch.object(ubuntu_guest, "run"), patch.object(Path, "unlink"):
            ubuntu_guest.configure_gnome_defaults({}, "dev", Path("/home/dev"))

        write.assert_any_call(
            "/etc/systemd/user/org.gnome.SettingsDaemon.Housekeeping.service.d/disable.conf",
            "[Unit]\nConditionPathExists=!/dev/null\n",
        )

    def test_localsearch_services_are_disabled(self):
        with patch.object(ubuntu_guest, "install_gnome_extension"), \
             patch.object(ubuntu_guest, "write") as write, \
             patch.object(ubuntu_guest, "run"), patch.object(Path, "unlink"):
            ubuntu_guest.configure_gnome_defaults({}, "dev", Path("/home/dev"))

        for unit in (
            "localsearch-3.service",
            "localsearch-control-3.service",
            "localsearch-writeback-3.service",
        ):
            write.assert_any_call(
                f"/etc/systemd/user/{unit}.d/disable.conf",
                "[Unit]\nConditionPathExists=!/dev/null\n",
            )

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

    def test_user_extensions_are_enabled_and_locked(self):
        with patch.object(ubuntu_guest, "install_gnome_extension"), \
             patch.object(ubuntu_guest, "write") as write, \
             patch.object(ubuntu_guest, "run"), patch.object(Path, "unlink"):
            ubuntu_guest.configure_gnome_defaults({}, "dev", Path("/home/dev"))

        dconf = next(call.args[1] for call in write.call_args_list
                     if call.args[0] == "/etc/dconf/db/local.d/00-ubuntu-vm")
        locks = next(call.args[1] for call in write.call_args_list
                     if call.args[0] == "/etc/dconf/db/local.d/locks/00-ubuntu-vm")
        self.assertIn("disable-user-extensions=false", dconf.splitlines())
        self.assertIn("/org/gnome/shell/disable-user-extensions", locks.splitlines())

    def test_system_proxy_uses_gsettings_dconf_paths(self):
        settings = {"mitmproxy": {"enabled": True, "proxyUrl": "http://192.168.125.1:8080"}}
        with patch.object(ubuntu_guest, "install_gnome_extension"), \
             patch.object(ubuntu_guest, "write") as write, \
             patch.object(ubuntu_guest, "run"), patch.object(Path, "unlink"):
            ubuntu_guest.configure_gnome_defaults(settings, "dev", Path("/home/dev"))

        dconf = next(call.args[1] for call in write.call_args_list
                     if call.args[0] == "/etc/dconf/db/local.d/00-ubuntu-vm")
        self.assertIn("[system/proxy]\nmode='manual'", dconf)
        self.assertIn("[system/proxy/http]\nenabled=true\nhost='192.168.125.1'\nport=8080", dconf)
        self.assertIn("[system/proxy/https]\nhost='192.168.125.1'\nport=8080", dconf)
        self.assertNotIn("[org/gnome/system/proxy", dconf)


if __name__ == "__main__":
    unittest.main()
