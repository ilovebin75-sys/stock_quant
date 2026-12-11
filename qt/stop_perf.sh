#!/bin/bash
launchctl bootout "gui/$(id -u)/com.qt.perf" 2>/dev/null && echo "계좌별 성과 자동 기록 해제" || echo "등록돼 있지 않음"
