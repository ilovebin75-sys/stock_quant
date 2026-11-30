"""spxl_pro / spxs_pro 실주문 켜기 (enabled + sell_enabled). 백업 후 적용, 켜진 종목 중복 검사."""
import json, shutil
from pathlib import Path
p = Path.home() / "stock_quant" / "qt_config.json"
shutil.copy(p, str(p) + ".bak_20261121_spxlpro_on")
c = json.loads(p.read_text()); S = c["strategies"]
for sid, sym in (("spxl_pro", "SPXL"), ("spxs_pro", "SPXS")):
    s = S[sid]
    assert s["symbol"] == sym and s["exchange"] == "NYSE" and s["params"]["signal_symbol"] == "SPXL" and s["params"]["signal_exchange"] == "NYSE"
    assert s["params"]["a_qty"] == 1 and s["params"]["tp_multiplier"] == "1.12"
    s.update(enabled=True, sell_enabled=True)
seen = {}
for k, v in S.items():
    if v.get("enabled"):
        assert v["symbol"] not in seen, ("중복 종목", v["symbol"], k, seen[v["symbol"]]); seen[v["symbol"]] = k
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
print({k: (v.get("enabled"), v.get("sell_enabled")) for k, v in S.items() if v.get("enabled")})
