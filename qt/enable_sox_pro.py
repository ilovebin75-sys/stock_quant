"""soxl_pro / soxs_pro 실주문 켜기 (enabled + sell_enabled). 백업 후 적용, 켜진 종목 중복 검사."""
import json, shutil
from pathlib import Path
p = Path.home() / "stock_quant" / "qt_config.json"
shutil.copy(p, str(p) + ".bak_20261121_sox_on")
c = json.loads(p.read_text()); S = c["strategies"]
for sid, sym in (("soxl_pro", "SOXL"), ("soxs_pro", "SOXS")):
    assert S[sid]["symbol"] == sym and S[sid]["exchange"] == "NYSE" and S[sid]["params"]["signal_exchange"] == "NYSE"
    assert S[sid]["params"]["a_qty"] == 4
    S[sid].update(enabled=True, sell_enabled=True)
seen = {}
for k, v in S.items():
    if v.get("enabled"):
        assert v["symbol"] not in seen, ("중복 종목", v["symbol"], k, seen[v["symbol"]]); seen[v["symbol"]] = k
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
print({k: (v.get("enabled"), v.get("sell_enabled")) for k, v in S.items() if v.get("enabled")})
