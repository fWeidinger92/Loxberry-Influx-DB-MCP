"""Check that every pinned dependency is available as a binary wheel for the supported platforms.

Uses uv's resolver in dry-run mode (no packages are installed).
Usage: python tools/check_wheels.py
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = ["aarch64-unknown-linux-gnu", "x86_64-unknown-linux-gnu"]
PYTHONS = ["3.11", "3.12", "3.13"]


def main() -> int:
    failures = 0
    for platform in PLATFORMS:
        for py in PYTHONS:
            with tempfile.TemporaryDirectory() as tmp:
                cmd = [sys.executable, "-m", "uv", "pip", "install", "--dry-run", "--target", tmp,
                       "--python-platform", platform, "--python-version", py, "--only-binary", ":all:",
                       "--require-hashes", "--no-deps", "-r", str(ROOT / "bin" / "requirements.lock")]
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            ok = proc.returncode == 0
            failures += not ok
            print(f"{'OK  ' if ok else 'FAIL'} {platform} python{py}")
            if not ok:
                print(proc.stderr.strip()[-1500:])
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
