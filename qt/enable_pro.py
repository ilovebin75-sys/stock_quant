"""tqqq_pro / sqqq_pro 실주문 켜기 (enabled + sell_enabled). 백업 후 적용, 켜진 종목 중복 검사."""
import json, shutil, sys
from pathlib import Path
p = Path.home() / "stock_quant" / "qt_config.json"
shutil.copy(p, str(p) + ".bak_20261121_enable_pro")
c = json.loads(p.read_text())
if c["strategies"]["tqqq"].get("enabled"):
    sys.exit("tqqq 가 켜져 있어 중단 (같은 종목)")
for sid in ("tqqq_pro", "sqqq_pro"):
    c["strategies"][sid]["enabled"] = True
    c["strategies"][sid]["sell_enabled"] = True
seen = {}
for k, v in c["strategies"].items():
    if v.get("enabled"):
        assert v["symbol"] not in seen, ("중복 종목", v["symbol"], k, seen[v["symbol"]]); seen[v["symbol"]] = k
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
print({k: (v.get("enabled"), v.get("sell_enabled")) for k, v in c["strategies"].items()})
