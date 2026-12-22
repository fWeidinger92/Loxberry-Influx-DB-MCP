#!/usr/bin/env bash
# Lifecycle test of the LoxBerry hook scripts: install -> configure -> upgrade -> uninstall.
#
# Runs the real hook scripts against a fake LoxBerry tree. System commands (systemctl, a2enconf,
# apache2ctl, useradd, ...) are replaced by stubs that record their calls. The Python environment
# is created for real (python3 -m venv is mapped to 'uv venv --seed' if python3-venv is missing)
# and dependencies are installed from requirements.lock unless IMCP_SKIP_PIP=1.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
# IMCP_ZIP=<plugin zip> tests the built package instead of the working tree.
SRC="$REPO"
if [ -n "${IMCP_ZIP:-}" ]; then
  mkdir -p "$T/unzipped" && python3 -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$IMCP_ZIP" "$T/unzipped"
  SRC="$(find "$T/unzipped" -mindepth 1 -maxdepth 1 -type d | head -1)"
  chmod +x "$SRC"/*.sh "$SRC/uninstall/uninstall" "$SRC/bin/influxdbmcp-cli" "$SRC/bin/fix-permissions.sh"
  echo "# testing package $IMCP_ZIP"
fi
LB="$T/opt/loxberry"
STUB="$T/stubs"
CALLS="$T/calls.log"
mkdir -p "$LB" "$STUB" "$T/systemd" "$T/apache/conf-available" "$T/apache/conf-enabled"
: > "$CALLS"
FAILS=0

stub() { printf '#!/usr/bin/env bash\necho "%s $*" >> "%s"\n%s\n' "$1" "$CALLS" "${2:-exit 0}" > "$STUB/$1"; chmod +x "$STUB/$1"; }
stub systemctl 'case "$1" in is-active) exit ${SYSTEMCTL_ACTIVE:-0};; *) exit 0;; esac'
stub a2enmod
stub a2enconf "ln -sf ../conf-available/\$2.conf \"$T/apache/conf-enabled/\$2.conf\""
stub a2disconf "rm -f \"$T/apache/conf-enabled/\$2.conf\""
stub apache2ctl 'exit ${APACHE_FAIL:-0}'
stub useradd "touch \"$T/user_exists\""
stub userdel "rm -f \"$T/user_exists\""
stub chown
stub runuser 'while [ "$1" != "--" ]; do shift; done; shift; exec "$@"'
cat > "$STUB/id" <<EOF
#!/usr/bin/env bash
if [ "\$1" = "-u" ] && [ "\${2:-}" = "influxdbmcp" ]; then [ -f "$T/user_exists" ] && echo 990 && exit 0; exit 1; fi
exec /usr/bin/id "\$@"
EOF
cat > "$STUB/python3" <<'EOF'
#!/usr/bin/env bash
if [ "$1" = "-m" ] && [ "$2" = "venv" ] && ! /usr/bin/python3 -c 'import ensurepip' 2>/dev/null; then
  shift 2; exec "${UV:-$HOME/.local/bin/uv}" venv --seed -q --python /usr/bin/python3 "$@"
fi
exec /usr/bin/python3 "$@"
EOF
chmod +x "$STUB/id" "$STUB/python3"

export PATH="$STUB:$PATH" IMCP_SYSTEMD_DIR="$T/systemd" IMCP_APACHE_DIR="$T/apache" IMCP_START_WAIT=0 IMCP_TEST=1
IMCP_OWNER="$(id -un)"
export IMCP_OWNER

check() { if eval "$2"; then echo "ok   - $1"; else echo "FAIL - $1"; FAILS=$((FAILS + 1)); fi; }

# Simulate the LoxBerry installer for one plugin version.
lb_install() {
  local version="$1" upgrade="$2" zr="$T/zip-$1"
  rm -rf "$zr"; mkdir -p "$zr"
  (cd "$SRC" && cp -r plugin.cfg preroot.sh preinstall.sh postinstall.sh preupgrade.sh postupgrade.sh postroot.sh \
     bin config templates webfrontend uninstall dpkg sudoers icons "$zr/")
  rm -rf "$zr/bin/venv"
  find "$zr" -name __pycache__ -type d -prune -exec rm -rf {} +
  local args=(tmp123 influxdbmcp influxdbmcp "$version" "$LB" "$zr")
  bash "$zr/preroot.sh" "${args[@]}"
  if [ "$upgrade" = 1 ]; then bash "$zr/preupgrade.sh" "${args[@]}"; fi
  rm -rf "$LB/bin/plugins/influxdbmcp" "$LB/config/plugins/influxdbmcp" "$LB/data/plugins/influxdbmcp" \
         "$LB/templates/plugins/influxdbmcp" "$LB/webfrontend/htmlauth/plugins/influxdbmcp"
  bash "$zr/preinstall.sh" "${args[@]}"
  mkdir -p "$LB/bin/plugins" "$LB/config/plugins" "$LB/data/plugins/influxdbmcp" "$LB/templates/plugins" \
           "$LB/webfrontend/htmlauth/plugins" "$LB/log/plugins/influxdbmcp" "$LB/data/system/uninstall"
  cp -r "$zr/bin" "$LB/bin/plugins/influxdbmcp"
  cp -r "$zr/config" "$LB/config/plugins/influxdbmcp"
  cp -r "$zr/templates" "$LB/templates/plugins/influxdbmcp"
  cp -r "$zr/webfrontend/htmlauth" "$LB/webfrontend/htmlauth/plugins/influxdbmcp"
  cp "$zr/uninstall/uninstall" "$LB/data/system/uninstall/influxdbmcp"
  bash "$zr/postinstall.sh" "${args[@]}"
  if [ "$upgrade" = 1 ]; then bash "$zr/postupgrade.sh" "${args[@]}"; fi
  bash "$zr/postroot.sh" "${args[@]}"
}

echo "# install"
lb_install 0.1.0 0 > "$T/install.log" 2>&1 || { cat "$T/install.log"; exit 1; }
PB="$LB/bin/plugins/influxdbmcp"
PC="$LB/config/plugins/influxdbmcp"
UNIT="$T/systemd/influxdbmcp.service"
check "venv created" "[ -x '$PB/venv/bin/python' ]"
if [ -z "${IMCP_SKIP_PIP:-}" ]; then
  check "dependencies importable" "PYTHONPATH='$PB' '$PB/venv/bin/python' -c 'import influxdbmcp.server, mcp, yaml'"
  check "initial settings created" "[ -f '$PC/settings.json' ]"
  check "CLI wrapper derives LoxBerry home from its location" "env -u LBHOMEDIR bash '$PB/influxdbmcp-cli' settings-get </dev/null | grep -q '$PC'"
fi
check "unit rendered" "grep -q '^ExecStart=$PB/venv/bin/python -m influxdbmcp serve' '$UNIT'"
check "unit uses dedicated account" "grep -q '^User=influxdbmcp' '$UNIT'"
check "no unresolved placeholders" "! grep -q '@[A-Z_]*@' '$UNIT' '$T/apache/conf-available/influxdbmcp.conf'"
check "apache conf rendered" "grep -q 'ProxyPass \"http://127.0.0.1:8766/mcp\"' '$T/apache/conf-available/influxdbmcp.conf'"
check "apache conf enabled" "[ -L '$T/apache/conf-enabled/influxdbmcp.conf' ]"
check "proxy modules enabled" "grep -q 'a2enmod -q proxy proxy_http headers' '$CALLS'"
check "service enabled+started" "grep -q 'systemctl enable influxdbmcp.service' '$CALLS' && grep -q 'systemctl restart influxdbmcp.service' '$CALLS'"
check "apache reloaded" "grep -q 'systemctl reload apache2' '$CALLS'"
check "account created" "[ -f '$T/user_exists' ]"
if command -v systemd-analyze >/dev/null 2>&1; then
  systemd-analyze verify "$UNIT" > "$T/verify.log" 2>&1 || true
  check "systemd-analyze: no unknown or invalid directives" "! grep -Ei 'unknown (key|lvalue|section)|invalid|failed to parse' '$T/verify.log'"
fi

echo "# configure (simulating the web UI)"
cat > "$PC/settings.json" <<'EOF'
{"version": 1, "influx": {"host": "influx.example", "database": "stats4lox", "username": "mcp_readonly"}, "mcp": {"enabled": true}}
EOF
echo '{"influx_password": "s3cret"}' > "$PC/secrets.json"
echo '{"version": 1, "tokens": [{"id": "a1", "name": "vscode", "hash": "abc", "created": "x", "prefix": "imcp_x"}]}' > "$PC/tokens.json"
printf 'version: 1\nbuilding: {name: Testhaus}\nrooms: [{id: wz, name: Wohnzimmer}]\n' > "$PC/building.yaml"
printf 'version: 1\nseries: [{measurement: Wohnzimmer Temperatur, field: Default, mapping_status: confirmed}]\n' > "$PC/measurements.yaml"
echo "-----BEGIN CERTIFICATE-----" > "$PC/ca.crt"
mkdir -p "$LB/data/plugins/influxdbmcp/state" && echo '{"tool_calls": 5}' > "$LB/data/plugins/influxdbmcp/state/status.json"
sums_before="$(cd "$PC" && sha256sum settings.json secrets.json tokens.json building.yaml measurements.yaml ca.crt)"

echo "# upgrade"
: > "$CALLS"
lb_install 0.1.1 1 > "$T/upgrade.log" 2>&1 || { cat "$T/upgrade.log"; exit 1; }
sums_after="$(cd "$PC" && sha256sum settings.json secrets.json tokens.json building.yaml measurements.yaml ca.crt)"
check "config preserved on upgrade" "[ \"\$sums_before\" = \"\$sums_after\" ]"
check "state preserved on upgrade" "grep -q tool_calls '$LB/data/plugins/influxdbmcp/state/status.json'"
check "backup cleaned" "[ ! -d '$T/zip-0.1.1/.influxdbmcp-upgrade' ]"
check "service stopped before upgrade" "grep -q 'systemctl stop influxdbmcp.service' '$CALLS'"
check "service restarted after upgrade" "grep -q 'systemctl restart influxdbmcp.service' '$CALLS'"

echo "# apache configtest failure is rolled back"
: > "$CALLS"
set +e
APACHE_FAIL=1 bash "$T/zip-0.1.1/postroot.sh" tmp influxdbmcp influxdbmcp 0.1.1 "$LB" "$T/zip-0.1.1" > "$T/fail.log" 2>&1
rc=$?
set -e
check "postroot reports error" "[ $rc -eq 1 ]"
check "broken proxy conf removed" "[ ! -e '$T/apache/conf-available/influxdbmcp.conf' ] && [ ! -L '$T/apache/conf-enabled/influxdbmcp.conf' ]"
check "apache not reloaded with broken conf" "! grep -q 'systemctl reload apache2' '$CALLS'"
bash "$T/zip-0.1.1/postroot.sh" tmp influxdbmcp influxdbmcp 0.1.1 "$LB" "$T/zip-0.1.1" > /dev/null 2>&1

echo "# disabled service is not started"
: > "$CALLS"
python3 - "$PC/settings.json" <<'EOF'
import json, sys
p = sys.argv[1]; d = json.load(open(p)); d["mcp"]["enabled"] = False; json.dump(d, open(p, "w"))
EOF
bash "$T/zip-0.1.1/postroot.sh" tmp influxdbmcp influxdbmcp 0.1.1 "$LB" "$T/zip-0.1.1" > /dev/null 2>&1
check "disabled service not restarted" "! grep -q 'systemctl restart influxdbmcp.service' '$CALLS'"

echo "# uninstall"
: > "$CALLS"
env -u LBHOMEDIR bash "$LB/data/system/uninstall/influxdbmcp" tmp influxdbmcp influxdbmcp 0.1.1 "" "" > "$T/uninstall.log" 2>&1
check "unit removed" "[ ! -e '$UNIT' ]"
check "apache conf removed" "[ ! -e '$T/apache/conf-available/influxdbmcp.conf' ] && [ ! -L '$T/apache/conf-enabled/influxdbmcp.conf' ]"
check "service disabled" "grep -q 'systemctl disable --now influxdbmcp.service' '$CALLS'"
check "account removed" "[ ! -f '$T/user_exists' ]"
check "proxy modules left enabled" "! grep -q a2dismod '$CALLS'"
check "nothing else touched" "! grep -Eiq 'influxd |influxdb.service|stats4lox|grafana' '$CALLS'"

echo "# $FAILS failure(s)"
exit $FAILS
