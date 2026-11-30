#!/bin/bash
launchctl bootout "gui/$(id -u)/com.qt.k2.weekly" 2>/dev/null && echo "k2계좌 주간 매매실적 자동 발송 해제" || echo "등록돼 있지 않음"
