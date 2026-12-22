#!/usr/bin/env bash
# Local UI development harness (NOT part of the plugin package).
# Builds a fake LoxBerry tree that links to this repository, then serves the plugin pages with
# PHP's built-in web server and stub LoxBerry SDK files.
#
# Usage: tools/dev-ui.sh <php-binary> <venv-dir> [port] [settings.json] [secrets.json]
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PHP="$1"
VENV="$2"
PORT="${3:-8099}"
LB="${DEV_LBHOMEDIR:-$HOME/.cache/imcp-devlb}"
mkdir -p "$LB/bin/plugins/influxdbmcp" "$LB/config/plugins/influxdbmcp" "$LB/data/plugins/influxdbmcp/state" \
         "$LB/log/plugins/influxdbmcp" "$LB/templates/plugins" "$LB/webfrontend/htmlauth/plugins"
ln -sfn "$REPO/bin/influxdbmcp" "$LB/bin/plugins/influxdbmcp/influxdbmcp"
ln -sfn "$VENV" "$LB/bin/plugins/influxdbmcp/venv"
ln -sfn "$REPO/templates" "$LB/templates/plugins/influxdbmcp"
ln -sfn "$REPO/webfrontend/htmlauth" "$LB/webfrontend/htmlauth/plugins/influxdbmcp"
[ -n "${4:-}" ] && cp "$4" "$LB/config/plugins/influxdbmcp/settings.json"
[ -n "${5:-}" ] && cp "$5" "$LB/config/plugins/influxdbmcp/secrets.json"
export DEV_LBHOMEDIR="$LB" DEV_PLUGIN_CFG="$REPO/plugin.cfg"
echo "Serving http://localhost:$PORT/index.php (fake LoxBerry at $LB)"
exec "$PHP" -n -d "include_path=.:$REPO/tools/dev-loxberry" -d display_errors=stderr \
  -S "0.0.0.0:$PORT" -t "$LB/webfrontend/htmlauth/plugins/influxdbmcp"
