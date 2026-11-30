#!/bin/bash
launchctl bootout "gui/$(id -u)/com.qt.weekly" 2>/dev/null && echo "주간 매매실적 자동 발송 해제" || echo "등록돼 있지 않음"
