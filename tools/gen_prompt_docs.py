"""Generate docs/PROMPTS.md from bin/influxdbmcp/prompts.py (single source of truth)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

from influxdbmcp import prompts  # noqa: E402


def main() -> int:
    out = [
        "# Beispiel-Prompts / Example prompts",
        "",
        "Diese Prompts stehen in MCP-Clients auch direkt als **MCP-Prompts** zur Verfügung (z. B. in VS Code über",
        "`/` im Chat bzw. in Claude Code über `/mcp__loxberry-influxdb__<name>`). Sie sind auf Englisch formuliert,",
        "der Agent antwortet in der Sprache der Nutzerin bzw. des Nutzers. Die Datei wird mit",
        "`python tools/gen_prompt_docs.py` aus `bin/influxdbmcp/prompts.py` erzeugt – bitte nicht manuell ändern.",
        "",
    ]
    for key, p in prompts.PROMPTS.items():
        args = "`room`, `period`" if key == "room_valve_analysis" else "`period`"
        out += [f"## {p['title']} (`{key}`)", "", p["description"], "", f"Argumente: {args}", "", "```text",
                prompts.render(key, "the last 30 days", "Wohnzimmer" if key == "room_valve_analysis" else ""),
                "```", ""]
    (ROOT / "docs" / "PROMPTS.md").write_text("\n".join(out), encoding="utf-8", newline="\n")
    print("docs/PROMPTS.md written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
