#!/bin/bash
launchctl bootout "gui/$(id -u)/com.qqqm.runner" 2>/dev/null && echo "자동 실행 해제 완료" || echo "등록돼 있지 않음"
