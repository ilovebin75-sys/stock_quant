#!/usr/bin/env python3
"""일일 리포트를 텔레그램으로 발송 (메일과 같은 본문). 주문과 무관한 읽기 전용 알림.
설정 파일: ~/stock_quant/qt_telegram.json  {"token","chat_id"}  (권한 600, 토큰은 이 파일에만 저장)
- HTTPS 인증서 검증은 항상 켠다 (mail_report.make_ssl_context 와 동일한 CA 목록).
- 4096자 제한이 있어 줄 단위로 나눠 여러 메시지로 보낸다.
- 실패해도 예외를 위로 올려 호출자(mail_report)가 '메일은 계속, 매매에는 영향 없음' 으로 처리한다.
- 오류 메시지에는 토큰이 절대 들어가지 않는다.
"""
import json
import urllib.error
import urllib.request
from pathlib import Path

TG_CFG = "~/stock_quant/qt_telegram.json"
API = "https://api.telegram.org/bot{token}/{method}"
MAX_LEN = 3800                                            # 한도 4096 보다 여유 있게


def load_tg_cfg(path=TG_CFG, required=False):
    """설정이 없으면 None (텔레그램을 쓰지 않는 상태). required=True 면 없을 때 예외."""
    p = Path(path).expanduser()
    if not p.is_file():
        if required:
            raise RuntimeError("TELEGRAM_CONFIG_MISSING")
        return None
    c = json.loads(p.read_text())
    for k in ("token", "chat_id"):
        if not str(c.get(k, "")).strip():
            raise RuntimeError("TELEGRAM_CONFIG_INCOMPLETE_" + k)
    return {"token": str(c["token"]).strip(), "chat_id": str(c["chat_id"]).strip()}


def split_text(text, limit=MAX_LEN):
    """줄 단위로 limit 이하 조각으로 나눈다. 한 줄이 limit 보다 길면 그 줄만 강제로 자른다."""
    chunks, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(line[:limit])
            line = line[limit:]
        add = line if not cur else cur + "\n" + line
        if len(add) > limit:
            chunks.append(cur)
            cur = line
        else:
            cur = add
    if cur or not chunks:
        chunks.append(cur)
    return chunks


def _post(cfg, method, payload, opener=None, ssl_ctx=None):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(API.format(token=cfg["token"], method=method), data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        if opener is not None:
            resp = opener(req, timeout=20)
        else:
            from .mail_report import make_ssl_context
            resp = urllib.request.urlopen(req, timeout=20, context=ssl_ctx or make_ssl_context())
        with resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError("TELEGRAM_HTTP_%s" % exc.code) from None      # URL(토큰 포함)을 메시지에 넣지 않는다
    except Exception as exc:
        raise RuntimeError("TELEGRAM_FAILED_%s" % type(exc).__name__) from None
    if not isinstance(body, dict) or body.get("ok") is not True:
        raise RuntimeError("TELEGRAM_NOT_OK")
    return body


def send(cfg, text, opener=None, ssl_ctx=None):
    """text 를 필요하면 여러 메시지로 나눠 보낸다. 보낸 메시지 수를 돌려준다."""
    parts = split_text(text)
    n = len(parts)
    for i, part in enumerate(parts, 1):
        msg = part if n == 1 else "(%d/%d)\n%s" % (i, n, part)
        _post(cfg, "sendMessage", {"chat_id": cfg["chat_id"], "text": msg,
                                   "disable_web_page_preview": True}, opener, ssl_ctx)
    return n


def find_chat_id(token, opener=None, ssl_ctx=None):
    """봇에게 먼저 말을 건 사람의 chat_id 를 찾는다 (설정 스크립트용). 없으면 None."""
    body = _post({"token": token}, "getUpdates", {"timeout": 0}, opener, ssl_ctx)
    ids = []
    for u in body.get("result", []):
        chat = (u.get("message") or {}).get("chat") or {}
        if chat.get("type") == "private" and chat.get("id") is not None:
            ids.append(str(chat["id"]))
    return ids[-1] if ids else None


def main(argv=None):
    import argparse
    import sys
    p = argparse.ArgumentParser(description="텔레그램 설정 보조")
    p.add_argument("--find-chat-id", action="store_true", help="토큰(환경변수 QT_TG_TOKEN)으로 chat_id 출력")
    p.add_argument("--test", action="store_true", help="저장된 설정으로 테스트 메시지 발송")
    a = p.parse_args(argv)
    try:
        if a.find_chat_id:
            import os
            cid = find_chat_id(os.environ["QT_TG_TOKEN"])
            if not cid:
                print("NO_CHAT")
                sys.exit(3)
            print(cid)
        elif a.test:
            send(load_tg_cfg(required=True), "[QQQM] 텔레그램 테스트\n이 메시지가 보이면 폰 알림 설정이 정상입니다.")
            print("텔레그램 테스트 발송 완료")
    except Exception as exc:
        print("텔레그램 실패: %s" % exc, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
