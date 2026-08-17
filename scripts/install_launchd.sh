#!/usr/bin/env bash
# Install JobPilot as a launchd user agent so it survives logout and reboot.
#
#   ./scripts/install_launchd.sh          install + start
#   ./scripts/install_launchd.sh --web    also run the review UI as an agent
#   ./scripts/install_launchd.sh --remove uninstall both
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$ROOT/.venv"
AGENTS="$HOME/Library/LaunchAgents"
AGENT_PLIST="$AGENTS/com.jobpilot.agent.plist"
WEB_PLIST="$AGENTS/com.jobpilot.web.plist"

unload() {
  for p in "$AGENT_PLIST" "$WEB_PLIST"; do
    [ -f "$p" ] && launchctl bootout "gui/$(id -u)" "$p" 2>/dev/null || true
  done
}

if [[ "${1:-}" == "--remove" ]]; then
  unload
  rm -f "$AGENT_PLIST" "$WEB_PLIST"
  echo "removed."
  exit 0
fi

[ -x "$VENV/bin/jobpilot" ] || {
  echo "error: $VENV/bin/jobpilot not found. Run the install steps in README.md first." >&2
  exit 1
}

mkdir -p "$AGENTS" "$ROOT/data"
unload

sed -e "s|__ROOT__|$ROOT|g" -e "s|__VENV__|$VENV|g" \
  "$ROOT/scripts/com.jobpilot.agent.plist" > "$AGENT_PLIST"
launchctl bootstrap "gui/$(id -u)" "$AGENT_PLIST"
echo "installed: com.jobpilot.agent  (logs: $ROOT/data/agent.log)"

if [[ "${1:-}" == "--web" ]]; then
  sed -e "s|__ROOT__|$ROOT|g" -e "s|__VENV__|$VENV|g" \
      -e "s|com.jobpilot.agent|com.jobpilot.web|" \
      -e "s|<string>run</string>|<string>web</string>|" \
      -e "s|data/agent.log|data/web.log|" -e "s|data/agent.err.log|data/web.err.log|" \
    "$ROOT/scripts/com.jobpilot.agent.plist" > "$WEB_PLIST"
  launchctl bootstrap "gui/$(id -u)" "$WEB_PLIST"
  echo "installed: com.jobpilot.web   (http://127.0.0.1:8787)"
fi

cat <<EOF

The agent only runs while the Mac is awake. To keep it working overnight:
    sudo pmset -a sleep 0        # never sleep on power
or schedule wakeups with 'pmset repeat'.

Useful:
    launchctl print gui/$(id -u)/com.jobpilot.agent   # status
    tail -f "$ROOT/data/agent.log"                     # logs
    ./scripts/install_launchd.sh --remove              # uninstall
EOF
