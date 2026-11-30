#!/bin/bash
set -euo pipefail
cd "$HOME/stock_quant"
if [[ ! -f qqqm_live_auto_scheduled.py ]]; then echo 'Missing qqqm_live_auto_scheduled.py in ~/stock_quant'; exit 1; fi
if [[ ! -x .venv/bin/python3 ]]; then echo 'Missing .venv/bin/python3'; exit 1; fi
.venv/bin/python3 -m py_compile qqqm_live_auto_scheduled.py
mkdir -p qqqm_state "$HOME/Library/LaunchAgents"
cp -p qqqm_live_auto.py "qqqm_live_auto_backup_before_autorun_$(date +%Y%m%d_%H%M%S).py"
cp qqqm_live_auto_scheduled.py qqqm_live_auto.py
PLIST="$HOME/Library/LaunchAgents/com.qqqm.quant.scheduled.plist"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.qqqm.quant.scheduled</string>
<key>ProgramArguments</key><array>
<string>$HOME/stock_quant/.venv/bin/python3</string>
<string>$HOME/stock_quant/qqqm_live_auto.py</string>
<string>scheduled</string>
</array>
<key>WorkingDirectory</key><string>$HOME/stock_quant</string>
<key>StartInterval</key><integer>300</integer>
<key>RunAtLoad</key><true/>
<key>StandardOutPath</key><string>$HOME/stock_quant/qqqm_state/scheduler_stdout.log</string>
<key>StandardErrorPath</key><string>$HOME/stock_quant/qqqm_state/scheduler_stderr.log</string>
</dict></plist>
EOF
plutil -lint "$PLIST"
launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/com.qqqm.quant.scheduled"
echo 'QQQM AUTO SCHEDULER INSTALLED (EVERY 300 SECONDS)'
echo 'LIVE ORDERS: BLOCKED / OBSERVATION ONLY'
echo "STOP: launchctl bootout gui/$(id -u) '$PLIST'"
