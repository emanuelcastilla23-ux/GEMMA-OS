#!/usr/bin/env bash
cd "$HOME/avatar" || exit 1
export DISPLAY="${DISPLAY:-:0}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=/run/user/$(id -u)/bus}"
python3 "$HOME/avatar/vigilancia_rama.py" --daemon >> /tmp/vigilancia_rama.log 2>&1
