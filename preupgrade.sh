#!/usr/bin/env bash
# Runs as user loxberry before the old plugin files are removed (upgrade only).
# LoxBerry deletes config and data folders during upgrades, so save them first.
. "$6/bin/system/common.sh"
imcp_init "$@"
log_info "Backing up configuration before upgrade to $BACKUP_DIR"
imcp_backup
exit 0
