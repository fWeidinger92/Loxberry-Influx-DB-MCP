#!/usr/bin/env bash
# Shared functions for the LoxBerry lifecycle scripts of the InfluxDB MCP plugin.
#
# LoxBerry passes: $1 temp name, $2 plugin name, $3 plugin folder, $4 version,
#                  $5 LoxBerry home, $6 extracted plugin root.
# Paths of system integration points can be overridden for tests (IMCP_* variables).

SERVICE_NAME="influxdbmcp.service"
SERVICE_ACCOUNT="influxdbmcp"
APACHE_CONF_NAME="influxdbmcp"

imcp_init() {
  PTEMP="${1:-}"
  PNAME="${2:-influxdbmcp}"
  PFOLDER="${3:-influxdbmcp}"
  PVERSION="${4:-}"
  LBHOME="${5:-${LBHOMEDIR:-$(getent passwd loxberry | cut -d: -f6)}}"
  PROOT="${6:-}"
  PBIN="$LBHOME/bin/plugins/$PFOLDER"
  PCONFIG="$LBHOME/config/plugins/$PFOLDER"
  PDATA="$LBHOME/data/plugins/$PFOLDER"
  PLOG="$LBHOME/log/plugins/$PFOLDER"
  PSTATE="$PDATA/state"
  SYSTEMD_DIR="${IMCP_SYSTEMD_DIR:-/etc/systemd/system}"
  APACHE_DIR="${IMCP_APACHE_DIR:-/etc/apache2}"
  if [ -n "$PROOT" ] && [ -d "$PROOT" ] && [ -w "$PROOT" ]; then
    BACKUP_DIR="$PROOT/.influxdbmcp-upgrade"
  else
    BACKUP_DIR="${TMPDIR:-/tmp}/influxdbmcp-upgrade-${PTEMP:-manual}"
  fi
  export LBHOMEDIR="$LBHOME"
}

log_info() { echo "<INFO> $*"; }
log_ok() { echo "<OK> $*"; }
log_warn() { echo "<WARNING> $*"; }
log_err() { echo "<ERROR> $*"; }

# Read a value from settings.json (dot path), printing a default if unavailable.
imcp_setting() {
  local path="$1" default="$2"
  python3 - "$PCONFIG/settings.json" "$path" "$default" <<'EOF' 2>/dev/null || echo "$default"
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    for key in sys.argv[2].split("."):
        data = data[key]
    print(str(data).lower() if isinstance(data, bool) else data)
except Exception:
    print(sys.argv[3])
EOF
}

imcp_python_ok() {
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null
}

# ------------------------------------------------------------------ upgrade backup / restore (loxberry user)

imcp_backup() {
  rm -rf "$BACKUP_DIR"
  mkdir -p "$BACKUP_DIR"
  chmod 700 "$BACKUP_DIR"
  if [ -d "$PCONFIG" ]; then
    cp -a "$PCONFIG" "$BACKUP_DIR/config"
    log_ok "Configuration backed up ($(find "$BACKUP_DIR/config" -type f | wc -l) files)"
  fi
  if [ -d "$PSTATE" ]; then
    cp -a "$PSTATE" "$BACKUP_DIR/state" 2>/dev/null || true
  fi
}

imcp_restore() {
  if [ -d "$BACKUP_DIR/config" ]; then
    mkdir -p "$PCONFIG"
    # Restored user files take precedence over shipped defaults.
    cp -a "$BACKUP_DIR/config/." "$PCONFIG/"
    log_ok "Configuration, building description and measurement metadata restored"
  fi
  if [ -d "$BACKUP_DIR/state" ]; then
    mkdir -p "$PSTATE"
    cp -a "$BACKUP_DIR/state/." "$PSTATE/" 2>/dev/null || true
  fi
}

imcp_cleanup_backup() {
  rm -rf "$BACKUP_DIR"
}

# ------------------------------------------------------------------ python environment (loxberry user)

