#!/usr/bin/env bash
# Runs as root at the end of install/upgrade: service account, permissions, systemd and Apache.
. "$6/bin/system/common.sh"
imcp_init "$@"
rc=0
imcp_ensure_account
imcp_install_service || rc=1
imcp_install_apache || rc=1
imcp_start_service
log_info "MCP endpoint: https://<loxberry>/plugins/$PFOLDER/mcp - create an access token in the plugin settings"
exit $rc
