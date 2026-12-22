"""Runs the bash based installer lifecycle test (tests/shell/test_lifecycle.sh).

On Windows it is executed through WSL. Requires network access for the pip install from
requirements.lock (set IMCP_SKIP_PIP=1 to skip dependency installation).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.shell
ROOT = Path(__file__).resolve().parents[1]


def _bash() -> list[str] | None:
    if os.name == "nt":
        if shutil.which("wsl"):
            return ["wsl", "-e", "bash"]
        return None
    return ["bash"] if shutil.which("bash") else None


@pytest.mark.skipif(not os.environ.get("INFLUXDBMCP_SHELL_TESTS"), reason="set INFLUXDBMCP_SHELL_TESTS=1")
def test_install_upgrade_uninstall_lifecycle():
    bash = _bash()
    if bash is None:
        pytest.skip("bash not available")
    script = "tests/shell/test_lifecycle.sh"
    proc = subprocess.run([*bash, script], cwd=ROOT, capture_output=True, text=True, timeout=900, check=False)
    print(proc.stdout[-5000:], proc.stderr[-2000:])
    assert proc.returncode == 0, proc.stdout[-3000:]
    assert "FAIL" not in proc.stdout
