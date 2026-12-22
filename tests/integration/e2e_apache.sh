#!/usr/bin/env bash
# End-to-end test: MCP client -> Apache (plugin proxy snippet, HTTP + HTTPS) -> MCP service -> InfluxDB.
#
# Requirements (user space, no root): a running test InfluxDB from setup_influx.sh (workdir $IT),
# an apache2 binary tree ($APACHE_ROOT, e.g. extracted from apache2-bin/libapr debs) and uv.
# Usage: e2e_apache.sh <influx-it-workdir> <apache-root>
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
IT="$1"
AROOT="$2"
UV="${UV:-$HOME/.local/bin/uv}"
W="$(mktemp -d)"
PIDS=()
cleanup() {
  for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null || true; done
  [ -f "$W/httpd.pid" ] && kill "$(cat "$W/httpd.pid")" 2>/dev/null || true
  rm -rf "$W"
}
trap cleanup EXIT
FAILS=0
check() { if eval "$2"; then echo "ok   - $1"; else echo "FAIL - $1"; FAILS=$((FAILS + 1)); fi; }

# --- MCP service in an isolated venv from the lock file
VENV="${E2E_VENV:-$HOME/.cache/imcp-e2e-venv}"
if [ ! -x "$VENV/bin/python" ]; then
  "$UV" venv -q --python /usr/bin/python3 "$VENV"
  "$UV" pip install -q --python "$VENV/bin/python" --require-hashes --only-binary :all: -r "$REPO/bin/requirements.lock"
fi
mkdir -p "$W/config" "$W/state" "$W/log"
export INFLUXDBMCP_CONFIG_DIR="$W/config" INFLUXDBMCP_STATE_DIR="$W/state" INFLUXDBMCP_LOG_DIR="$W/log" PYTHONPATH="$REPO/bin"
cat > "$W/config/settings.json" <<EOF
{"influx": {"scheme": "https", "host": "localhost", "port": 18086, "database": "stats4lox",
            "username": "mcp_readonly", "ca_file": "$IT/ca.crt"},
 "mcp": {"port": 18766, "timezone": "UTC"}}
EOF
echo '{"influx_password": "readonlypw"}' > "$W/config/secrets.json"
TOKEN="$(echo '{"name": "e2e"}' | "$VENV/bin/python" -m influxdbmcp token-create | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')"
"$VENV/bin/python" -m influxdbmcp serve > "$W/service.out" 2>&1 &
PIDS+=($!)

# --- Apache with the plugin snippet (HTTP 18998, HTTPS 18999)
M="$AROOT/usr/lib/apache2/modules"
export LD_LIBRARY_PATH="$AROOT/usr/lib/x86_64-linux-gnu"
sed -e "s#@FOLDER@#influxdbmcp#g;s#@PORT@#18766#g" "$REPO/bin/system/apache-influxdbmcp.conf.in" > "$W/plugin.conf"
cat > "$W/httpd.conf" <<EOF
ServerRoot $W
ServerName localhost
PidFile $W/httpd.pid
Listen 127.0.0.1:18998
Listen 127.0.0.1:18999
LoadModule mpm_event_module $M/mod_mpm_event.so
LoadModule authz_core_module $M/mod_authz_core.so
LoadModule headers_module $M/mod_headers.so
LoadModule proxy_module $M/mod_proxy.so
LoadModule proxy_http_module $M/mod_proxy_http.so
LoadModule socache_shmcb_module $M/mod_socache_shmcb.so
LoadModule ssl_module $M/mod_ssl.so
ErrorLog $W/error.log
<VirtualHost 127.0.0.1:18999>
  SSLEngine on
  SSLCertificateFile $IT/server.crt
  SSLCertificateKeyFile $IT/server.key
</VirtualHost>
Include $W/plugin.conf
EOF
"$AROOT/usr/sbin/apache2" -f "$W/httpd.conf" -k start
for _ in $(seq 1 60); do curl -s -o /dev/null http://127.0.0.1:18766/healthz && break; sleep 0.25; done

URL="https://localhost:18999/plugins/influxdbmcp/mcp"
H=(-H "Content-Type: application/json" -H "Accept: application/json, text/event-stream")
INIT='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"e2e","version":"1"}}}'
CALL='{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get_statistics","arguments":{"series":[{"measurement":"Wohnzimmer Stellwert Ventil"}],"start":"2026-01-05T00:00:00Z","end":"2026-01-12T00:00:00Z"}}}'
code() { curl -s -o "$W/body" -w '%{http_code}' --cacert "$IT/ca.crt" "$@"; }

AUTH=(-H "Authorization: Bearer $TOKEN")
HTTP_URL="http://localhost:18998/plugins/influxdbmcp/mcp"
r=$(code "${H[@]}" -d "$INIT" "$URL"); check "HTTPS without token -> 401 ($r)" "[ $r = 401 ]"
r=$(code "${H[@]}" "${AUTH[@]}" -d "$INIT" "$URL"); check "HTTPS with token -> 200 ($r)" "[ $r = 200 ]"
r=$(code "${H[@]}" "${AUTH[@]}" -H "MCP-Protocol-Version: 2025-06-18" -d "$CALL" "$URL")
check "tool call through proxy returns time-weighted mean ($r)" "[ $r = 200 ] && grep -q '16.66' '$W/body'"
r=$(code "${H[@]}" "${AUTH[@]}" -d "$INIT" "$HTTP_URL"); check "plain HTTP rejected ($r)" "[ $r = 403 ]"
r=$(code "${H[@]}" "${AUTH[@]}" -H "X-InfluxDBMCP-Scheme: https" -d "$INIT" "$HTTP_URL")
check "spoofed scheme header over HTTP still rejected ($r)" "[ $r = 403 ]"
r=$(code "${H[@]}" "${AUTH[@]}" -H "Origin: https://evil.example" -d "$INIT" "$URL"); check "foreign Origin rejected ($r)" "[ $r = 403 ]"
r=$(code "${H[@]}" "${AUTH[@]}" -H "Host: evil.example" -d "$INIT" "$URL"); check "foreign Host rejected ($r)" "[ $r = 421 ]"
check "token never written to logs" "! grep -rq '$TOKEN' '$W/log' '$W/service.out'"
check "password never written to logs" "! grep -rq readonlypw '$W/log' '$W/service.out'"
check "tool call logged" "grep -q 'tool=get_statistics status=ok' '$W/log/service.log'"
echo "# $FAILS failure(s)"
exit $FAILS
