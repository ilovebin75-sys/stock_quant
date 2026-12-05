#!/bin/bash
# 나스닥선물 관찰 자동 실행 해제
LABEL="com.qt.intraday.watch"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "해제 완료: $LABEL"
