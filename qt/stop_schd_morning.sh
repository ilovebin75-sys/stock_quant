#!/bin/bash
launchctl bootout "gui/$(id -u)/com.qt.schd.morning" 2>/dev/null && echo "SCHD 아침 리포트 자동 발송 해제" || echo "등록돼 있지 않음"
