#!/usr/bin/env bash
# Repairs ownership and permissions of the plugin's runtime directories. Runs as root
# (systemd ExecStartPre=+ and postroot.sh). Never touches anything outside the plugin folders.
set -u

CONFIG_DIR="${INFLUXDBMCP_CONFIG_DIR:?}"
STATE_DIR="${INFLUXDBMCP_STATE_DIR:?}"
LOG_DIR="${INFLUXDBMCP_LOG_DIR:?}"
SVC="${SERVICE_USER:-influxdbmcp}"
OWNER="${IMCP_OWNER:-loxberry}"

if [ "$(id -u)" != "0" ] && [ -z "${IMCP_TEST:-}" ]; then
  echo "fix-permissions.sh must run as root" >&2
  exit 0
fi

mkdir -p "$CONFIG_DIR" "$STATE_DIR" "$LOG_DIR"
if [ "$SVC" = "$OWNER" ]; then
  GROUP="$OWNER"
else
  GROUP="$SVC"
fi

# Config: written by the web UI (loxberry), readable by the service group only. setgid keeps the group.
chown "$OWNER:$GROUP" "$CONFIG_DIR"
chmod 2750 "$CONFIG_DIR"
find "$CONFIG_DIR" -mindepth 1 -maxdepth 1 -type f -exec chown "$OWNER:$GROUP" {} + -exec chmod 0640 {} +

# Runtime state: written by the service, readable by the web UI.
chown "$SVC:$OWNER" "$STATE_DIR"
chmod 0755 "$STATE_DIR"
find "$STATE_DIR" -mindepth 1 -maxdepth 1 -type f -exec chown "$SVC:$OWNER" {} + -exec chmod 0644 {} +

# Logs: directory group-writable for the service (rotation), files readable for the log viewer.
chown "$OWNER:$GROUP" "$LOG_DIR"
chmod 2775 "$LOG_DIR"
find "$LOG_DIR" -mindepth 1 -maxdepth 1 -type f -name 'service.log*' -exec chown "$SVC:$GROUP" {} + -exec chmod 0644 {} +
exit 0
