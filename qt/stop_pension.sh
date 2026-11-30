#!/bin/bash
launchctl bootout "gui/$(id -u)/com.pension.etfreport" 2>/dev/null && echo "연금 ETF 리포트 자동 발송 해제 완료" || echo "등록돼 있지 않음"
