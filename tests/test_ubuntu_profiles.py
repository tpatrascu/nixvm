import importlib.util
from importlib.machinery import SourceFileLoader
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

wrapper_path = Path(__file__).parents[1] / "uvm"
spec = importlib.util.spec_from_loader("ubuntu_vm_wrapper", SourceFileLoader("ubuntu_vm_wrapper", str(wrapper_path)))
ubuntu_vm_wrapper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ubuntu_vm_wrapper)


class ProfileSelectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.infra = self.root / "infrastructure"
        self.infra.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_vm_name_selector_is_removed_from_command_arguments(self):
        name, command = ubuntu_vm_wrapper.extract_name(["up", "-n", "workvm", "-no-color"])
        self.assertEqual(name, "workvm")
        self.assertEqual(command, ["up", "-no-color"])

    def test_variable_arguments_force_name_from_selected_file(self):
        profile_file = self.infra / "workvm.tfvars"
        profile_file.touch()
        with patch.object(ubuntu_vm_wrapper, "ROOT", self.root), \
             patch.object(ubuntu_vm_wrapper, "INFRA", self.infra), \
             patch.dict(os.environ, {"UBUNTUVM_VAR_FILE": ""}):
            variables, operation = ubuntu_vm_wrapper.split_arguments([
                "-var-file", str(profile_file), "-lock-timeout=10s"
            ], "workvm")
        self.assertEqual(variables, [f"-var-file={profile_file}", "-var=name=workvm"])
        self.assertEqual(operation, ["-lock-timeout=10s"])

    def test_invalid_vm_name_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "VM names must be lowercase"):
            ubuntu_vm_wrapper.valid_vm_name("Work VM")

    def test_existing_profile_workspace_is_selected(self):
        with patch.dict(os.environ, {"TF_WORKSPACE": "default", "UBUNTUVM_PROFILE": "default"}), \
             patch.object(ubuntu_vm_wrapper, "run", return_value=SimpleNamespace(stdout="  default\n* workvm\n")) as run:
            ubuntu_vm_wrapper.ensure_workspace("workvm")
            self.assertEqual(os.environ["TF_WORKSPACE"], "workvm")
            self.assertEqual(run.call_args.args[0][-2:], ["select", "workvm"])

    def test_missing_profile_workspace_is_created(self):
        with patch.dict(os.environ, {"TF_WORKSPACE": "default", "UBUNTUVM_PROFILE": "default"}), \
             patch.object(ubuntu_vm_wrapper, "run", return_value=SimpleNamespace(stdout="* default\n")) as run:
            ubuntu_vm_wrapper.ensure_workspace("workvm")
            self.assertEqual(os.environ["TF_WORKSPACE"], "workvm")
            self.assertEqual(run.call_args.args[0][-2:], ["new", "workvm"])

    def test_up_auto_approves_tofu_apply(self):
        with patch.dict(os.environ, {}, clear=False), \
             patch.object(ubuntu_vm_wrapper, "up_ssh_variables", side_effect=lambda variables, _name: variables), \
             patch.object(ubuntu_vm_wrapper, "ensure_workspace"), \
             patch.object(ubuntu_vm_wrapper, "split_arguments", return_value=(
                 ["-var=name=uvm"], ["-lock-timeout=30s"]
             )), \
             patch.object(ubuntu_vm_wrapper, "internal"), \
             patch.object(ubuntu_vm_wrapper, "tofu") as tofu, \
             patch.object(ubuntu_vm_wrapper, "firewall_tests"), \
             patch.object(ubuntu_vm_wrapper, "current_vm_name", return_value="uvm"), \
             patch.object(ubuntu_vm_wrapper, "install_spice_shortcut"):
            ubuntu_vm_wrapper.main(["up", "-lock-timeout=30s"])
        tofu.assert_called_once_with("apply", [
            "-var=name=uvm", "-lock-timeout=30s", "-auto-approve"
        ])

    def test_up_does_not_duplicate_explicit_auto_approve(self):
        with patch.dict(os.environ, {}, clear=False), \
             patch.object(ubuntu_vm_wrapper, "up_ssh_variables", side_effect=lambda variables, _name: variables), \
             patch.object(ubuntu_vm_wrapper, "ensure_workspace"), \
             patch.object(ubuntu_vm_wrapper, "split_arguments", return_value=(
                 ["-var=name=uvm"], ["-auto-approve"]
             )), \
             patch.object(ubuntu_vm_wrapper, "internal"), \
             patch.object(ubuntu_vm_wrapper, "tofu") as tofu, \
             patch.object(ubuntu_vm_wrapper, "firewall_tests"), \
             patch.object(ubuntu_vm_wrapper, "current_vm_name", return_value="uvm"), \
             patch.object(ubuntu_vm_wrapper, "install_spice_shortcut"):
            ubuntu_vm_wrapper.main(["up", "-auto-approve"])
        tofu.assert_called_once_with("apply", ["-var=name=uvm", "-auto-approve"])

    def test_default_profile_persists_and_is_used_when_name_omitted(self):
        default_file = self.root / ".runtime" / ".default-profile"
        with patch.object(ubuntu_vm_wrapper, "DEFAULT_PROFILE_FILE", default_file):
            self.assertEqual(ubuntu_vm_wrapper.read_default_profile(), "uvm")
            ubuntu_vm_wrapper.main(["default", "uvmi"])
            self.assertEqual(default_file.read_text(encoding="utf-8"), "uvmi\n")
            name, command = ubuntu_vm_wrapper.extract_name(["ssh"])
            self.assertEqual(name, "uvmi")
            self.assertEqual(command, ["ssh"])
            # Explicit -n overrides the saved default
            name, command = ubuntu_vm_wrapper.extract_name(["-n", "workvm", "ssh"])
            self.assertEqual(name, "workvm")
            self.assertEqual(command, ["ssh"])

    def test_default_profile_accepts_name_flag_and_rejects_conflicts(self):
        default_file = self.root / ".runtime" / ".default-profile"
        with patch.object(ubuntu_vm_wrapper, "DEFAULT_PROFILE_FILE", default_file):
            ubuntu_vm_wrapper.main(["-n", "uvmm", "default"])
            self.assertEqual(ubuntu_vm_wrapper.read_default_profile(), "uvmm")
            with self.assertRaisesRegex(ValueError, "not both"):
                ubuntu_vm_wrapper.main(["-n", "uvmm", "default", "uvmi"])



if __name__ == "__main__":
    unittest.main()
