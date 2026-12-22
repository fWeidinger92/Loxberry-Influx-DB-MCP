"""Build the installable LoxBerry plugin ZIP.

Usage: python tools/build_plugin.py [--out dist]

* verifies that plugin.cfg, pyproject.toml and the Python package carry the same version
* includes only files LoxBerry needs (no tests, tools, venvs or caches)
* normalises line endings to LF and sets executable bits for scripts
"""

from __future__ import annotations

import argparse
import configparser
import hashlib
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = ["plugin.cfg", "preroot.sh", "preinstall.sh", "preupgrade.sh", "postinstall.sh", "postupgrade.sh",
           "postroot.sh", "LICENSE", "README.md", "CHANGELOG.md", "bin", "config", "templates", "webfrontend",
           "uninstall", "dpkg", "sudoers", "icons"]
EXCLUDE_PARTS = {"__pycache__", "venv", ".venv", ".pytest_cache", ".ruff_cache"}
EXECUTABLE = {"preroot.sh", "preinstall.sh", "preupgrade.sh", "postinstall.sh", "postupgrade.sh", "postroot.sh",
              "uninstall/uninstall", "bin/influxdbmcp-cli", "bin/fix-permissions.sh", "bin/system/common.sh"}
BINARY_SUFFIXES = {".png", ".jpg", ".ico", ".zip"}


def versions() -> dict[str, str]:
    cfg = configparser.ConfigParser()
    cfg.read(ROOT / "plugin.cfg", encoding="utf-8")
    init = (ROOT / "bin" / "influxdbmcp" / "__init__.py").read_text(encoding="utf-8")
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return {
        "plugin.cfg": cfg["PLUGIN"]["VERSION"],
        "__init__.py": re.search(r'__version__ = "([^"]+)"', init).group(1),
        "pyproject.toml": re.search(r'^version = "([^"]+)"', pyproject, re.M).group(1),
    }


def files() -> list[Path]:
    out: list[Path] = []
    for item in INCLUDE:
        p = ROOT / item
        if p.is_file():
            out.append(p)
        elif p.is_dir():
            out.extend(f for f in sorted(p.rglob("*")) if f.is_file() and not EXCLUDE_PARTS & set(f.relative_to(ROOT).parts))
        else:
            raise SystemExit(f"Missing required path: {item}")
    return out


def build(out_dir: Path) -> Path:
    v = versions()
    if len(set(v.values())) != 1:
        raise SystemExit(f"Version mismatch: {v}")
    version = v["plugin.cfg"]
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"loxberry-plugin-influxdbmcp-{version}.zip"
    prefix = f"influxdbmcp-{version}/"
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files():
            rel = f.relative_to(ROOT).as_posix()
            data = f.read_bytes()
            if f.suffix.lower() not in BINARY_SUFFIXES:
                data = data.replace(b"\r\n", b"\n")
                # LoxBerry's installer warns about hardcoded home paths ("HARDCODED PATH'S").
                if b"/opt/" + b"loxberry" in data:
                    raise SystemExit(f"Hardcoded LoxBerry path in {rel} - derive it from LBHOMEDIR instead")
            info = zipfile.ZipInfo(prefix + rel, date_time=(2026, 1, 1, 0, 0, 0))
            mode = 0o755 if rel in EXECUTABLE else 0o644
            info.external_attr = (0o100000 | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    (target.with_suffix(".zip.sha256")).write_text(f"{digest}  {target.name}\n", encoding="utf-8")
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "dist"))
    args = parser.parse_args()
    target = build(Path(args.out))
    with zipfile.ZipFile(target) as zf:
        names = zf.namelist()
    print(f"Built {target} ({target.stat().st_size // 1024} KiB, {len(names)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
