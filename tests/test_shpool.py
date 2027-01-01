import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch


spec = importlib.util.spec_from_file_location(
    "ubuntu_guest", Path(__file__).parents[1] / "scripts/ubuntu_guest.py"
)
ubuntu_guest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ubuntu_guest)


class ShpoolServiceTests(unittest.TestCase):
    def test_configure_shpool_service_installs_unit_and_enables_linger(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home/dev"
            prefix = root / "linuxbrew"
            service_src = prefix / "opt/shpool/sh.brew.shpool.service"
            service_src.parent.mkdir(parents=True, exist_ok=True)
            service_src.write_text("[Unit]\nDescription=shpool\n")

            id_result = MagicMock(stdout="dev\n")
            with patch.object(ubuntu_guest.subprocess, "run", return_value=id_result), \
                 patch.object(ubuntu_guest, "run") as run_mock:
                ubuntu_guest.configure_shpool_service("dev", 99999, home, prefix=prefix)

            run_mock.assert_any_call(["loginctl", "enable-linger", "dev"])
            unit_dst = home / ".config/systemd/user/sh.brew.shpool.service"
            wants_link = home / ".config/systemd/user/default.target.wants/sh.brew.shpool.service"
            self.assertTrue(unit_dst.exists())
            self.assertEqual(unit_dst.read_text(), "[Unit]\nDescription=shpool\n")
            self.assertTrue(wants_link.is_symlink())
            self.assertEqual(wants_link.resolve(), unit_dst.resolve())

    def test_homebrew_formulas_include_shpool(self):
        source = (Path(__file__).parents[1] / "scripts/ubuntu_guest.py").read_text()
        self.assertIn('formulas = ["shpool", "tokei"]', source)

    def test_dotfiles_links_include_shpool_config(self):
        variables = (Path(__file__).parents[1] / "infrastructure/variables.tf").read_text()
        self.assertIn('".config/shpool/config.toml"', variables)


if __name__ == "__main__":
    unittest.main()
