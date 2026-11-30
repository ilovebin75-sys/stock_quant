#!/usr/bin/env python3
"""일일 리포트를 메일로 발송 (읽기 전용 리포트 + 메일 전송만. 주문과 무관).
  python -m qt.mail_report          리포트를 메일로 발송
  python -m qt.mail_report --test   테스트 메일 발송
설정 파일: ~/stock_quant/qt_mail.json  {"host","port","user","password","to"}  (권한 600, 비밀번호는 이 파일에만 저장)
"""
import argparse
import json
import smtplib
import ssl
import sys
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

from .core.common import NY

MAIL_CFG = "~/stock_quant/qt_mail.json"


def load_mail_cfg(path=MAIL_CFG):
    p = Path(path).expanduser()
    if not p.is_file():
        raise RuntimeError("MAIL_CONFIG_MISSING")
    c = json.loads(p.read_text())
    for k in ("host", "port", "user", "password", "to"):
        if not c.get(k):
            raise RuntimeError("MAIL_CONFIG_INCOMPLETE_" + k)
    return c


def build_message(c, subject, body):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = c["user"], c["to"], subject
    m.set_content(body)                                   # UTF-8 일반 텍스트
    return m


def make_ssl_context():
    """서버 인증서 검증은 항상 켠다. 파이썬 기본 인증서 목록이 비어 있는 환경(uv 도구 환경 등)을 위해
    certifi 목록, 없으면 macOS 기본 목록(/etc/ssl/cert.pem)을 사용한다."""
    cafile = None
    try:
        import certifi
        cafile = certifi.where()
    except ImportError:
        if Path("/etc/ssl/cert.pem").is_file():
            cafile = "/etc/ssl/cert.pem"
    return ssl.create_default_context(cafile=cafile)


def send(c, subject, body, smtp_factory=None):
    """465 는 SSL, 그 외(587)는 STARTTLS. 비밀번호는 로그/본문에 남기지 않는다."""
    msg = build_message(c, subject, body)
    ctx = make_ssl_context()
    if int(c["port"]) == 465:
        srv = (smtp_factory or smtplib.SMTP_SSL)(c["host"], 465, timeout=30, context=ctx)
    else:
        srv = (smtp_factory or smtplib.SMTP)(c["host"], int(c["port"]), timeout=30)
    with srv:
        if int(c["port"]) != 465:
            srv.starttls(context=ctx)
        srv.login(c["user"], c["password"])
        srv.send_message(msg)


def notify_telegram(text, tg_send=None, tg_cfg=None):
    """텔레그램 설정이 있으면 같은 내용을 보낸다. 설정이 없으면 건너뜀(None), 성공 True, 실패 False."""
    try:
        from . import notify_telegram as tg
        cfg = tg_cfg if tg_cfg is not None else tg.load_tg_cfg()
        if cfg is None:
            return None
        (tg_send or tg.send)(cfg, text)
        return True
    except Exception as exc:                              # 폰 알림 실패가 메일/매매에 영향을 주지 않는다
        print(f"텔레그램 발송 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
        return False


def account_label(config_path):
    """메일·텔레그램 제목 머리말. 설정 global.account_label, 없으면 프로필에서 (quant_bin -> bin계좌, quant_k2 -> k2계좌).
    설정을 못 읽으면 예전 머리말 QQQM."""
    try:
        gl = json.loads(Path(config_path).expanduser().read_text()).get("global", {})
    except Exception:
        return "QQQM"
    if gl.get("account_label"):
        return str(gl["account_label"])
    prof = str(gl.get("profile", "quant_bin"))
    return (prof[len("quant_"):] if prof.startswith("quant_") else prof) + "계좌"


def main(argv=None):
    p = argparse.ArgumentParser(description="QT 일일 리포트 메일 + 텔레그램 발송")
    p.add_argument("--test", action="store_true")
    p.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config.json"))
    p.add_argument("--strategy", default="all", help="전략 id 또는 all(켜진 전략 전부)")
    p.add_argument("--days", type=int, default=7)
    a = p.parse_args(argv)
    day = datetime.now(NY).strftime("%Y-%m-%d")
    tag = f"[{account_label(a.config)}]"                     # 계좌별 제목: [bin계좌] / [k2계좌]
    ok = True
    try:
        if a.test:
            subject, body = f"{tag} 테스트 메일", "이 메일이 보이면 메일 설정이 정상입니다."
        else:
            from .report import render_all
            body = render_all(a.config, a.strategy, a.days)
            if not body.strip():
                body = "켜진 전략이 없습니다 (설정 파일의 enabled 확인). 주문도 나가지 않습니다."
            bad = "BLOCKED" in body or "확인 필요" in body or "조회 실패" in body or "⚠" in body
            subject = (f"{tag} 일일 리포트 {day}" + (" ⚠ 확인 필요" if bad else "")
                       + (" · 예산부족" if "[예산 부족]" in body else ""))       # 1주도 못 사는 전략이 있으면 제목에 표시
            body = f"계좌: {tag[1:-1]} · 설정 {Path(a.config).name}\n\n" + body
    except Exception as exc:
        print(f"리포트 생성 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
        subject, body = f"{tag} 리포트 생성 실패 {day} ⚠", f"리포트를 만들지 못했습니다: {type(exc).__name__}"
        ok = False
    try:                                                   # 메일과 텔레그램은 서로 독립 (한쪽 실패가 다른 쪽을 막지 않음)
        send(load_mail_cfg(), subject, body)
        print("메일 발송 완료")
    except Exception as exc:
        print(f"메일 발송 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
        ok = False
    tg = notify_telegram(subject + "\n\n" + body)
    if tg:
        print("텔레그램 발송 완료")
    elif tg is False:
        ok = False
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
