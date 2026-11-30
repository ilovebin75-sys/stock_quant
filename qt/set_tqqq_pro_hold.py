"""tqqq 전략 끄기 + tqqq_pro 에 보유 TQQQ 2주(평단 51.275) 입고 등록. tqqq_pro 는 꺼진 채로 둔다. 실행 전 백업."""
import json, shutil
from pathlib import Path
p = Path.home() / "stock_quant" / "qt_config.json"
shutil.copy(p, str(p) + ".bak_20261120_hold")
c = json.loads(p.read_text())
c["strategies"]["tqqq"]["enabled"] = False
t = c["strategies"]["tqqq_pro"]
t["enabled"] = False
t["transfer_in"] = [{"id": "tqqq_pro_initial_20261120", "shares": 2}]
t["auto_rebase_manual_sell"] = True
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
print({k: (v.get("enabled"), v.get("sell_enabled")) for k, v in c["strategies"].items()})
print("tqqq_pro transfer_in:", t["transfer_in"])
