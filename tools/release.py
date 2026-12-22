"""Release helpers.

  python tools/release.py bump 0.2.0            # set version in plugin.cfg, pyproject.toml, __init__.py, CHANGELOG.md
  python tools/release.py cfg 0.2.0             # write release.cfg AND prerelease.cfg (stable release)
  python tools/release.py cfg 0.3.0-beta.1      # write prerelease.cfg only (version contains '-')

LoxBerry's plugin auto-update downloads release.cfg / prerelease.cfg (URLs from plugin.cfg), compares VERSION
with the installed version and installs ARCHIVEURL, which must be the direct ZIP download of the GitHub release.
"""

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_URL = "https://github.com/fWeidinger92/Loxberry-Influx-DB-MCP"
SEMVER = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")


def _sub(path: Path, pattern: str, repl: str, count: int = 1) -> None:
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(pattern, repl, text, count=count, flags=re.M)
    if n == 0:
        raise SystemExit(f"Pattern not found in {path.name}: {pattern}")
    path.write_text(new, encoding="utf-8", newline="\n")


def bump(version: str) -> None:
    _sub(ROOT / "plugin.cfg", r"^VERSION=.*$", f"VERSION={version}")
    _sub(ROOT / "pyproject.toml", r'^version = ".*"$', f'version = "{version}"')
    _sub(ROOT / "bin" / "influxdbmcp" / "__init__.py", r'^__version__ = ".*"$', f'__version__ = "{version}"')
    changelog = ROOT / "CHANGELOG.md"
    text = changelog.read_text(encoding="utf-8")
    if f"## [{version}]" not in text:
        marker = text.index("\n## [")
        entry = f"\n## [{version}] - {date.today().isoformat()}\n\n### Changed\n- \n"
        changelog.write_text(text[:marker] + entry + text[marker:], encoding="utf-8", newline="\n")
    print(f"Version set to {version}. Fill in CHANGELOG.md, commit, then: git tag v{version} && git push --tags")


def cfg_text(version: str) -> str:
    asset = f"loxberry-plugin-influxdbmcp-{version}.zip"
    return ("[AUTOUPDATE]\n"
            f"VERSION={version}\n"
            f"ARCHIVEURL={REPO_URL}/releases/download/v{version}/{asset}\n"
            f"INFOURL={REPO_URL}/releases/tag/v{version}\n")


def write_cfg(version: str) -> list[str]:
    files = ["prerelease.cfg"] if "-" in version else ["release.cfg", "prerelease.cfg"]
    for name in files:
        (ROOT / name).write_text(cfg_text(version), encoding="utf-8", newline="\n")
    print("Updated " + ", ".join(files))
    return files


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("bump", "cfg") or not SEMVER.match(argv[1]):
        print(__doc__)
        return 2
    if argv[0] == "bump":
        bump(argv[1])
    else:
        write_cfg(argv[1])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
