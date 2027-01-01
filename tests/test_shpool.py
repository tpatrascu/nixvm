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
            oom_dropin = home / ".config/systemd/user/sh.brew.shpool.service.d/oom.conf"
            wants_link = home / ".config/systemd/user/default.target.wants/sh.brew.shpool.service"
            self.assertTrue(unit_dst.exists())
            self.assertEqual(unit_dst.read_text(), "[Unit]\nDescription=shpool\n")
            self.assertTrue(oom_dropin.exists())
            self.assertEqual(oom_dropin.read_text(), "[Service]\nOOMPolicy=continue\n")
            self.assertTrue(wants_link.is_symlink())
            self.assertEqual(wants_link.resolve(), unit_dst.resolve())

    def test_configure_cargo_config_sets_mold_and_bounded_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home/dev"
            id_result = MagicMock(stdout="dev\n")
            with patch.object(ubuntu_guest.subprocess, "run", return_value=id_result), \
                 patch.object(ubuntu_guest, "run"):
                ubuntu_guest.configure_cargo_config(
                    "dev", home, cpu_count=7, mem_bytes=15 * 1024**3, arch="x86_64"
                )
            cfg = (home / ".cargo/config.toml").read_text()
            self.assertIn("jobs = 4", cfg)
            self.assertIn("[target.x86_64-unknown-linux-gnu]", cfg)
            self.assertIn('rustflags = ["-C", "link-arg=-fuse-ld=mold"]', cfg)

    def test_cargo_build_jobs_scales_with_cpus_and_memory(self):
        self.assertEqual(ubuntu_guest.cargo_build_jobs(cpu_count=7, mem_bytes=15 * 1024**3), 4)
        self.assertEqual(ubuntu_guest.cargo_build_jobs(cpu_count=16, mem_bytes=44 * 1024**3), 8)
        self.assertEqual(ubuntu_guest.cargo_build_jobs(cpu_count=14, mem_bytes=38 * 1024**3), 7)
        self.assertEqual(ubuntu_guest.cargo_build_jobs(cpu_count=4, mem_bytes=6 * 1024**3), 2)

    def test_apt_packages_include_mold(self):
        source = (Path(__file__).parents[1] / "scripts/ubuntu_guest.py").read_text()
        self.assertIn('"build-essential", "mold"', source)

    def test_homebrew_formulas_include_shpool(self):
        source = (Path(__file__).parents[1] / "scripts/ubuntu_guest.py").read_text()
        self.assertIn('formulas = ["shpool", "tokei"]', source)

    def test_guest_runs_dotfiles_setup_script(self):
        guest_src = (Path(__file__).parents[1] / "scripts/ubuntu_guest.py").read_text()
        self.assertIn("run_dotfiles_setup(", guest_src)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home/dev"
            dotfiles = home / ".dotfiles"
            dotfiles.mkdir(parents=True)
            script = dotfiles / "setup.sh"
            script.write_text("#!/usr/bin/env bash\n")
            with patch.object(ubuntu_guest, "run") as run_mock:
                ubuntu_guest.run_dotfiles_setup("dev", home, dotfiles)
            run_mock.assert_called_once_with(
                ["sudo", "-u", "dev", "env", f"HOME={home}", "bash", str(script)]
            )

    def test_dotfiles_links_default_empty(self):
        variables = (Path(__file__).parents[1] / "infrastructure/variables.tf").read_text()
        self.assertIn('default     = {}', variables)


if __name__ == "__main__":
    unittest.main()
