"""전환 전략들의 매수 수량을 '예산(원) 안 최대 주수'로 변경. 사용: python3 qt/set_budget_pro.py 전략id[,전략id...] [예산원=200000] [환율=1400]. 저장 후 다시 읽어 확인."""
import json, shutil, sys
from pathlib import Path
if len(sys.argv) < 2: sys.exit("사용: set_budget_pro.py usd_pro,ssg_pro,sso_pro,sds_pro [예산] [환율]")
ids = sys.argv[1].split(","); budget = sys.argv[2] if len(sys.argv) > 2 else "200000"; fx = sys.argv[3] if len(sys.argv) > 3 else "1400"
assert int(budget) > 0 and int(fx) > 0
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
for sid in ids: assert sid in S and sid.endswith("_pro"), ("없거나 전환 전략이 아님", sid)
shutil.copy(p, str(p) + ".bak_20261121_budget2")
for sid in ids:
    pr = S[sid]["params"]; pr.pop("a_qty", None); pr["a_budget_krw"] = budget; pr["fx_krw_per_usd"] = fx
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
chk = json.loads(p.read_text())["strategies"]
for sid in ids:
    pr = chk[sid]["params"]
    assert pr["a_budget_krw"] == budget and pr["fx_krw_per_usd"] == fx and "a_qty" not in pr, "저장 실패"
    print(sid, "저장 확인 완료: 예산", pr["a_budget_krw"], "원 / 환율", pr["fx_krw_per_usd"], "| 켜짐", chk[sid]["enabled"], "매도", chk[sid]["sell_enabled"])
