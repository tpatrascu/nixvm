import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("ubuntu_vm", Path(__file__).parents[1] / "scripts/ubuntu_vm.py")
ubuntu_vm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ubuntu_vm)


class HostPackageTests(unittest.TestCase):
    def install_commands(self, installed, candidate):
        def query(args, **kwargs):
            if args[0] == "dpkg-query":
                return subprocess.CompletedProcess(args, 0 if args[-1] in installed else 1,
                                                   "ii " if args[-1] in installed else "", "")
            return subprocess.CompletedProcess(args, 0, f"  Candidate: {candidate}\n", "")

        with patch.object(ubuntu_vm, "host_os_release", return_value={"ID": "ubuntu"}), \
             patch.object(ubuntu_vm.shutil, "which", return_value="/usr/bin/apt-get"), \
             patch.object(ubuntu_vm.os, "geteuid", return_value=0), \
             patch.object(ubuntu_vm, "HOST_APT_PACKAGES", ["qemu-system-x86"]), \
             patch.object(ubuntu_vm.subprocess, "run", side_effect=query), \
             patch.object(ubuntu_vm, "run") as run:
            ubuntu_vm.install_missing_host_packages()
        return [call.args[0] for call in run.call_args_list]

    def test_existing_variants_are_kept(self):
        for package in ("qemu-system-x86", "qemu-system-x86-hwe"):
            with self.subTest(package=package):
                self.assertEqual(self.install_commands({package}, "1.0"), [])

    def test_prefers_hwe_when_available(self):
        self.assertIn(["apt-get", "install", "-y", "qemu-system-x86-hwe"],
                      self.install_commands(set(), "1.0"))

    def test_falls_back_when_hwe_unavailable(self):
        self.assertIn(["apt-get", "install", "-y", "qemu-system-x86"],
                      self.install_commands(set(), "(none)"))
