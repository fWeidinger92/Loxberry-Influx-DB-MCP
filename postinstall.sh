#!/usr/bin/env bash
# Runs as user loxberry after the plugin files were copied (install and upgrade).
. "$6/bin/system/common.sh"
imcp_init "$@"
umask 027
imcp_restore
mkdir -p "$PCONFIG" "$PSTATE" "$PLOG"
imcp_setup_venv || exit 2
imcp_initial_settings
exit 0
