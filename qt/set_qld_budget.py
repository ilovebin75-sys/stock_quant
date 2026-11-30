"""qld_pro / qid_pro 매수 수량을 '예산(원) 안 최대 주수'로 변경. 사용: python3 qt/set_qld_budget.py [예산원=200000] [환율=1400]. 저장 후 다시 읽어 확인."""
import json, shutil, sys
from pathlib import Path
budget = sys.argv[1] if len(sys.argv) > 1 else "200000"
fx = sys.argv[2] if len(sys.argv) > 2 else "1400"
assert int(budget) > 0 and int(fx) > 0
p = Path.home() / "stock_quant" / "qt_config.json"
shutil.copy(p, str(p) + ".bak_20261121_budget")
c = json.loads(p.read_text()); S = c["strategies"]
for sid in ("qld_pro", "qid_pro"):
    pr = S[sid]["params"]
    pr.pop("a_qty", None); pr["a_budget_krw"] = budget; pr["fx_krw_per_usd"] = fx
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
chk = json.loads(p.read_text())["strategies"]
for sid in ("qld_pro", "qid_pro"):
    pr = chk[sid]["params"]
    assert pr["a_budget_krw"] == budget and pr["fx_krw_per_usd"] == fx and "a_qty" not in pr, "저장 실패"
    print(sid, "저장 확인 완료: 예산", pr["a_budget_krw"], "원 / 환율", pr["fx_krw_per_usd"], "| 켜짐", chk[sid]["enabled"], "매도", chk[sid]["sell_enabled"])
