"""bin 계좌 보유 수량 변동 내역을 CSV 로 내보낸다 (읽기 전용: 저널 DB 와 설정 파일을 읽기만 함, 주문·설정 변경 없음).
사용: cd ~/stock_quant && python3 qt/export_qty_history.py [시작일 YYYYMMDD=20261111]
결과: qt/qty_history.csv (행: 날짜, 전략, 종목, 구분, 변동수량, 변동후수량, 가격, 상태, 비고) + qt/qty_summary.csv (전략별 현재 수량).
수량은 '시작 보유(설정의 initial_position + 편입) -> 자동 체결 -> 장부 재설정(수동 매매 반영)' 순서로 다시 계산한다."""
import csv, json, sqlite3, sys
from pathlib import Path
start = sys.argv[1] if len(sys.argv) > 1 else "20261111"
root = Path.home() / "stock_quant"
cfg = json.loads((root / "qt_config.json").read_text())
db = Path(str(cfg["global"].get("journal_path", "~/stock_quant/qt_state/journal.sqlite3"))).expanduser()
con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
con.row_factory = sqlite3.Row
ev = {}
for r in con.execute("SELECT strategy_id,symbol,trading_day,slot,side,qty,filled_qty,fill_price,limit_price,state,order_type,updated_utc "
                     "FROM intents WHERE trading_day>=? ORDER BY trading_day,updated_utc", (start,)):
    ev.setdefault(r["strategy_id"], []).append(("I", r["trading_day"], r["updated_utc"], dict(r)))
for r in con.execute("SELECT strategy_id,created_utc,trading_day,shares,avg_cost,reason FROM rebases WHERE trading_day>=? ORDER BY created_utc", (start,)):
    ev.setdefault(r["strategy_id"], []).append(("R", r["trading_day"], r["created_utc"], dict(r)))
rows, summ = [], []
for sid, lst in sorted(ev.items()):
    sc = cfg["strategies"].get(sid, {}); sym = sc.get("symbol", "")
    ip = sc.get("initial_position", {}) or {}
    sh = int(ip.get("shares", 0) or 0)
    # 설정의 편입(transfer_in)은 최초 보유로 취급
    for t in sc.get("transfer_in", []) or []:
        sh += int(t.get("shares", 0) or 0)
    rows.append([start, sid, sym, "시작 보유(설정)", "", sh, ip.get("avg_cost", ""), "", "initial_position + transfer_in"])
    for kind, day, ts, d in sorted(lst, key=lambda x: (x[1], x[2])):
        if kind == "I":
            f = int(d["filled_qty"] or 0)
            if f <= 0: continue
            delta = f if d["side"] == "BUY" else -f
            sh += delta
            rows.append([day, sid, sym, "자동 매수" if d["side"] == "BUY" else "자동 매도", delta, sh, d["fill_price"] or d["limit_price"], d["state"], f'{d["slot"]} {d["order_type"]} 주문 {d["qty"]}주 중 {f}주 체결'])
        else:
            delta = int(d["shares"]) - sh
            sh = int(d["shares"])
            rows.append([day, sid, sym, "장부 재설정(수동 매매 반영)", delta, sh, d["avg_cost"], "", d["reason"]])
    summ.append([sid, sym, sh, "켜짐" if sc.get("enabled") else "꺼짐"])
rows.sort(key=lambda r: (str(r[0]), r[1]))
hdr = ["날짜(NY)", "전략", "종목", "구분", "변동수량", "변동후수량", "가격", "상태", "비고"]
with open(root / "qt" / "qty_history.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f); w.writerow(hdr); w.writerows(rows)
with open(root / "qt" / "qty_summary.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f); w.writerow(["전략", "종목", "현재수량(재계산)", "켜짐"]); w.writerows(summ)
print(f"저장 완료: qt/qty_history.csv {len(rows)}행, qt/qty_summary.csv {len(summ)}전략 (읽기 전용 내보내기)")