imcp_setup_venv() {
  local venv="$PBIN/venv"
  if ! imcp_python_ok; then
    log_err "Python >= 3.11 is required (found: $(python3 --version 2>&1))"
    return 2
  fi
  log_info "Creating isolated Python environment in $venv"
  rm -rf "$venv"
  if ! python3 -m venv "$venv"; then
    log_err "Could not create the virtual environment (is python3-venv installed?)"
    return 2
  fi
  if [ -n "${IMCP_SKIP_PIP:-}" ]; then
    log_warn "IMCP_SKIP_PIP set - skipping dependency installation (tests only)"
    return 0
  fi
  log_info "Installing pinned Python dependencies (hash-checked, binary wheels only)"
  if ! "$venv/bin/python" -m pip install --disable-pip-version-check --no-input --no-cache-dir \
      --require-hashes --only-binary=:all: --no-deps -r "$PBIN/requirements.lock"; then
    log_err "Installing Python dependencies failed. Check internet access and the log above."
    return 2
  fi
  if ! PYTHONPATH="$PBIN" "$venv/bin/python" -c 'import influxdbmcp.server' ; then
    log_err "The Python environment is incomplete"
    return 2
  fi
  log_ok "Python environment ready ($("$venv/bin/python" --version 2>&1))"
}

# Pre-fill settings from a detected Stats4Lox installation on first install (no credentials are read).
imcp_initial_settings() {
  if [ -f "$PCONFIG/settings.json" ]; then
    return 0
  fi
  local out
  out="$(cd "$PBIN" && PFOLDER="$PFOLDER" PYTHONPATH="$PBIN" INFLUXDBMCP_CONFIG_DIR="$PCONFIG" "$PBIN/venv/bin/python" - <<'EOF' 2>/dev/null
import json
from influxdbmcp import cli
from influxdbmcp.config import Settings, save_settings
d = cli.cmd_detect({})
s = Settings()
for key in ("scheme", "host", "port", "database"):
    if key in d:
        setattr(s.influx, key, d[key])
s.mcp.public_path = s.mcp.public_path.replace("/influxdbmcp/", "/" + __import__("os").environ.get("PFOLDER", "influxdbmcp") + "/")
save_settings(s)
print("stats4lox" if d.get("stats4lox") else "defaults")
EOF
)" || true
  log_info "Initial settings created (${out:-defaults})"
}

# ------------------------------------------------------------------ system integration (root)

imcp_ensure_account() {
  if id -u "$SERVICE_ACCOUNT" >/dev/null 2>&1; then
    return 0
  fi
  local nologin=/usr/sbin/nologin
  [ -x "$nologin" ] || nologin=/bin/false
  if useradd --system --user-group --no-create-home --home-dir /nonexistent --shell "$nologin" "$SERVICE_ACCOUNT"; then
    log_ok "Created unprivileged system account '$SERVICE_ACCOUNT'"
  else
    log_warn "Could not create system account '$SERVICE_ACCOUNT'"
  fi
}

# Decide which account runs the service: the dedicated account if it can access the program files.
imcp_service_user() {
  if id -u "$SERVICE_ACCOUNT" >/dev/null 2>&1 && \
     runuser -u "$SERVICE_ACCOUNT" -- test -x "$PBIN/venv/bin/python" 2>/dev/null && \
     runuser -u "$SERVICE_ACCOUNT" -- test -r "$PBIN/influxdbmcp/server.py" 2>/dev/null; then
    echo "$SERVICE_ACCOUNT"
  else
    echo "loxberry"
  fi
}

imcp_render() {
  # imcp_render <template> <target> ; substitutes @VARS@
  local user="$SVC_USER" group="$SVC_USER"
  sed -e "s#@LBHOMEDIR@#$LBHOME#g" \
      -e "s#@BIN_DIR@#$PBIN#g" \
      -e "s#@CONFIG_DIR@#$PCONFIG#g" \
      -e "s#@STATE_DIR@#$PSTATE#g" \
      -e "s#@LOG_DIR@#$PLOG#g" \
      -e "s#@FOLDER@#$PFOLDER#g" \
      -e "s#@PORT@#$MCP_PORT#g" \
      -e "s#@SERVICE_USER@#$user#g" \
      -e "s#@SERVICE_GROUP@#$group#g" \
      "$1" > "$2.tmp"
  mv "$2.tmp" "$2"
}

imcp_fix_permissions() {
  SERVICE_USER="$SVC_USER" INFLUXDBMCP_CONFIG_DIR="$PCONFIG" INFLUXDBMCP_STATE_DIR="$PSTATE" \
    INFLUXDBMCP_LOG_DIR="$PLOG" "$PBIN/fix-permissions.sh"
}

