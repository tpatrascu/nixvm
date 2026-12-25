#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
python3 -m py_compile "$ROOT/uvm" "$ROOT/scripts/ubuntu_vm.py" "$ROOT/scripts/ubuntu_guest.py" "$ROOT/scripts/mitmproxy_policy.py" "$ROOT/scripts/ssh_forward.py" "$ROOT"/tests/*.py
tofu -chdir="$ROOT/infrastructure" fmt -check
tofu -chdir="$ROOT/infrastructure" validate
