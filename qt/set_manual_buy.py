"""앱에서 직접 산 수량을 장부에 자동 반영 (auto_rebase_manual_buy). 사용: python3 qt/set_manual_buy.py [on|off]
수동매도 자동반영이 켜진 전략 전체(켜진/꺼진 모두)에 적용. 백업 후 저장하고 다시 읽어 검증."""
import json, shutil, sys
from pathlib import Path
mode = sys.argv[1] if len(sys.argv) > 1 else "on"
assert mode in ("on", "off"), "사용: set_manual_buy.py on|off"
flag = mode == "on"
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
ids = [k for k, v in S.items() if v.get("auto_rebase_manual_sell") is True]
assert ids, "대상 없음"
shutil.copy(p, str(p) + ".bak_20261123_manualbuy")
for k in ids: S[k]["auto_rebase_manual_buy"] = flag
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
chk = json.loads(p.read_text())["strategies"]
assert all(chk[k].get("auto_rebase_manual_buy") is flag for k in ids), "저장 실패"
print(f"저장 확인 완료. auto_rebase_manual_buy={flag} 대상 {len(ids)}개:", ", ".join(ids))
print("켜진 전략:", {k: chk[k].get("auto_rebase_manual_buy") for k, v in chk.items() if v.get("enabled")})
