#!/usr/bin/env bash
# Runs as user loxberry before the plugin files are installed: check prerequisites.
. "$6/bin/system/common.sh"
imcp_init "$@"
if ! command -v python3 >/dev/null 2>&1; then
  log_err "python3 is not installed"
  exit 2
fi
if ! imcp_python_ok; then
  log_err "Python 3.11 or newer is required, found $(python3 --version 2>&1). Please update LoxBerry."
  exit 2
fi
log_ok "Python $(python3 -c 'import platform; print(platform.python_version())') on $(uname -m)"
exit 0
