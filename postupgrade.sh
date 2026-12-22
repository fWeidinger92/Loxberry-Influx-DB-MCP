#!/usr/bin/env bash
# Runs as user loxberry after postinstall.sh (upgrade only).
. "$6/bin/system/common.sh"
imcp_init "$@"
imcp_cleanup_backup
log_ok "Upgrade to $PVERSION finished; configuration preserved"
exit 0
