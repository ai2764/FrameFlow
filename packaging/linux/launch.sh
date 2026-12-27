#!/bin/bash
set -eu
umask 077
root="$(dirname "$(readlink -f "$0")")"
export FRAMEFLOW_BUNDLE="$root"
state="${XDG_DATA_HOME:-$HOME/.local/share}/frameflow"
mkdir -p "$state"
export FRAMEFLOW_HOME="${FRAMEFLOW_HOME:-$state/projects}"
export FRAMEFLOW_CONFIG="${FRAMEFLOW_CONFIG:-$state/settings.local.json}"
cd "$root/app"
exec "$root/python/bin/python3" -E -s -B -u launch.py "$@"
