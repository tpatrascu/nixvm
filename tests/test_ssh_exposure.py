import importlib.util
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch, call

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ubuntu_vm", ROOT / "scripts/ubuntu_vm.py")
ubuntu_vm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ubuntu_vm)


class SshExposureTests(unittest.TestCase):
    def test_forwarding_without_ufw(self):
        with tempfile.TemporaryDirectory() as directory:
            unit = Path(directory) / "service"
            state = Path(directory) / "state.json"
            config = {"name": "uvm", "ssh_expose_port": 2222,
                      "method": "disabled", "connection": "test"}
            with patch.object(ubuntu_vm, "ssh_exposure_paths", return_value=(unit, state)), \
                 patch.object(ubuntu_vm.shutil, "which", return_value=None), \
                 patch.object(ubuntu_vm, "reconcile_ssh_ufw") as ufw, \
                 patch.object(ubuntu_vm, "run"):
                ubuntu_vm.configure_ssh_exposure(config)
                self.assertFalse(json.loads(state.read_text())["manage_ufw"])
                ubuntu_vm.cleanup_ssh_exposure("uvm")
                ufw.assert_not_called()
                self.assertFalse(unit.exists())
                self.assertFalse(state.exists())

    def test_switch_to_disabled_removes_previous_rule(self):
        with tempfile.TemporaryDirectory() as directory:
            unit = Path(directory) / "service"
            state = Path(directory) / "state.json"
            state.write_text('{"port": 2222}')
            with patch.object(ubuntu_vm, "ssh_exposure_paths", return_value=(unit, state)), \
                 patch.object(ubuntu_vm, "remove_ssh_ufw_rule") as remove, \
                 patch.object(ubuntu_vm, "run"):
                ubuntu_vm.configure_ssh_exposure({"name": "uvm", "ssh_expose_port": 2222,
                                                 "method": "disabled", "connection": "test"})
                remove.assert_called_once_with("uvm")
                self.assertFalse(json.loads(state.read_text())["manage_ufw"])

    def test_existing_rule_is_kept_and_can_be_removed(self):
        rule = ["allow", "in", "from", "0.0.0.0/0", "to", "any", "port", "2222",
                "proto", "tcp", "comment", "uvm-ssh-exposure-uvm"]
        with patch.object(ubuntu_vm, "ssh_ufw_rules", return_value=[rule]), \
             patch.object(ubuntu_vm, "run") as run:
            ubuntu_vm.reconcile_ssh_ufw(["sudo"], "uvm", 2222)
            run.assert_not_called()
            ubuntu_vm.reconcile_ssh_ufw(["sudo"], "uvm", None)
            run.assert_called_once_with(["sudo", "ufw", "--force", "delete", *rule])

    def test_other_vm_rules_are_preserved(self):
        status = "ufw allow 2222/tcp comment 'uvm-ssh-exposure-other'"
        with patch.object(ubuntu_vm, "output", return_value=status):
            self.assertEqual(ubuntu_vm.ssh_ufw_rules([], "uvm"), [])

    def test_exposure_paths_reject_invalid_names(self):
        with self.assertRaises(ValueError):
            ubuntu_vm.ssh_exposure_paths("../other")
