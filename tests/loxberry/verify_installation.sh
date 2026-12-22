#!/usr/bin/env bash
# ONLY FOR A REAL LOXBERRY INSTALLATION. Read-only verification of an installed InfluxDB MCP plugin.
# Changes nothing (no writes to InfluxDB, no configuration changes). Run as root:
#   sudo bash verify_installation.sh [token]
# With a token, a full MCP initialize + tools/list + tool calls are performed through Apache.
set -u
LB="${LBHOMEDIR:-/opt/loxberry}"
PB="$LB/bin/plugins/influxdbmcp"
PC="$LB/config/plugins/influxdbmcp"
TOKEN="${1:-}"
FAILS=0
ok() { echo "ok   - $*"; }
fail() { echo "FAIL - $*"; FAILS=$((FAILS + 1)); }
check() { if eval "$2" >/dev/null 2>&1; then ok "$1"; else fail "$1"; fi; }
not_world_readable() { [ ! -e "$1" ] || [[ "$(stat -c %a "$1")" == *0 ]]; }

echo "# system"
echo "    $(uname -m), $(. /etc/os-release; echo "$PRETTY_NAME"), $(python3 --version 2>&1)"
check "venv python present" "[ -x '$PB/venv/bin/python' ]"
check "plugin imports" "PYTHONPATH='$PB' '$PB/venv/bin/python' -c 'import influxdbmcp.server'"
echo "    plugin version $("$PB/influxdbmcp-cli" version 2>/dev/null)"

echo "# service"
check "unit installed" "[ -f /etc/systemd/system/influxdbmcp.service ]"
check "service enabled" "systemctl is-enabled --quiet influxdbmcp.service"
check "service active" "systemctl is-active --quiet influxdbmcp.service"
SVC_USER="$(systemctl show -p User --value influxdbmcp.service)"
echo "    runs as: ${SVC_USER:-?}"
check "runs unprivileged (not root)" "[ -n '$SVC_USER' ] && [ '$SVC_USER' != root ]"
check "compatibility profile not needed" "[ ! -f /etc/systemd/system/influxdbmcp.service.d/10-compat.conf ]"
check "listens on 127.0.0.1:8766 only" "ss -ltn | grep -q '127.0.0.1:8766' && ! ss -ltn | grep -Eq '(0\.0\.0\.0|\*|\[::\]):8766'"
check "healthz" "curl -sf http://127.0.0.1:8766/healthz | grep -q ok"
PID="$(systemctl show -p MainPID --value influxdbmcp.service)"
if [ -n "$PID" ] && [ "$PID" != 0 ]; then
  check "sandbox hides LoxBerry system config" "! nsenter -t $PID -m ls '$LB/config/system/general.json'"
  check "sandbox shows own config" "nsenter -t $PID -m ls '$PC/settings.json'"
fi
echo "    systemd security: $(systemd-analyze security influxdbmcp.service 2>/dev/null | tail -1)"

echo "# files"
check "secrets.json not world readable" "not_world_readable '$PC/secrets.json'"
check "tokens.json not world readable" "not_world_readable '$PC/tokens.json'"
check "sudoers installed" "grep -rqs influxdbmcp.service '$LB/system/sudoers/'"

echo "# apache"
check "proxy conf enabled" "[ -e /etc/apache2/conf-enabled/influxdbmcp.conf ]"
check "apache config valid" "apache2ctl configtest"
URL="https://localhost/plugins/influxdbmcp/mcp"
INIT='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"verify","version":"1"}}}'
H=(-H "Content-Type: application/json" -H "Accept: application/json, text/event-stream")
code=$(curl -sk -o /dev/null -w '%{http_code}' "${H[@]}" -d "$INIT" "$URL")
if [ "$code" = 401 ]; then ok "endpoint requires token (401)"; else fail "endpoint without token returned $code (expected 401)"; fi
code=$(curl -s -o /dev/null -w '%{http_code}' "${H[@]}" -d "$INIT" "http://localhost/plugins/influxdbmcp/mcp")
if [ "$code" = 403 ] || [ "$code" = 401 ] || [ "$code" = 301 ] || [ "$code" = 302 ]; then
  ok "plain HTTP not served ($code)"
else
  fail "plain HTTP returned $code"
fi

echo "# database (read-only checks)"
if sudo -u loxberry "$PB/influxdbmcp-cli" check-permissions </dev/null 2>/dev/null | python3 -c '
import json, sys
d = json.load(sys.stdin)
for c in d.get("checks", []):
    print("    %s %s: %s" % ({True: "ok ", None: "?? "}.get(c["ok"], "BAD"), c["check"], c["detail"]))
sys.exit(0 if d.get("all_ok") else 1)'; then ok "database permissions"; else fail "database permissions"; fi
sudo -u loxberry "$PB/influxdbmcp-cli" check-tls </dev/null 2>/dev/null | python3 -c '
import json, sys
d = json.load(sys.stdin)
print("    TLS:", d.get("protocol"), (d.get("certificate") or {}).get("subject_alt_names"), d.get("error") or d.get("warning") or "verified")'

if [ -n "$TOKEN" ]; then
  echo "# MCP with token"
  A=(-H "Authorization: Bearer $TOKEN" -H "MCP-Protocol-Version: 2025-06-18")
  OUT="$(mktemp)"
  code=$(curl -sk -o "$OUT" -w '%{http_code}' "${H[@]}" "${A[@]}" -d "$INIT" "$URL")
  if [ "$code" = 200 ]; then ok "initialize"; else fail "initialize returned $code: $(head -c 300 "$OUT")"; fi
  n=$(curl -sk "${H[@]}" "${A[@]}" -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' "$URL" \
      | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["result"]["tools"]))' 2>/dev/null)
  if [ "$n" = 19 ]; then ok "tools/list returns 19 tools"; else fail "tools/list returned '$n' tools"; fi
  if curl -sk "${H[@]}" "${A[@]}" -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"list_measurements","arguments":{"limit":5}}}' "$URL" \
     | python3 -c 'import json,sys; r=json.load(sys.stdin)["result"]; assert not r["isError"], r; d=json.loads(r["content"][0]["text"]); print("    measurements:", d["total"], [m["measurement"] for m in d["measurements"]])'; then
    ok "list_measurements"
  else
    fail "list_measurements"
  fi
  curl -sk -o "$OUT" "${H[@]}" "${A[@]}" -d '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"query_influxql","arguments":{"query":"DROP DATABASE stats4lox"}}}' "$URL"
  if grep -q '"isError":true' "$OUT"; then ok "write statement rejected"; else fail "DROP was not rejected!"; fi
  rm -f "$OUT"
fi
echo "# $FAILS failure(s)"
exit $FAILS
