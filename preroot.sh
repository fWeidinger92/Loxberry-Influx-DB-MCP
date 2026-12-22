#!/usr/bin/env bash
# Runs as root before anything else (install and upgrade): stop a running service.
. "$6/bin/system/common.sh"
imcp_init "$@"
log_info "InfluxDB MCP $PVERSION: pre-root checks"
if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet "$SERVICE_NAME" 2>/dev/null; then
  systemctl stop "$SERVICE_NAME" && log_ok "Stopped running MCP service for the update"
fi
exit 0
