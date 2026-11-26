#!/bin/bash
# No-root alternative to the systemd unit. Add to the frappe user's crontab:
#   * * * * * /home/frappe/dreamtech-bench/apps/server_monitoring/deploy/agent-keepalive.sh
# The launch is guarded by a lock file, so this line starts the agent after a reboot or crash and is a no-op the rest of the time.
APP=/home/frappe/dreamtech-bench/apps/server_monitoring
LOG_DIR="$HOME/.local/state/server-monitor"
mkdir -p "$LOG_DIR"
cd "$APP" || exit 1
# flock -n: if a previous launch still holds the lock, do nothing at all.
nohup flock -n "$LOG_DIR/keepalive.lock" \
	/home/frappe/dreamtech-bench/env/bin/python -m server_monitoring.agent >> "$LOG_DIR/agent.log" 2>&1 &
