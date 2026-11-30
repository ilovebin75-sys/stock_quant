"""spxl 끄기 + spxl_pro 켜기(보유 SPXL 입고 등록). spxs_pro 는 설정만 추가하고 꺼둔다. 사용: python3 qt/switch_spxl_pro.py <SPXL보유수량> [SPXS거래소=NYSE]"""
import json, shutil, sys
from pathlib import Path
if len(sys.argv) < 2: sys.exit("사용: switch_spxl_pro.py <SPXL보유수량> [SPXS거래소]")
n = int(sys.argv[1]); exs = (sys.argv[2] if len(sys.argv) > 2 else "NYSE").upper()
assert n >= 0 and exs in ("NASDAQ", "NYSE", "AMEX")
cfgp = Path.home() / "stock_quant" / "qt_config.json"
tpl = json.loads((Path(__file__).parent / "tests" / "template_config.json").read_text())["strategies"]
shutil.copy(cfgp, str(cfgp) + ".bak_20261121_spxlpro_on")
c = json.loads(cfgp.read_text()); S = c["strategies"]
for sid, ex in (("spxl_pro", "NYSE"), ("spxs_pro", exs)):
    if sid not in S:
        b = json.loads(json.dumps(tpl[sid])); b.update(enabled=False, sell_enabled=False, exchange=ex, history_start="20261123")
        b["params"]["signal_exchange"] = "NYSE"
        S[sid] = b
S["spxl"]["enabled"] = False
S["spxl_pro"].update(enabled=True, sell_enabled=True, auto_rebase_manual_sell=True)
if n:
    S["spxl_pro"]["transfer_in"] = [{"id": "spxl_pro_initial_20261121", "shares": n}]
S["spxs_pro"].update(enabled=False, sell_enabled=False)
seen = {}
for k, v in S.items():
    if v.get("enabled"):
        assert v["symbol"] not in seen, ("중복 종목", v["symbol"], k, seen[v["symbol"]]); seen[v["symbol"]] = k
cfgp.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
print({k: (v.get("enabled"), v.get("sell_enabled")) for k, v in S.items() if k in ("spxl", "spxl_pro", "spxs_pro")})
print("spxl_pro transfer_in:", S["spxl_pro"].get("transfer_in"), "| tp", S["spxl_pro"]["params"]["tp_multiplier"], "a_qty", S["spxl_pro"]["params"]["a_qty"])
