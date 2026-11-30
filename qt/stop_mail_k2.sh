#!/bin/bash
launchctl bootout "gui/$(id -u)/com.qt.k2.mailreport" 2>/dev/null && echo "k2계좌 리포트 발송 해제 완료" || echo "등록돼 있지 않음"