imcp_install_service() {
  MCP_PORT="$(imcp_setting mcp.port 8766)"
  SVC_USER="$(imcp_service_user)"
  if [ "$SVC_USER" != "$SERVICE_ACCOUNT" ]; then
    log_warn "Dedicated account cannot access $PBIN - running the service as 'loxberry' (still sandboxed)"
  fi
  chmod 755 "$PBIN/fix-permissions.sh" "$PBIN/influxdbmcp-cli" 2>/dev/null || true
  imcp_fix_permissions
  imcp_render "$PBIN/system/influxdbmcp.service.in" "$SYSTEMD_DIR/$SERVICE_NAME"
  chmod 644 "$SYSTEMD_DIR/$SERVICE_NAME"
  systemctl daemon-reload
  log_ok "systemd unit installed ($SYSTEMD_DIR/$SERVICE_NAME, user $SVC_USER, port $MCP_PORT)"
}

imcp_install_apache() {
  local avail="$APACHE_DIR/conf-available/$APACHE_CONF_NAME.conf"
  MCP_PORT="${MCP_PORT:-$(imcp_setting mcp.port 8766)}"
  imcp_render "$PBIN/system/apache-influxdbmcp.conf.in" "$avail"
  chmod 644 "$avail"
  a2enmod -q proxy proxy_http headers >/dev/null || log_warn "a2enmod failed"
  a2enconf -q "$APACHE_CONF_NAME" >/dev/null || log_warn "a2enconf failed"
  if apache2ctl configtest >/dev/null 2>&1; then
    systemctl reload apache2 || log_warn "Apache reload failed"
    log_ok "Apache reverse proxy enabled for /plugins/$PFOLDER/mcp"
  else
    log_err "Apache configuration test failed - reverting the plugin's proxy configuration"
    a2disconf -q "$APACHE_CONF_NAME" >/dev/null 2>&1 || true
    rm -f "$avail"
    apache2ctl configtest >/dev/null 2>&1 && systemctl reload apache2
    return 1
  fi
}

imcp_start_service() {
  if [ "$(imcp_setting mcp.enabled true)" != "true" ]; then
    systemctl disable "$SERVICE_NAME" >/dev/null 2>&1 || true
    log_info "MCP service is disabled in the settings - not started"
    return 0
  fi
  systemctl enable "$SERVICE_NAME" >/dev/null 2>&1 || log_warn "Could not enable $SERVICE_NAME"
  systemctl restart "$SERVICE_NAME" || true
  sleep "${IMCP_START_WAIT:-4}"
  if systemctl is-active --quiet "$SERVICE_NAME"; then
    log_ok "MCP service is running"
    return 0
  fi
  # Some kernels/containers do not support all sandboxing options: fall back to a compatible profile.
  if systemctl status "$SERVICE_NAME" 2>&1 | grep -qE "226/NAMESPACE|status=226|Failed to set up mount namespacing"; then
    log_warn "Sandbox mount namespacing not supported - enabling compatibility profile"
    mkdir -p "$SYSTEMD_DIR/$SERVICE_NAME.d"
    cp "$PBIN/system/compat.conf" "$SYSTEMD_DIR/$SERVICE_NAME.d/10-compat.conf"
    systemctl daemon-reload
    systemctl restart "$SERVICE_NAME" || true
    sleep "${IMCP_START_WAIT:-4}"
    systemctl is-active --quiet "$SERVICE_NAME" && { log_ok "MCP service is running (compatibility profile)"; return 0; }
  fi
  log_warn "MCP service is not running yet. Complete the database settings in the plugin web interface."
  return 0
}

imcp_remove_system_integration() {
  systemctl disable --now "$SERVICE_NAME" >/dev/null 2>&1 || true
  rm -f "$SYSTEMD_DIR/$SERVICE_NAME"
  rm -rf "$SYSTEMD_DIR/$SERVICE_NAME.d"
  systemctl daemon-reload || true
  log_ok "systemd service removed"
  if [ -f "$APACHE_DIR/conf-available/$APACHE_CONF_NAME.conf" ] || [ -e "$APACHE_DIR/conf-enabled/$APACHE_CONF_NAME.conf" ]; then
    a2disconf -q "$APACHE_CONF_NAME" >/dev/null 2>&1 || true
    rm -f "$APACHE_DIR/conf-available/$APACHE_CONF_NAME.conf"
    if apache2ctl configtest >/dev/null 2>&1; then
      systemctl reload apache2 || true
    fi
    log_ok "Apache proxy configuration removed (proxy modules stay enabled; other services may use them)"
  fi
  if id -u "$SERVICE_ACCOUNT" >/dev/null 2>&1; then
    userdel "$SERVICE_ACCOUNT" >/dev/null 2>&1 && log_ok "System account '$SERVICE_ACCOUNT' removed" || true
  fi
}
