#!/bin/bash
launchctl bootout "gui/$(id -u)/com.qqqm.mailreport" 2>/dev/null && echo "메일 발송 해제 완료" || echo "등록돼 있지 않음"
